#!/usr/bin/env python3
"""Shared Mantella dialogue for Skyrim Together co-op.

Mantella (AI NPC conversations) needs Mantella.exe plus a local Ollama model on the graphics card. Each PC that has
been set up for that (setup-host) runs its own, so either player can talk to NPCs. When an NPC speaks, Skyrim Together
sends the partner only the *path* of the voice file (DialogueRequest), and the partner's game plays that path from its
own disk. Mantella reuses two voice-file slots for every line, so this relay copies each new line to the other PC the
moment Mantella writes it. The other game then plays the same audio (and lip sync), and STR syncs the subtitle itself.

  python -I tools/mantella_mirror.py setup-host [--pull]  # once per PC that runs voices: Mantella config.ini + Ollama model
  python -I tools/mantella_mirror.py check [--reply]   # is everything ready? (--reply: also time an answer)
  python -I tools/mantella_mirror.py host              # on the PC that runs the game server: wait for the other one (TCP 10579)
  python -I tools/mantella_mirror.py join HOST [--save]  # on the other PC: connect to it
  python -I tools/mantella_mirror.py backend           # before the game: Mantella.exe ready where it is set up, hidden elsewhere
  python -I tools/mantella_mirror.py backend --after-game   # after the game: once the NPC's memories are written, close Mantella.exe
  python -I tools/mantella_mirror.py boost IN.wav [OUT.wav]  # measure (and raise) one line's loudness

host and join differ only in who connects to whom, because the PC with the game server is the one that can be reached
from outside. Lines travel both ways. A PC without the voices setup only receives. Both games use the same two slots, so
while this PC's own NPC is talking, lines from the other PC are left out (OWN_LINE_HOLD).

A PC that hasn't updated yet still works with an updated one, but only the lines of the PC running "host" are shared.

The shared secret is the Skyrim Together server password (sPassword in
Server/config/STServer.ini) of whoever runs the server. That PC reads it from there; the other one passes
--password, or is asked once and can keep it with --save (stored in .work/).
Standard library only, except the voice loudness step (numpy; see VOICE_TARGET_LUFS).
"""
from __future__ import annotations

import argparse
import contextlib
import getpass
import hashlib
import hmac
import http.client
import io
import json
import os
import queue
import re
import secrets
import select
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

sys.path.insert(0, str(Path(__file__).resolve().parent))
from skylib import procs  # noqa: E402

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
KIT_INFO = PROJECT / "kit" / "kit-info.json"  # only in player 2's kit folder: tells the two PCs apart, whoever hosts

# Mantella v0.14 src/games/skyrim.py: DIALOGUELINE1_FILENAME / DIALOGUELINE2_FILENAME.
# The game alternates between the two topic infos, so a line never overwrites the one playing.
SLOTS = ("MantellaDi_MantellaDialogu_00001D8B_1", "MantellaDi_MantellaDialogu_0018B644_1")
FILES = tuple(slot + ext for slot in SLOTS for ext in (".wav", ".lip"))

PORT = 10579  # next to Skyrim Together's 10578
MAGIC = b"MMIR1"
VOICES_STATE = PROJECT / ".work" / "mantella_voices.json"  # setup-host worked here: this PC runs its own Mantella
MAX_FILE = 32 * 1024 * 1024
POLL = 0.01
SETTLE = 0.015
PING_EVERY = 5.0
IDLE_TIMEOUT = 20.0  # an updated PC pings every PING_EVERY seconds
OWN_LINE_HOLD = 15.0  # seconds after a line of this PC's own Mantella in which the other PC's lines are left out
CATCH_UP = 60.0  # a PC that connects gets the lines of the last minute, not old ones

# Voice loudness (host only). Piper writes every line peak-normalized, at about -18 LUFS (vanilla voice files are
# about -20), so the file is not what makes Mantella quiet: the game plays its lines with Say() as positional speech
# from the NPC, outside the dialogue menu, and a recording in the Resting Pilgrim on 2026-12-10 caught them at 1/5
# to 1/3 of the inn's other sound (a gain of 0.1-0.2 from file to speakers). Likely cause: the engine plays speech
# it does not "highlight" 12 dB quieter while other speech overlaps (fNonHighlightSpeechAtten:Audio, default 12;
# not tested in game yet). The host relay raises each new line to VOICE_TARGET_LUFS behind a look-ahead limiter
# (VOICE_CEILING_DB) right after Mantella writes it, before the game plays it (the game starts a line 0.5 s or more
# after the file appears; this takes about 0.1 s), and sends the friend that same louder file. Piper's lines are
# already at full scale, so the limiter, not the gain, sets how far this can go: -12 LUFS (+5 to +6 LU) keeps the
# limiter's pull moderate. `host --voice-target 0` turns it off. If the game-side cause gets fixed, lower this.
VOICE_TARGET_LUFS = -12.0
VOICE_CEILING_DB = -1.0
VOICE_MAX_GAIN_DB = 10.0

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


def runs_voices() -> bool:
    """Does this PC run its own Mantella? Player 2's does after setup-host; the PC without a kit folder always does."""
    return VOICES_STATE.exists() or not KIT_INFO.exists()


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


