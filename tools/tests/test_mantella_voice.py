"""Offline test of the voice fix inside Mantella.exe (modlist/patches/mantella/coop_mantella/voice.py):
python -I tools/tests/test_mantella_voice.py

Mantella's Piper class and piper.exe are small stand-ins here, with the same pipes and the same reader thread as Mantella
0.14's. With the real ones: tools/tests/mantella_voice_exe_test.py.
"""
import importlib.util
import json
import os
import sys
import tempfile
import threading
import time
import types
from pathlib import Path

sys.dont_write_bytecode = True   # the release ships modlist/patches as it is
PROJECT = Path(__file__).resolve().parents[2]
FIX = "modlist/patches/mantella/coop_mantella/voice.py"
CHILD = r'''
import os, sys, time
_, done, sound, slow = sys.argv
for line in sys.stdin:
    if line.startswith("say"):   # writes half the sound file, and the rest a little later, or never if there is a file "slow"
        with open(sound, "w") as f:
            f.write(line[4:-3]); f.flush()
            time.sleep(60 if os.path.exists(slow) and not os.remove(slow) else 0.2)
            f.write(line[-3:-1])
    sys.stderr.write("x" * 250 + "\n"); sys.stderr.flush()
    open(done, "a").write(".")
    print("Enter command: \n" + ("Model loaded" if line.startswith("load") else "out.wav\nSynthesis complete"), flush=True)
'''
MANTELLA = r'''
import os, subprocess, sys, time
from queue import Queue
from threading import Thread

def enqueue_output(out, queue, stop_flag):
    for line in iter(out.readline, ''):
        queue.put(line)
        if stop_flag():
            break
    out.close()

class TTSServiceFailure(Exception):
    pass

class Piper:
    restarts, _last_voice, voices = 0, "malenord", ()

    def tts_synthesize(self, voiceline, final_voiceline_file, synth_options):
        self.process.stdin.write(f"say {voiceline}\n")
        while not (os.path.exists(final_voiceline_file) and os.path.getsize(final_voiceline_file)):
            time.sleep(0.001)

    def _restart_piper(self):
        self.restarts += 1
        self.process.kill()
        self.process.wait()
        self._run_piper()

    def change_voice(self, voice):
        self.voices += (voice,)
        self._last_voice = voice

    def _run_piper(self):
        self.process = subprocess.Popen([sys.executable, "-I", "-c", CHILD, DONE, SOUND, SLOW], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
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
        self.sound, self.slow = folder / f"out-{fixed}.wav", folder / f"slow-{fixed}"
        self.module = types.ModuleType("src.tts.piper")
        self.module.__dict__.update(CHILD=CHILD, DONE=str(self.done), SOUND=str(self.sound), SLOW=str(self.slow))
        exec(MANTELLA, self.module.__dict__)
        if fixed:
            fix = load_fix(self.module)
            self.wait = fix.WAIT = 1
            fix.apply()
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

    def say(self, text: str) -> str:
        """One line the way Mantella does it: make the sound file, then rename it at once. What the file says."""
        self.piper.tts_synthesize(text, str(self.sound), None)
        renamed = self.sound.rename(self.sound.with_suffix(".new"))
        try:
            return renamed.read_text()
        finally:
            renamed.unlink()

    def meanwhile(self, act) -> threading.Thread:
        """Do something as soon as there is half a line in the sound file."""
        def wait():
            while not (self.sound.exists() and self.sound.stat().st_size):
                time.sleep(0.001)
            act()
        t = threading.Thread(target=wait, daemon=True)
        t.start()
        return t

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


def test_open_file_as_it_was(folder: Path) -> str:
    t = Talk(folder, fixed=False)
    try:
        t.say("hello")
        raise SystemExit("the stand-in no longer shows the fault")
    except PermissionError:
        return "the renaming fails"
    finally:
        t.stop()


def test_open_file(folder: Path) -> str:
    t = Talk(folder, fixed=True)
    p = t.piper
    for n in range(5):
        t.sound.write_text("an earlier line")
        assert t.say(f"line {n}") == f"line {n}", "an earlier line's sound must not pass for this one"
    assert p.restarts == 0
    t.slow.touch()
    assert t.say("never closed") == "never closed" and p.restarts == 1 and p.voices == ("malenord",)
    t.meanwhile(lambda: p.process.kill())
    assert t.say("Piper stops") == "Piper stops", "half a line must not pass for a whole one"
    assert p.restarts == 2 and p.voices == ("malenord",) * 2
    t.sound.write_text("an earlier line")
    held = open(t.sound)   # now Mantella waits before it speaks
    threading.Timer(0.2, p.process.kill).start()
    threading.Timer(0.5, held.close).start()
    assert t.say("Piper stops before it") == "Piper stops before it" and p.restarts == 3 and p.voices == ("malenord",) * 3
    t.meanwhile(lambda: p._restart_piper())
    assert t.say("somebody restarts Piper") == "somebody restarts Piper" and p._last_voice == "malenord"
    t.stop()
    return "waits for Piper; a Piper that hangs, stops or is restarted meanwhile says the line again, with its voice"


def test_another_program(folder: Path) -> str:
    t = Talk(folder, fixed=True)
    p, longest = t.piper, 0
    for when, restarts, waits in (("before the line", 0, 1), ("while Piper writes", 1, 2)):
        held = []
        t.sound.write_text("an earlier line")
        if waits == 1:
            held.append(open(t.sound))
        else:
            t.sound.unlink()
            t.meanwhile(lambda: held.append(open(t.sound)))
        began = time.monotonic()
        try:
            t.say("blocked")
            raise SystemExit("it must give up")
        except t.module.TTSServiceFailure:
            took = time.monotonic() - began
        assert p.restarts == restarts and took < waits * t.wait + 1, (when, p.restarts, took)
        longest = max(longest, took)
        assert p._last_voice == ("" if restarts else "malenord"), "a new Piper must be told the voice"
        held[0].close()
        assert t.say("free again") == "free again"
    t.stop()
    return f"gives up after {longest / t.wait:.1f} times the limit at most, and the next line works"


def test_after_an_update(folder: Path) -> str:
    names = ("enqueue_output", "TTSServiceFailure", "Piper._run_piper", "Piper.tts_synthesize", "Piper._restart_piper", "Piper.change_voice")
    for name in names:
        t = Talk(folder, fixed=False)
        t.stop()
        owner = t.module.Piper if "." in name else t.module
        delattr(owner, name.split(".")[-1])
        before = dict(vars(t.module)), dict(vars(t.module.Piper))
        try:
            load_fix(t.module).apply()
            raise SystemExit(f"it must refuse a Mantella without {name}")
        except AttributeError:
            assert before == (dict(vars(t.module)), dict(vars(t.module.Piper))), "nothing half done"
    return f"refuses when one of {len(names)} names is gone, and changes nothing"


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
