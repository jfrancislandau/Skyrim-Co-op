#!/usr/bin/env python3
"""Shared Mantella dialogue for Skyrim Together co-op.

Mantella (AI NPC conversations) runs only on the host PC: Mantella.exe plus a
local Ollama model on the host's GPU. When an NPC speaks, Skyrim Together sends
the partner only the *path* of the voice file (DialogueRequest), and the
partner's game plays that path from its own disk. Mantella reuses two voice-file
slots for every line, so this tool copies each new line from the host to the
friend the moment Mantella writes it. The friend's game then plays the same
audio (and lip sync) the host hears, and STR syncs the subtitle text itself.

  python -I tools/mantella_mirror.py setup-host        # host, once: Mantella config.ini + Ollama model
  python -I tools/mantella_mirror.py check             # host: is everything ready?
  python -I tools/mantella_mirror.py host              # host, every session: serve voice lines (TCP 10579)
  python -I tools/mantella_mirror.py join HOST [--save]  # friend, every session: receive them

The shared secret is the Skyrim Together server password (sPassword in
Server/config/STServer.ini). The host reads it from there; the friend passes
--password, or is asked once and can keep it with --save (stored in .work/).
Standard library only.
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import json
import os
import queue
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

if sys.version_info < (3, 10):
    sys.exit("Python 3.10 or newer is needed.")

PROJECT = Path(__file__).resolve().parent.parent
MO2 = PROJECT / "MO2"
VOICE_SUB = Path("Sound") / "Voice" / "Mantella.esp" / "MantellaVoice00"
MOD_DIR = MO2 / "mods" / "Mantella"
MOD_VOICE = MOD_DIR / VOICE_SUB
OVERWRITE_VOICE = MO2 / "overwrite" / VOICE_SUB
MANTELLA_EXE = MOD_DIR / "SKSE" / "Plugins" / "MantellaSoftware" / "Mantella.exe"
HIDDEN_SUFFIX = ".mohidden"  # MO2's own "hide file" convention
STR_INI = PROJECT / "Server" / "config" / "STServer.ini"
LOCAL_STATE = PROJECT / ".work" / "mantella_mirror.json"

# Mantella v0.14 src/games/skyrim.py: DIALOGUELINE1_FILENAME / DIALOGUELINE2_FILENAME.
# The game alternates between the two topic infos, so a line never overwrites the one playing.
SLOTS = ("MantellaDi_MantellaDialogu_00001D8B_1", "MantellaDi_MantellaDialogu_0018B644_1")
FILES = tuple(slot + ext for slot in SLOTS for ext in (".wav", ".lip"))

PORT = 10579  # next to Skyrim Together's 10578
MAGIC = b"MMIR1"
MAX_FILE = 32 * 1024 * 1024
POLL = 0.01
SETTLE = 0.015
PING_EVERY = 5.0
CLIENT_TIMEOUT = 20.0

OLLAMA = "http://127.0.0.1:11434"
OLLAMA_BASE_MODEL = "qwen3.5:9b"
OLLAMA_MODEL = "mantella-qwen3.5-9b"
OLLAMA_CTX = 8192

# Values setup-host writes into Mantella's config.ini. Everything else stays as Mantella/the UI left it.
MANTELLA_SETTINGS: dict[str, dict[str, str]] = {
    "Game": {
        "game": "Skyrim",
        # only used when Mantella.exe runs standalone; in-game (--integrated) it derives paths itself
        "skyrim_mod_folder": str(MOD_DIR),
    },
    "LLM": {
        "llm_api": f"{OLLAMA}/v1",
        "model": OLLAMA_MODEL,
        "custom_token_count": str(OLLAMA_CTX),
        # reasoning off: with thinking on, qwen3.5 spends its whole budget reasoning (48 s, empty reply)
        "llm_params": json.dumps({"max_tokens": 250, "stop": ["#"], "reasoning_effort": "none"}),
    },
    "TTS": {
        "tts_service": "Piper",
        "lip_generation": "Lazy",
        # MUST stay off for co-op: it plays the first line from Mantella.exe instead of in-game,
        # so Skyrim Together never sends that line to the partner.
        "fast_response_mode": "False",
    },
    "Actions": {
        # Mantella's defaults plus Inventory and MoveTo (item hand-off and NPC moves desync in STR)
        "disabled_actions": ", ".join([
            "AbsolveCrime", "AddToConversation", "Brawl", "CancelTravel", "CastSpell", "CheckDirections",
            "CollectIngredients", "Emote", "Follow", "Inventory", "LeadTo", "Look", "Loot", "MoveTo",
            "ReportCrime", "ShareConversation", "Teleport", "TravelTo", "Unfollow", "Wait",
        ]),
    },
    "Startup": {"auto_launch_ui": "False"},  # the UI stays at http://localhost:4999/ui
    "Other": {"port": "4999"},
}


def log(msg: str) -> None:
    print(time.strftime("%H:%M:%S ") + msg, flush=True)


def voice_dirs() -> list[Path]:
    """Every real folder that can back Data/Sound/Voice/Mantella.esp/MantellaVoice00 in MO2.

    Mantella writes through MO2's virtual file system, so its files can end up in the Mantella mod,
    in overwrite, or in whatever mod overwrite was later moved into (e.g. Local Settings (per player)).
    """
    dirs = [MOD_VOICE, OVERWRITE_VOICE]
    mods = MO2 / "mods"
    if mods.is_dir():
        for d in sorted(mods.iterdir()):
            cand = d / VOICE_SUB
            if cand not in dirs and cand.is_dir():
                dirs.append(cand)
    return dirs


# ---------------------------------------------------------------- shared secret

def read_str_password() -> str | None:
    if not STR_INI.exists():
        return None
    for line in STR_INI.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"\s*sPassword\s*=\s*(.*?)\s*$", line, re.I)
        if m:
            return m.group(1)
    return None


def load_state() -> dict:
    try:
        return json.loads(LOCAL_STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(state: dict) -> None:
    LOCAL_STATE.parent.mkdir(parents=True, exist_ok=True)
    LOCAL_STATE.write_text(json.dumps(state, indent=1), encoding="utf-8")


def mac(secret: str, tag: str, a: str, b: str) -> str:
    return hmac.new(secret.encode(), f"{tag}|{a}|{b}".encode(), hashlib.sha256).hexdigest()


# ---------------------------------------------------------------- framing

def read_line(sock: socket.socket, limit: int = 4096) -> bytes:
    buf = bytearray()
    while not buf.endswith(b"\n"):
        ch = sock.recv(1)
        if not ch:
            raise ConnectionError("connection closed")
        buf += ch
        if len(buf) > limit:
            raise ConnectionError("line too long")
    return bytes(buf[:-1])


def read_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(min(65536, n - len(buf)))
        if not chunk:
            raise ConnectionError("connection closed")
        buf += chunk
    return bytes(buf)


def file_frame(name: str, data: bytes) -> bytes:
    head = {"t": "file", "name": name, "size": len(data), "sha1": hashlib.sha1(data).hexdigest(), "sent": time.time()}
    return json.dumps(head).encode() + b"\n" + data


PING_FRAME = json.dumps({"t": "ping"}).encode() + b"\n"


def tune(sock: socket.socket) -> None:
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)


# ---------------------------------------------------------------- host side

def wav_complete(data: bytes) -> bool:
    return len(data) >= 12 and data[:4] == b"RIFF" and int.from_bytes(data[4:8], "little") + 8 == len(data)


class Watcher(threading.Thread):
    """Polls the voice slots (mod folder and overwrite) and hands every new, fully written file to on_change."""

    def __init__(self, dirs: list[Path], on_change):
        super().__init__(daemon=True)
        self.dirs = dirs
        self.on_change = on_change
        self.seen: dict[Path, tuple[int, int]] = {}
        self.unsettled_since: dict[Path, float] = {}
        self.last_sha: dict[str, str] = {}
        self.latest: dict[str, bytes] = {}
        self.lock = threading.Lock()
        self._prime()

    def _sig(self, p: Path) -> tuple[int, int] | None:
        try:
            st = p.stat()
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_size)

    def _prime(self) -> None:
        """Remember what is there now; the newest copy of each slot is the initial sync for new clients."""
        newest: dict[str, tuple[int, Path]] = {}
        for d in self.dirs:
            for name in FILES:
                p = d / name
                sig = self._sig(p)
                if sig is None:
                    continue
                self.seen[p] = sig
                if name not in newest or sig[0] > newest[name][0]:
                    newest[name] = (sig[0], p)
        for name, (_, p) in newest.items():
            try:
                data = p.read_bytes()
            except OSError:
                continue
            self.latest[name] = data
            self.last_sha[name] = hashlib.sha1(data).hexdigest()

    def snapshot(self) -> dict[str, bytes]:
        with self.lock:
            return dict(self.latest)

    def _read_settled(self, p: Path, sig: tuple[int, int]) -> bytes | None:
        time.sleep(SETTLE)
        try:
            data = p.read_bytes()
        except OSError:
            return None
        if self._sig(p) != sig or len(data) != sig[1]:
            return None
        if p.suffix.lower() == ".wav" and not wav_complete(data):
            # header not final yet; accept anyway once the file has been still for a while
            first = self.unsettled_since.setdefault(p, time.monotonic())
            if time.monotonic() - first < 0.3:
                return None
        self.unsettled_since.pop(p, None)
        return data

    def run(self) -> None:
        while True:
            for d in self.dirs:
                for name in FILES:
                    p = d / name
                    sig = self._sig(p)
                    if sig is None or self.seen.get(p) == sig:
                        continue
                    data = self._read_settled(p, sig)
                    if data is None:
                        continue  # still being written: look again next poll
                    self.seen[p] = sig
                    sha = hashlib.sha1(data).hexdigest()
                    if self.last_sha.get(name) == sha:
                        continue
                    with self.lock:
                        self.last_sha[name] = sha
                        self.latest[name] = data
                    self.on_change(name, data, sig[0])
            time.sleep(POLL)


class Client:
    def __init__(self, sock: socket.socket, addr):
        self.sock = sock
        self.addr = f"{addr[0]}:{addr[1]}"
        self.q: queue.Queue[bytes | None] = queue.Queue()
        self.alive = True

    def send_loop(self, on_dead) -> None:
        try:
            while self.alive:
                try:
                    item = self.q.get(timeout=PING_EVERY)
                except queue.Empty:
                    item = PING_FRAME
                if item is None:
                    break
                self.sock.sendall(item)
        except OSError as e:
            log(f"friend {self.addr} dropped ({e.__class__.__name__})")
        finally:
            self.alive = False
            try:
                self.sock.close()
            except OSError:
                pass
            on_dead(self)


class Host:
    def __init__(self, secret: str, port: int, dirs: list[Path], bind: str = "0.0.0.0"):
        self.secret = secret
        self.port = port
        self.bind = bind
        self.clients: list[Client] = []
        self.clients_lock = threading.Lock()
        self.watcher = Watcher(dirs, self.broadcast)

    def broadcast(self, name: str, data: bytes, mtime_ns: int) -> None:
        lag_ms = (time.time_ns() - mtime_ns) / 1e6
        frame = file_frame(name, data)
        with self.clients_lock:
            targets = [c for c in self.clients if c.alive]
        for c in targets:
            c.q.put(frame)
        log(f"new {name} ({len(data) // 1024} KB, {lag_ms:.0f} ms after Mantella wrote it) -> {len(targets)} friend(s)")

    def _drop(self, c: Client) -> None:
        with self.clients_lock:
            if c in self.clients:
                self.clients.remove(c)

    def _handshake(self, sock: socket.socket, addr) -> None:
        try:
            sock.settimeout(10)
            tune(sock)
            snonce = secrets.token_hex(16)
            sock.sendall(MAGIC + b" " + snonce.encode() + b"\n")
            parts = read_line(sock).decode("ascii", "replace").split()
            if len(parts) != 2 or not hmac.compare_digest(parts[1], mac(self.secret, "c", snonce, parts[0])):
                sock.sendall(b"DENIED\n")
                sock.close()
                log(f"refused {addr[0]}: wrong password")
                return
            sock.sendall(b"OK " + mac(self.secret, "s", parts[0], snonce).encode() + b"\n")
            sock.settimeout(30)
        except (OSError, ConnectionError, UnicodeError) as e:
            log(f"handshake with {addr[0]} failed: {e}")
            try:
                sock.close()
            except OSError:
                pass
            return
        c = Client(sock, addr)
        snap = self.watcher.snapshot()
        for name in FILES:
            if name in snap:
                c.q.put(file_frame(name, snap[name]))
        with self.clients_lock:
            self.clients.append(c)
        log(f"friend connected from {c.addr} (sent {len(snap)} current files)")
        threading.Thread(target=c.send_loop, args=(self._drop,), daemon=True).start()

    def serve(self) -> None:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE if hasattr(socket, "SO_EXCLUSIVEADDRUSE") else socket.SO_REUSEADDR, 1)
        srv.bind((self.bind, self.port))
        srv.listen(4)
        self.watcher.start()
        while True:
            sock, addr = srv.accept()
            threading.Thread(target=self._handshake, args=(sock, addr), daemon=True).start()


# ---------------------------------------------------------------- Ollama keep-warm (host)

def ollama_request(path: str, body: dict | None = None, timeout: float = 120) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(OLLAMA + path, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    return json.loads(raw) if raw.strip() else {}


def mantella_model() -> str | None:
    """The model Mantella is set to use, if it is served by the local Ollama."""
    cfg = read_mantella_config()
    llm = cfg.get("LLM", {})
    if "11434" not in llm.get("llm_api", ""):
        return None
    return llm.get("model") or None


# The first real reply after Ollama loads a model is slow: 15 s for a 55-token prompt and 32 s for Mantella's first
# 443-token prompt in the logs, against 0.1-0.5 s afterwards, so the NPC stood silent through the first exchange.
# Only loading the model ("keep_alive" alone) does not pay that cost, so one throwaway reply on a prompt about the
# size of Mantella's first one does, before the game starts.
WARMUP_PROMPT = (
    "You are an innkeeper in a cold northern hamlet. A traveler walks in out of the snow, stamps the frost off "
    "their boots and asks for a room, a hot meal and any news from the roads. " * 12
    + "\nReply in one short sentence."
)


def model_loaded(model: str) -> bool:
    want = model if ":" in model else model + ":latest"
    try:
        return any(m.get("name") in (model, want) for m in ollama_request("/api/ps", timeout=10).get("models", []))
    except (OSError, ValueError):
        return False


def warm_up(model: str) -> None:
    t0 = time.time()
    ollama_request("/api/generate", {
        "model": model, "prompt": WARMUP_PROMPT, "stream": False, "keep_alive": "10m",
        "options": {"num_predict": 8},
    }, timeout=180)
    log(f"first reply done ({time.time() - t0:.1f} s), so the first NPC answer in game is quick")


def keep_warm(stop: threading.Event) -> None:
    model = mantella_model()
    if not model:
        log("keep-warm off: Mantella is not set to a local Ollama model")
        return
    first = True
    while not stop.is_set():
        try:
            was_loaded = model_loaded(model)
            t0 = time.time()
            ollama_request("/api/generate", {"model": model, "keep_alive": "10m"})
            if first:
                log(f"Ollama model {model} loaded on the GPU ({time.time() - t0:.1f} s); kept warm while this runs")
            elif not was_loaded:
                log(f"Ollama had dropped {model}; loaded it again ({time.time() - t0:.1f} s)")
            if first or not was_loaded:
                warm_up(model)
            first = False
        except (OSError, ValueError) as e:
            log(f"Ollama keep-warm failed: {e} (is Ollama running?)")
        stop.wait(240)
    try:
        ollama_request("/api/generate", {"model": model, "keep_alive": 0}, timeout=10)
        log(f"unloaded {model} from the GPU")
    except (OSError, ValueError):
        pass


def local_ips() -> list[str]:
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith("127."))


def cmd_host(a) -> int:
    secret = a.password if a.password is not None else read_str_password()
    if secret is None:
        print(f"No Skyrim Together password found in {STR_INI}; pass --password.")
        return 2
    if not MANTELLA_EXE.exists():
        hidden = MANTELLA_EXE.with_name(MANTELLA_EXE.name + HIDDEN_SUFFIX)
        if hidden.exists():
            print(f"Mantella.exe is hidden on this PC ({hidden.name}). The host needs it: un-hide it in MO2 or rename it back.")
        else:
            print(f"Mantella is not installed at {MOD_DIR}.")
        return 2
    dirs = [Path(d) for d in a.watch] if a.watch else voice_dirs()
    extra = [str(d.relative_to(MO2)) for d in dirs[2:]] if not a.watch else []
    if extra:
        log("also watching other copies of the voice folder: " + "; ".join(extra))
    host = Host(secret, a.port, dirs, a.bind)
    stop = threading.Event()
    if not a.no_warm:
        threading.Thread(target=keep_warm, args=(stop,), daemon=True).start()
    ips = ", ".join(local_ips()) or "?"
    log(f"Mantella voice mirror on TCP {a.port}. Your addresses: {ips}")
    log("The friend runs: python -I tools/mantella_mirror.py join <your address>")
    log("Leave this window open while you play. Ctrl+C stops it.")
    try:
        host.serve()
    except KeyboardInterrupt:
        pass
    except OSError as e:
        print(f"Cannot listen on port {a.port}: {e}")
        return 1
    finally:
        stop.set()
        time.sleep(0.2)
    return 0


# ---------------------------------------------------------------- friend side

def write_atomic(target: Path, data: bytes) -> None:
    tmp = target.with_name(f".{target.name}.mirror-tmp")
    tmp.write_bytes(data)
    deadline = time.monotonic() + 2.0
    while True:
        try:
            os.replace(tmp, target)
            return
        except PermissionError:
            # the game may still hold the old line open; it finishes within a moment
            if time.monotonic() > deadline:
                try:
                    with open(target, "r+b") as f:
                        f.write(data)
                        f.truncate()
                    tmp.unlink(missing_ok=True)
                    return
                except OSError:
                    tmp.unlink(missing_ok=True)
                    raise
            time.sleep(0.02)


def hide_backend() -> None:
    hidden = MANTELLA_EXE.with_name(MANTELLA_EXE.name + HIDDEN_SUFFIX)
    if MANTELLA_EXE.exists():
        if hidden.exists():
            hidden.unlink()
        MANTELLA_EXE.rename(hidden)
        log("hid Mantella.exe on this PC (only the host runs the backend; outside the co-op fingerprint)")


def receive(sock: socket.socket, dests: list[Path], stats: dict) -> None:
    while True:
        head = json.loads(read_line(sock, 65536))
        if head.get("t") == "ping":
            continue
        if head.get("t") != "file":
            continue
        name, size = head.get("name"), int(head.get("size", -1))
        if name not in FILES or not (0 <= size <= MAX_FILE):
            raise ConnectionError(f"unexpected file from host: {name!r} ({size} bytes)")
        data = read_exact(sock, size)
        if hashlib.sha1(data).hexdigest() != head.get("sha1"):
            raise ConnectionError(f"{name}: checksum mismatch")
        for d in dests:
            target = d / name
            if d == dests[0] or target.exists():  # other folders only shadow the mod when they already hold a copy
                write_atomic(target, data)
        stats["files"] += 1
        transit = (time.time() - float(head.get("sent", time.time()))) * 1000
        log(f"got {name} ({size // 1024} KB, {transit:.0f} ms in transit)")


def cmd_join(a) -> int:
    state = load_state()
    hostname = a.host or state.get("host")
    if not hostname:
        print("Give the host's address: python -I tools/mantella_mirror.py join 10.147.x.x")
        return 2
    secret = a.password if a.password is not None else state.get("password")
    if secret is None:
        secret = getpass.getpass("Skyrim Together server password (same one you connect with): ")
    if a.save:
        save_state({"host": hostname, "password": secret, "port": a.port})
        log(f"saved host and password to {LOCAL_STATE} (next time just run: join)")
    port = a.port or state.get("port") or PORT
    dests = [Path(a.dest)] if a.dest else voice_dirs()
    if not dests[0].is_dir():
        print(f"Mantella's voice folder is missing: {dests[0]}\nInstall the Mantella mod first (both PCs need it).")
        return 2
    if not a.keep_backend and not a.dest:
        hide_backend()
    stats = {"files": 0}
    backoff = 1.0
    log(f"connecting to {hostname}:{port} ... leave this window open while you play. Ctrl+C stops it.")
    while True:
        try:
            with socket.create_connection((hostname, port), timeout=5) as sock:
                tune(sock)
                sock.settimeout(10)
                hello = read_line(sock).split()
                if len(hello) != 2 or hello[0] != MAGIC:
                    raise ConnectionError("that address is not a Mantella voice mirror")
                snonce = hello[1].decode()
                cnonce = secrets.token_hex(16)
                sock.sendall(f"{cnonce} {mac(secret, 'c', snonce, cnonce)}\n".encode())
                reply = read_line(sock).decode("ascii", "replace").split()
                if reply[:1] == ["DENIED"]:
                    print("The host refused the password. Use the Skyrim Together server password.")
                    return 3
                if len(reply) != 2 or reply[0] != "OK" or not hmac.compare_digest(reply[1], mac(secret, "s", cnonce, snonce)):
                    raise ConnectionError("host failed to prove the password")
                log("connected: NPC lines from the host's Mantella will play on this PC")
                backoff = 1.0
                sock.settimeout(CLIENT_TIMEOUT)
                receive(sock, dests, stats)
        except KeyboardInterrupt:
            return 0
        except (OSError, ConnectionError, ValueError) as e:
            log(f"not connected ({e}); retrying in {backoff:.0f} s")
        try:
            time.sleep(backoff)
        except KeyboardInterrupt:
            return 0
        backoff = min(backoff * 2, 15.0)


# ---------------------------------------------------------------- Mantella config (host)

def documents_dir() -> Path:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders") as k:
            return Path(winreg.QueryValueEx(k, "Personal")[0])
    except (ImportError, OSError):
        return Path.home() / "Documents"


def mantella_user_folder() -> Path:
    """Same lookup as Mantella: custom_user_folder.ini next to the exe, else Documents/My Games/Mantella."""
    ini = MANTELLA_EXE.parent / "custom_user_folder.ini"
    if ini.exists():
        for line in ini.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"\s*custom_user_folder\s*=\s*(.+?)\s*$", line)
            if m:
                return Path(m.group(1))
    return documents_dir() / "My Games" / "Mantella"


def mantella_config_path() -> Path:
    return mantella_user_folder() / "config.ini"


def read_mantella_config() -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    p = mantella_config_path()
    if not p.exists():
        return out
    section = None
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"\[(.+)\]\s*$", line)
        if m:
            section = out.setdefault(m.group(1), {})
            continue
        m = re.match(r"([A-Za-z0-9_]+)\s*=\s*(.*)$", line)
        if m and section is not None:
            section[m.group(1)] = m.group(2).strip()
    return out


def patch_ini(text: str, settings: dict[str, dict[str, str]]) -> str:
    """Set section/key values in Mantella's config.ini, keeping its comments and every other value."""
    lines = text.splitlines()
    out: list[str] = []
    section = None
    done: set[tuple[str, str]] = set()
    skip_continuation = False

    def flush_missing(sec: str | None) -> None:
        if sec in settings:
            for k, v in settings[sec].items():
                if (sec, k) not in done:
                    out.append(f"{k} = {v}")
                    done.add((sec, k))

    for line in lines:
        if skip_continuation:
            if line[:1] in (" ", "\t") and line.strip() and not line.lstrip().startswith(";"):
                continue  # old multi-line value
            skip_continuation = False
        m = re.match(r"\[(.+)\]\s*$", line)
        if m:
            flush_missing(section)
            section = m.group(1)
            out.append(line)
            continue
        m = re.match(r"([A-Za-z0-9_]+)\s*=", line)
        if m and section in settings and m.group(1) in settings[section]:
            key = m.group(1)
            out.append(f"{key} = {settings[section][key]}")
            done.add((section, key))
            skip_continuation = True
            continue
        out.append(line)
    flush_missing(section)
    for sec, kv in settings.items():
        missing = [(k, v) for k, v in kv.items() if (sec, k) not in done]
        if missing:
            out.append(f"[{sec}]")
            out.extend(f"{k} = {v}" for k, v in missing)
    return "\r\n".join(out) + "\r\n"


