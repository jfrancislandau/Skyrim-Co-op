"""Offline test of tools/voices-setup.ps1 (Set up AI voices) in Windows PowerShell 5.1, and of its button in the launcher.
Run: python -I tools/tests/test_voices_setup.py [folder for the pictures of the windows]

Nothing here is real: nvidia-smi, winget, the Ollama app and pip are small stand-ins that write down how they were called, and
a stand-in Ollama answers on a port of its own. Only mantella_mirror.py is the real one, in throwaway installs with their own
Mantella settings. The windows run on a separate desktop, so nothing shows on this PC's screen."""
import ctypes
import http.server
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes as w
from pathlib import Path

sys.dont_write_bytecode = True
TOOLS = Path(__file__).resolve().parents[1]
REAL_OLLAMA = "127.0.0.1:11434"
PS = Path(os.environ["WINDIR"]) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
CSC = Path(os.environ["WINDIR"]) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
HIDE = 0x08000000   # CREATE_NO_WINDOW: a console would show on the real screen
VOICE = "MO2/mods/Mantella/Sound/Voice/Mantella.esp/MantellaVoice00"
EXE = "MO2/mods/Mantella/SKSE/Plugins/MantellaSoftware/Mantella.exe"
GB = 6_500_000_000

# Does what <its name>.plan says, line by line, and writes its command line to calls.txt. "python" passes everything on to the
# real one, except pip and the question whether numpy is there.
STANDIN = r'''
using System; using System.Diagnostics; using System.IO; using System.Threading;
class P {
    static int Main(string[] a) {
        string me = Process.GetCurrentProcess().MainModule.FileName, dir = Path.GetDirectoryName(me), name = Path.GetFileNameWithoutExtension(me);
        string line = String.Join(" ", a);
        for (int i = 0; i < 50; i++) { try { File.AppendAllText(Path.Combine(dir, "calls.txt"), name + " " + line + "\n"); break; } catch (IOException) { Thread.Sleep(20); } }
        if (name == "python" && line.Contains("import numpy")) return File.Exists(Path.Combine(dir, "numpy-here")) ? 0 : 1;
        if (name == "python" && !line.Contains("-m pip")) {
            string cmd = Environment.CommandLine.TrimStart();
            cmd = cmd[0] == '"' ? cmd.Substring(cmd.IndexOf('"', 1) + 1) : cmd.Substring(cmd.IndexOf(' '));
            var si = new ProcessStartInfo(File.ReadAllText(Path.Combine(dir, "python.real")), cmd); si.UseShellExecute = false;
            var p = Process.Start(si); p.WaitForExit(); return p.ExitCode;
        }
        string plan = Path.Combine(dir, name + ".plan");
        if (!File.Exists(plan)) return 0;
        foreach (string l in File.ReadAllLines(plan)) {
            string[] c = l.Split(new[] {' '}, 2);
            if (c[0] == "out") { Console.Out.Write(c[1].Replace("\\r", "\r") + "\n"); Console.Out.Flush(); }
            else if (c[0] == "sleep") Thread.Sleep(int.Parse(c[1]));
            else if (c[0] == "touch") File.WriteAllText(Path.Combine(dir, c[1]), "");
            else if (c[0] == "install") File.Copy(Path.Combine(dir, c[1] + ".new"), Path.Combine(dir, c[1]), true);
            else if (c[0] == "exit") return int.Parse(c[1]);
        }
        return 0;
    }
}
'''


