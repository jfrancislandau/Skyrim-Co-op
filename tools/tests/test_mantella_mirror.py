"""Offline test of tools/mantella_mirror.py's relay, with throwaway installs on 127.0.0.1.
Run: python -I tools/tests/test_mantella_mirror.py [older mantella_mirror.py]
With an older copy it also checks that a PC which hasn't updated yet still works with an updated one."""
import contextlib
import hashlib
import http.server
import importlib.util
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.dont_write_bytecode = True   # a cache file next to the script would hold this PC's folder names
NEW = Path(__file__).resolve().parents[1] / "mantella_mirror.py"
OLD = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else None
SLOT = "MantellaDi_MantellaDialogu_00001D8B_1.wav"
SLOT2 = "MantellaDi_MantellaDialogu_0018B644_1.wav"
VOICE = Path("MO2/mods/Mantella/Sound/Voice/Mantella.esp/MantellaVoice00")
EXE = Path("MO2/mods/Mantella/SKSE/Plugins/MantellaSoftware/Mantella.exe")
HIDDEN = EXE.with_name("Mantella.exe.mohidden")
PAGE = Path(__file__).with_name("mantella_settings_page.ini")  # part of a config.ini that Mantella 0.14 saved itself, from the released settings
REAL_OLLAMA = "127.0.0.1:11434"
os.environ["SKYCOOP_NO_INSTALLS"] = "1"   # nothing is downloaded, except by the test of just that, from a page of its own
standin = {"address": "", "asked": []}  # every script copy talks to this instead of this PC's own Ollama
procs: list[subprocess.Popen] = []


class NoOllama(http.server.BaseHTTPRequestHandler):
    """An Ollama that does nothing, and remembers what it was asked."""
    def log_message(self, *a): pass
    def do_GET(self):
        standin["asked"].append(self.path)
        self.send_error(503)
    do_POST = do_GET


def copy_script(script: Path, to: Path) -> None:
    code = script.read_text(encoding="utf-8")
    assert REAL_OLLAMA in code and standin["address"]
    to.write_text(code.replace(REAL_OLLAMA, standin["address"]), encoding="utf-8")


def install(root: Path, name: str, script: Path, friend: bool, server_password: str | None = None, voices: bool = False) -> Path:
    d = root / name
    (d / "tools").mkdir(parents=True)
    copy_script(script, d / "tools" / "mantella_mirror.py")
    (d / "tools" / "skylib").mkdir()
    for f in ("__init__.py", "procs.py"):
        shutil.copy2(NEW.parent / "skylib" / f, d / "tools" / "skylib" / f)
    (d / VOICE).mkdir(parents=True)
    (d / EXE).parent.mkdir(parents=True)
    (d / EXE).write_bytes(b"exe")
    # Mantella's settings live in the real Documents folder, one set for the whole PC: a throwaway install has its own
    (d / EXE).with_name("custom_user_folder.ini").write_text(f"[UserFolder]\ncustom_user_folder = {d / 'Documents' / 'My Games' / 'Mantella'}\n")
    if friend:
        (d / "kit").mkdir()
        (d / "kit" / "kit-info.json").write_text("{}")
    if voices:
        (d / ".work").mkdir()
        (d / ".work" / "mantella_voices.json").write_text('{"ready": true}')
    if server_password:
        (d / "Server" / "config").mkdir(parents=True)
        (d / "Server" / "config" / "STServer.ini").write_text(f"[GameServer]\nsPassword={server_password}\n")
    return d


def start(d: Path, *args: str) -> subprocess.Popen:
    out = open(d / "out.txt", "a", encoding="utf-8")
    p = subprocess.Popen([sys.executable, "-I", "-X", "utf8", str(d / "tools" / "mantella_mirror.py"), *args],
                         stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, cwd=d)
    procs.append(p)
    return p


def text(d: Path) -> str:
    return (d / "out.txt").read_text(encoding="utf-8")


def wait(what: str, cond, seconds: float = 12) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if cond():
                return
        except PermissionError:   # a file that the relay is replacing right now
            pass
        time.sleep(0.02)
    raise AssertionError(f"timed out: {what}")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wav(n: int) -> bytes:
    data = os.urandom(n)
    return b"RIFF" + (n + 4).to_bytes(4, "little") + b"WAVE" + data


def stop(*ps: subprocess.Popen) -> None:
    for p in ps:
        p.kill()
        p.wait()


def line_arrives(src: Path, dst: Path, label: str, slot: str = SLOT) -> bytes:
    data = wav(90_000)
    (src / VOICE / slot).write_bytes(data)
    wait(f"{label}: voice line arrives", lambda: (dst / VOICE / slot).exists() and (dst / VOICE / slot).read_bytes() == data)
    return data


QUIET = ["--no-warm", "--voice-target", "0"]


def other_pc(d: Path) -> bool | None:
    """What the relay tells the launcher about the other PC: does it run its own Mantella?"""
    try:
        return json.loads((d / ".work" / "mantella_peer.json").read_text())["voices"]
    except (OSError, ValueError):
        return None


def pair(root: Path, label: str, host_script: Path, join_script: Path, host_friend: bool, voices: tuple[bool, bool], two_kits: bool = False):
    """A relay on both PCs: h runs the game server, j joins. voices: does each run its own Mantella? two_kits: neither is the usual host's PC"""
    h = install(root, label + "-h", host_script, host_friend, "pw-one-two-11", voices[0])
    j = install(root, label + "-j", join_script, two_kits or not host_friend, None, voices[1])
    port = str(free_port())
    a = start(h, "host", "--bind", "127.0.0.1", "--port", port, *QUIET)
    b = start(j, "join", "127.0.0.1", "--port", port, "--password", "pw-one-two-11", *(QUIET if join_script == NEW else []))
    wait(f"{label}: connects", lambda: "connected: NPC lines" in text(j))
    return h, j, a, b, port


