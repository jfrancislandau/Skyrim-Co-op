"""Offline test of tools/mantella_mirror.py's relay, with throwaway installs on 127.0.0.1.
Run: python -I tools/tests/test_mantella_mirror.py [older mantella_mirror.py]
With an older copy it also checks that a PC which hasn't updated yet still works with an updated one."""
import contextlib
import http.server
import importlib.util
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

NEW = Path(__file__).resolve().parents[1] / "mantella_mirror.py"
OLD = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else None
SLOT = "MantellaDi_MantellaDialogu_00001D8B_1.wav"
SLOT2 = "MantellaDi_MantellaDialogu_0018B644_1.wav"
VOICE = Path("MO2/mods/Mantella/Sound/Voice/Mantella.esp/MantellaVoice00")
EXE = Path("MO2/mods/Mantella/SKSE/Plugins/MantellaSoftware/Mantella.exe")
HIDDEN = EXE.with_name("Mantella.exe.mohidden")
procs: list[subprocess.Popen] = []


def install(root: Path, name: str, script: Path, friend: bool, server_password: str | None = None, voices: bool = False) -> Path:
    d = root / name
    (d / "tools").mkdir(parents=True)
    shutil.copy2(script, d / "tools" / "mantella_mirror.py")
    (d / "tools" / "skylib").mkdir()
    for f in ("__init__.py", "procs.py"):
        shutil.copy2(NEW.parent / "skylib" / f, d / "tools" / "skylib" / f)
    (d / VOICE).mkdir(parents=True)
    (d / EXE).parent.mkdir(parents=True)
    (d / EXE).write_bytes(b"exe")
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


def pair(root: Path, label: str, host_script: Path, join_script: Path, host_friend: bool, voices: tuple[bool, bool]):
    """A relay on both PCs: h runs the game server, j joins. voices: does each run its own Mantella?"""
    h = install(root, label + "-h", host_script, host_friend, "pw-one-two-11", voices[0])
    j = install(root, label + "-j", join_script, not host_friend, None, voices[1])
    port = str(free_port())
    a = start(h, "host", "--bind", "127.0.0.1", "--port", port, *QUIET)
    b = start(j, "join", "127.0.0.1", "--port", port, "--password", "pw-one-two-11", *(QUIET if join_script == NEW else []))
    wait(f"{label}: connects", lambda: "connected: NPC lines" in text(j))
    return h, j, a, b, port


def one_mantella(root: Path) -> None:
    """Player 2's PC without the voices setup, first joining and then hosting: it receives, and its Mantella.exe is hidden."""
    h, j, a, b, _ = pair(root, "one", NEW, NEW, False, (True, False))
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
    for label, hs, js in (("host updated, other PC not yet", NEW, OLD), ("other PC updated, host not yet", OLD, NEW)):
        h, j, a, b, _ = pair(root, label.replace(" ", "-").replace(",", ""), hs, js, False, (True, True))
        line_arrives(h, j, label)
        (j / VOICE / SLOT2).write_bytes(wav(300_000))                  # an old PC never reads this: it must not be sent, or stall anything
        time.sleep(0.5)
        line_arrives(h, j, label + " (still going)", SLOT) if js == OLD else None
        assert a.poll() is None and b.poll() is None and not (h / VOICE / SLOT2).exists()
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
    state = {"models": [], "fail": True, "calls": [], "vram": 5_400_000_000}

    class Fake(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def reply(self, *objs):
            self.send_response(200); self.end_headers()
            for o in objs: self.wfile.write(json.dumps(o).encode() + b"\n")
        def do_GET(self):
            self.reply({"models": [{"name": m, "size": 5_400_000_000, "size_vram": state["vram"]} for m in state["models"]]})
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state["calls"].append((self.path, body))
            if self.path == "/api/pull":
                if state["fail"]:
                    state["fail"] = False
                    return self.reply({"status": "pulling manifest"}, {"error": "no space left on device"})
                state["models"].append(body["model"])
                return self.reply({"status": "pulling manifest"}, {"status": "pulling x", "total": 6_500_000_000},
                                  {"status": "pulling x", "total": 6_500_000_000, "completed": 6_500_000_000}, {"status": "success"})
            if self.path == "/api/create":
                state["models"].append(body["model"] + ":latest")
                return self.reply({"status": "success"})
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

    code, out = run("setup-host")
    assert code == 1 and "setup-host --pull" in out and not ready.exists(), out
    code, out = run("setup-host", "--pull")
    assert code == 1 and "no space left" in out and not ready.exists(), out
    code, out = run("setup-host", "--pull")
    assert code == 0 and ready.exists() and "100%" in out, out
    assert ("/api/create", {"model": "mantella-qwen3.5-9b", "from": "qwen3.5:9b", "parameters": {"num_ctx": 8192}, "stream": False}) in state["calls"]
    cfg = (d / "Documents" / "My Games" / "Mantella" / "config.ini").read_text()
    assert "fast_response_mode = False" in cfg and "mantella-qwen3.5-9b" in cfg
    (d / EXE).rename(d / EXE.with_name("Mantella.exe.mohidden"))
    code, out = run("check", "--reply")
    assert code == 0 and "hidden until the next Play" in out and "100% on the GPU" in out and "all good" in out, out
    state["vram"] = 3_000_000_000
    code, out = run("check", "--reply")
    assert code == 1 and "56% on the GPU" in out, out                  # part of the model runs on the CPU: too slow
    srv.shutdown()
    print("ok - voices setup: download, config, ready mark, and a check that the model fits the GPU")


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="mirror-test-"))
    try:
        with ThreadPoolExecutor(4) as pool:
            tests = [one_mantella, both_mantellas, held_line, saved_and_refused, backend] + ([older_versions] if OLD else [])
            for f in [pool.submit(t, root) for t in tests]:
                f.result()
        leftover(root)       # these two read what is printed, by anyone: nothing may run beside them
        voices_setup(root)
    finally:
        for p in procs:
            if p.poll() is None:   # with what it started: a stand-in Piper would keep the folder
                subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, creationflags=0x08000000)
        shutil.rmtree(root, ignore_errors=True)
    print("all passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