class Ollama:
    """A stand-in Ollama. It answers only once its app was started, like the real one."""

    def __init__(self, tools: Path):
        self.models, self.calls, self.loaded, self.vram, self.pull, self.slow = [], [], None, 5_400_000_000, None, 0.0
        self.gone, self.think = None, 0.0   # gone: how it breaks off in the middle of a download
        me = self

        class Handler(http.server.BaseHTTPRequestHandler):
            chunked = False
            def log_message(self, *a): pass
            def send(self, o) -> None:
                data = json.dumps(o).encode() + b"\n"
                self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data) if self.chunked else data)
                self.wfile.flush()
            def up(self) -> bool:
                if not (tools / "ollama-runs").exists():
                    self.close_connection = True
                    return False
                self.send_response(200)
                self.end_headers()
                return True
            def do_GET(self):
                if not self.up():
                    return
                if self.path == "/api/version":
                    self.send({"version": "0.40.25"})
                elif self.path == "/api/ps":
                    self.send({"models": [{"name": "mantella-qwen3.5-9b:latest", "size": 5_400_000_000, "size_vram": me.loaded}] if me.loaded is not None else []})
                else:
                    self.send({"models": [{"name": m} for m in me.models]})
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                me.calls.append((self.path, body))
                if self.path == "/api/pull" and me.gone in ("between two chunks", "in a chunk"):   # as the real one sends it
                    self.chunked = True
                    self.wfile.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n")
                elif not self.up():
                    return
                if self.path == "/api/pull":
                    return self.do_pull(body["model"])
                if self.path == "/api/create":
                    me.models.append(body["model"] + ":latest")
                if self.path == "/api/generate":
                    time.sleep(me.think)
                    me.loaded = None if body.get("keep_alive") == 0 else me.vram if me.loaded is None else me.loaded
                if self.path == "/v1/chat/completions":
                    return self.send({"choices": [{"message": {"content": "Come in, sit by the fire."}}]})
                self.send({"parameters": "num_ctx 16384"} if self.path == "/api/show" else {"status": "success"})
            def do_pull(self, model):
                self.send({"status": "pulling manifest"})
                try:
                    for i in range(11):
                        if me.pull and i == 4:
                            return self.send({"error": me.pull})
                        if me.gone and i == 4:
                            (tools / "ollama-runs").unlink()
                            if me.gone == "killed":   # Windows then resets the connection
                                self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("hh", 1, 0))
                                return socket.close(self.connection.detach())
                            self.wfile.write({"in a line": b'{"status": "pull', "in a chunk": b'50\r\n{"status": "pull'}.get(me.gone, b""))
                            return
                        self.send({"status": "pulling x", "total": GB, "completed": GB * i // 10})
                        time.sleep(me.slow)
                except OSError:   # the other end was stopped
                    return
                me.models.append(model)
                self.send({"status": "success"})

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.srv.handle_error = lambda *a: None
        self.address = f"127.0.0.1:{self.srv.server_port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def asked(self, path: str) -> int:
        return sum(p == path for p, _ in self.calls)


class PC:
    """A throwaway install on a made-up PC: an NVIDIA card with 16 GB, winget, and nothing set up yet."""

    def __init__(self, name: str, card: str | None = "NVIDIA GeForce RTX 5070 Ti, 16303", ready: bool = False):
        self.d, self.t = root / name, root / name / "stand-ins"
        self.t.mkdir(parents=True)
        self.ollama = Ollama(self.t)
        (self.d / "tools" / "skylib").mkdir(parents=True)
        for f in ("voices-setup.ps1", "mantella_mirror.py"):
            code = (TOOLS / f).read_bytes().decode()
            assert REAL_OLLAMA in code
            (self.d / "tools" / f).write_bytes(code.replace(REAL_OLLAMA, self.ollama.address).encode())
        shutil.copy2(TOOLS / "launcher.ps1", self.d / "tools")
        for f in ("__init__.py", "procs.py"):
            shutil.copy2(TOOLS / "skylib" / f, self.d / "tools" / "skylib")
        (self.d / VOICE).mkdir(parents=True)
        for slot in ("00001D8B", "0018B644"):
            for ext in ("wav", "lip"):
                (self.d / VOICE / f"MantellaDi_MantellaDialogu_{slot}_1.{ext}").write_bytes(b"x")
        exe = self.d / (EXE + ".mohidden")
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"exe")
        self.settings = self.d / "Documents" / "My Games" / "Mantella"
        exe.with_name("custom_user_folder.ini").write_text(f"[UserFolder]\ncustom_user_folder = {self.settings}\n")
        (self.d / "MO2" / "profiles" / "Coop").mkdir(parents=True)
        (self.d / "MO2" / "profiles" / "Coop" / "modlist.txt").write_text("+Mantella\n+UIExtensions\n+FonixData Lip Sync Fix\n+Spell Perk Item Distributor\n")
        (self.d / "MO2" / "ModOrganizer.exe").write_bytes(b"")
        (self.d / "kit").mkdir()
        (self.d / "kit" / "kit-info.json").write_text('{"kit_id": "20261223-1200-abc"}')
        (self.d / ".work").mkdir()
        (self.d / ".work" / "friend-state.json").write_text('{"installed_kit": "20261223-1200-abc", "verified_kit": "20261223-1200-abc", "identical": true}')
        (self.d / ".work" / "update-state.json").write_text(json.dumps({"python": str(self.t / "python.exe")}))
        # the PC
        (self.t / "disk.txt").write_text("212.5")
        (self.t / "video.txt").write_text("AMD Radeon(TM) Graphics\n")
        (self.t / "python.real").write_text(sys.executable)
        for exe in ("python", "winget"):
            shutil.copy2(root / "console.exe", self.t / f"{exe}.exe")
        if card:
            shutil.copy2(root / "console.exe", self.t / "nvidia-smi.exe")
            self.plan("nvidia-smi", f"out {card}")
        shutil.copy2(root / "windowed.exe", self.t / "ollama app.exe.new")
        self.plan("winget", "out    - \\r   \\\\ \\r", "out Found Ollama [Ollama.Ollama] Version 0.40.25", "out   ######----  1024 KB / 2.11 GB", "sleep 300",
                  "out   ##########  1.06 GB / 2.11 GB", "sleep 300", "install ollama app.exe", "out Successfully installed")
        self.plan("ollama app", "sleep 700", "touch ollama-runs")
        self.plan("python", "touch numpy-here")
        if ready:
            for f in ("ollama-runs", "numpy-here"):
                (self.t / f).write_text("")
            shutil.copy2(root / "windowed.exe", self.t / "ollama app.exe")
            self.ollama.models = ["qwen3.5:9b", "mantella-qwen3.5-9b:latest"]

    def plan(self, exe: str, *lines: str) -> None:
        (self.t / f"{exe}.plan").write_text("\n".join(lines))

    def env(self, **extra: str) -> dict[str, str]:
        e = {k: v for k, v in os.environ.items() if k.upper() not in ("PSMODULEPATH", "OLLAMA_HOST", "OLLAMA_MODELS")}
        return {**e, "SKYCOOP_VOICES_TOOLS": str(self.t), "SKYCOOP_NO_BROWSER": "1", "SKYCOOP_NO_INSTALLS": "1", "SKYCOOP_VOICES_WAIT": "8", **extra}

    def start(self, *args: str, **extra: str) -> subprocess.Popen:
        p = subprocess.Popen([str(PS), "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(self.d / "tools" / "voices-setup.ps1"), *args],
                             env=self.env(**extra), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=HIDE)
        procs.append(p)
        return p

    def run(self, *args: str, **extra: str) -> tuple[int, str, list[dict]]:
        """-Unattended (or what args say) to its end: exit code, what it printed, its events for the window."""
        ev = self.d / f"events-{time.monotonic_ns()}.jsonl"
        p = self.start(*(args or ("-Unattended",)), "-EventFile", str(ev), **extra)
        out = p.communicate(timeout=120)[0].decode("utf-8", "replace")
        return p.returncode, out, [json.loads(l) for l in ev.read_text(encoding="utf-8").splitlines()]

    def calls(self) -> list[str]:
        f = self.t / "calls.txt"
        return f.read_text().splitlines() if f.exists() else []

    def called(self, what: str) -> int:
        return sum(what in c for c in self.calls())

    def log(self) -> str:
        f = self.d / ".work" / "mantella-setup.log"
        return f.read_text(encoding="utf-8") if f.exists() else ""

    def done(self) -> bool | None:
        f = self.d / ".work" / "voices-setup.json"
        return json.loads(f.read_text(encoding="utf-8"))["done"] if f.exists() else None

    def works(self) -> bool:
        return (self.d / ".work" / "mantella_voices.json").exists()

    def stays_off(self) -> None:
        """A setup that didn't get to a good answer changes nothing about playing: Play leaves Mantella.exe out of the way."""
        assert not self.works() and self.done() is False
        r = subprocess.run([sys.executable, "-I", str(self.d / "tools" / "mantella_mirror.py"), "backend"], capture_output=True, text=True, creationflags=HIDE)
        assert r.returncode == 0 and "not set up on this PC" in r.stdout and not (self.d / EXE).exists() and (self.d / (EXE + ".mohidden")).exists(), r

    def cannot(self) -> str | None:
        """What voices-setup.ps1 noted for the launcher about this PC."""
        f = self.d / ".work" / "voices-setup.json"
        return json.loads(f.read_text(encoding="utf-8")).get("cannot") if f.exists() else None


def ends(r: tuple[int, str, list[dict]], code: int, kind: str, *texts: str) -> dict:
    got, out, ev = r
    last = ev[-1]
    assert (got, last["t"], last["code"], last["kind"]) == (code, "finish", code, kind), (got, last, out)
    said = " ".join([last["head"], last["text"], str(last["detail"]), *(last["items"] or [])])
    for t in texts:
        assert t in said, (t, said)
    return last


def wait(what: str, cond, seconds: float = 40):
    end = time.monotonic() + seconds
    while not (got := cond()):
        assert time.monotonic() < end, f"timed out: {what}"
        time.sleep(0.1)
    return got


# ---------------------------------------------------------------- without the window

def cannot() -> None:
    """What is in the way is said before anything is installed, and nothing is left behind."""
    pc = PC("small-card", "NVIDIA GeForce RTX 4070, 12282")
    e = ends(pc.run(), 2, "card-small", "GeForce RTX 4070 in this PC has 12 GB", "would stutter", "still host", "still hear")
    assert not e["link"] and pc.done() is None and not pc.works() and pc.calls() == ["nvidia-smi --query-gpu=name,memory.total --format=csv,noheader,nounits"], pc.calls()
    assert pc.cannot() == "card"
    (pc.d / ".work" / "voices-setup.json").unlink()
    ends(pc.run("-CheckOnly"), 2, "card-small")
    assert pc.cannot() == "card" and pc.done() is None, "the window's first look is enough for the launcher to stop asking"
    pc.plan("nvidia-smi", "out NVIDIA GeForce GT 1030, 2048", "out NVIDIA GeForce RTX 5080, 16303")
    ends(pc.run("-CheckOnly"), 0, "can")                                   # the bigger of two cards counts
    assert pc.cannot() is None, "a new card"
    pc.plan("nvidia-smi", "out NVIDIA-SMI has failed because it couldn't communicate with the NVIDIA driver.", "exit 9")
    (pc.t / "video.txt").write_text("Intel(R) UHD Graphics 770\nNVIDIA GeForce RTX 5080\n")
    assert ends(pc.run("-CheckOnly"), 2, "card-driver", "NVIDIA GeForce RTX 5080")["link"]["url"].startswith("https://www.nvidia.com/")
    assert pc.cannot() is None, "it may well be able to"

    pc = PC("no-card", None)
    (pc.t / "video.txt").write_text("AMD Radeon(TM) Graphics\nAMD Radeon RX 9070 XT\nMicrosoft Remote Display Adapter\n")
    ends(pc.run(), 2, "card-none", "AMD Radeon RX 9070 XT", "only been tried with NVIDIA", "still host")
    (pc.t / "video.txt").write_text("")
    ends(pc.run(), 2, "card-none", "No NVIDIA graphics card was found")
    assert pc.calls() == [] and pc.done() is None and pc.cannot() == "card"

    pc = PC("full-disk")
    (pc.t / "disk.txt").write_text("9.7")
    ends(pc.run(), 2, "disk", "need about 15 GB", "there are 9 GB now")
    pc.ollama.models = ["qwen3.5:9b"]
    (pc.t / "ollama-runs").write_text("")
    code, _, ev = pc.run("-CheckOnly")                                     # with everything here it needs none
    assert code == 0 and ev[0]["missing"] == [] and [i["state"] for i in ev[0]["items"]] == ["ok"], ev
    (pc.t / "skyrim-runs").write_text("")
    ends(pc.run(), 2, "game", "Close Skyrim")
    (pc.t / "skyrim-runs").unlink()
    (pc.d / (EXE + ".mohidden")).unlink()
    ends(pc.run(), 2, "kit", "Click Update")
    assert pc.called("winget") == 0 and pc.done() is None
    print("ok - 12 GB card, no NVIDIA card, no driver, too little disk, Skyrim running, no Mantella: said first, nothing touched")


def from_nothing() -> None:
    pc = PC("fresh")
    r = pc.run()
    last = ends(r, 0, "ready", "all of it on your graphics card")
    assert pc.called("winget install -e --id Ollama.Ollama") == 1 and "ollama app --hide --fast-startup" in pc.calls(), pc.calls()
    assert pc.called("-m pip install") == 1 and pc.called("--user") == 0
    assert [pc.ollama.asked(p) for p in ("/api/pull", "/api/create", "/v1/chat/completions")] == [1, 1, 1] and pc.works() and pc.done() is True
    steps = [(e["id"], e["state"]) for e in r[2] if e["t"] == "step"]
    assert [s for i, s in enumerate(steps) if s not in steps[:i]] == [(i, s) for i in ("pc", "ollama", "sound", "model", "test") for s in ("current", "done")], steps
    assert r[2][1]["missing"] == ["ollama", "model"] and r[2][1]["mantella"] is False and last["items"] == []
    bars = [(round(e["done"]), round(e["total"])) for e in r[2] if e["t"] == "progress"]
    assert (1.06e9, 2.11e9) in bars and (GB, GB) in bars and (0, GB) in bars, bars
    assert "#" not in pc.log() and "@pull" not in pc.log() and "100%" in pc.log() and "all good" in pc.log()
    assert "mantella-qwen3.5-9b" in (pc.settings / "config.ini").read_text()
    # again, with everything there: nothing is installed, downloaded or started a second time
    before = (pc.called("winget"), pc.called("ollama app"), pc.called("-m pip"), pc.ollama.asked("/api/pull"))
    r = pc.run()
    ends(r, 0, "ready")
    assert r[2][1]["mantella"] is False, "its own settings are not somebody else's"
    assert before == (pc.called("winget"), pc.called("ollama app"), pc.called("-m pip"), pc.ollama.asked("/api/pull")) == (1, 1, 1, 1)
    # Ollama is installed but doesn't run: it is started, not installed
    (pc.t / "ollama-runs").unlink()
    ends(pc.run(), 0, "ready")
    assert (pc.called("winget"), pc.called("ollama app")) == (1, 2)
    print("ok - from nothing to a tried-out answer, and a second run installs nothing")


OWN_MANTELLA = "[Game]\nskyrim_mod_folder = C:\\Games\\My Skyrim\\Data\n[LLM]\nmodel = my-own-model\n[STT]\nstt_language = fr\n"


def own_mantella() -> None:
    """A person who uses Mantella outside the co-op too: it is said first, only written when the model is here, and kept."""
    pc = PC("own-mantella")
    ini, kept = pc.settings / "config.ini", pc.settings / "config.ini.before-coop"
    pc.settings.mkdir(parents=True)
    ini.write_text(OWN_MANTELLA)
    code, out, ev = pc.run("-CheckOnly")
    assert code == 0 and ev[0]["mantella"] is True and "The old ones are kept as config.ini.before-coop in Documents" in out, (ev, out)
    pc.ollama.pull = "max retries exceeded: no such host"
    ends(pc.run(), 1, "download")
    assert ini.read_text() == OWN_MANTELLA and [f.name for f in pc.settings.iterdir()] == ["config.ini"], "without the model nothing is written"
    pc.ollama.pull = None
    ends(pc.run(), 0, "ready")
    assert "mantella-qwen3.5-9b" in ini.read_text() and kept.read_text() == OWN_MANTELLA
    print("ok - a Mantella outside the co-op: said before the click, its settings are kept, and replaced only when the model is here")


def ollama_trouble() -> None:
    pc = PC("no-winget")
    (pc.t / "winget.exe").unlink()
    assert ends(pc.run(), 2, "no-winget", "download Ollama for Windows")["link"]["url"] == "https://ollama.com/download/windows" and pc.done() is False
    shutil.copy2(pc.t / "ollama app.exe.new", pc.t / "ollama app.exe")     # the person installed it by hand
    ends(pc.run(), 0, "ready")

    pc = PC("winget-fails")
    pc.plan("winget", "out Failed in attempting to update the source: winget", "exit 1")
    assert ends(pc.run(), 2, "ollama-failed", "Failed in attempting")["link"] and pc.called("-m pip") == 0

    pc = PC("silent", ready=True)
    (pc.t / "ollama-runs").unlink()
    pc.plan("ollama app", "exit 1")
    ends(pc.run(SKYCOOP_VOICES_WAIT="2"), 2, "ollama-silent", "Restart the PC")
    ends(pc.run(SKYCOOP_VOICES_WAIT="2", OLLAMA_HOST="127.0.0.1:9999"), 2, "ollama-port", "OLLAMA_HOST")

    pc = PC("network", ready=True)
    for value, open_ in (("0.0.0.0:11434", True), ("0.0.0.0", True), (":11434", True), ("http://10.1.2.3:11434", True), ("[::]:11434", True),
                         ("127.0.0.1:11434", False), ("http://localhost:11434/", False), ("[::1]", False)):
        code, out, ev = pc.run("-CheckOnly", OLLAMA_HOST=value)
        assert code == 0 and [i["state"] for i in ev[0]["items"]] == ["ok"] + ["warn"] * open_, (value, ev)
    r = pc.run(OLLAMA_HOST="http://10.1.2.3:11434")
    ends(r, 0, "ready")
    assert any(e["t"] == "warn" and "other devices in your network" in e["text"] for e in r[2]) and "10.1.2.3" not in r[1] + pc.log()

    pc = PC("old-ollama")
    pc.ollama.pull = "pull model manifest: 412:\n\nThe model you are attempting to pull requires a newer version of Ollama.\n\nPlease download the latest version"
    assert ends(pc.run(), 2, "ollama-old", "too old")["link"]["label"] == "Open ollama.com"
    print("ok - no winget, winget fails, Ollama silent, too old, elsewhere or open to the network: each says what to do")


def interrupted() -> None:
    pc = PC("broken-download")
    pc.ollama.pull = "max retries exceeded: dial tcp: lookup registry.ollama.ai: no such host"
    e = ends(pc.run(), 1, "download", "goes on where it stopped", "no such host")
    assert "setup-host" not in e["detail"] and pc.done() is False and not pc.works()
    pc.ollama.pull = "write blobs: no space left on device"
    ends(pc.run(), 2, "disk", "The disk is full")
    pc.ollama.pull = None
    ends(pc.run(), 0, "ready")
    assert pc.done() is True and pc.called("winget") == 1

    # Ollama itself is closed or crashes in the middle of it: that is said, and the next run starts it again
    for i, how in enumerate(("between two lines", "in a line", "between two chunks", "in a chunk", "killed")):
        pc = PC(f"ollama-gone-{i}")
        pc.ollama.gone = how
        ends(pc.run(), 1, "download", "Click Try again", "goes on where it stopped", "Ollama closed the connection")
        assert "Ollama closed the connection" in pc.log() and "Traceback" not in pc.log() and not pc.works(), (how, pc.log())
    pc.ollama.gone = None
    ends(pc.run(), 0, "ready")
    assert (pc.called("winget"), pc.called("ollama app")) == (1, 2)

    # the PC goes off while the model is tried out: nothing says that the voices work here
    pc = PC("power-cut", ready=True)
    pc.ollama.think = 30
    p = pc.start("-Unattended")
    wait("the model is loaded", lambda: pc.ollama.asked("/api/generate"))
    subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, creationflags=HIDE)
    p.communicate(timeout=30)
    pc.stays_off()

    # the window is closed during the download: python is stopped with it, and the next run goes on
    pc = PC("closed-download")
    pc.ollama.slow = 1.0
    stop = pc.d / "stop"
    p = pc.start("-Unattended", "-StopFile", str(stop))
    wait("the download runs", lambda: pc.ollama.asked("/api/pull"))
    stop.write_text("")
    t = time.monotonic()
    out = p.communicate(timeout=30)[0].decode()
    assert p.returncode == 2 and "Nothing is lost" in out and time.monotonic() - t < 8, out
    assert not running(pc.d) and pc.done() is False and not pc.works(), running(pc.d)
    pc.ollama.slow = 0
    ends(pc.run(), 0, "ready")

    # ... or it is gone without a word
    pc = PC("window-gone")
    pc.ollama.slow = 1.0
    window = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(300)"], creationflags=HIDE)
    procs.append(window)
    p = pc.start("-Unattended", SKYCOOP_WINDOW_PID=str(window.pid))
    wait("the download runs", lambda: pc.ollama.asked("/api/pull"))
    window.kill()
    window.wait()
    p.communicate(timeout=30)
    assert p.returncode == 2 and not running(pc.d)

    # closed while winget installs: that finishes, the rest doesn't start, and a new run waits for it
    pc = PC("closed-install")
    pc.plan("winget", "touch installing", "sleep 5000", "install ollama app.exe", "touch installed")
    stop = pc.d / "stop"
    p = pc.start("-Unattended", "-StopFile", str(stop))
    wait("winget runs", (pc.t / "installing").exists)
    stop.write_text("")
    r = pc.run()
    p.communicate(timeout=30)
    assert p.returncode == 2 and (pc.t / "installed").exists() and pc.called("winget") == 1, pc.calls()
    ends(r, 0, "ready")
    assert any("still being installed" in e.get("text", "") for e in r[2])

    # Skyrim was started meanwhile
    pc = PC("game-meanwhile")
    pc.ollama.slow = 0.3
    p = pc.start("-Unattended")
    wait("the download runs", lambda: pc.ollama.asked("/api/pull"))
    (pc.t / "skyrim-runs").write_text("")
    out = p.communicate(timeout=30)[0].decode()
    assert p.returncode == 2 and "Close Skyrim first" in out and not pc.ollama.asked("/api/generate"), out
    print("ok - interrupted at any point: nothing is lost, nothing keeps running, the next run goes on")


def the_card() -> None:
    pc = PC("full-card", ready=True)
    pc.ollama.vram = 3_000_000_000
    (pc.t / "gpu-use.txt").write_text("Some Other Game (6.1 GB)\nA Browser (1.2 GB)\n")
    e = ends(pc.run(), 2, "gpu-full", "Only 56%", "Close other programs")
    assert e["items"] == ["Some Other Game (6.1 GB)", "A Browser (1.2 GB)"] and "Browser (" not in pc.log()
    pc.stays_off()
    assert pc.ollama.loaded is None, "the game gets the model's memory back"
    pc.ollama.vram, pc.ollama.loaded = 5_400_000_000, 3_000_000_000        # they were closed: Try again loads the model anew
    ends(pc.run(), 0, "ready")
    assert pc.works()
    pc.ollama.vram, pc.ollama.loaded = 0, None
    assert "nvidia.com" in ends(pc.run(), 2, "gpu-unused", "driver")["link"]["url"]
    assert pc.works() and pc.done() is False, "voices that were set up before are not taken away"
    pc.ollama.vram = 5_400_000_000
    (pc.d / "MO2" / "profiles" / "Coop" / "modlist.txt").write_text("+Mantella\n-UIExtensions\n+FonixData Lip Sync Fix\n+Spell Perk Item Distributor\n")
    ends(pc.run(), 2, "kit", "Click Update", "UIExtensions is not enabled")
    pc = PC("processor", ready=True)
    pc.ollama.vram = 0
    ends(pc.run(), 2, "gpu-unused", "you can play as before")
    pc.stays_off()
    assert pc.ollama.loaded is None
    pc = PC("no-numpy")
    pc.plan("python", "out ERROR: No matching distribution found for numpy", "exit 1")
    r = pc.run()
    ends(r, 0, "ready")                                                    # only quieter: no reason to stop
    assert any(e["t"] == "warn" and "louder" in e["text"] for e in r[2])
    print("ok - an answer that runs partly or fully on the processor, a missing mod, no numpy")


def private_log() -> None:
    """The log goes into Send logs: nothing in it may say whose PC this is."""
    pc = PC("private")
    who = "Vorname Nachname"
    documents = ctypes.create_unicode_buffer(260)
    ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, documents)    # only asked where it is
    pc.plan("winget", rf"out read D:\{who}\Documents\My Games\Mantella\config.ini", rf"out write E:/{who}/models/blobs/sha256-1-partial: no space",
            rf"out {documents.value}\moved.txt", f"out made for {os.environ['USERNAME']}.", r"out C:\Program Files\Some App\app.exe", rf"out Installing to C:\Users\{who}\AppData\Local\Programs\Ollama", r"out proxy http://user:hunter2@proxy.example.org:8080", "out from 192.0.2.44 and 2001:db8:0:1::5",
            rf"out {os.environ['USERPROFILE']}\file", r"out D:\OneDrive - Some School\Documents", "out 0.40.25 at 12:34:56 from 127.0.0.1", "exit 1")
    ends(pc.run(), 2, "ollama-failed")
    log = pc.log()
    for good in (r"D:\...\config.ini", "E:/...\\sha256-1-partial: no space", r"<Documents>\moved.txt", "made for <user>.", r"C:\Program Files\Some App\app.exe"):
        assert good in log, (good, log)
    assert r"C:\Users\<user>\AppData" in log and "://<login>@proxy" in log and r"%USERPROFILE%\file" in log and "0.40.25 at 12:34:56 from 127.0.0.1" in log, log
    for bad in (who, "hunter2", "Some School", str(pc.d), "192.0.2", "2001:db8", os.environ["USERPROFILE"], os.environ["USERNAME"]):
        assert bad.lower() not in log.lower(), (bad, log)
    # Mantella's settings in a folder with the person's name, wherever that is
    pc = PC("private-settings", ready=True)
    (pc.d / EXE).with_name("custom_user_folder.ini").write_text(f"[UserFolder]\ncustom_user_folder = {root / who / 'Mantella'}\n")
    ends(pc.run(), 0, "ready")
    assert (root / who / "Mantella" / "config.ini").exists() and "Mantella config written" in pc.log() and who not in pc.log(), pc.log()
    # and Send logs takes it: its name is one of those friend-send-logs.ps1 looks for
    names = re.findall(r"-match '([^']*mantella[^']*)'", (TOOLS / "friend-send-logs.ps1").read_text(encoding="utf-8"))
    assert any(re.search(n, "mantella-setup.log") for n in names), names
    print("ok - the log names nobody")