def ollama_models() -> dict[str, dict]:
    return {m["name"]: m for m in ollama_request("/api/tags", timeout=10).get("models", [])}


def ensure_ollama_model() -> bool:
    try:
        models = ollama_models()
    except (OSError, ValueError) as e:
        print(f"Ollama is not reachable at {OLLAMA} ({e}). Start Ollama, then re-run setup-host.")
        return False
    if any(n.split(":")[0] == OLLAMA_MODEL for n in models):
        print(f"Ollama model {OLLAMA_MODEL}: present")
        return True
    if not any(n == OLLAMA_BASE_MODEL or n == OLLAMA_BASE_MODEL + ":latest" for n in models):
        print(f"Ollama has no {OLLAMA_BASE_MODEL}. Run: ollama pull {OLLAMA_BASE_MODEL}")
        return False
    mf = PROJECT / ".work" / "Modelfile.mantella"
    mf.parent.mkdir(parents=True, exist_ok=True)
    mf.write_text(f"FROM {OLLAMA_BASE_MODEL}\nPARAMETER num_ctx {OLLAMA_CTX}\n", encoding="utf-8")
    r = subprocess.run(["ollama", "create", OLLAMA_MODEL, "-f", str(mf)], capture_output=True, text=True)
    if r.returncode != 0:
        print(f"ollama create failed:\n{r.stdout}{r.stderr}")
        return False
    print(f"Ollama model {OLLAMA_MODEL}: created ({OLLAMA_BASE_MODEL} with a {OLLAMA_CTX}-token context)")
    return True


