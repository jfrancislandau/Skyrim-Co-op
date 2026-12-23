"""Offline test of the voice fix inside Mantella.exe (modlist/patches/mantella/coop_mantella/voice.py):
python -I tools/tests/test_mantella_voice.py

Mantella's Piper class and piper.exe are small stand-ins here, with the same pipes and the same reader thread as Mantella
0.14's. With the real ones: tools/tests/mantella_voice_exe_test.py.
"""
import importlib.util
import json
import sys
import tempfile
import time
import types
from pathlib import Path

sys.dont_write_bytecode = True   # the release ships modlist/patches as it is
PROJECT = Path(__file__).resolve().parents[2]
FIX = "modlist/patches/mantella/coop_mantella/voice.py"
CHILD = r'''
import sys
for line in sys.stdin:
    sys.stderr.write("x" * 250 + "\n"); sys.stderr.flush()
    open(sys.argv[1], "a").write(".")
    print("Enter command: \n" + ("Model loaded" if line.startswith("load") else "out.wav\nSynthesis complete"), flush=True)
'''
MANTELLA = r'''
import subprocess, sys
from queue import Queue
from threading import Thread

def enqueue_output(out, queue, stop_flag):
    for line in iter(out.readline, ''):
        queue.put(line)
        if stop_flag():
            break
    out.close()

class Piper:
    def _run_piper(self):
        self.process = subprocess.Popen([sys.executable, "-I", "-c", CHILD, DONE], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, universal_newlines=True, encoding="utf-8", bufsize=1)
        self.q, self.stop_thread = Queue(), False
        self.t = Thread(target=enqueue_output, args=(self.process.stdout, self.q, lambda: self.stop_thread), daemon=True)
        self.t.start()
'''


class Talk:
    """Mantella with (or without) the fix, talking to the stand-in for piper.exe."""

    def __init__(self, folder: Path, fixed: bool):
        self.done = folder / f"done-{fixed}"
        self.done.touch()
        self.module = types.ModuleType("src.tts.piper")
        self.module.__dict__.update(CHILD=CHILD, DONE=str(self.done))
        exec(MANTELLA, self.module.__dict__)
        if fixed:
            load_fix(self.module).apply()
        self.piper = self.module.Piper()
        self.piper._run_piper()

    def send(self, text: str, wait: float = 2.0) -> bool:
        """One command; False if Piper stands still."""
        size, end = self.done.stat().st_size, time.monotonic() + wait
        self.piper.process.stdin.write(text + "\n")
        while self.done.stat().st_size == size:
            if time.monotonic() > end:
                return False
            time.sleep(0.001)
        return True

    def stop(self):
        self.piper.process.kill()
        self.piper.process.wait()


def load_fix(piper_module):
    tts = types.ModuleType("src.tts")
    tts.piper = piper_module
    sys.modules.update({"src": types.ModuleType("src"), "src.tts": tts, "src.tts.piper": piper_module})
    spec = importlib.util.spec_from_file_location("voice", PROJECT / FIX)
    fix = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fix)
    return fix


def test_as_it_was(folder: Path) -> str:
    t = Talk(folder, fixed=False)
    lines = next((n for n in range(100) if not t.send("synthesize a line")), None)
    t.stop()
    assert lines and lines < 40, f"the stand-in no longer shows the fault: {lines}"
    return f"stands still after {lines} lines"


def test_fixed(folder: Path) -> str:
    t = Talk(folder, fixed=True)
    for start in range(2):   # the second time is after a restart
        for change in range(1, 3):
            assert all(t.send("synthesize a line") for _ in range(150)), "Piper stood still"
            assert t.piper.q.empty(), "nothing may pile up while one voice talks"
            assert t.send("load_model another")
            assert "Model loaded" in t.piper.q.get(timeout=2), "the message Mantella waits for must come through"
        t.stop()
        t.piper.t.join(5)
        assert not t.piper.t.is_alive(), "the reader ends with its Piper"
        if not start:
            t.piper._run_piper()
    return "600 lines, 4 voice changes, 1 restart"


def test_after_an_update(folder: Path) -> str:
    t = Talk(folder, fixed=False)
    t.stop()
    run = t.module.Piper._run_piper
    del t.module.enqueue_output
    try:
        load_fix(t.module).apply()
        raise SystemExit("it must refuse a Mantella it doesn't know")
    except AttributeError:
        assert t.module.Piper._run_piper is run, "nothing half done"
    return "refuses, and changes nothing"


def test_recipe(_folder: Path) -> str:
    mods = json.loads((PROJECT / "modlist/install.json").read_text(encoding="utf-8"))["mods"]
    steps = next(m for m in mods if m.get("id") == "mantella")["patches"]
    step = [s for s in steps if s.get("copy") == FIX]
    assert len(step) == 1 and step[0]["to"].endswith("/_internal/coop_mantella/voice.py")
    loader = any(s.get("to", "").endswith("/coop_mantella/__init__.py") for s in steps)
    return "" if loader else "NOTE: the recipe has no loader yet (pull request 12), so Mantella doesn't run the fix"


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        for name, run in list(globals().items()):
            if name.startswith("test_"):
                print("ok  ", name, "-", run(Path(tmp)))
