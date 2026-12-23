"""Does the voice fix (coop_mantella/voice.py) work in the real Mantella.exe? Its own Piper class makes the lines, in three
separate copies at once: as it was, with only the log pipe read, and with the whole fix. One to two minutes.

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
BENCH = r'''"""Test only: Mantella's Piper says one line, changes voice, says many lines, changes voice again; then Mantella stops."""
import ctypes, json, os, time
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
    make = tts.tts_synthesize
    def make_and_close(text, file, options):
        # Lines follow each other here without the pauses of a game, so about 1 in 800 was renamed while Piper still had the
        # file open. Mantella then takes the leftover file for the next lines, and the count of restarts means nothing.
        make(text, file, options)
        for _ in range(200):
            try:
                return os.rename(file, file)   # Windows refuses this while the file is open
            except PermissionError:
                time.sleep(0.01)
    tts.tts_synthesize = make_and_close
    restart = tts._restart_piper
    tts._restart_piper = lambda: (restarts.append(at[0]), restart())
    def say(voice, text):
        began = time.time()
        tts.synthesize(voice, text, voice, voice, "en", options)
        return time.time() - began
    a, b = job["voices"]
    result = {"start": say(a, job["texts"][0]), "change after 1 line": say(b, job["texts"][0])}
    used, times = memory(tts.process.pid), []
    for at[0], text in enumerate(job["texts"], 1):
        times.append(say(b, text))
    at[0] = "voice change"
    result |= {"lines": len(times), "median": sorted(times)[len(times) // 2], "slowest": max(times), "queue": tts.q.qsize(),
               "change after all": say(a, job["texts"][0]), "restarts at": restarts, "Piper MB": [used, memory(tts.process.pid)]}
    tts.process.kill()
    (here / "result.new").write_text(json.dumps(result), "utf-8")
    os.replace(here / "result.new", here / "result.json")
    os._exit(0)
'''


class Copy:
    def __init__(self, install: Path, root: Path, kind: str, texts: list[str]):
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
        if kind == "as it was":
            fix.unlink()
        elif kind == "only the log read":
            text = fix.read_text(encoding="utf-8")
            assert text.count("    piper.enqueue_output = enqueue_output\n") == 1
            fix.write_text(text.replace("    piper.enqueue_output = enqueue_output\n", ""), encoding="utf-8")
        (ours / "zz_bench.py").write_text(BENCH, encoding="utf-8")
        (root / "job.json").write_text(json.dumps({"voices": VOICES, "texts": texts}), encoding="utf-8")
        (self.soft / "custom_user_folder.ini").write_text(f"[UserFolder]\ncustom_user_folder = {root / 'user'}\n")
        (root / "user/config.ini").write_text(
            f"[Game]\ngame = Skyrim\nskyrim_mod_folder = {root / 'Mantella'}\n[LLM]\nllm_api = http://127.0.0.1:9/v1\nmodel = none\n"
            "custom_token_count = 8192\n[TTS]\ntts_service = Piper\n[Startup]\nauto_launch_ui = False\nplay_startup_sound = False\n")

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
        finally:
            subprocess.run(["taskkill", "/PID", str(exe.pid), "/T", "/F"], capture_output=True)
        if done.exists():
            self.result = json.loads(done.read_text(encoding="utf-8"))


def main() -> int:
    install, work = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    if work.exists() and any(work.iterdir()):
        raise SystemExit(f"{work} is not empty")
    texts = json.loads(Path(sys.argv[3]).read_text(encoding="utf-8")) if len(sys.argv) > 3 else TEXTS * 40
    copies = {k: Copy(install, work / k.replace(" ", "-"), k, t) for k, t in
              (("as it was", texts[:40]), ("only the log read", texts), ("fixed", texts))}
    threads = [threading.Thread(target=c.run) for c in copies.values()]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    r = {k: c.result for k, c in copies.items()}
    for k, x in r.items():
        print(k + ":", json.dumps({n: round(v, 2) if isinstance(v, float) else v for n, v in x.items()}) if x else "NO RESULT, see its console.txt")
    if not all(r.values()):
        return 1
    fixed, half = r["fixed"], r["only the log read"]
    shown = len(r["as it was"]["restarts at"]) >= 2 and half["queue"] > 2 * len(texts) and half["change after all"] > fixed["change after all"] + 1
    good = not fixed["restarts at"] and fixed["queue"] == 0 and fixed["change after all"] < fixed["change after 1 line"] + 1
    print("both faults show without the fix:", "yes" if shown else "NO: did Mantella change?")
    print("fixed copy:", "PASSED" if good else "FAILED")
    return 0 if shown and good else 1


if __name__ == "__main__":
    sys.exit(main())