def cmd_setup_host(a) -> int:
    ok = ensure_ollama_model()
    p = mantella_config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    before = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
    after = patch_ini(before, MANTELLA_SETTINGS)
    if after != before:
        if before:
            p.with_name("config.ini.before-coop").write_text(before, encoding="utf-8")
        p.write_text(after, encoding="utf-8", newline="")
        print(f"Mantella config written: {p}")
    else:
        print(f"Mantella config already set: {p}")
    return 0 if ok else 1


def cmd_check(a) -> int:
    problems = 0

    def bad(msg: str) -> None:
        nonlocal problems
        problems += 1
        print("  PROBLEM " + msg)

    print("Mantella host check")
    if MANTELLA_EXE.exists():
        print(f"  ok      Mantella.exe present")
    else:
        bad(f"Mantella.exe missing or hidden: {MANTELLA_EXE}")
    for name in FILES:
        if not (MOD_VOICE / name).exists():
            bad(f"voice slot missing: {MOD_VOICE / name}")
    cfg = read_mantella_config()
    if not cfg:
        bad(f"no Mantella config at {mantella_config_path()}: run setup-host")
    for sec, kv in MANTELLA_SETTINGS.items():
        for k, want in kv.items():
            have = cfg.get(sec, {}).get(k)
            if cfg and have != want and not (k == "skyrim_mod_folder"):
                level = "PROBLEM" if k in ("fast_response_mode", "llm_api", "model") else "note   "
                if level == "PROBLEM":
                    bad(f"[{sec}] {k} = {have!r}, expected {want!r}")
                else:
                    print(f"  note    [{sec}] {k} = {have!r} (setup-host would set {want!r})")
    if cfg.get("TTS", {}).get("fast_response_mode") == "False":
        print("  ok      Fast Response Mode off (every line plays in-game, so STR syncs it)")
    try:
        models = ollama_models()
        model = cfg.get("LLM", {}).get("model", OLLAMA_MODEL)
        if any(n == model or n.split(":")[0] == model for n in models):
            print(f"  ok      Ollama up, model {model} present")
        else:
            bad(f"Ollama has no model {model}: run setup-host")
    except (OSError, ValueError):
        bad(f"Ollama not reachable at {OLLAMA}")
    if read_str_password() is None:
        bad(f"no Skyrim Together password in {STR_INI} (the mirror uses it as its shared secret)")
    modlist = MO2 / "profiles" / "Coop" / "modlist.txt"
    if modlist.exists():
        enabled = {l[1:].strip() for l in modlist.read_text(encoding="utf-8", errors="replace").splitlines() if l.startswith("+")}
        for need in ("Mantella", "UIExtensions", "FonixData Lip Sync Fix", "Spell Perk Item Distributor"):
            if need in enabled:
                print(f"  ok      {need} enabled in Coop")
            else:
                bad(f"{need} is not enabled in the Coop profile")
    print("all good" if not problems else f"{problems} problem(s)")
    return 0 if not problems else 1