def running(d: Path) -> list[str]:
    """Programs started out of that folder."""
    r = subprocess.run([str(PS), "-NoProfile", "-Command", "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like \"*$env:LOOK*\" -and $_.ProcessId -ne $PID } | ForEach-Object { \"$($_.ProcessId) $($_.Name)\" }"],
                       env={**{k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}, "LOOK": str(d)}, capture_output=True, text=True, creationflags=HIDE)
    return r.stdout.split("\n")[:-1]


# ---------------------------------------------------------------- the windows, on a desktop of their own

user32, kernel32 = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
user32.CreateDesktopW.restype = w.HANDLE
user32.CreateDesktopW.argtypes = [w.LPCWSTR, w.LPCWSTR, ctypes.c_void_p, w.DWORD, w.DWORD, ctypes.c_void_p]
user32.SetThreadDesktop.argtypes = user32.CloseDesktop.argtypes = [w.HANDLE]
EACH = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
user32.EnumDesktopWindows.argtypes = [w.HANDLE, EACH, w.LPARAM]
user32.EnumChildWindows.argtypes = [w.HWND, EACH, w.LPARAM]
user32.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
user32.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
user32.SendMessageTimeoutW.argtypes = [w.HWND, w.UINT, w.WPARAM, ctypes.c_void_p, w.UINT, w.UINT, ctypes.c_void_p]


