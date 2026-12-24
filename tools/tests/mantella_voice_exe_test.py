"""Does the voice fix (coop_mantella/voice.py) work in the real Mantella.exe? Its own Piper class makes the lines, in four
separate copies at once: three with one part of the fix left out, and one with the whole fix. Under two minutes.

  python -I tools/tests/mantella_voice_exe_test.py <folder with MO2> <empty work folder on the same drive> [lines.json]

lines.json: a list of texts to use instead of the ones below. The copies are hard links with their own settings and temp
folder. Each one stops before it opens its web page, so there is no port, microphone, sound, language model or window, and
the installed Mantella and its settings stay as they are. Don't run it while Skyrim runs. Not run by the release build.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT / "tools"))
from skylib import build as bld  # noqa: E402

SOFT = "SKSE/Plugins/MantellaSoftware"
VOICES = ("malenord", "femalenord")
TEXTS = ["The road to the city is long and the night is cold, so stay close to the fire.",
         "Have you seen my brother? He went to the mine and never came back.",
         "Keep your blade sharp. There are wolves in the hills again.", "I have nothing more to say to you, traveler."]
PARTS = {"log not read": "    piper.Piper._run_piper = run_piper\n",   # the line that switches the part on
         "queue not emptied": "    piper.enqueue_output = enqueue_output\n",
         "file not awaited": "    piper.Piper.tts_synthesize = tts_synthesize\n"}
BENCH = r'''"""Test only: Mantella's Piper says one line, changes voice, says many lines, changes voice again. Then some lines whose sound
file is opened as soon as Piper makes it and stays open for a while: without that, Mantella meets an open file only once in
some hundred lines. Then Mantella stops."""
import ctypes, json, os, threading, time, traceback, wave
from pathlib import Path
from types import SimpleNamespace

def memory(pid):
    size = (ctypes.c_size_t * 10)()   # PROCESS_MEMORY_COUNTERS; [2] is the working set
    k = ctypes.windll.kernel32
    k.OpenProcess.restype = ctypes.c_void_p
    h = ctypes.c_void_p(k.OpenProcess(0x1000, False, pid))
    k.K32GetProcessMemoryInfo(h, size, ctypes.sizeof(size))
    k.CloseHandle(h)
    return size[2] >> 20

def apply():
    try:
        test()
    except BaseException:
        traceback.print_exc()   # to console.txt
    os._exit(0)   # in any case before Mantella opens its web page

def test():
    from src import utils
    from src.config.definitions.game_definitions import GameEnum
    from src.tts.piper import Piper
    from src.tts.synthesization_options import SynthesizationOptions
    utils.play_error_sound = lambda: None
    here = Path(os.environ["MANTELLA_TEST_VOICE"])
    job = json.loads((here / "job.json").read_text("utf-8"))
    config = SimpleNamespace(lipgen_path="", facefx_path="", tts_print=False, save_folder=str(here), language="en",
                             lip_generation="disabled", game=GameEnum.SKYRIM, piper_path=utils.resolve_path() + "/piper")
    game = SimpleNamespace(game_name_in_filepath="skyrim", find_best_voice_model=lambda *a, **k: job["voices"][0])
    tts, at, restarts, options = Piper(config, game), [0], [], SynthesizationOptions(False, True)
    restart = tts._restart_piper
    tts._restart_piper = lambda: (restarts.append(at[0]), restart())
    def say(voice, text):
        began = time.time()
        file = tts.synthesize(voice, text, voice, voice, "en", options)
        return time.time() - began, file
    a, b = job["voices"]
    result = {"start": say(a, "Good morning to you.")[0], "change after 1 line": say(b, "Good morning to you.")[0]}
    used, times = memory(tts.process.pid), []
    for at[0], text in enumerate(job["texts"], 1):
        times.append(say(b, text)[0])
    at[0] = "voice change"
    result |= {"lines": len(times), "median": sorted(times)[len(times) // 2], "slowest": max(times), "queue": tts.q.qsize(),
               "change after all": say(a, "Good morning to you.")[0], "Piper MB": [used, memory(tts.process.pid)]}
    at[0], lost, slow = "held lines", 0, []
    def hold(seconds, stop_piper):
        while not over.is_set():   # on a busy PC a file can come and go before this thread has seen it
            try:
                file = open(tts._voiceline_folder + "/out.wav", "rb")
                break
            except OSError:
                time.sleep(0)
        else:
            return
        caught.set()
        with file:
            while os.fstat(file.fileno()).st_size < 100 and not over.is_set():
                time.sleep(0)
            if stop_piper == "meanwhile":
                tts.process.kill()
            time.sleep(seconds)
    for n, how in enumerate(job["hold"]):
        over, caught = threading.Event(), threading.Event()
        for _ in range(20):   # until the file was held: else the line shows nothing
            other = threading.Thread(target=hold, args=how, daemon=True)
            other.start()
            if how[1] == "before":
                tts.process.kill()
                tts.process.wait()
            took, file = say(a, f"This is line {n}.")
            over.set()
            if caught.wait(0.1) or how[1] == "before":
                break
            other.join()
            over.clear()
        slow.append(took)
        if os.path.exists(file):
            with wave.open(file) as w:
                lost += len(w.readframes(w.getnframes())) < w.getnframes() * w.getsampwidth()   # cut off
        else:
            lost += 1
        other.join()
    result |= {"held lines": len(slow), "lost": lost, "slowest held": max(slow, default=0), "restarts at": restarts}
    tts.process.kill()
    (here / "result.new").write_text(json.dumps(result), "utf-8")
    os.replace(here / "result.new", here / "result.json")
'''


class Copy:
    def __init__(self, install: Path, root: Path, kind: str, texts: list[str], hold: list[tuple]):
        self.root, self.result = root, None
        theirs, self.soft = install / "MO2/mods/Mantella" / SOFT, root / "Mantella" / SOFT
        for src in theirs.rglob("*"):
            rel = src.relative_to(theirs)
            if src.is_dir() or (rel.parts[:2] == ("piper", "models") and src.name.split(".")[0] not in VOICES):
                continue
            (self.soft / rel).parent.mkdir(parents=True, exist_ok=True)
            (os.link if src.stat().st_size > 1 << 20 else shutil.copyfile)(src, self.soft / rel)
        for d in ("user", "tmp"):
            (root / d).mkdir()
        mods = json.loads((PROJECT / "modlist/install.json").read_text(encoding="utf-8"))["mods"]
        steps = next(m for m in mods if m.get("id") == "mantella")["patches"]
        if bld.check_patches(root / "Mantella", steps, PROJECT):
            bld.apply_patches(root / "Mantella", steps, PROJECT, lambda *_: None)
        ours = self.soft / "_internal/coop_mantella"
        if not (ours / "__init__.py").is_file():
            raise SystemExit("the recipe has no coop_mantella/__init__.py: merge pull request 12 first")
        fix = ours / "voice.py"
        if kind in PARTS:
            text = fix.read_text(encoding="utf-8")
            assert text.count(PARTS[kind]) == 1
            fix.write_text(text.replace(PARTS[kind], ""), encoding="utf-8")
        (ours / "zz_bench.py").write_text(BENCH, encoding="utf-8")
        (root / "job.json").write_text(json.dumps({"voices": VOICES, "texts": texts, "hold": hold}), encoding="utf-8")
        (self.soft / "custom_user_folder.ini").write_text(f"[UserFolder]\ncustom_user_folder = {root / 'user'}\n")
        (root / "user/config.ini").write_text(
            f"[Game]\ngame = Skyrim\nskyrim_mod_folder = {root / 'Mantella'}\n[LLM]\nllm_api = http://127.0.0.1:9/v1\nmodel = none\n"
            "custom_token_count = 8192\n[TTS]\ntts_service = Piper\n[Startup]\nauto_launch_ui = False\nplay_startup_sound = False\n"
            "[Other]\nport = 4989\n")   # never the port of the installed one, not even if the test can't stop it in time

    def run(self) -> None:
        env = {k: v for k, v in os.environ.items() if k != "NODEFAULTCURRENTDIRECTORYINEXEPATH"}  # breaks lip files
        env |= {"TMP": str(self.root / "tmp"), "TEMP": str(self.root / "tmp"), "MANTELLA_TEST_VOICE": str(self.root)}
        with open(self.root / "console.txt", "w") as console:
            exe = subprocess.Popen([str(self.soft / "Mantella.exe"), "--integrated"], cwd=self.soft, env=env, stdin=subprocess.DEVNULL,
                                   stdout=console, stderr=subprocess.STDOUT, creationflags=0x08000000)   # no window
        done = self.root / "result.json"
        try:
            end = time.monotonic() + 400
            while time.monotonic() < end and exe.poll() is None and not done.exists():
                time.sleep(0.2)
            self.ended = "it ran too long" if exe.poll() is None else f"Mantella.exe ended with exit code {exe.returncode}"
        finally:
            subprocess.run(["taskkill", "/PID", str(exe.pid), "/T", "/F"], capture_output=True)
        if done.exists():
            self.result = json.loads(done.read_text(encoding="utf-8"))


def main() -> int:
    install, work = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    if work.exists() and any(work.iterdir()):
        raise SystemExit(f"{work} is not empty")
    texts = json.loads(Path(sys.argv[3]).read_text(encoding="utf-8")) if len(sys.argv) > 3 else TEXTS * 40
    held = [(0.2, "")] * 10   # seconds, and when somebody stops Piper
    copies = {k: Copy(install, work / k.replace(" ", "-"), k, t, h) for k, t, h in
              (("log not read", texts[:40], []), ("queue not emptied", texts, []), ("file not awaited", texts[:4], held), ("fixed", texts, held + [(3, ""), (0.5, "meanwhile"), (0, "before")]))}
    threads = [threading.Thread(target=c.run) for c in copies.values()]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    r = {k: c.result for k, c in copies.items()}
    for k, x in r.items():
        print(k + ":", json.dumps({n: round(v, 2) if isinstance(v, float) else v for n, v in x.items()}) if x else f"NO RESULT: {copies[k].ended}; see its console.txt")
    if not all(r.values()):
        return 1
    fixed, unread, half, early = r["fixed"], r["log not read"], r["queue not emptied"], r["file not awaited"]
    shown = {"Piper stands still": len(unread["restarts at"]) >= 2 and unread["slowest"] > 5,
             "slow voice change": half["queue"] > 2 * len(texts) and half["change after all"] > fixed["change after all"] + 1,
             "lost lines": early["lost"] >= 5}
    # 3 seconds is over the limit of 2: a restart, and the line comes all the same. Piper stopped in the middle of a line: a restart
    # for that line, if its file was cut off. Piper gone before a line: a restart
    good = (fixed["restarts at"] in (["held lines"] * 2, ["held lines"] * 3) and fixed["queue"] == 0 and fixed["change after all"] < fixed["change after 1 line"] + 1
            and not fixed["lost"] and fixed["slowest held"] < 8)
    for fault, seen in shown.items():
        print(f"without its part of the fix, {fault}:", "yes" if seen else "NO: did Mantella change?")
    print("fixed copy:", "PASSED" if good else "FAILED")
    return 0 if all(shown.values()) and good else 1


if __name__ == "__main__":
    sys.exit(main())
