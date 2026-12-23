"""Test of the Piper patch (the AI voices' 5 second freeze) and of the "program" patch step that installs it.
Run: python -I tools/tests/test_piper_stall.py [project folder with MO2\\mods\\Mantella]

1. The patch step, on throwaway files: apply, check, undo, refuse what doesn't fit.
2. With Mantella installed: copies of its piper.exe, driven the way Mantella 0.14 does (src/tts/piper.py: stderr is a
   pipe nobody reads). The original must hang after about 16 lines, the patched one must never. Installed files are
   only read. Takes about 40 seconds, longer on a busy PC.
"""
import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import wave
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT / "tools"))
import skymod  # noqa: E402
from skylib import build as bld  # noqa: E402

ROOT = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else PROJECT
RECIPE = next(m for m in json.loads((PROJECT / "modlist/install.json").read_text(encoding="utf-8"))["mods"]
              if m.get("id") == "mantella")
STEPS = RECIPE["patches"]
REL = STEPS[0]["program"]
LINES = 36        # the original hangs about every 16
WAIT = 12         # A hung Piper never finishes a line. A busy PC only makes it slow: 3.7 s seen, and over 5 s for the
#                   first line after a start, patched or not. (Mantella itself gives up after 5 s.)
WORDS = ("The road to the city is long and the night is cold, so stay close to the fire.",
         "Have you seen my brother? He went to the mine and never came back.",
         "Keep your blade sharp. There are wolves in the hills again.",
         "I have nothing more to say to you, traveler.")


def test_patch_step() -> None:
    a, b = "AA0102", "AA0902"
    step = {"program": "x/prog.exe", "find": a, "replace": b}
    original = b"head" + bytes.fromhex(a) + b"tail"
    quiet = lambda *_: None
    with tempfile.TemporaryDirectory() as t:
        mod = Path(t) / "mod"
        f = mod / "x/prog.exe"
        f.parent.mkdir(parents=True)
        f.write_bytes(original)
        os.link(f, Path(t) / "other-copy.exe")  # MO2 mods can share files with other folders

        assert bld.check_patches(mod, [step], PROJECT), "an unpatched file must be reported"
        assert bld.undo_program_patches(mod, [], [step]) == {"x/prog.exe"}, "a first patch needs no archive"
        assert f.read_bytes() == original
        bld.apply_patches(mod, [step], PROJECT, quiet)
        assert f.read_bytes() == b"head" + bytes.fromhex(b) + b"tail"
        assert (Path(t) / "other-copy.exe").read_bytes() == original, "the shared copy must stay as it was"
        assert not bld.check_patches(mod, [step], PROJECT)

        # the recipe drops the step: the original comes back, without the archive (there is none here)
        with contextlib.redirect_stdout(io.StringIO()):
            skymod._restore_patched_files(mod, [{"file": "missing.zip"}], [step], [], Path(t))
        assert f.read_bytes() == original

        for bad, why in (({**step, "replace": "AA09"}, "length"), ({**step, "find": "FFFF", "replace": "FFFE"}, "0 times")):
            try:
                bld.apply_patches(mod, [bad], PROJECT, quiet)
                raise SystemExit(f"a step that doesn't fit was applied: {bad}")
            except RuntimeError as e:
                assert why in str(e), e
        f.write_bytes(original + original)
        assert bld.undo_program_patches(mod, [], [step]) == set(), "found twice: take the file from the archive"
        f.write_bytes(b"changed by hand")
        assert bld.undo_program_patches(mod, [step], []) == set()
        assert f.read_bytes() == b"changed by hand"
    print("ok  the program patch step: apply, check, undo, shared copies, refusals")


def test_next_to_binary_edit() -> None:
    """A step that edits a binary file by offset ("edit" with a "bytes" list) in the same recipe or the same file."""
    old, new = b"compiled script", b"compiled Script"
    step = {"program": "x/prog.exe", "find": "AA0102", "replace": "AA0902"}
    edit = {"edit": "Scripts/a.pex", "bytes": [[9, "73", "53"]],
            "sha256": [hashlib.sha256(old).hexdigest(), hashlib.sha256(new).hexdigest()]}
    both = [edit, step]
    with tempfile.TemporaryDirectory() as t:
        mod, dl = Path(t) / "mod", Path(t) / "downloads"
        dl.mkdir()
        original = {"x/prog.exe": b"head" + bytes.fromhex("AA0102"), "Scripts/a.pex": old}
        with zipfile.ZipFile(dl / "mod.zip", "w") as z:
            for name, data in original.items():
                z.writestr(name, data)
                (mod / name).parent.mkdir(parents=True)
                (mod / name).write_bytes(data)
        now = lambda: {name: (mod / name).read_bytes() for name in original}

        assert bld.undo_program_patches(mod, [], both) == {"x/prog.exe"}, "the other step's file is not ours to undo"
        assert bld.undo_program_patches(mod, both, []) == set() and now() == original
        same_file = {**edit, "edit": "x/prog.exe"}
        assert bld.undo_program_patches(mod, [], [same_file, step]) == set(), "a shared file comes from the archive"

        (mod / "Scripts/a.pex").write_bytes(new)
        bld.apply_patches(mod, [step], PROJECT, lambda *_: None)
        scratch, skymod.SCRATCH = skymod.SCRATCH, Path(t)
        try:
            skymod._restore_patched_files(mod, [{"file": "mod.zip"}], both, both, dl)
        finally:
            skymod.SCRATCH = scratch
        assert now() == original, "both files must be as in the archive again"

        if hasattr(bld, "edit_bytes"):  # the code that reads the other step (pull request 9)
            bld.apply_patches(mod, both, PROJECT, lambda *_: None)
            assert now() == {"x/prog.exe": b"head" + bytes.fromhex("AA0902"), "Scripts/a.pex": new}
            assert not bld.check_patches(mod, both, PROJECT)
            (mod / "Scripts/a.pex").write_bytes(old)
            assert len(bld.check_patches(mod, both, PROJECT)) == 1, "the other step must still be checked"
            print("ok  next to a binary edit step: undo, restore, apply and check")
        else:
            print("ok  next to a binary edit step: undo and restore (its own code isn't in this copy)")