def one_mantella(root: Path) -> None:
    """Player 2's PC without the voices setup, first joining and then hosting: it receives, and its Mantella.exe is hidden."""
    h, j, a, b, _ = pair(root, "one", NEW, NEW, False, (True, False))
    wait("one: both know what the other PC has", lambda: (other_pc(h), other_pc(j)) == (False, True))
    line_arrives(h, j, "one: the host's line")
    assert (h / EXE).exists() and not (j / EXE).exists() and (j / HIDDEN).exists()
    stop(a, b)
    h, j, a, b, _ = pair(root, "two", NEW, NEW, True, (False, True))
    wait("two: greeted", lambda: "isn't set up to run Mantella" in text(j))
    line_arrives(j, h, "two: the joining PC's line")
    assert (j / EXE).exists() and not (h / EXE).exists() and (h / HIDDEN).exists()
    (h / VOICE / SLOT2).write_bytes(wav(5_000))
    time.sleep(0.6)
    assert not (j / VOICE / SLOT2).exists(), "a PC without voices sends nothing"
    assert (other_pc(h), other_pc(j)) == (True, False)
    stop(b)
    wait("two: nothing is known of a PC that is gone", lambda: other_pc(h) is None)
    stop(a)
    h, j, a, b, _ = pair(root, "none", NEW, NEW, True, (False, False), True)
    wait("none: both know", lambda: (other_pc(h), other_pc(j)) == (False, False))
    wait("none: said", lambda: "neither PC is set up" in text(h) and "neither PC is set up" in text(j) and "only this PC" not in text(h) + text(j))
    stop(a, b)
    print("ok - one PC runs Mantella: its lines reach the other one, whoever hosts")


def both_mantellas(root: Path) -> None:
    h, j, a, b, port = pair(root, "both", NEW, NEW, True, (True, True))
    assert (h / EXE).exists() and (j / EXE).exists(), "both PCs keep their Mantella.exe"
    wait("both: greeted", lambda: "isn't set up" not in text(j) and "hello" not in text(j))
    first = line_arrives(j, h, "both: the joining player's line")
    time.sleep(0.8)
    assert "sent " + SLOT not in text(h), "a received line is not sent back"
    # the joining player's NPC is talking, so a line of the other player's NPC must not land in the slot being played
    theirs = wav(40_000)
    (h / VOICE / SLOT).write_bytes(theirs)
    wait("both: left out", lambda: "your own NPC is talking" in text(j))
    assert (j / VOICE / SLOT).read_bytes() == first
    stop(b)
    print("ok - both PCs run Mantella: lines go both ways, no echo, and your own NPC's line is never replaced")

    # reconnects by itself, gets the last minute's lines, and old ones are not sent
    time.sleep(0.3)
    (j / VOICE / SLOT).unlink()
    b = start(j, "join", "127.0.0.1", "--port", port, "--password", "pw-one-two-11", *QUIET)
    wait("both: catches up", lambda: (j / VOICE / SLOT).exists() and (j / VOICE / SLOT).read_bytes() == theirs)
    stop(a)
    a = start(h, "host", "--bind", "127.0.0.1", "--port", port, *QUIET)
    wait("both: reconnects", lambda: text(j).count("connected: NPC lines") == 3, 40)
    n = text(j).count("got ")
    time.sleep(0.6)
    assert text(j).count("got ") == n, "a restarted relay doesn't send what was there before"
    line_arrives(h, j, "both: after the reconnect", SLOT2)
    stop(a, b)
    print("ok - both PCs run Mantella: reconnects, catches up, leaves old lines alone")


