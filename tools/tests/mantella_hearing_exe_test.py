"""Does the real Mantella.exe use the larger speech recognition model, and does it let you finish? A pretend game and a
pretend microphone talk to two separate copies of it at once: one without coop_mantella/hearing.py, one with it. A Windows
voice makes a pause in the middle of a sentence and says the name of somebody near. The second copy gets the model only
after its first conversation, as when the download is not finished yet. In the end the NPC speaks, and its own voice comes
softly back out of the headphones: that is nobody's answer. About a minute.

  python -I tools/tests/mantella_hearing_exe_test.py <folder with MO2> <empty work folder on the same drive> [model folder]

The model folder is <folder with MO2>/.work/hearing/moonshine-medium-..., unless you name another one. Copies, ports and
safety are those of mantella_exe_test.py: own settings and memories, no sound, no microphone, not beside Skyrim.
"""
from __future__ import annotations

import array
import http.server
import json
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mantella_exe_test as base  # noqa: E402
import mantella_words_exe_test as words_test  # noqa: E402

SAID = {   # what the voice says; a number is a pause in milliseconds
    "long pause": ["Hello. I was looking for", 600, "the old man called Nazeem."],
    "one word": ["Yes."],
    "two sentences": ["I found your sword. Do you want to have it back?"],
}
LEAK = "My brother keeps bees."   # shorter than the NPC's line
NEAR = base.market("Nazeem", "Ysolda")


def speak(parts: list, file: Path):
    made = " ".join(f"$p.AppendBreak([TimeSpan]::FromMilliseconds({x}));" if isinstance(x, int) else f"$p.AppendText('{x}');" for x in parts)
    subprocess.run(["powershell", "-NoProfile", "-Command", "Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                    "$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, 'Sixteen', 'Mono'); $p = New-Object System.Speech.Synthesis.PromptBuilder; "
                    f"{made} $s.SetOutputToWaveFile('{file}', $f); $s.Speak($p); $s.Dispose()"], check=True, creationflags=base.NO_WINDOW)


def softly(file: Path, voice: float, room: float):
    """Make it as soft as the microphone hears headphones, in a quiet room (both in dB below the loudest possible)."""
    with wave.open(str(file)) as w:
        kind, x = w.getparams(), array.array("h", w.readframes(w.getnframes()))
    clear = [v for v in x if abs(v) > 300]
    by = 32768 * 10 ** (voice / 20) / (sum(v * v for v in clear) / len(clear)) ** 0.5
    with wave.open(str(file), "wb") as w:
        w.setparams(kind)
        w.writeframes(array.array("h", (round(v * by + random.gauss(0, 32768 * 10 ** (room / 20))) for v in x)).tobytes())