# ---------------------------------------------------------------- main

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("setup-host", help="write Mantella's config.ini for co-op and create the Ollama model")
    s.set_defaults(fn=cmd_setup_host)
    s = sub.add_parser("check", help="host: check Mantella, Ollama and the profile")
    s.set_defaults(fn=cmd_check)
    s = sub.add_parser("host", help="host: push Mantella voice lines to the friend")
    s.add_argument("--port", type=int, default=PORT)
    s.add_argument("--password", help="defaults to sPassword from Server/config/STServer.ini")
    s.add_argument("--no-warm", action="store_true", help="don't keep the Ollama model loaded")
    s.add_argument("--watch", action="append", help="folder to watch instead of the MO2 voice folders (testing)")
    s.add_argument("--bind", default="0.0.0.0", help="address to listen on (127.0.0.1 for a local test)")
    s.set_defaults(fn=cmd_host)
    s = sub.add_parser("join", help="friend: receive the host's Mantella voice lines")
    s.add_argument("host", nargs="?", help="host address (ZeroTier IP or public IP)")
    s.add_argument("--port", type=int, default=None)
    s.add_argument("--password", help="the Skyrim Together server password (asked if missing)")
    s.add_argument("--save", action="store_true", help=f"remember host and password in {LOCAL_STATE.relative_to(PROJECT)}")
    s.add_argument("--keep-backend", action="store_true", help="don't hide this PC's Mantella.exe")
    s.add_argument("--dest", help="folder to write into instead of the MO2 voice folders (testing)")
    s.set_defaults(fn=cmd_join)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