def load_state(path: Path = LOCAL_STATE) -> dict:
    try:
        state = json.loads(path.read_text(encoding="utf-8-sig"))
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(state: dict, path: Path = LOCAL_STATE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=1), encoding="utf-8")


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


def note_frame(kind: str, **more) -> bytes:
    return json.dumps({"t": kind, **more}).encode() + b"\n"


PING_FRAME = note_frame("ping")


# ---------------------------------------------------------------- handshake
# The side that accepts the connection challenges first, and the side that connects proves the password first. So a
# stranger who finds the open port gets nothing to guess the password from.

class WrongPassword(ConnectionError):
    pass


def accept_handshake(sock: socket.socket, secret: str) -> None:
    snonce = secrets.token_hex(16)
    sock.sendall(MAGIC + b" " + snonce.encode() + b"\n")
    parts = read_line(sock).decode("ascii", "replace").split()
    if len(parts) != 2 or not hmac.compare_digest(parts[1].encode(), mac(secret, "c", snonce, parts[0]).encode()):
        sock.sendall(b"DENIED\n")
        raise WrongPassword("wrong password")
    sock.sendall(b"OK " + mac(secret, "s", parts[0], snonce).encode() + b"\n")


def connect_handshake(sock: socket.socket, secret: str) -> None:
    hello = read_line(sock).split()
    if len(hello) == 2 and hello[0] == b"MMIR1P":
        raise ConnectionError("that PC runs an older version, which waits the other way round: update it")
    if len(hello) != 2 or hello[0] != MAGIC:
        raise ConnectionError("that address is not a Mantella voice mirror")
    snonce = hello[1].decode()
    cnonce = secrets.token_hex(16)
    sock.sendall(f"{cnonce} {mac(secret, "c", snonce, cnonce)}\n".encode())
    reply = read_line(sock).decode("ascii", "replace").split()
    if reply[:1] == ["DENIED"]:
        raise WrongPassword("the other PC refused the password")
    if len(reply) != 2 or reply[0] != "OK" or not hmac.compare_digest(reply[1].encode(), mac(secret, "s", cnonce, snonce).encode()):
        raise ConnectionError("host failed to prove the password")


def tune(sock: socket.socket) -> None:
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)


# ---------------------------------------------------------------- this PC's own lines

def wav_complete(data: bytes) -> bool:
    return len(data) >= 12 and data[:4] == b"RIFF" and int.from_bytes(data[4:8], "little") + 8 == len(data)


class Watcher(threading.Thread):
    """Polls the voice slots (mod folder and overwrite) and hands every new, fully written file to on_change."""

    def __init__(self, dirs: list[Path], on_change, transform=None):
        super().__init__(daemon=True)
        self.dirs = dirs
        self.on_change = on_change
        self.transform = transform  # (path, name, data) -> new data or None, before anyone gets the file
        self.seen: dict[Path, tuple[int, int]] = {}
        self.unsettled_since: dict[Path, float] = {}
        self.last_sha: dict[str, str] = {}
        self.latest: dict[str, tuple[float, bytes]] = {}  # name -> (when, data): lines of this PC's own Mantella
        self.received: dict[str, str] = {}  # name -> sha1 of the other PC's line now in that slot: not ours to send back
        self.own_line_at = float("-inf")
        self.lock = threading.Lock()
        self._prime()

    def _sig(self, p: Path) -> tuple[int, int] | None:
        try:
            st = p.stat()
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_size)

    def _prime(self) -> None:
        """What is there now is old: only what Mantella writes from here on is a new line."""
        for d in self.dirs:
            for name in FILES:
                sig = self._sig(d / name)
                if sig is not None:
                    self.seen[d / name] = sig

    def snapshot(self) -> dict[str, bytes]:
        now = time.monotonic()
        with self.lock:
            return {name: data for name, (at, data) in self.latest.items() if now - at < CATCH_UP}

    def own_npc_talks(self) -> bool:
        return time.monotonic() - self.own_line_at < OWN_LINE_HOLD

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
                    if self.received.get(name) == hashlib.sha1(data).hexdigest():
                        continue  # the other PC's line, which this relay wrote
                    self.own_line_at = time.monotonic()
                    if self.transform:
                        new = self.transform(p, name, data)
                        if new is not None:
                            data = new
                            self.seen[p] = self._sig(p) or sig  # its own rewrite is not a new line
                    sha = hashlib.sha1(data).hexdigest()
                    if self.last_sha.get(name) == sha:
                        continue
                    with self.lock:
                        self.last_sha[name] = sha
                        self.latest[name] = (time.monotonic(), data)
                    self.on_change(name, data, sig[0])
            time.sleep(POLL)


# ---------------------------------------------------------------- the relay (the same on both PCs)