def held_line(root: Path) -> None:
    """After OWN_LINE_HOLD seconds without a line of our own, the other PC's lines come in again."""
    d = install(root, "hold", NEW, False)
    spec = importlib.util.spec_from_file_location("mirror_hold", d / "tools" / "mantella_mirror.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    w = m.Watcher([d / VOICE], lambda *a: None)
    assert not w.own_npc_talks()
    w.own_line_at = time.monotonic() - m.OWN_LINE_HOLD + 1
    assert w.own_npc_talks()
    w.own_line_at -= 2
    assert not w.own_npc_talks()
    print("ok - the other player's lines come back once your NPC is quiet")


def older_versions(root: Path) -> None:
    if "OWN_LINE_HOLD" in OLD.read_text(encoding="utf-8"):   # both PCs can run Mantella since then: lines go both ways
        for label, hs, js in (("new-host", NEW, OLD), ("old-host", OLD, NEW)):
            for way in ("there", "back"):   # each on fresh PCs: after a line of your own NPC the other player's wait
                h, j, a, b, _ = pair(root, f"{label}-{way}", hs, js, True, (True, True))
                wait(f"{label}: greeted", lambda: "isn't set up" not in text(j))
                line_arrives(*((h, j) if way == "there" else (j, h)), f"{label}, {way}")
                assert a.poll() is None and b.poll() is None
                stop(a, b)
        print("ok - one PC updated, the other not yet: lines still go both ways, whoever hosts")
        return
    for label, hs, js in (("host updated, other PC not yet", NEW, OLD), ("other PC updated, host not yet", OLD, NEW)):
        h, j, a, b, _ = pair(root, label.replace(" ", "-").replace(",", ""), hs, js, False, (True, True))
        line_arrives(h, j, label)
        (j / VOICE / SLOT2).write_bytes(wav(300_000))                  # an old PC never reads this: it must not be sent, or stall anything
        time.sleep(0.5)
        line_arrives(h, j, label + " (still going)", SLOT) if js == OLD else None
        assert a.poll() is None and b.poll() is None and not (h / VOICE / SLOT2).exists()
        assert other_pc(h if hs == NEW else j) is None, "an old PC never says what it has: nothing may be claimed"
        stop(a, b)
        print("ok -", label)


def saved_and_refused(root: Path) -> None:
    h = install(root, "saved-h", NEW, True, "her-server-33", True)
    j = install(root, "saved-j", NEW, False)
    port = str(free_port())
    b = start(j, "join", "127.0.0.1:10578", "--port", port, "--password", "her-server-33", "--save", *QUIET)   # before the other one hosts
    wait("saved: retries", lambda: "not connected" in text(j))
    a = start(h, "host", "--bind", "127.0.0.1", "--port", port, *QUIET)
    wait("saved: connects", lambda: "connected: NPC lines" in text(j), 20)
    stop(b)
    b = start(j, "join", *QUIET)
    wait("saved: settings used", lambda: text(j).count("connected: NPC lines") == 2)
    stop(b)
    b = start(j, "join", "127.0.0.1", "--port", port, "--password", "wrong", *QUIET)
    assert b.wait(15) == 3 and "refused the password" in text(j)
    wait("saved: logs the refusal", lambda: "wrong password" in text(h))
    # a stranger who finds the open port learns nothing to guess the password from
    with socket.create_connection(("127.0.0.1", int(port)), timeout=5) as s:
        s.sendall(b"00112233445566778899aabbccddeeff 00\n")
        s.settimeout(5)
        got = b""
        while chunk := s.recv(4096):
            got += chunk
    lines = got.split(b"\n")
    assert lines[0].startswith(b"MMIR1 ") and lines[1:] == [b"DENIED", b""], got
    stop(a)
    print("ok - saved address, waits for the host, wrong password and strangers are turned away")


def backend(root: Path) -> None:
    def run(d: Path) -> int:
        return start(d, "backend").wait(15)
    f = install(root, "exe-friend", NEW, True, "hosts-too-44")
    assert run(f) == 0 and not (f / EXE).exists() and (f / HIDDEN).exists()
    (f / EXE).write_bytes(b"exe back after an update")
    assert run(f) == 0 and not (f / EXE).exists()
    (f / ".work").mkdir()
    (f / ".work" / "mantella_voices.json").write_text("{}")            # set up for voices since
    assert run(f) == 0 and (f / EXE).read_bytes() == b"exe back after an update" and not (f / HIDDEN).exists()
    h = install(root, "exe-usual", NEW, False)                          # the PC without a kit folder always runs Mantella
    (h / EXE).rename(h / HIDDEN)                                        # as an older version left it after Join friend
    assert run(h) == 0 and (h / EXE).exists() and not (h / HIDDEN).exists()
    (h / HIDDEN).write_bytes(b"old copy")
    assert run(h) == 0 and (h / EXE).read_bytes() == b"exe" and not (h / HIDDEN).exists()
    print("ok - Mantella.exe is ready where the voices are set up, and out of the way elsewhere")


FAKE_MANTELLA = '''
"""Mantella.exe as the game leaves it behind: Mantella.exe <this file> <port> <seconds to save>. It starts a Piper too.
Like the real one it answers the first "end" once it has saved, and others until then at once. Below 0: it answers nothing."""
import http.server, json, pathlib, subprocess, sys, threading, time
port, saving = int(sys.argv[2]), float(sys.argv[3])
here = pathlib.Path(sys.argv[1])
subprocess.Popen([str(pathlib.Path(sys.argv[4]) / "piper.exe"), "-c", "import time; time.sleep(60)"])
state = {}

class Server(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["mantella_request_type"]
        assert asked == "mantella_end_conversation"
        first = "since" not in state
        since = state.setdefault("since", time.monotonic())
        if first or saving < 0:
            time.sleep(saving if saving >= 0 else 999)
        done = time.monotonic() - since >= saving
        if done:
            (here / f"saved {port}").touch()
        body = json.dumps({"mantella_reply_type": asked if done else "mantella_init_completed"}).encode()
        try:
            self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
        except OSError:
            pass   # nobody waits for this answer any more

server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Server)
(here / f"ready {port}").touch()
server.serve_forever()
'''


def leftover(root: Path) -> None:
    """Real processes: this install's own Mantella.exe is closed with its Piper, a separate copy that uses the same Piper isn't."""
    d = install(root, "exe-left", NEW, False)
    other = root / "separate copy"
    soft, piper = (d / EXE).parent, (d / EXE).parent / "piper"
    base = Path(sys.base_prefix)
    for folder, name in ((soft, "Mantella.exe"), (piper, "piper.exe"), (other, "Mantella.exe")):   # Python under their names
        folder.mkdir(exist_ok=True)
        shutil.copyfile(base / "python.exe", folder / name)
        for dll in [*base.glob("python3*.dll"), *base.glob("vcruntime*.dll")]:
            shutil.copyfile(dll, folder / dll.name)
    (d / "fake.py").write_text(FAKE_MANTELLA)
    (soft / "custom_user_folder.ini").write_text(f"[UserFolder]\ncustom_user_folder = {d}\n")
    spec = importlib.util.spec_from_file_location("mirror_left", d / "tools" / "mantella_mirror.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    games = []
    m.procs.running = lambda names=None: games
    ports = [free_port() for _ in range(5)]

    def run(exe: Path, port: int, saving: float) -> subprocess.Popen:
        p = subprocess.Popen([str(exe / "Mantella.exe"), str(d / "fake.py"), str(d), str(port), str(saving), str(piper)],
                             env={**os.environ, "PYTHONHOME": str(base)}, stdin=subprocess.DEVNULL, creationflags=0x08000000)
        procs.append(p)
        wait(f"fake Mantella on {port}", lambda: (d / f"ready {port}").exists())
        return p

    def backend(*args: str) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            assert m.main(["backend", *args]) == 0
        return out.getvalue()

    def pipers(p: subprocess.Popen) -> list[int]:
        return [pid for pid, n, by in m.procs._entries() if n == "piper.exe" and by == p.pid]

    stranger = run(other, ports[0], 0)
    ours = run(soft, ports[1], 1.5)
    (d / "config.ini").write_text(f"[Other]\nport = {ports[1]}\n")
    mine, theirs = pipers(ours), pipers(stranger)
    assert len(mine) == len(theirs) == 1
    games.append((1, "SkyrimTogether.exe"))
    assert "left alone" in backend("--after-game") and ours.poll() is None and not (d / f"saved {ports[1]}").exists()
    games.clear()
    assert f"would close the Mantella.exe of an earlier game (pid {ours.pid}, {mine[0]})" in backend("--after-game", "--dry-run") and ours.poll() is None
    out = backend("--after-game")
    assert f"closed the Mantella.exe of an earlier game (pid {ours.pid}, {mine[0]})" in out and "ready" not in out, out
    assert ours.wait(5) == 1 and (d / f"saved {ports[1]}").exists(), "closed once the memories were written"
    m.ASK_WAIT, m.PLAY_WAIT = 0.3, 1.0
    for port, saving, m.SAVING_WAIT, lost in ((ports[2], 3.0, 60, False),   # Play waits longer while it is saving
                                              (ports[3], 999, 2, True),     # but not for ever
                                              (ports[4], -1, 60, True)):    # an older Mantella that waits for your words
        ours = run(soft, port, saving)
        (d / "config.ini").write_text(f"[Other]\nport = {port}\n")
        t = time.monotonic()
        out = backend()   # Play
        assert "closed the Mantella.exe" in out and "Mantella.exe is ready on this PC" in out and time.monotonic() - t < 15, out
        assert ours.wait(5) == 1 and (d / f"saved {port}").exists() is not lost and ("had not finished saving" in out) is lost, (port, out)
    assert backend("--after-game") == "", "nothing left: nothing to say"
    assert backend("--after-game", "--dry-run", "--log", str(d / "log.txt")) == "" and (d / "log.txt").exists()
    # by who started it, not by number: Windows soon gives a closed program's number to another one
    assert stranger.poll() is None and pipers(stranger) == theirs, f"the separate copy and its Piper go on: {stranger.poll()}, {theirs}, {pipers(stranger)}"
    subprocess.run(["taskkill", "/PID", str(stranger.pid), "/T", "/F"], capture_output=True, creationflags=0x08000000)
    print("ok - a Mantella.exe left from an earlier game is closed once it has saved; separate copies and running games aren't touched")


def voices_setup(root: Path) -> None:
    """setup-host --pull and check --reply on a PC with nothing but Ollama, against a stand-in Ollama."""
    d = install(root, "setup-friend", NEW, True)
    for slot in ("MantellaDi_MantellaDialogu_00001D8B_1", "MantellaDi_MantellaDialogu_0018B644_1"):
        for ext in (".wav", ".lip"):
            (d / VOICE / (slot + ext)).write_bytes(b"x")
    state = {"models": [], "fail": True, "gone": False, "calls": [], "vram": 5_400_000_000, "ctx": 16384, "loaded": None}

    class Fake(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def reply(self, *objs):
            self.send_response(200); self.end_headers()
            for o in objs: self.wfile.write(json.dumps(o).encode() + b"\n")
        def do_GET(self):
            if self.path == "/api/ps":   # what is loaded stays as it was loaded, like in Ollama
                return self.reply({"models": [{"name": "mantella-qwen3.5-9b:latest", "size": 5_400_000_000, "size_vram": state["loaded"]}] if state["loaded"] else []})
            self.reply({"models": [{"name": m} for m in state["models"]]})
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state["calls"].append((self.path, body))
            if self.path == "/api/pull":
                if state["fail"]:
                    state["fail"] = False
                    return self.reply({"status": "pulling manifest"}, {"error": "no space left on device"})
                if state["gone"]:   # Ollama was closed meanwhile
                    state["gone"] = False
                    return self.reply({"status": "pulling x", "total": 6_500_000_000, "completed": 1_300_000_000})
                state["models"].append(body["model"])
                return self.reply({"status": "pulling manifest"}, {"status": "pulling x", "total": 6_500_000_000},
                                  {"status": "pulling x", "total": 6_500_000_000, "completed": 6_500_000_000}, {"status": "success"})
            if self.path == "/api/create":
                state["models"].append(body["model"] + ":latest")
                return self.reply({"status": "success"})
            if self.path == "/api/show":
                return self.reply({"parameters": f"temperature 1\nnum_ctx                        {state['ctx']}\ntop_k 20"})
            if self.path == "/api/generate":
                state["loaded"] = None if body.get("keep_alive") == 0 else state["loaded"] or state["vram"]
            if self.path == "/v1/chat/completions":
                return self.reply({"choices": [{"message": {"content": "Come in, sit by the fire."}}]})
            self.reply({})

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    spec = importlib.util.spec_from_file_location("mirror_setup", d / "tools" / "mantella_mirror.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.OLLAMA = f"http://127.0.0.1:{srv.server_port}"
    m.documents_dir = lambda: d / "Documents"
    m.MANTELLA_SETTINGS["LLM"]["llm_api"] = m.OLLAMA + "/v1"
    (d / "MO2" / "profiles" / "Coop").mkdir(parents=True)
    (d / "MO2" / "profiles" / "Coop" / "modlist.txt").write_text("+Mantella\n+UIExtensions\n+FonixData Lip Sync Fix\n+Spell Perk Item Distributor\n")
    ready = d / ".work" / "mantella_voices.json"

    def run(*args: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = m.main(list(args))
        return code, out.getvalue()

    children = []   # each time the setup sent for the voice for children; how it comes is in childrens_voice()
    m.fetch_children_later = lambda: children.append(m.settings_are_ours())

    # this person uses Mantella in another Skyrim too: its settings stay until the model is there, and then they are kept
    ini = d / "Documents" / "My Games" / "Mantella" / "config.ini"
    ini.parent.mkdir(parents=True)
    own = "[Game]\nskyrim_mod_folder = C:\\Games\\My Skyrim\\Data\n[LLM]\nmodel = my-own-model\n"
    ini.write_text(own)
    code, out = run("setup-host")
    assert code == 1 and "setup-host --pull" in out and not ready.exists(), out
    code, out = run("setup-host", "--pull")
    assert code == 1 and "no space left" in out and not ready.exists(), out
    state["gone"] = True
    code, out = run("setup-host", "--pull")
    assert code == 1 and "The download stopped: Ollama closed the connection. Run setup-host --pull again" in out and not ready.exists(), out
    assert ini.read_text() == own and [f.name for f in ini.parent.iterdir()] == ["config.ini"] and run("whose") == (0, "own\n")
    assert not children, "nothing is fetched for a PC that has no model yet"
    code, out = run("setup-host", "--pull", "--untested")
    assert children == [True], f"Set up AI voices sends for the voice for children too, once Mantella's settings are ours: {children}"
    assert run("whose") == (0, "coop\n")
    assert code == 0 and not ready.exists() and "check --reply --ready" in out, out   # for Set up AI voices: only a good answer counts
    state["vram"] = 3_000_000_000
    assert run("check", "--reply", "--ready")[0] == 1 and run("check", "--ready")[0] == 1 and not ready.exists()
    assert state["loaded"] is None, "a model that is of no use doesn't stay on the card"
    state["vram"] = 5_400_000_000
    assert run("check", "--reply")[0] == 0 and not ready.exists(), "a check alone changes nothing"
    assert run("check", "--reply", "--ready")[0] == 0 and ready.exists()
    assert run("setup-host", "--untested")[0] == 0 and ready.exists(), "a PC that runs them already goes on doing so"
    state["models"].clear()
    ready.unlink()
    state["loaded"] = None
    code, out = run("setup-host", "--pull", "--progress")
    assert code == 0 and ready.exists() and "@pull 0 6500000000\n@pull 6500000000 6500000000\n" in out and "100%" not in out, out
    state["models"].clear()
    ready.unlink()
    children.clear()
    code, out = run("setup-host", "--pull")
    assert code == 0 and ready.exists() and "100%" in out and "@pull" not in out, out
    assert children == [True], "and so does setup-host by hand"
    assert ("/api/create", {"model": "mantella-qwen3.5-9b", "from": "qwen3.5:9b", "parameters": {"num_ctx": m.OLLAMA_CTX}, "stream": False}) in state["calls"]
    cfg = ini.read_text()
    assert "fast_response_mode = False" in cfg and "mantella-qwen3.5-9b" in cfg
    settings_updates(d, m, ini, state, run)
    moved_folder(root / "old place", d, m, ini, run)
    assert ini.with_name("config.ini.before-coop").read_text() == own, "never overwritten with our own settings"
    (d / EXE).rename(d / EXE.with_name("Mantella.exe.mohidden"))
    state["ctx"] = 8192
    code, out = run("check")
    assert code == 1 and "room for 8192 tokens and Mantella counts on 16384" in out, out
    state["ctx"] = 16384
    code, out = run("check", "--reply")
    assert code == 0 and "hidden until the next Play" in out and "100% on the GPU" in out and "all good" in out, out
    state["vram"] = 3_000_000_000
    state["loaded"] = None
    code, out = run("check", "--reply")
    assert code == 1 and "56% on the GPU" in out, out                  # part of the model runs on the CPU: too slow
    state["vram"], state["loaded"] = 5_400_000_000, 3_000_000_000      # other programs were closed: it is loaded again
    code, out = run("check", "--reply")
    assert code == 0 and "100% on the GPU" in out, out
    state["calls"].clear()
    assert run("check", "--reply")[0] == 0 and not any(b.get("keep_alive") == 0 for _, b in state["calls"]), "a model that fits stays loaded"
    srv.shutdown()
    print("ok - voices setup: download, config, ready mark, and a check that the model fits the GPU")


def settings_updates(d: Path, m, ini: Path, state: dict, run) -> None:
    """Before every game start: what an update of the project changed gets into config.ini, what the person chose stays."""
    record, people = d / ".work" / "mantella_settings.json", ini.parent / "data" / "Skyrim" / "character_overrides" / m.CHARACTER_FILE
    now = lambda: m.read_mantella_config()
    ours = {s: dict(kv) for s, kv in m.MANTELLA_SETTINGS.items()}
    assert people.exists() and json.loads(people.read_text(encoding="cp1252"))[0]["name"], "Mantella reads this file without naming an encoding"
    code, out = run("backend")
    assert code == 0 and "updated" not in out, out

    # an update of the project, on a PC whose person has changed two settings
    m.MANTELLA_SETTINGS["LLM"]["max_response_sentences_single"] = "2"
    m.MANTELLA_SETTINGS["Prompts"]["memory_prompt"] = '"Remember \\# 50%% of it."'
    everybody = m.MANTELLA_CHARACTERS
    m.MANTELLA_CHARACTERS = (*everybody, {**everybody[0], "name": "Test"})
    multi = "max_response_sentences_multi = " + ours["LLM"]["max_response_sentences_multi"]
    before = ini.read_text()
    assert multi in before
    ini.write_text(before.replace(multi, "max_response_sentences_multi = 9").replace("[TTS]", "[TTS]\nnumber_words_tts = 5"), newline="")
    before = ini.read_bytes()
    state["ctx"] = 8192
    code, out = run("backend")
    cfg = ini.read_text()
    assert code == 0 and "updated: max_response_sentences_single, memory_prompt, coop_helgen.json" in out and "8192 -> 16384" in out, out
    assert "max_response_sentences_single = 2" in cfg and '= "Remember \\# 50%% of it."' in cfg, cfg
    assert "max_response_sentences_multi = 9" in cfg and "number_words_tts = 5" in cfg and people.read_text() == m.characters_text()
    assert ini.with_name("config.ini.before-update").read_bytes() == before
    assert state["calls"][-1] == ("/api/create", {"model": "mantella-qwen3.5-9b", "from": "mantella-qwen3.5-9b", "parameters": {"num_ctx": 16384}, "stream": False})
    state["ctx"] = 16384
    m.MANTELLA_CHARACTERS = everybody
    m.MANTELLA_SETTINGS.update({s: dict(kv) for s, kv in ours.items()})
    run("backend")

    def saved_by_the_page(chosen: dict[str, str] = {}) -> None:
        """config.ini as the settings page leaves it: Mantella's default for everything nobody has set."""
        text = PAGE.read_bytes().decode("utf-8").replace("MOD_DIR", str(m.MOD_DIR)).replace(f"http://{REAL_OLLAMA}/v1", m.OLLAMA + "/v1")
        for k, v in chosen.items():
            text, n = re.subn(rf"(?m)^{k} = .*?(?=\r?$)", lambda _: f"{k} = {v}", text)
            assert n == 1, k
        ini.write_bytes(text.encode("utf-8"))

    def differs() -> set[str]:
        return {k for s, kv in m.MANTELLA_SETTINGS.items() for k, v in kv.items() if not m.same(now()[s].get(k), v)}

    # the first Play after the update: no PC has a record of what was written yet
    released = {s: {**kv, **({"llm_api": m.OLLAMA + "/v1"} if s == "LLM" else {})} for s, kv in m.RELEASED.items()}
    m.RELEASED.update(released)
    chosen = {"lip_generation": "Disabled", "max_response_sentences_single": "12"}
    for what, write in (("as setup-host left it", lambda: ini.write_text(m.patch_ini("", released), newline="")), ("saved by the page", saved_by_the_page)):
        write()
        record.unlink()
        people.unlink()
        code, out = run("backend")
        assert not differs() and people.exists(), (what, differs())
        assert m.plain(now()["Prompts"]["skyrim_prompt"]) == m.PROMPT_SINGLE and m.plain(now()["LLM"]["llm_params"])["stop"][0] == "#"
    # who changed the prompt of the release before this one keeps it, with its note about words for the friend: without these stop words
    # the NPC would answer after "not for me)". And the sentence limits count that note
    assert {"ot for me)", "ot for us)"} <= set(json.loads(ours["LLM"]["llm_params"])["stop"]) and "ot for me" not in m.PROMPT_SINGLE
    assert int(ours["LLM"]["max_response_sentences_single"]) >= 8 and int(ours["LLM"]["max_response_sentences_multi"]) >= 10
    for what, write in (("not saved by the page", lambda: ini.write_text(m.patch_ini(m.patch_ini("", released), {"TTS": {"lip_generation": "Disabled"}, "LLM": {
                         "max_response_sentences_single": "12"}}), newline="")), ("saved by the page", lambda: saved_by_the_page(chosen))):
        write()
        record.unlink()
        code, out = run("backend")
        assert differs() == set(chosen) and "max_response_sentences_single" not in out, (what, differs(), out)
        code, out = run("backend")
        assert "updated" not in out and differs() == set(chosen), out

    # the page has saved our own settings, in its own spelling: later updates still arrive, and what the person then chose stays
    saved_by_the_page({**{k: v.replace("#", "\\#") if k == "llm_params" else v for kv in ours.values() for k, v in kv.items()}, "lip_generation": "Lazy"})
    assert "\\#" in now()["LLM"]["llm_params"] and differs() == {"lip_generation"}
    code, out = run("check")
    assert "llm_params" not in out and "lip_generation = 'Lazy'" in out, out
    params = json.dumps({**json.loads(ours["LLM"]["llm_params"]), "temperature": 0.1})
    m.MANTELLA_SETTINGS["LLM"]["llm_params"] = params
    m.MANTELLA_SETTINGS["TTS"]["number_words_tts"] = "4"   # a setting the project had never written before
    code, out = run("backend")
    assert "updated: llm_params, number_words_tts" in out and now()["LLM"]["llm_params"] == params and differs() == {"lip_generation"}, out
    del m.MANTELLA_SETTINGS["TTS"]["number_words_tts"]
    m.MANTELLA_SETTINGS["LLM"]["llm_params"] = ours["LLM"]["llm_params"]
    run("backend")

    # the way back in MANTELLA.md: put the old file back and delete the character file. The next Play leaves it so
    ini.write_text(m.patch_ini("", released), newline="")
    people.unlink()
    code, out = run("backend")
    assert "updated" not in out and not people.exists() and "Prompts" not in now() and "16384 -> 8192" in out, out
    assert run("setup-host")[0] == 0 and not differs() and people.exists()

    # Ollama wasn't running when Play was clicked: the relay fits the model before it loads it
    m.mantella_model = lambda: m.OLLAMA_MODEL
    state["ctx"] = 8192
    state["calls"].clear()
    stopped = threading.Event()
    t = threading.Thread(target=m.keep_warm, args=(stopped,), daemon=True)
    t.start()
    wait("the relay loads the model", lambda: any(p == "/api/generate" for p, _ in state["calls"]))
    stopped.set()
    t.join(10)
    paths = [p for p, _ in state["calls"]]
    assert paths.index("/api/create") < paths.index("/api/generate"), paths
    state["ctx"] = 16384
    print("ok - an update of the settings reaches a PC that is already set up, also after Mantella's own page has saved, and the person's choices stay")


def moved_folder(old: Path, d: Path, m, ini: Path, run) -> None:
    """The install folder was moved, with everything in it: the settings follow. Those of a folder that still exists, or that
    this copy never wrote, stay."""
    here, notes = m.MANTELLA_SETTINGS["Game"]["skyrim_mod_folder"], d / ".work" / "mantella_settings.json"
    m.MANTELLA_SETTINGS["Game"]["skyrim_mod_folder"] = str(old)
    assert run("setup-host")[0] == 0 and str(old) in ini.read_text()
    ini.write_text(ini.read_text().replace("lip_generation = ", "lip_generation = Lazy ;", 1), newline="")
    m.MANTELLA_SETTINGS["Game"]["skyrim_mod_folder"] = here
    sentences = m.MANTELLA_SETTINGS["LLM"]["max_response_sentences_single"]
    m.MANTELLA_SETTINGS["LLM"]["max_response_sentences_single"] = "3"
    before = ini.read_text()
    old.mkdir()                                       # a copy of the folder: the first one is still there
    assert "belong to another folder" in run("backend")[1] and ini.read_text() == before
    old.rmdir()
    notes.rename(notes.with_suffix(".away"))          # some other copy, which never wrote these settings
    assert "belong to another folder" in run("backend")[1] and ini.read_text() == before
    notes.with_suffix(".away").rename(notes)
    code, out = run("backend")
    now = m.read_mantella_config()
    assert code == 0 and set(re.search("updated: (.*)", out)[1].split(", ")) == {"skyrim_mod_folder", "max_response_sentences_single"}, out
    assert m.same(now["Game"]["skyrim_mod_folder"], here) and now["LLM"]["max_response_sentences_single"] == "3" and now["TTS"]["lip_generation"].startswith("Lazy")
    m.MANTELLA_SETTINGS["LLM"]["max_response_sentences_single"] = sentences
    run("backend")
    print("ok - after the install folder was moved, Mantella's settings follow, and only then")


def childrens_voice(root: Path) -> None:
    """The voice for children comes by itself with a Play, which doesn't wait for it, and has its name only when it is whole."""
    voice, about = "en_US-libritts_r-medium.onnx", "en_US-libritts_r-medium.onnx.json"
    files = {about: b"{}", voice: os.urandom(500_000)}
    asked, go, wrong, breaks = [], threading.Event(), [], [voice]

    class Page(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            name, since = self.path.rsplit("/", 1)[1], self.headers.get("Range")
            if name not in files:   # some other download
                self.send_error(404)
                return
            asked.append((name, since))
            go.wait(30)
            data = files[name] if name not in wrong else bytes(len(files[name]))
            start_at = int(since[6:-1]) if since else 0
            self.send_response(206 if since else 200)
            self.send_header("Content-Length", str(len(data) - start_at))
            self.end_headers()
            if name in breaks:   # the connection breaks in the middle
                breaks.remove(name)
                self.wfile.write(data[start_at:start_at + 200_000])
                self.close_connection = True
            else:
                self.wfile.write(data[start_at:])

    page = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=page.serve_forever, daemon=True).start()
    env = {k: v for k, v in os.environ.items() if k != "SKYCOOP_NO_INSTALLS"}

    def pc(name: str, friend: bool = False, ours: bool = True) -> Path:
        d = install(root, name, NEW, friend)
        script, ini = d / "tools" / "mantella_mirror.py", d / "Documents" / "My Games" / "Mantella" / "config.ini"
        code = script.read_text(encoding="utf-8").replace("https://huggingface.co", f"http://127.0.0.1:{page.server_port}").replace(standin["address"], f"127.0.0.1:{page.server_port}")
        code, n = re.subn(r"(?ms)^CHILDREN_FILES = \{.*?^\}", lambda _: f"CHILDREN_FILES = { {k: (len(v), hashlib.sha256(v).hexdigest()) for k, v in files.items()} }", code)
        code, k = re.subn(r"(?m)^(\w+_PAUSES) = \(.*?\)", r"\1 = (0, 0.1, 0.1)", code)   # any other download that a Play begins gives up soon too
        assert n == 1 <= k
        script.write_text(code, encoding="utf-8")
        ini.parent.mkdir(parents=True)
        ini.write_text(f"[Game]\nskyrim_mod_folder = {d / 'MO2' / 'mods' / 'Mantella' if ours else 'C:/Games/Mantella'}\n")
        return d

    def play(d: Path) -> str:
        r = subprocess.run([sys.executable, "-I", "-X", "utf8", str(d / "tools" / "mantella_mirror.py"), "backend"], env=env, capture_output=True, text=True, timeout=30)
        assert r.returncode == 0, r.stdout + r.stderr
        return r.stdout   # and nobody still holds the other end of it

    d = pc("children")
    place, note = d / ".work" / "voices", d / ".work" / "mantella-children.log"
    assert "79 MB" in play(d), "Play says so and doesn't wait"
    wait("the download begins", lambda: asked)
    assert "79 MB" in play(d), "Play again, while it runs"
    wait("only one at a time", lambda: "being downloaded already" in note.read_text(encoding="utf-8"))
    assert asked == [(about, None)] and not (place / voice).exists()
    go.set()
    wait("all of it is there", lambda: (place / voice).exists())
    assert {f.name: f.read_bytes() for f in place.glob("en_US*")} == files
    assert (voice, "bytes=200000-") in asked, f"it goes on where it stopped: {asked}"
    wait("it says so", lambda: "is here" in note.read_text(encoding="utf-8"))
    assert "stopped" in note.read_text(encoding="utf-8") and str(d) not in note.read_text(encoding="utf-8")
    asked.clear()
    assert "79 MB" not in play(d) and not asked, "once is enough"

    d = pc("children-wrong")
    note = d / ".work" / "mantella-children.log"
    wrong.append(voice)
    play(d)
    wait("three tries", lambda: note.exists() and note.read_text(encoding="utf-8").count("not the file") == 3)
    assert [f.name for f in (d / ".work" / "voices").glob("en_US*")] == [about], "a wrong file is never used"
    wrong.clear()
    asked.clear()
    play(d)
    wait("the next Play gets it", lambda: (d / ".work" / "voices" / voice).exists())
    assert [n for n, _ in asked] == [voice], "what was there and right stays"

    asked.clear()
    for d in (pc("children-no-voices", friend=True), pc("children-second-copy", ours=False)):
        assert "79 MB" not in play(d)
    time.sleep(0.5)
    assert not asked, "not where the voices don't run, and not for a second copy of the project"
    page.shutdown()
    print("ok - the voice for children comes by itself, whole or not at all, and Play doesn't wait for it")


def other_copy(root: Path) -> None:
    """A second copy of the project never changes settings that belong to the first one."""
    d = install(root, "second-copy", NEW, False)
    ini = d / "Documents" / "My Games" / "Mantella" / "config.ini"
    ini.parent.mkdir(parents=True)
    ini.write_text("[Game]\nskyrim_mod_folder = C:\\Games\\Skyrim\\MO2\\mods\\Mantella\n[LLM]\nmodel = mantella-qwen3.5-9b\ncustom_token_count = 8192\n")
    before = ini.read_bytes()
    assert start(d, "backend").wait(15) == 0 and "belong to another folder" in text(d), text(d)
    assert ini.read_bytes() == before and [p.name for p in ini.parent.iterdir()] == ["config.ini"]
    print("ok - a second copy of the project leaves Mantella's settings alone")


def larger_hearing(root: Path) -> None:
    """The larger speech recognition model comes by itself with a Play, which doesn't wait for it. Mantella sees it when all of it is there."""
    files = {"streaming_config.json": b"{}", "encoder.ort": os.urandom(300_000), "decoder_kv.ort": os.urandom(500_000)}
    asked, go, wrong, breaks = [], threading.Event(), [], ["encoder.ort", "decoder_kv.ort"]

    class Page(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            name, since = self.path.rsplit("/", 1)[1], self.headers.get("Range")
            if name not in files:   # "check" also asks for Ollama's models here
                return self.send_error(404)
            asked.append((name, since))
            go.wait(30)
            data = files[name] if name not in wrong else bytes(len(files[name]))
            start = int(since[6:-1]) if since else 0
            self.send_response(206 if since else 200)
            self.send_header("Content-Length", str(len(data) - start))
            self.end_headers()
            if name in breaks:   # the connection breaks in the middle
                breaks.remove(name)
                self.wfile.write(data[start:start + 200_000])
                self.close_connection = True
            else:
                self.wfile.write(data[start:])

    page = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=page.serve_forever, daemon=True).start()
    env = {k: v for k, v in os.environ.items() if k != "SKYCOOP_NO_INSTALLS"}

    def pc(name: str, friend: bool = False, ours: bool = True) -> Path:
        d = install(root, name, NEW, friend)
        script, ini = d / "tools" / "mantella_mirror.py", d / "Documents" / "My Games" / "Mantella" / "config.ini"
        code = script.read_text(encoding="utf-8").replace("https://huggingface.co", f"http://127.0.0.1:{page.server_port}").replace(standin["address"], f"127.0.0.1:{page.server_port}")
        code, n = re.subn(r"(?ms)^HEARING_FILES = \{.*?^\}", lambda _: f"HEARING_FILES = { {k: (len(v), hashlib.sha256(v).hexdigest()) for k, v in files.items()} }", code)
        code, k = re.subn(r"(?m)^(\w+_PAUSES) = \(.*?\)", r"\1 = (0, 0.1, 0.1)", code)   # any other download that a Play begins gives up soon too
        assert n == 1 <= k
        script.write_text(code, encoding="utf-8")
        ini.parent.mkdir(parents=True)
        ini.write_text(f"[Game]\nskyrim_mod_folder = {d / 'MO2' / 'mods' / 'Mantella' if ours else 'C:/Games/Mantella'}\n")
        return d

    def play(d: Path) -> str:
        r = subprocess.run([sys.executable, "-I", "-X", "utf8", str(d / "tools" / "mantella_mirror.py"), "backend"], env=env, capture_output=True, text=True, timeout=30)
        assert r.returncode == 0, r.stdout + r.stderr
        return r.stdout   # and nobody still holds the other end of it

    def model(d: Path) -> Path | None:
        found = [x for x in (d / ".work" / "hearing").glob("moonshine*") if x.suffix != ".part"]
        return found[0] if found else None

    d = pc("hearing")
    assert "269 MB" in play(d), "Play says so and doesn't wait"
    wait("the download begins", lambda: asked)
    log = d / ".work" / "mantella-hearing.log"
    assert "269 MB" in play(d), "Play again, while it runs"
    wait("only one at a time", lambda: "being downloaded already" in log.read_text(encoding="utf-8"))
    assert model(d) is None and asked == [("streaming_config.json", None)]
    go.set()
    wait("all of it is there", lambda: model(d))
    assert {f.name: f.read_bytes() for f in model(d).iterdir()} == files
    assert ("encoder.ort", "bytes=200000-") in asked and ("decoder_kv.ort", "bytes=200000-") in asked, f"it goes on where it stopped: {asked}"
    said = log.read_text(encoding="utf-8")
    assert "stopped" in said and "is here" in said and str(d) not in said, said
    asked.clear()
    assert "269 MB" not in play(d) and not asked, "once is enough"

    def check(d: Path) -> str:
        r = subprocess.run([sys.executable, "-I", "-X", "utf8", str(d / "tools" / "mantella_mirror.py"), "check"], env=env, capture_output=True, text=True, timeout=60)
        return next((x.strip() for x in r.stdout.splitlines() if "larger speech recognition" in x), r.stdout + r.stderr)

    assert check(d).startswith("ok"), check(d)
    here = model(d)
    (here / "decoder_kv.ort").write_bytes(files["decoder_kv.ort"][:120_000])   # a disk error, a cleaner, a virus scanner
    (here / "streaming_config.json").unlink()
    assert "damaged" in check(d) and "Play downloads what is missing" in check(d), check(d)
    assert "269 MB" in play(d)
    wait("the model is whole again", lambda: check(d).startswith("ok"))
    assert {f.name: f.read_bytes() for f in model(d).iterdir()} == files
    assert sorted(asked, key=str) == [("decoder_kv.ort", "bytes=120000-"), ("streaming_config.json", None)], f"only what was missing: {asked}"
    # Mantella can't load it, though every file has its size: it gives it back the name of an unfinished download
    asked.clear()
    (here / "encoder.ort").write_bytes(bytes(len(files["encoder.ort"])))
    assert "269 MB" not in play(d)
    here.rename(here.with_name(here.name + ".part"))
    play(d)
    wait("the wrong file comes again", lambda: check(d).startswith("ok"))
    assert asked == [("encoder.ort", None)] and (model(d) / "encoder.ort").read_bytes() == files["encoder.ort"], asked

    d = pc("hearing-wrong")
    wrong.append("encoder.ort")
    play(d)
    wait("three tries", lambda: (d / ".work" / "mantella-hearing.log").exists() and (d / ".work" / "mantella-hearing.log").read_text(encoding="utf-8").count("not the file") == 3)
    assert model(d) is None and not list((d / ".work" / "hearing").rglob("encoder.ort")), "a wrong file is never used"
    wrong.clear()
    asked.clear()
    play(d)
    wait("the next Play gets it", lambda: model(d))
    assert "streaming_config.json" not in [n for n, _ in asked], "what was there and right stays"

    asked.clear()
    for d in (pc("hearing-no-voices", friend=True), pc("hearing-second-copy", ours=False)):
        assert "269 MB" not in play(d)
    time.sleep(0.5)
    assert not asked, "not where the voices don't run, and not for a second copy of the project"
    page.shutdown()
    print("ok - the larger speech recognition model comes by itself, whole or not at all, and Play doesn't wait for it")


def real_settings() -> dict[str, tuple]:
    """This PC's own Mantella settings, which no test may touch."""
    spec = importlib.util.spec_from_file_location("mirror_real", NEW)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    folder = m.documents_dir() / "My Games" / "Mantella"
    files = [*folder.glob("config.ini*"), *(folder / "data" / "Skyrim" / "character_overrides").glob("*")]
    return {str(f): (f.stat().st_mtime_ns, f.stat().st_size) for f in files}


def real_model() -> list | None:
    """The models of this PC's own Ollama, only read. None: it isn't running."""
    try:
        with urllib.request.urlopen(f"http://{REAL_OLLAMA}/api/tags", timeout=5) as r:
            return sorted((x["name"], x["digest"], x["modified_at"]) for x in json.load(r)["models"])
    except (OSError, ValueError):
        return None


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="mirror-test-"))
    mine, models = real_settings(), real_model()
    ollama = http.server.ThreadingHTTPServer(("127.0.0.1", 0), NoOllama)
    threading.Thread(target=ollama.serve_forever, daemon=True).start()
    standin["address"] = f"127.0.0.1:{ollama.server_port}"
    try:
        with ThreadPoolExecutor(4) as pool:
            tests = [one_mantella, both_mantellas, held_line, saved_and_refused, backend, other_copy, larger_hearing] + ([older_versions] if OLD else [])
            for f in [pool.submit(t, root) for t in tests]:
                f.result()
        leftover(root)       # these two read what is printed, by anyone: nothing may run beside them
        voices_setup(root)
        childrens_voice(root)
        assert real_settings() == mine, "a test changed this PC's own Mantella settings"
        assert not standin["asked"], f"only the voices setup needs Ollama, but a test asked for {standin['asked']}"
        assert models is None or real_model() in (models, None), "a test changed a model of this PC's own Ollama"
    finally:
        ollama.shutdown()
        for p in procs:
            if p.poll() is None:   # with what it started: a stand-in Piper would keep the folder
                subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, creationflags=0x08000000)
        shutil.rmtree(root, ignore_errors=True)
    print("all passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
