"""Offline test of the voice fix inside Mantella.exe (modlist/patches/mantella/coop_mantella/voice.py):
python -I tools/tests/test_mantella_voice.py

Mantella's Piper class and piper.exe are small stand-ins here, with the same pipes and the same reader thread as Mantella
0.14's. With the real ones: tools/tests/mantella_voice_exe_test.py.
Nothing here depends on how fast the PC is: LONG is for what must come, and only a wait that can't succeed has a short limit.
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
LONG = 60   # seconds
CHILD = r'''
import os, sys, time
_, done, sound, slow = sys.argv
for line in sys.stdin:
    if line.startswith("say"):   # writes half the sound file, and the rest a little later, or never if there is a file "slow"
        text = line[4:-1].encode()   # stands for the sound. Like Piper: first how long it is, then the sound
        with open(sound, "wb") as f:
            f.write(b"RIFF" + (36 + len(text)).to_bytes(4, "little") + b"WAVEfmt " + bytes((16, 0, 0, 0, 1, 0, 1, 0, 64, 31, 0, 0, 64, 31, 0, 0, 1, 0, 8, 0))
                    + b"data" + len(text).to_bytes(4, "little") + text[:-2])
            f.flush()
            time.sleep(600 if os.path.exists(slow) and not os.remove(slow) else 0.2)
            f.write(text[-2:])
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
            self.limit, self.limits, self.ran_out, self.act, real = fix.WAIT, [], 0, None, fix.allowed

            def allowed(change, *files):
                def tried(*files):
                    try:
                        change(*files)
                    except PermissionError:   # now Mantella waits
                        act, self.act = self.act, None
                        if act:
                            act()
                        raise
                fix.WAIT = self.limits.pop(0) if self.limits else LONG
                done = real(tried, *files)
                self.ran_out += not done
                return done
            fix.allowed = allowed
            fix.apply()
        self.piper = self.module.Piper()
        self.piper._run_piper()

    def send(self, text: str, wait: float = LONG) -> bool:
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
            return renamed.read_bytes()[44:].decode()
        finally:
            renamed.unlink()

    def say_and(self, text: str, act, limits=()) -> str:
        """Piper stops in the middle of this line. Do something as soon as Mantella waits for the file."""
        self.slow.touch()
        self.act, self.limits = act, list(limits)
        return self.say(text)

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
    assert t.send("load_model one"), "the stand-in doesn't start"
    lines = next((n for n in range(100) if not t.send("synthesize a line", 2)), None)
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
            assert "Model loaded" in t.piper.q.get(timeout=LONG), "the message Mantella waits for must come through"
        t.stop()
        t.piper.t.join(LONG)
        assert not t.piper.t.is_alive(), "the reader ends with its Piper"
        if not start:
            t.piper._run_piper()
    return "600 lines, 4 voice changes, 1 restart"


def test_open_file_as_it_was(folder: Path) -> str:
    t = Talk(folder, fixed=False)
    t.slow.touch()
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
    assert t.say_and("never closed", None, [LONG, 1]) == "never closed" and t.ran_out == 1   # a limit for each wait: delete, rename
    assert p.restarts == 1 and p.voices == ("malenord",)

    def stop_piper():
        p.process.kill()
        p.process.wait()
        p.process.poll = lambda: None   # Windows closes the files of a process a moment before it counts as ended
    assert t.say_and("Piper stops", stop_piper) == "Piper stops", "half a line must not pass for a whole one"
    assert p.restarts == 2 and p.voices == ("malenord",) * 2
    t.sound.write_text("an earlier line")
    held = open(t.sound)   # now Mantella waits before it speaks
    t.act = lambda: (p.process.kill(), p.process.wait(), held.close())
    assert t.say("Piper stops before it") == "Piper stops before it" and p.restarts == 3 and p.voices == ("malenord",) * 3
    assert t.say_and("somebody restarts Piper", p._restart_piper) == "somebody restarts Piper"
    assert p.restarts == 5 and p._last_voice == "malenord" and t.ran_out == 1
    t.stop()
    return "waits for Piper; a Piper that hangs, stops or is restarted meanwhile says the line again, with its voice"


def test_another_program(folder: Path) -> str:
    t = Talk(folder, fixed=True)
    p, held = t.piper, []
    for when, restarts, waits in (("before the line", 0, 1), ("while Piper writes", 1, 2)):
        t.ran_out = 0
        try:
            if waits == 1:
                t.sound.write_text("an earlier line")
                held.append(open(t.sound))
                t.limits = [1]
                t.say("blocked")
            else:
                t.say_and("blocked", lambda: held.append(open(t.sound)), [LONG, 1, 1])
            raise SystemExit("it must give up")
        except t.module.TTSServiceFailure:
            pass
        assert (p.restarts, t.ran_out) == (restarts, waits), (when, p.restarts, t.ran_out)
        assert p._last_voice == ("" if restarts else "malenord"), "a new Piper must be told the voice"
        held.pop().close()
        assert t.say("free again") == "free again"
    t.stop()
    return f"gives up after 2 waits of {t.limit} seconds at most, and the next line works"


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