class Copy(words_test.Copy):
    def __init__(self, install: Path, root: Path, port: int, model: http.server.HTTPServer, fixed: bool):
        super().__init__(install, root, port, model, True)
        if not fixed:
            (self.soft / "_internal" / "coop_mantella" / "hearing.py").unlink()
        # Mantella finds its own folder by itself; the fix looks here for the folder of the project
        self.ini.write_text(re.sub(r"(?m)^skyrim_mod_folder = .*$", lambda _: f"skyrim_mod_folder = {root / 'MO2' / 'mods' / 'Mantella'}", self.rest))

    def heard(self) -> str:
        """What Mantella understood last, out of its log: only of this copy, and of the voice above."""
        found = re.findall(r"Player said '(.*?)'\s*$", (self.root / "user" / "logging.log").read_text("utf-8", "replace"), re.M)
        return found[-1] if found else ""

    def talk(self, r: dict, sounds: dict, which: list[str]):
        self.start()
        for name in which:
            reply = self.later("player_input", mantella_player_input="", **NEAR)
            time.sleep(1)
            base.Copy.say(self, sounds[name])   # into the pretend microphone
            assert reply(20), "it heard nothing"
            r.setdefault(name, []).append(self.heard())
            time.sleep(1)
            self.until_your_turn()
        assert self.ask("end_conversation", mantella_endconversation_timestamp=1.5)

    def headphones(self, r: dict, leak: Path, yes: Path):
        """The game asks for your words when the NPC's last line begins, not when it ends."""
        self.start()
        noticed, heard = 0, []
        for n in range(4):
            assert self.ask("player_input", mantella_player_input="Tell me about your brother.", **NEAR)["mantella_reply_type"] == "mantella_npc_talk"
            lines = self.until_your_turn()
            if n == 0:   # Mantella tells the model first who is near, and the pretend model stumbles over that
                continue
            assert lines, "the NPC says nothing"
            before = self.log("Speech detected")
            reply = self.later("player_input", mantella_player_input="", **NEAR)
            base.Copy.say(self, leak)
            time.sleep(4)
            noticed += self.log("Speech detected") - before
            base.Copy.say(self, yes)
            assert reply(20), "it heard nothing"
            heard.append(self.heard())
            time.sleep(0.5)
            self.until_your_turn()
        r["speech noticed while the NPC spoke"] = noticed
        r["your words after it"] = heard
        assert self.ask("end_conversation", mantella_endconversation_timestamp=1.5)

    def run(self, r: dict, sounds: dict, model: Path | None):
        assert self.launch(), "it doesn't start"
        try:
            self.talk(r, sounds, ["long pause"])
            if model:
                to = self.root / ".work" / "hearing" / re.search(r'(?m)^MODEL = "(.+?)"', (base.PROJECT / "modlist/patches/mantella/coop_mantella/hearing.py").read_text(encoding="utf-8"))[1]
                shutil.copytree(model, to.with_name(to.name + ".part"))
                to.with_name(to.name + ".part").rename(to)
            began = time.monotonic()
            self.talk({}, sounds, ["one word"])   # it loads the model while this one goes on with the small one
            while model and not self.log("Speech recognition: moonshine-medium") and time.monotonic() < began + 30:
                time.sleep(0.2)
            self.talk(r, sounds, list(SAID))
            self.headphones(r, sounds["leak"], sounds["one word"])
            text = (self.root / "user" / "logging.log").read_text("utf-8", "replace")
            r["loaded"] = re.findall(r"Speech recognition: moonshine-medium.*", text)
            r["errors in the log"] = [x[:160] for x in text.splitlines() if re.search("ERROR|Traceback|NOT on", x) and not re.search("FaceFXWrapper|out.lip", x)][:5]
            r["memory"] = subprocess.run(["tasklist", "/FI", f"PID eq {self.exe.pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True, creationflags=base.NO_WINDOW).stdout.strip().split('","')[-1].strip('"')
        finally:
            self.stop()


def main() -> int:
    install, work = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    model = Path(sys.argv[3]).resolve() if len(sys.argv) > 3 else next((x for x in (install / ".work" / "hearing").glob("moonshine-medium*") if x.suffix != ".part"), None)
    if not model or not (model / "decoder_kv.ort").exists():
        raise SystemExit("no model: python -I tools/mantella_mirror.py hearing downloads it")
    if base.skyrim_runs():
        raise SystemExit("Skyrim is running: try again later")
    if work.exists() and any(work.iterdir()):
        raise SystemExit(f"{work} is not empty")
    work.mkdir(parents=True, exist_ok=True)
    sounds = {name: work / f"{name}.wav" for name in SAID}
    for name, parts in SAID.items():
        speak(parts, sounds[name])
    sounds["leak"] = work / "leak.wav"
    speak([LEAK], sounds["leak"])
    softly(sounds["leak"], -60, -72)
    copies, results, runs = [], {}, []
    for name, port in (("as it was", 5995), ("fixed", 5996)):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), words_test.Model)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        copies.append(c := Copy(install, work / name, port, server, name == "fixed"))
        r = results[name] = {}

        def run(c=c, r=r, name=name):
            try:
                c.run(r, sounds, model if name == "fixed" else None)
            except Exception as e:
                r["FAILED"] = repr(e)
        runs.append(threading.Thread(target=run))
    for t in runs:
        t.start()
    while any(t.is_alive() for t in runs):
        time.sleep(1)
        if base.UNSAFE.is_set() or base.skyrim_runs():
            for c in copies:
                c.stop()
            raise SystemExit("stopped: Skyrim runs, or the pretend microphone is not in place")
    print(json.dumps(results, indent=1))
    old, new = results["as it was"], results["fixed"]
    whole = lambda text: "looking for" in text and "Nazeem" in text
    good = ("FAILED" not in new and not new["errors in the log"] and len(new["loaded"]) == 1 and whole(new["long pause"][-1])
            and new["speech noticed while the NPC spoke"] == 0 and new["your words after it"] == ["Yes."] * 3
            and new["one word"] == ["Yes."] and "sword" in new["two sentences"][0] and "back" in new["two sentences"][0])
    print("without the fix:", "it hears the whole sentence too, so this test shows nothing" if whole(old.get("long pause", [""])[-1]) else "cut off, as expected")
    print("fixed copy:", "PASSED" if good else "FAILED")
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