class Peer:
    """The connection to the other PC."""

    def __init__(self, sock: socket.socket, addr, ready: bool):
        self.sock = sock
        self.addr = f"{addr[0]}:{addr[1]}"
        self.q: queue.Queue[bytes | None] = queue.Queue()
        self.alive = True
        self.ready = ready  # may we send lines? An older "host" never reads what the other side sends
        self.pings = False  # does it ping, so that silence means it is gone?

    def close(self) -> None:
        self.alive = False
        self.q.put(None)
        try:
            self.sock.shutdown(socket.SHUT_RDWR)  # wakes the thread that waits for data
        except OSError:
            pass
        self.sock.close()

    def send_loop(self) -> None:
        try:
            while self.alive:
                try:
                    item = self.q.get(timeout=PING_EVERY)
                except queue.Empty:
                    item = PING_FRAME if self.ready else None
                    if item is None:
                        continue
                if item is None:
                    break
                self.sock.sendall(item)
        except OSError:
            pass
        finally:
            self.close()


class Relay:
    """Sends the lines of this PC's own Mantella (when it runs one) and puts the other PC's lines in place."""

    def __init__(self, secret: str, dirs: list[Path], own_voices: bool, voice_target: float | None = None):
        self.secret = secret
        self.dirs = dirs
        self.own_voices = own_voices
        self.voice_target = voice_target
        self.peers: list[Peer] = []
        self.lock = threading.Lock()
        self.watcher: Watcher | None = None
        if own_voices:
            self.watcher = Watcher(dirs, self.broadcast, self.louder if voice_target is not None else None)
            self.watcher.start()

    def louder(self, p: Path, name: str, data: bytes) -> bytes | None:
        """Raise a new voice line's loudness in place before the game plays it (see VOICE_TARGET_LUFS)."""
        if self.voice_target is None or not name.endswith(".wav"):
            return None
        t0 = time.perf_counter()
        try:
            r = boost_voice(data, self.voice_target)
        except Exception as e:  # the sound step must never stop the relay
            log(f"voice loudness step failed ({type(e).__name__}: {e}): lines play as Mantella wrote them")
            self.voice_target = None
            return None
        if r is None:
            return None
        new, before, after = r
        where = "" if replace_now(p, new) else " (the game already had it open: only the other PC's copy is louder)"
        log(f"louder {name}: {before:.1f} -> {after:.1f} LUFS in {(time.perf_counter() - t0) * 1000:.0f} ms{where}")
        return new

    def broadcast(self, name: str, data: bytes, mtime_ns: int) -> None:
        lag_ms = (time.time_ns() - mtime_ns) / 1e6
        frame = file_frame(name, data)
        with self.lock:
            targets = [c for c in self.peers if c.alive and c.ready]
        for c in targets:
            c.q.put(frame)
        log(f"sent {name} ({len(data) // 1024} KB, {lag_ms:.0f} ms after Mantella wrote it) to {len(targets)} PC(s)")

    def _greet(self, c: Peer) -> None:
        c.q.put(note_frame("hello", v=2, voices=self.own_voices))
        for name, data in (self.watcher.snapshot() if self.watcher else {}).items():
            c.q.put(file_frame(name, data))

    def talk(self, c: Peer, greet: bool) -> None:
        """One connection, until it drops (always ends with an exception)."""
        with self.lock:
            self.peers.append(c)
        if greet:
            self._greet(c)
        threading.Thread(target=c.send_loop, daemon=True).start()
        try:
            while True:
                if not select.select([c.sock], [], [], IDLE_TIMEOUT)[0]:
                    if c.pings or not c.alive:
                        raise ConnectionError("nothing heard from it")
                    continue
                head = json.loads(read_line(c.sock, 65536))
                kind = head.get("t")
                if kind == "hello":
                    c.pings = True
                    if not c.ready:
                        c.ready = True
                        self._greet(c)
                    if not head.get("voices"):
                        log("the other PC isn't set up to run Mantella: only this PC's player can start AI conversations")
                elif kind == "file":
                    self._take(c, head)
        finally:
            c.close()
            with self.lock:
                self.peers.remove(c)

    def _take(self, c: Peer, head: dict) -> None:
        name, size = head.get("name"), int(head.get("size", -1))
        if name not in FILES or not (0 <= size <= MAX_FILE):
            raise ConnectionError(f"unexpected file: {name!r} ({size} bytes)")
        data = read_exact(c.sock, size)
        sha = hashlib.sha1(data).hexdigest()
        if sha != head.get("sha1"):
            raise ConnectionError(f"{name}: checksum mismatch")
        if self.watcher:
            if self.watcher.own_npc_talks():
                log(f"left out {name} from the other PC: your own NPC is talking")
                return
            self.watcher.received[name] = sha  # before it is written, so it is never taken for a line of our own
            self.watcher.last_sha.pop(name, None)
        for d in self.dirs:
            target = d / name
            if d == self.dirs[0] or target.exists():  # other folders only shadow the mod when they already hold a copy
                write_atomic(target, data)
        log(f"got {name} ({size // 1024} KB)")

    # -- the PC that runs the game server
    def _accept(self, sock: socket.socket, addr) -> None:
        try:
            sock.settimeout(10)
            tune(sock)
            accept_handshake(sock, self.secret)
            sock.settimeout(30)
            log(f"connected: NPC lines are shared with {addr[0]}")
            self.talk(Peer(sock, addr, ready=True), greet=True)
        except (OSError, ConnectionError, ValueError) as e:
            log(f"refused {addr[0]}: wrong password" if isinstance(e, WrongPassword) else f"{addr[0]} disconnected ({e}); waiting")
            sock.close()

    def serve(self, bind: str, port: int) -> None:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE if hasattr(socket, "SO_EXCLUSIVEADDRUSE") else socket.SO_REUSEADDR, 1)
        srv.bind((bind, port))
        srv.listen(4)
        srv.settimeout(1.0)  # so Ctrl+C works while nobody connects
        while True:
            try:
                sock, addr = srv.accept()
            except TimeoutError:
                continue
            threading.Thread(target=self._accept, args=(sock, addr), daemon=True).start()

    # -- the other PC
    def connect(self, to: str, port: int) -> int:
        """Connect, and again whenever it drops. Returns only when the password is wrong."""
        backoff = 1.0
        while True:
            try:
                sock = socket.create_connection((to, port), timeout=5)
                try:
                    tune(sock)
                    sock.settimeout(10)
                    connect_handshake(sock, self.secret)
                    sock.settimeout(30)
                except BaseException:
                    sock.close()
                    raise
                log("connected: NPC lines are shared with the other PC")
                backoff = 1.0
                c = Peer(sock, (to, port), ready=False)  # until it says hello
                c.pings = True
                self.talk(c, greet=False)
            except WrongPassword:
                print("The other PC refused the password. Use the password of the server you join (from the invite).")
                return 3
            except (OSError, ConnectionError, ValueError) as e:
                log(f"not connected ({e}); retrying in {backoff:.0f} s")
            time.sleep(backoff)
            backoff = min(backoff * 2, 15.0)