class Piper:
    """Mantella's side of the conversation with piper.exe."""

    def __init__(self, exe: Path, model: Path, cwd: Path, count_stderr: bool = False):
        self.exe, self.model, self.cwd, self.count = exe, model, cwd, count_stderr
        cwd.mkdir()
        self.hangs, self.slowest, self.stderr_bytes = [], 0.0, 0
        self.start()

    def start(self) -> None:
        self.p = subprocess.Popen([str(self.exe)], cwd=self.cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, universal_newlines=True, encoding="utf-8", bufsize=1)
        self.loaded = threading.Event()
        threading.Thread(target=self._stdout, args=(self.p, self.loaded), daemon=True).start()
        if self.count:
            threading.Thread(target=self._stderr, args=(self.p,), daemon=True).start()
        self.write(f"load_model {self.model}\n")
        if not self.loaded.wait(20):
            raise SystemExit("piper.exe did not load the voice")

    @staticmethod
    def _stdout(p, loaded) -> None:
        for line in iter(p.stdout.readline, ""):
            if "Model loaded" in line:
                loaded.set()

    def _stderr(self, p) -> None:
        while chunk := os.read(p.stderr.fileno(), 4096):
            self.stderr_bytes += len(chunk)

    def write(self, text: str) -> None:
        self.p.stdin.write(text)
        self.p.stdin.flush()

    def stop(self) -> None:
        self.p.kill()
        self.p.wait()

    def say(self, number: int, text: str) -> None:
        out = self.cwd / "out.wav"
        for _ in range(200):  # Piper may still be closing the previous line's file
            with contextlib.suppress(PermissionError):
                out.unlink(missing_ok=True)
                break
            time.sleep(0.005)
        for _ in range(3):
            self.write(f"synthesize {text}\n")
            begin = time.monotonic()
            end = begin + WAIT
            while time.monotonic() < end:
                with contextlib.suppress(OSError, EOFError, wave.Error), wave.open(str(out), "rb") as w:
                    if w.getnframes() > 0:
                        self.slowest = max(self.slowest, time.monotonic() - begin)
                        return
                time.sleep(0.01)
            self.hangs.append(number)
            self.stop()
            self.start()
        raise SystemExit(f"no voice file after three tries: {text!r}")


def talk(exe: Path, model: Path, cwd: Path, count_stderr: bool = False) -> Piper:
    p = Piper(exe, model, cwd, count_stderr)
    try:
        for i in range(LINES):
            p.say(i + 1, WORDS[i % len(WORDS)])
    finally:
        p.stop()
    return p


def test_piper() -> None:
    mod = ROOT / "MO2/mods/Mantella"
    installed = mod / REL
    if not installed.is_file():
        print(f"SKIPPED the piper.exe part: no {installed}. Give the project folder that has Mantella installed.")
        return
    model = next(iter(sorted((installed.parent / "models/skyrim/low").glob("malenord*.onnx"))))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
        copies = {}
        for name in ("original", "patched"):
            folder = copies[name] = Path(t) / name
            dst = (folder / REL).parent
            shutil.copytree(installed.parent, dst, ignore=shutil.ignore_patterns("models"))
            if not bld.check_patches(folder, STEPS, PROJECT):  # the installed one has the patch already
                assert bld.undo_program_patches(folder, STEPS, []) == {REL}
        bld.apply_patches(copies["patched"], STEPS, PROJECT, lambda *_: None)
        assert not bld.check_patches(copies["patched"], STEPS, PROJECT)
        a, b = ((copies[n] / REL).read_bytes() for n in ("original", "patched"))
        assert len(a) == len(b) and sum(x != y for x, y in zip(a, b)) == 1, "the patch must change exactly one byte"

        with ThreadPoolExecutor(3) as pool:
            before = pool.submit(talk, copies["original"] / REL, model, Path(t) / "w1")
            after = pool.submit(talk, copies["patched"] / REL, model, Path(t) / "w2")
            counted = pool.submit(talk, copies["patched"] / REL, model, Path(t) / "w3", True)
            before, after, counted = before.result(), after.result(), counted.result()
        print(f"    {LINES} lines, stderr never read: original hung at lines {before.hangs}, patched at "
              f"{after.hangs + counted.hangs}; slowest line {max(after.slowest, counted.slowest):.2f} s; "
              f"the patched one wrote {counted.stderr_bytes} bytes to stderr")
        assert len(before.hangs) >= 2, "the original no longer hangs: Mantella or Piper changed, is the patch still needed?"
        assert not after.hangs and not counted.hangs, "the patched piper.exe hung"
        assert counted.stderr_bytes == 0, "the patched piper.exe still logs"
    print("ok  piper.exe: the original hangs, the patched one doesn't")


if __name__ == "__main__":
    test_patch_step()
    test_next_to_binary_edit()
    test_piper()
    print("all good")