class SI(ctypes.Structure):
    _fields_ = [("cb", w.DWORD), ("r", w.LPWSTR), ("lpDesktop", w.LPWSTR), ("title", w.LPWSTR), *((n, w.DWORD) for n in ("x", "y", "cx", "cy", "ccx", "ccy", "fill", "flags")),
                ("show", w.WORD), ("cb2", w.WORD), ("p2", ctypes.c_void_p), ("i", w.HANDLE), ("o", w.HANDLE), ("e", w.HANDLE)]


class PI(ctypes.Structure):
    _fields_ = [("p", w.HANDLE), ("t", w.HANDLE), ("pid", w.DWORD), ("tid", w.DWORD)]


class Desktop:
    def __init__(self):
        self.name = f"SkyCoopVoicesTest{os.getpid()}-{threading.get_ident()}"     # tests that run side by side don't find each other's windows
        self.h = user32.CreateDesktopW(self.name, None, None, 0, 0x10000000, None)
        assert self.h, ctypes.get_last_error()
        assert user32.SetThreadDesktop(self.h), ctypes.get_last_error()   # this thread may now talk to the windows there

    def start(self, pc: PC, script: str, *args: str, **extra: str) -> int:
        block = ctypes.create_unicode_buffer("".join(f"{k}={v}\0" for k, v in sorted(pc.env(**extra).items(), key=lambda x: x[0].upper())) + "\0")
        si, pi = SI(), PI()
        si.cb, si.lpDesktop = ctypes.sizeof(SI), "winsta0\\" + self.name
        cmd = subprocess.list2cmdline([str(PS), "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(pc.d / "tools" / script), *args])
        assert kernel32.CreateProcessW(None, ctypes.create_unicode_buffer(cmd), None, None, False, HIDE | 0x400, block, str(pc.d), ctypes.byref(si), ctypes.byref(pi)), ctypes.get_last_error()
        pids.append(pi.pid)
        return pi.pid

    def windows(self, title: str) -> list[tuple[int, int]]:
        """Visible windows with that title: (handle, process id)."""
        out = []

        def each(h, _):
            if user32.IsWindowVisible(h) and text_of(h) == title:
                pid = w.DWORD()
                user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
                out.append((h, pid.value))
            return True
        user32.EnumDesktopWindows(self.h, EACH(each), 0)
        return out

    def parts(self, pid: int, buttons: bool = False) -> dict[str, int]:
        """The texts that a program's windows show now, with their handles (message boxes too). buttons: only what can be clicked."""
        tops, out = [], {}

        def top(h, _):
            p = w.DWORD()
            user32.GetWindowThreadProcessId(h, ctypes.byref(p))
            if p.value == pid and user32.IsWindowVisible(h):
                tops.append(h)
            return True

        def child(h, _):
            if user32.IsWindowVisible(h) and (not buttons or "BUTTON" in class_of(h).upper()):
                out.setdefault(text_of(h), h)
            return True
        user32.EnumDesktopWindows(self.h, EACH(top), 0)
        for h in tops:
            user32.EnumChildWindows(h, EACH(child), 0)
        return out

    def sees(self, pid: int, part: str, seconds: float = 40) -> str:
        try:
            return wait(f"the window says: {part}", lambda: next((t for t in self.parts(pid) if part in t), None), seconds)
        except AssertionError as e:
            raise AssertionError(f"{e}\nit says: {[t for t in self.parts(pid) if t]}") from None

    def click(self, pid: int, name: str) -> None:
        h = wait(f"a button {name}", lambda: next((h for t, h in self.parts(pid, True).items() if t.replace("&", "") == name and user32.IsWindowEnabled(h)), None))
        user32.PostMessageW(h, 0xF5, 0, 0)   # BM_CLICK

    def close(self, pid: int, title: str) -> None:
        h = next(h for h, p in self.windows(title) if p == pid)
        user32.PostMessageW(h, 0x112, 0xF060, 0)   # the X


def text_of(h: int) -> str:
    b = ctypes.create_unicode_buffer(2000)
    user32.SendMessageTimeoutW(h, 0x0D, 2000, b, 2, 2000, None)
    return b.value


def class_of(h: int) -> str:
    b = ctypes.create_unicode_buffer(200)
    user32.GetClassNameW(h, b, 200)
    return b.value


def alive(pid: int) -> bool:
    h = kernel32.OpenProcess(0x100000, False, pid)
    if not h:
        return False
    try:
        return kernel32.WaitForSingleObject(h, 0) == 0x102
    finally:
        kernel32.CloseHandle(h)


def the_windows(shots: Path) -> None:
    d, title = Desktop(), "Set up AI voices"
    # from the launcher's button to the end
    pc = PC("window")
    pc.ollama.slow = 0.7
    (pc.d / ".work" / "session.json").write_text('{"mode": "join"}')
    game = pc.d / "stand-ins" / "no-game.exe"
    launcher = d.start(pc, "launcher.ps1", "-TestGameExe", str(game), SKYCOOP_SHOT_DIR=str(shots / "all"))
    d.sees(launcher, "AI voices: not set up on this PC")
    d.click(launcher, title)
    _, pid = wait("the setup window", lambda: next(iter(d.windows(title)), None))
    d.sees(pid, "Graphics card: NVIDIA GeForce RTX 5070 Ti, 16 GB")
    d.sees(pid, "installs Ollama")
    assert pc.called("winget") == 0 and pc.done() is None, "nothing happens before the click"
    d.click(launcher, title)                                               # a second one only brings the first to the front
    time.sleep(4)
    assert len(d.windows(title)) == 1
    d.click(pid, title)
    d.sees(pid, "Step 2 of 6: Ollama")
    d.sees(pid, "Step 4 of 6: Language model")
    d.sees(pid, " of 6.5 GB")
    d.sees(pid, "The AI voices work on this PC")
    d.click(pid, "Open sound settings")
    wait("the sound settings", lambda: "ms-settings:sound" in read(pc.d / ".work" / "voices-setup" / "opened.txt"))
    d.click(pid, "Close")
    wait("the window is closed", lambda: not alive(pid))
    d.sees(launcher, "The AI voices are set up on this PC. Click Play")
    d.sees(launcher, "AI voices: start with Play")
    assert title not in d.parts(launcher, True) and "AI voices" in d.parts(launcher), "the button is gone"
    d.close(launcher, "Skyrim Co-op")

    # a card that can't, a full card, a broken download, closing in the middle
    small = PC("window-small", "NVIDIA GeForce RTX 4070, 12282")
    a = d.start(small, "voices-setup.ps1", SKYCOOP_SHOT_DIR=str(shots / "small"))
    full = PC("window-full", ready=True)
    full.ollama.vram = 3_000_000_000
    (full.t / "gpu-use.txt").write_text("Some Other Game (6.1 GB)\nA Browser (1.2 GB)\n")
    b = d.start(full, "voices-setup.ps1", SKYCOOP_SHOT_DIR=str(shots / "full"), OLLAMA_HOST="0.0.0.0")
    broken = PC("window-broken")
    broken.ollama.pull = "max retries exceeded: no such host"
    broken.settings.mkdir(parents=True)
    (broken.settings / "config.ini").write_text(OWN_MANTELLA)
    c = d.start(broken, "voices-setup.ps1", SKYCOOP_SHOT_DIR=str(shots / "broken"))
    d.sees(a, "This card has too little memory")
    d.sees(a, "you still hear the NPCs")
    assert not {title, "Check again", "Try again"} & set(d.parts(a, True)), "nothing to start or to repeat"
    d.click(a, "Close")
    wait("closed", lambda: not alive(a))
    d.sees(c, "replaces the settings of the Mantella you already use. The old ones are kept as config.ini.before-coop")
    assert not any("the Mantella you already use" in t for t in d.parts(b))
    d.click(b, title)
    d.click(c, title)
    d.sees(b, "Something else fills the graphics card")
    d.sees(b, "Some Other Game (6.1 GB)")
    full.ollama.vram = 5_400_000_000
    d.click(b, "Try again")
    d.sees(b, "The AI voices work on this PC")
    d.sees(b, "other devices in your network")
    d.close(b, title)
    wait("closed", lambda: not alive(b))
    d.sees(c, "The download stopped")
    broken.ollama.pull, broken.ollama.slow = None, 1.0
    d.click(c, "Try again")
    d.sees(c, " of 6.5 GB")
    d.close(c, title)
    d.sees(c, "Nothing is lost")
    d.click(c, "No")
    time.sleep(1)
    assert alive(c)
    d.close(c, title)
    d.click(c, "Yes")
    wait("closed", lambda: not alive(c))
    wait("nothing runs on", lambda: not running(broken.d), 15)
    assert broken.done() is False and not broken.works()
    for p in (pc, small, full, broken):
        assert not (p.d / ".work" / "voices-setup" / "window-errors.log").exists(), read(p.d / ".work" / "voices-setup" / "window-errors.log")
    print("ok - the windows: from the launcher's button to Click Play, one window at a time, Try again, closing in the middle")


def read(f: Path) -> str:
    return f.read_text(encoding="utf-8", errors="replace") if f.exists() else ""


def launcher_lines() -> None:
    """What the launcher says about the AI voices: only what it can know."""
    src = (TOOLS / "launcher.ps1").read_text(encoding="ascii")
    cut = "\n".join(re.search(rf"(?ms)^function {f}[ (].*?^\}}\r?$|^function {f}\b[^\n]*\}}\r?$", src)[0] for f in ("Read-Json", "New-Line", "Test-RunsVoices", "Test-VoicesUnfinished", "Test-OffersVoices", "Get-PeerVoices", "Get-ConnectedText", "Get-Lines"))
    d = root / "lines"
    (d / ".work").mkdir(parents=True)
    (d / "lines.ps1").write_text(cut + r'''
$ErrorActionPreference = 'Stop'
$Root = $PSScriptRoot; $Work = "$Root\.work"; $RelayPort = 1; $Now = Get-Date
$VoicesState = "$Work\mantella_voices.json"; $VoicesSetupState = "$Work\voices-setup.json"; $PeerState = "$Work\mantella_peer.json"; $VoicesSetupPs1 = $PSCommandPath
$ui = @{ installed = $true; checkData = $null }
function Get-Mode { return 'join' }
function Get-Server { return , @() }
function Get-RelayPort { return 1 }
function Get-Relay { if ($Kind) { return , @([pscustomobject]@{ kind = $Kind; CreationDate = $Now.AddMinutes($Age) }) }; return , @() }
function Get-RelayKind($R) { return $R.kind }
function Test-RelayConnected { return $Up }
foreach ($case in (Get-Content "$Root\cases.json" -Raw | ConvertFrom-Json)) {
    $IsSource = $case.source; $Kind = $case.relay; $Up = $case.up; $Age = -5; if ($case.newer) { $Age = 5 }
    Remove-Item "$Work\*" -ErrorAction SilentlyContinue
    foreach ($f in @($case.files.PSObject.Properties)) { [IO.File]::WriteAllText("$Work\$($f.Name)", ($f.Value | ConvertTo-Json)) }
    $l = Get-Lines
    "$($l.relay.text) | $([bool](Test-OffersVoices)) | $([bool]$l.voices)"
    Get-ConnectedText $l
}
''', encoding="ascii")
    own, yes, no = {"mantella_voices.json": {"ready": True}}, {"mantella_peer.json": {"voices": True}}, {"mantella_peer.json": {"voices": False}}
    open_, card = {"voices-setup.json": {"done": False}}, {"voices-setup.json": {"done": None, "cannot": "card"}}
    ask = "click Set up AI voices"
    cases = [   # what it says | offers the setup | somebody has the voices, and a part of the notification when the relay connects
        ({}, "AI voices: not set up on this PC | True | False"),
        ({"files": open_}, "AI voices: the setup is not finished yet | True | False"),                     # stopped, or the test failed
        ({"files": card}, "AI voices: not set up on this PC | True | False"),
        ({"source": True}, "AI voices: start with Play | False | True"),
        ({"files": own}, "AI voices: start with Play | False | True"),                                    # set up by hand
        ({"files": {**own, "voices-setup.json": {"done": True}}}, "AI voices: start with Play | False | True"),
        ({"files": {**own, **open_}}, "AI voices: the setup is not finished yet | True | False"),          # set up once, tried again, failed
        ({"relay": "join", "up": True, "files": {**own, **open_}}, "AI voices: connected, but the setup is not finished yet | True | False", "aren't set up"),
        ({"relay": "join", "up": True, "files": {**own, **open_, **yes}}, "AI voices: connected, but the setup is not finished yet | True | True", "you both hear"),
        ({"relay": "join", "up": True, "files": {**open_, **yes}}, "AI voices: connected. Only your friend can talk to NPCs. | True | True", "you both hear"),
        ({"relay": "join", "up": True, "files": {**open_, **no}}, "AI voices: not set up on either PC yet | True | False", ask),
        ({"relay": "join", "up": True, "files": {**card, **no}}, "AI voices: not set up on either PC yet | True | False", "talk as usual"),
        ({"relay": "host"}, "AI voices: waiting for the other player | True | False"),
        ({"relay": "host", "files": own}, "AI voices: ready, waiting for the other player | False | True"),
        ({"relay": "join", "up": True, "files": {**own, **no}}, "AI voices: connected. You both hear every AI NPC. | False | True", "you both hear"),
        ({"relay": "join", "up": True, "files": yes}, "AI voices: connected. Only your friend can talk to NPCs. | True | True"),
        ({"relay": "join", "up": True, "files": no}, "AI voices: not set up on either PC yet | True | False", ask),
        ({"relay": "join", "up": True}, "AI voices: connected, but not set up on this PC | True | False"),  # an older version there
        ({"relay": "join", "up": True, "files": yes, "newer": True}, "AI voices: connected, but not set up on this PC | True | False"),  # what an earlier relay left
    ]
    (d / "cases.json").write_text(json.dumps([{"source": False, "relay": None, "up": False, "newer": False, "files": {}, **c} for c, *_ in cases]))
    r = subprocess.run([str(PS), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(d / "lines.ps1")], capture_output=True, text=True, creationflags=HIDE,
                       env={k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"})
    got = r.stdout.splitlines()
    assert not r.stderr, r.stderr
    for (c, want, *note), g, says in zip(cases, got[::2], got[1::2], strict=True):
        assert g == want and all(n in says for n in note), (c, g, want, says)
        assert ask not in says or note == [ask], (c, says)
    print("ok - the launcher says and offers the right thing in every state")


def ships() -> None:
    """The new file goes into the kit, runs under 5.1 and is known to the publishing script."""
    for f in ("make-friend-kit.ps1", "publish-update.ps1"):
        assert "voices-setup.ps1" in (TOOLS / f).read_text(encoding="utf-8"), f
    for f in ("voices-setup.ps1", "launcher.ps1", "friend-host.ps1"):
        code = (TOOLS / f).read_bytes()
        assert code.isascii(), f
        r = subprocess.run([str(PS), "-NoProfile", "-Command", f"$e = $null; [void][System.Management.Automation.Language.Parser]::ParseFile('{TOOLS / f}', [ref]$null, [ref]$e); $e | ForEach-Object {{ $_.Message }}"],
                           capture_output=True, text=True, creationflags=HIDE)
        assert r.returncode == 0 and not r.stdout.strip(), (f, r.stdout, r.stderr)
    print("ok - ships with the kit, plain ASCII, parses in 5.1")


def real_model() -> list | None:
    """The models of this PC's own Ollama, only read. None: it isn't running."""
    try:
        with urllib.request.urlopen(f"http://{REAL_OLLAMA}/api/tags", timeout=5) as r:
            return sorted((x["name"], x["digest"], x["modified_at"]) for x in json.load(r)["models"])
    except (OSError, ValueError):
        return None


root = Path(tempfile.mkdtemp(prefix="voices-setup-test-"))
procs: list[subprocess.Popen] = []
pids: list[int] = []


def main() -> int:
    shots = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else root / "shots"
    models = real_model()
    try:
        (root / "standin.cs").write_text(STANDIN)
        for name, kind in (("console", "exe"), ("windowed", "winexe")):
            subprocess.run([str(CSC), "/nologo", f"/target:{kind}", f"/out:{root / name}.exe", str(root / "standin.cs")], check=True, capture_output=True, creationflags=HIDE)
        with ThreadPoolExecutor(8) as pool:
            tests = [pool.submit(t) for t in (cannot, from_nothing, own_mantella, ollama_trouble, interrupted, the_card, private_log, launcher_lines, ships)]
            tests.append(pool.submit(the_windows, shots))
            failed = [e for f in tests if (e := f.exception())]
        for e in failed[1:]:
            traceback.print_exception(e)
        if failed:
            raise failed[0]
        assert models is None or real_model() in (models, None), "a test changed a model of this PC's own Ollama"
    finally:
        for pid in [p.pid for p in procs if p.poll() is None] + [p for p in pids if alive(p)]:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, creationflags=HIDE)
        time.sleep(0.5)
        shutil.rmtree(root, ignore_errors=True)
    print("all passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