# ---------------------------------------------------------------- Ollama keep-warm (a PC that runs voices)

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


def split_address(text: str) -> str:
    """'1.2.3.4:10578' (as in an invite) -> the address alone; that port is the game server's, not the relay's."""
    m = re.match(r"^\s*([^\s:]+)(?::\d+)?\s*$", text)
    return m.group(1) if m else text.strip()


def make_relay(a, secret: str) -> tuple[Relay | None, threading.Event]:
    """What host and join have in common: Mantella.exe in or out of the way, and this PC's own lines watched."""
    stop = threading.Event()
    dirs = voice_dirs()
    if not dirs[0].is_dir():
        print(f"Mantella's voice folder is missing: {dirs[0]}\nInstall the Mantella mod first (both PCs need it).")
        return None, stop
    own = runs_voices()
    try:
        set_backend(own)
    except OSError as e:
        print(f"Could not {'bring back' if own else 'hide'} Mantella.exe: {e}")
        return None, stop
    if own and not MANTELLA_EXE.exists():
        log(f"Mantella.exe is missing in {MOD_DIR}: this PC only receives the other one's voice lines")
        own = False
    if len(dirs) > 2:
        log("also watching other copies of the voice folder: " + "; ".join(str(d.relative_to(MO2)) for d in dirs[2:]))
    target = a.voice_target if own and a.voice_target else None
    if target is not None:
        try:
            import numpy  # noqa: F401
            log(f"Mantella's lines are raised to {target:g} LUFS before the game plays them (--voice-target 0: off)")
        except ImportError:
            log("numpy is missing, so Mantella's lines play as quiet as Piper wrote them: pip install numpy")
            target = None
    relay = Relay(secret, dirs, own, target)
    if own and not a.no_warm:
        threading.Thread(target=keep_warm, args=(stop,), daemon=True).start()
    return relay, stop


def cmd_host(a) -> int:
    secret = a.password if a.password is not None else read_str_password()
    if secret is None:
        print(f"No server password in {STR_INI}: start hosting first (Host this session), or pass --password.")
        return 2
    relay, stop = make_relay(a, secret)
    if relay is None:
        return 2
    log(f"AI voice relay: waiting for the other PC on TCP {a.port}. Your addresses: {', '.join(local_ips()) or '?'}")
    log("Leave this window open while you play. Ctrl+C stops it.")
    try:
        relay.serve(a.bind, a.port)
    except KeyboardInterrupt:
        pass
    except OSError as e:
        print(f"Cannot listen on port {a.port}: {e} (is a voice relay already running?)")
        return 1
    finally:
        stop.set()
        time.sleep(0.2)
    return 0


def replace_now(target: Path, data: bytes) -> bool:
    """Swap target's content in one step; False (target unchanged) when something holds it open."""
    tmp = target.with_name(f".{target.name}.louder-tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, target)
        return True
    except OSError:
        tmp.unlink(missing_ok=True)
        return False


# ---------------------------------------------------------------- voice loudness (host, numpy)

def _k_weighting(n: int, fs: int):
    """ITU-R BS.1770 K-weighting (high shelf, then high pass) as the frequency response of an n-point rfft."""
    import numpy as np
    zi = np.exp(-2j * np.pi * np.arange(n // 2 + 1) / n)  # z^-1 at every bin

    def biquad(b, a):
        return (b[0] + b[1] * zi + b[2] * zi * zi) / (a[0] + a[1] * zi + a[2] * zi * zi)

    w0 = 2 * np.pi * 1681.9744509555319 / fs  # filter parameters as in pyloudnorm, valid at any sample rate
    big_a, c = 10 ** (3.99984385397 / 40), np.cos(w0)
    al, sa = np.sin(w0) / (2 * 0.7071752369554193), np.sqrt(10 ** (3.99984385397 / 40))
    shelf = biquad((big_a * ((big_a + 1) + (big_a - 1) * c + 2 * sa * al), -2 * big_a * ((big_a - 1) + (big_a + 1) * c),
                    big_a * ((big_a + 1) + (big_a - 1) * c - 2 * sa * al)),
                   ((big_a + 1) - (big_a - 1) * c + 2 * sa * al, 2 * ((big_a - 1) - (big_a + 1) * c),
                    (big_a + 1) - (big_a - 1) * c - 2 * sa * al))
    w0 = 2 * np.pi * 38.13547087613982 / fs
    c, al = np.cos(w0), np.sin(w0) / (2 * 0.5003270373253953)
    return shelf * biquad(((1 + c) / 2, -(1 + c), (1 + c) / 2), (1 + al, -2 * c, 1 - al))


def loudness(x, fs: int) -> float:
    """Integrated loudness in LUFS (BS.1770-4, one channel) of samples x in [-1, 1]."""
    import numpy as np
    n = 1 << int(np.ceil(np.log2(len(x) + fs)))  # padded, so the filters' tails don't wrap around
    y = np.fft.irfft(np.fft.rfft(x, n) * _k_weighting(n, fs), n)[:len(x)]
    blk, step = int(0.4 * fs), int(0.1 * fs)
    if len(y) < blk:
        z = np.array([np.mean(y ** 2)])
    else:
        cs = np.concatenate([[0.0], np.cumsum(y ** 2)])
        starts = np.arange(0, len(y) - blk + 1, step)
        z = (cs[starts + blk] - cs[starts]) / blk
    lk = -0.691 + 10 * np.log10(np.maximum(z, 1e-12))
    z, lk = z[lk > -70], lk[lk > -70]  # absolute gate
    if not len(z):
        return float("-inf")
    z = z[lk > -0.691 + 10 * np.log10(np.mean(z)) - 10]  # relative gate
    return float(-0.691 + 10 * np.log10(np.mean(z)))


def _window_min(v, w: int):
    """out[i] = min(v[i:i+w]) in linear time (van Herk / Gil-Werman)."""
    import numpy as np
    n = len(v)
    blocks = np.concatenate([v, np.full((-n) % w, np.inf)]).reshape(-1, w)
    pre = np.minimum.accumulate(blocks, axis=1).ravel()
    suf = np.minimum.accumulate(blocks[:, ::-1], axis=1)[:, ::-1].ravel()
    i = np.arange(n - w + 1)
    return np.minimum(suf[i], pre[i + w - 1])


def _mean(v, w: int):
    import numpy as np
    cs = np.concatenate([[0.0], np.cumsum(v)])
    return (cs[w:] - cs[:-w]) / w


def limit(x, fs: int, ceiling: float):
    """Look-ahead peak limiter for x (samples x channels): no sample above ceiling, and the gain moves smoothly
    (about 3 ms down, 40 ms back up) instead of clipping. Each stage keeps the gain at or below what every sample
    needs: a minimum over the window, then an average over windows that all contain that sample."""
    import numpy as np
    need = np.minimum(1.0, ceiling / np.maximum(np.abs(x).max(axis=1), 1e-9))
    la, rel = max(1, int(0.003 * fs)), max(1, int(0.040 * fs))
    g = _window_min(np.concatenate([need, np.ones(la - 1)]), la)  # min of the next la samples
    g = _mean(np.concatenate([np.full(la - 1, g[0]), g]), la)  # mean of the last la of those
    g = _window_min(np.concatenate([np.full(rel - 1, g[0]), g]), rel)  # min of the last rel
    g = _mean(np.concatenate([g, np.full(rel - 1, g[-1])]), rel)  # mean of the next rel of those
    return np.clip(x * g[:, None], -ceiling, ceiling)


def _ceiling_sample() -> int:
    return round(10 ** (VOICE_CEILING_DB / 20) * 32767)


def boost_voice(data: bytes, target: float = VOICE_TARGET_LUFS) -> tuple[bytes, float, float] | None:
    """A 16-bit PCM wav raised to target LUFS behind the limiter: (new wav, LUFS before, after). None when it is
    not 16-bit PCM, silent, already within 0.5 LU of target, or already raised: a raised line peaks exactly at
    the limiter's ceiling (Piper's peak at full scale), so a line is never raised twice."""
    import io
    import wave
    import numpy as np
    try:
        with wave.open(io.BytesIO(data)) as w:
            ch, sw, fs, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
            if sw != 2 or n == 0:
                return None
            pcm = np.frombuffer(w.readframes(n), dtype="<i2")
    except (wave.Error, EOFError, ValueError):
        return None
    if len(pcm) == 0 or len(pcm) % ch or int(np.abs(pcm.astype(np.int32)).max()) == _ceiling_sample():
        return None
    x = pcm.astype(np.float64).reshape(-1, ch) / 32768.0
    before = loudness(x.mean(axis=1), fs)
    if not np.isfinite(before) or before >= target - 0.5:
        return None
    ceiling = 10 ** (VOICE_CEILING_DB / 20)
    gain_db = min(target - before, VOICE_MAX_GAIN_DB)
    for _ in range(4):  # the limiter takes some loudness back: add it again until within 0.2 LU, or the cap
        y = limit(x * 10 ** (gain_db / 20), fs, ceiling)
        after = loudness(y.mean(axis=1), fs)
        if abs(target - after) < 0.2 or gain_db >= VOICE_MAX_GAIN_DB:
            break
        gain_db = min(gain_db + target - after, VOICE_MAX_GAIN_DB)
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(ch)
        w.setsampwidth(2)
        w.setframerate(fs)
        w.writeframes(np.round(y * 32767).astype("<i2").tobytes())  # y within +-ceiling: peaks at _ceiling_sample
    return out.getvalue(), before, after


def cmd_boost(a) -> int:
    import numpy as np
    data = Path(a.input).read_bytes()
    r = boost_voice(data, a.target)
    if r is None:
        print(f"{a.input}: not changed (not 16-bit PCM, silent, or already at {a.target:g} LUFS or louder)")
        return 0
    new, before, after = r
    peak = lambda b: 20 * np.log10(max(1, np.abs(np.frombuffer(b[44:], dtype="<i2").astype(int)).max()) / 32768)
    print(f"{a.input}: {before:.1f} LUFS, peak {peak(data):.1f} dBFS -> {after:.1f} LUFS, peak {peak(new):.1f} dBFS")
    if a.output:
        Path(a.output).write_bytes(new)
    return 0


# ---------------------------------------------------------------- the other PC's lines, and Mantella.exe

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


def show_backend() -> bool:
    """Bring Mantella.exe back on a PC that runs its own voices. True when it was hidden."""
    hidden = MANTELLA_EXE.with_name(MANTELLA_EXE.name + HIDDEN_SUFFIX)
    if not hidden.exists():
        return False
    if MANTELLA_EXE.exists():   # an update reinstalled it: the hidden one is the old copy
        hidden.unlink()
        return False
    hidden.rename(MANTELLA_EXE)
    log("brought Mantella.exe back: this PC runs its own AI voices")
    return True


def hide_backend() -> None:
    hidden = MANTELLA_EXE.with_name(MANTELLA_EXE.name + HIDDEN_SUFFIX)
    if MANTELLA_EXE.exists():
        if hidden.exists():
            hidden.unlink()
        MANTELLA_EXE.rename(hidden)
        log("hid Mantella.exe on this PC (the AI voices are not set up here; outside the co-op fingerprint)")


def set_backend(own: bool) -> None:
    if own:
        show_backend()
    else:
        hide_backend()


ASK_WAIT = 5       # seconds for one answer from Mantella
PLAY_WAIT = 20     # before Play, when Mantella answers nothing at all
SAVING_WAIT = 120  # after the game, and as long as Mantella answers that it is still saving


def finish_conversation(seconds: float) -> bool:
    """Have Mantella write the NPC's memories of a conversation that the game left open, and wait for that: so many seconds
    for an answer, longer while it answers that it is still writing. False if it didn't get done."""
    port = read_mantella_config().get("Other", {}).get("port", "4999")
    body = json.dumps({"mantella_request_type": "mantella_end_conversation"}).encode()
    ask = urllib.request.Request(f"http://127.0.0.1:{port}/mantella", body, {"Content-Type": "application/json"})
    start = time.monotonic()
    while (left := start + seconds - time.monotonic()) > 0 and not procs.running():
        try:
            with urllib.request.urlopen(ask, timeout=min(left, ASK_WAIT)) as r:
                reply = json.load(r)
        except (OSError, ValueError, http.client.HTTPException) as e:
            if isinstance(getattr(e, "reason", e), TimeoutError):
                continue   # busy with it, or it hangs: the next question tells
            return True   # its server isn't up, so no conversation is either
        if not isinstance(reply, dict) or reply.get("mantella_reply_type") != "mantella_init_completed":
            return True   # done, or there was nothing to write
        seconds = max(seconds, SAVING_WAIT)   # it is writing them already
        time.sleep(0.5)
    return False


def stop_mantella(seconds: float, dry_run: bool = False) -> None:
    """Close this install's own Mantella.exe when no game runs. It outlives the game: it would go on listening, and the
    next game would use it again as it is, without what an update changed."""
    if not procs.close_mantella(MOD_DIR, dry_run=True):
        return
    saved = dry_run or finish_conversation(seconds)
    if procs.running():   # also when it has started in the meantime
        print("a game runs: Mantella.exe is left alone")
        return
    closed = procs.close_mantella(MOD_DIR, dry_run)
    if closed:
        print(f"{'would close' if dry_run else 'closed'} the Mantella.exe of an earlier game (pid {', '.join(map(str, closed))})")
        if not saved:
            print("it had not finished saving: the NPC may not remember the last conversation, or not all of it")


def cmd_backend(a) -> int:
    if not a.log:
        return prepare_backend(a)
    said = io.StringIO()   # not the whole time open: the launcher writes to the same log
    with contextlib.redirect_stdout(said):
        code = prepare_backend(a)
    with open(a.log, "a", encoding="utf-8") as f:
        f.write(said.getvalue())
    return code


def prepare_backend(a) -> int:
    """Before every game start: an update that reinstalls Mantella brings Mantella.exe back, also where it can't work."""
    try:
        # the person waits for the game to start: longer only while Mantella says that it is saving
        stop_mantella(SAVING_WAIT if a.after_game else PLAY_WAIT, a.dry_run)
    except OSError as e:
        print(f"Could not close the Mantella.exe of an earlier game: {e}")
    if a.after_game or a.dry_run:
        return 0
    own = runs_voices()
    try:
        set_backend(own)
    except OSError as e:
        print(f"Could not {'bring back' if own else 'hide'} Mantella.exe: {e}")
        return 1
    if own:
        print("Mantella.exe is ready on this PC" if MANTELLA_EXE.exists() else "Mantella is not installed on this PC")
    else:
        print("the AI voices are not set up on this PC: Mantella.exe is out of the way")
    return 0


def cmd_join(a) -> int:
    state = load_state()
    hostname = split_address(a.host) if a.host else state.get("host")
    if not hostname:
        print("Give the address of the PC that runs the server: python -I tools/mantella_mirror.py join 1.2.3.4")
        return 2
    secret = a.password if a.password is not None else (state.get("password") if state.get("host") == hostname else None)
    if secret is None:
        secret = getpass.getpass("Skyrim Together server password (same one you connect with): ")
    port = a.port or state.get("port") or PORT
    if a.save:
        save_state({"host": hostname, "password": secret, "port": a.port})
        log(f"saved the address and password to {LOCAL_STATE} (next time just run: join)")
    relay, stop = make_relay(a, secret)
    if relay is None:
        return 2
    log(f"AI voice relay: connecting to {hostname}:{port} ... leave this window open while you play. Ctrl+C stops it.")
    try:
        return relay.connect(hostname, port)
    except KeyboardInterrupt:
        return 0
    finally:
        stop.set()
        time.sleep(0.2)


# ---------------------------------------------------------------- Mantella config (a PC that runs voices)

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


def pull_base_model() -> bool:
    """Download the base model through Ollama's API: the ollama command may not be on PATH right after its install."""
    print(f"Downloading {OLLAMA_BASE_MODEL} (6.6 GB) through Ollama ...")
    req = urllib.request.Request(OLLAMA + "/api/pull", data=json.dumps({"model": OLLAMA_BASE_MODEL}).encode(),
                                 headers={"Content-Type": "application/json"})
    shown = -10
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            for raw in r:
                msg = json.loads(raw)
                if "error" in msg:
                    print(f"Ollama could not download it: {msg['error']}")
                    return False
                total, now = msg.get("total") or 0, msg.get("completed") or 0
                if total > 1e9 and 100 * now / total >= shown + 10:
                    shown = int(100 * now / total)
                    print(f"  {shown}%", flush=True)
                if msg.get("status") == "success":
                    return True
    except (OSError, ValueError) as e:
        print(f"The download stopped: {e}. Run setup-host --pull again: it continues where it stopped.")
    return False


def ensure_ollama_model(pull: bool = False) -> bool:
    try:
        models = ollama_models()
    except (OSError, ValueError) as e:
        print(f"Ollama is not reachable at {OLLAMA} ({e}). Start Ollama, then re-run setup-host.")
        return False
    if any(n.split(":")[0] == OLLAMA_MODEL for n in models):
        print(f"Ollama model {OLLAMA_MODEL}: present")
        return True
    if not any(n == OLLAMA_BASE_MODEL or n == OLLAMA_BASE_MODEL + ":latest" for n in models):
        if not pull:
            print(f"Ollama has no {OLLAMA_BASE_MODEL}. Run setup-host --pull (a 6.6 GB download).")
            return False
        if not pull_base_model():
            return False
    try:
        ollama_request("/api/create", {"model": OLLAMA_MODEL, "from": OLLAMA_BASE_MODEL,
                                       "parameters": {"num_ctx": OLLAMA_CTX}, "stream": False})
    except (OSError, ValueError) as e:
        print(f"Ollama could not create {OLLAMA_MODEL}: {e}")
        return False
    print(f"Ollama model {OLLAMA_MODEL}: created ({OLLAMA_BASE_MODEL} with a {OLLAMA_CTX}-token context)")
    return True


def cmd_setup_host(a) -> int:
    ok = ensure_ollama_model(a.pull)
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
    if ok:
        save_state({"ready": True}, VOICES_STATE)   # the launchers read this: hosting here now includes the voices
        print("This PC can run the AI voices.")
    return 0 if ok else 1


def reply_test(model: str) -> tuple[bool, str]:
    """Load the model and time one short answer, as Mantella asks for it. The first one after a load is the slow one."""
    try:
        warm_up(model)
        t0 = time.time()
        out = ollama_request("/v1/chat/completions", {
            "model": model, "max_tokens": 40, "reasoning_effort": "none",
            "messages": [{"role": "user", "content": "You are an innkeeper in Skyrim. Greet a traveler in one short sentence."}]})
        took = time.time() - t0
        said = out["choices"][0]["message"]["content"].strip()
        run = next((m for m in ollama_request("/api/ps").get("models", []) if m["name"].split(":")[0] == model.split(":")[0]), {})
    except (OSError, ValueError, KeyError, IndexError) as e:
        return False, f"the model did not answer: {e}"
    share = 100 * run.get("size_vram", 0) / run["size"] if run.get("size") else 0
    text = f"answered in {took:.1f} s, {share:.0f}% on the GPU, {run.get('size_vram', 0) / 1e9:.1f} GB of graphics memory: {said[:120]!r}"
    return bool(said) and share > 99, text


def cmd_check(a) -> int:
    problems = 0

    def bad(msg: str) -> None:
        nonlocal problems
        problems += 1
        print("  PROBLEM " + msg)

    print("Mantella voices check")
    if MANTELLA_EXE.exists():
        print("  ok      Mantella.exe present")
    elif KIT_INFO.exists() and MANTELLA_EXE.with_name(MANTELLA_EXE.name + HIDDEN_SUFFIX).exists():
        print("  ok      Mantella.exe present (hidden until the next Play)")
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
            if a.reply:
                good, said = reply_test(model)
                print(f"  ok      {said}") if good else bad(said)
        else:
            bad(f"Ollama has no model {model}: run setup-host")
    except (OSError, ValueError):
        bad(f"Ollama not reachable at {OLLAMA}")
    if read_str_password() is None and KIT_INFO.exists():
        print("  note    no server on this PC yet: Start hosting makes it, with its password")
    elif read_str_password() is None:
        bad(f"no Skyrim Together password in {STR_INI} (the mirror uses it as its shared secret)")
    try:
        import numpy  # noqa: F401
        print(f"  ok      voice loudness step ready (lines raised to {VOICE_TARGET_LUFS:g} LUFS by the relay)")
    except ImportError:
        print("  note    numpy missing: the relay can't raise Mantella's quiet lines (pip install numpy)")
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
    s = sub.add_parser("setup-host", help="set this PC up to run voices: Mantella's config.ini and the Ollama model")
    s.add_argument("--pull", action="store_true", help=f"download {OLLAMA_BASE_MODEL} (6.6 GB) if Ollama doesn't have it")
    s.set_defaults(fn=cmd_setup_host)
    s = sub.add_parser("check", help="check Mantella, Ollama and the profile on this PC")
    s.add_argument("--reply", action="store_true", help="also load the model, time one answer and see that it fits the GPU")
    s.set_defaults(fn=cmd_check)
    s = sub.add_parser("host", help="on the PC that runs the game server: share voice lines with the other PC")
    s.add_argument("--port", type=int, default=PORT)
    s.add_argument("--password", help="defaults to sPassword from Server/config/STServer.ini")
    s.add_argument("--bind", default="0.0.0.0", help="address to listen on (127.0.0.1 for a local test)")
    s.set_defaults(fn=cmd_host)
    j = sub.add_parser("join", help="on the other PC: connect to it and share voice lines")
    j.add_argument("host", nargs="?", help="address of the PC that runs the server (none: the saved one)")
    j.add_argument("--port", type=int, default=None)
    j.add_argument("--password", help="the Skyrim Together server password (asked if missing)")
    j.add_argument("--save", action="store_true", help=f"remember address and password in {LOCAL_STATE.relative_to(PROJECT)}")
    j.set_defaults(fn=cmd_join)
    for s in (s, j):
        s.add_argument("--no-warm", action="store_true", help="don't keep the Ollama model loaded")
        s.add_argument("--voice-target", type=float, default=VOICE_TARGET_LUFS,
                       help=f"raise each new line to this loudness in LUFS before the game plays it (default {VOICE_TARGET_LUFS:g}; 0 = off)")
    s = sub.add_parser("backend", help="before the game: Mantella.exe ready where the voices are set up, hidden elsewhere")
    s.add_argument("--after-game", action="store_true", help="only close Mantella.exe, once the NPC's memories are written")
    s.add_argument("--dry-run", action="store_true", help="only say which Mantella.exe it would close")
    s.add_argument("--log", help="add what it says to this file instead")
    s.set_defaults(fn=cmd_backend)
    s = sub.add_parser("boost", help="measure one voice line's loudness and write a louder copy (testing)")
    s.add_argument("input")
    s.add_argument("output", nargs="?")
    s.add_argument("--target", type=float, default=VOICE_TARGET_LUFS)
    s.set_defaults(fn=cmd_boost)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
