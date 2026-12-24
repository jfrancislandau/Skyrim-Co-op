"""Who speaks with which voice in the real Mantella.exe, without and with coop_mantella/voices.py and names.py. About a minute.

  python -I tools/tests/mantella_voices_exe_test.py <folder with MO2> <empty work folder on the same drive> [folder with the voice for children]

The last folder is <project>/.work/voices, where mantella_mirror.py puts the download; it is also looked for in the first one.
The two copies are made as in mantella_voice_exe_test.py: no port, microphone, sound, language model or window, and the
installed Mantella stays as it is. Don't run it while Skyrim runs. Not run by the release build.
"""
from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mantella_voice_exe_test as base  # noqa: E402

CAST = [   # name, voice type, race, is a woman, what the NPC says, the voice he gets, and that comes from
    ["Haming", "MaleChild", "NordRaceChild", False, "Are you really the Dragonborn?", "boy", "a voice of his own"],
    ["Haming", "MaleChild", "NordRaceChild", False, "I want to be a hunter.", "boy", "the same again, without loading it"],
    ["Fjotra", "FemaleChild", "BretonRaceChild", True, "Please, can I go home now?", "girl", "a voice of her own"],
    ["Aventus Aretino", "MaleUniqueAventusAretino", "ImperialRaceChild", False, "You came! I knew you would come.", "boy", "a child without a child's voice type"],
    ["Forsworn", "MaleForsworn", "BretonRace", False, "The Jarl of Markarth will pay for this.", "maleforsworn", "his own voice type"],
    ["Salonia Carvain", "FemaleCoward", "ImperialRace", True, "Vici won't miss it.", "femaleshrill", "the most similar one"],
    ["Ghost", "FemaleUniqueGhost", "NordRace", True, "Leave this place.", "femaleeventoned", "a clear voice with an echo"],
    ["Ghost", "MaleUniqueGhost", "NordRace", False, "Leave this place.", "maleuniquetullius", "a clear voice with an echo"],
]
MODELS = ("malenord", "femalenord", "femaleshrill", "femaleeventoned", "maleeventoned", "maleforsworn", "maleuniquetullius", "maleuniqueghost", "femaleuniqueghost")
BENCH = r'''"""Test only: Mantella's own classes let everybody of the cast say a line. Then Mantella stops."""
import gc, json, os, traceback, wave
from pathlib import Path

def apply():
    try:
        test()
    except BaseException:
        traceback.print_exc()   # to console.txt
    os._exit(0)   # in any case before Mantella opens its web page

def test():
    from src import utils
    from src.character_manager import Character
    from src.config.config_loader import ConfigLoader
    from src.games.equipment import Equipment
    from src.games.skyrim import Skyrim
    from src.llm.sentence_content import SentenceContent, SentenceTypeEnum
    from src.output_manager import ChatManager
    from src.tts.piper import Piper
    utils.play_error_sound = lambda *a: None
    here = Path(os.environ["MANTELLA_TEST_VOICE"])
    config = next(o for o in gc.get_objects() if isinstance(o, ConfigLoader))
    game, sent, result = Skyrim(config), [], []
    tts = Piper(config, game)
    pipe = tts.process.stdin
    class Listen:
        def write(self, text):
            sent.append(text)
            return pipe.write(text)
        def __getattr__(self, name):
            return getattr(pipe, name)
    tts.process.stdin = Listen()
    chat = ChatManager(config, tts, None, game)
    for name, voice, race, woman, text in json.loads((here / "job.json").read_text("utf-8"))["texts"]:
        race = f"[Race <{race} (00013746)>]"
        del sent[:]
        try:
            e = game.load_external_character_info("0ABCDE", name, race, woman, f"[VoiceType <{voice} (00000000)>]")
            who = Character("0ABCDE", "0ABCDF", name, woman, race, False, e.bio, False, False, 0, e.is_generic_npc, e.ingame_voice_model, e.tts_voice_model,
                            e.csv_in_game_voice_model, e.advanced_voice_model, e.voice_accent, Equipment({}), {})
            said = chat.generate_sentence(SentenceContent(who, text, SentenceTypeEnum.SPEECH, False))
            with wave.open(said.voice_file) as w:
                seconds = w.getnframes() / w.getframerate()
            sent[:] = [x if isinstance(x, str) else x.decode("utf-8", "replace") for x in sent]
            result.append({"voice": Path(str(tts._last_voice)).name, "loaded": sum("load_model" in x for x in sent), "seconds": round(seconds, 2),
                           "Piper reads": next(x for x in sent if "synthesize" in x).split(" ", 1)[1].strip(), "subtitle": said.content.text})
        except Exception as e:
            result.append({"voice": "", "error": f"{type(e).__name__}: {e}"[:200]})
    tts.process.kill()
    (here / "result.new").write_text(json.dumps(result), "utf-8")
    os.replace(here / "result.new", here / "result.json")
'''


def main() -> int:
    install, work = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    if work.exists() and any(work.iterdir()):
        raise SystemExit(f"{work} is not empty")
    voices = Path(sys.argv[3]).resolve() if len(sys.argv) > 3 else install / ".work" / "voices"
    base.VOICES, base.BENCH = MODELS, BENCH
    copies = {}
    for kind in ("without", "with"):
        project = work / kind
        c = copies[kind] = base.Copy(install, project / "MO2" / "mods", kind, [x[:5] for x in CAST], [])
        if kind == "without":
            for name in ("voices.py", "names.py"):
                (c.soft / "_internal/coop_mantella" / name).unlink()
        (project / ".work" / "voices").mkdir(parents=True)
        for f in voices.glob("en_US-libritts_r-medium.onnx*"):
            os.link(f, project / ".work" / "voices" / f.name)
    threads = [threading.Thread(target=c.run) for c in copies.values()]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if not all(c.result for c in copies.values()):
        print({k: c.ended for k, c in copies.items()}, "- see its console.txt")
        return 1
    downloaded = (voices / "en_US-libritts_r-medium.onnx").exists()
    print("the voice for children is", "here" if downloaded else "not here: they have the makeshift one")
    good, wrong_before = True, 0
    for x, was, now in zip(CAST, copies["without"].result, copies["with"].result):
        want = x[5] if downloaded or x[5] not in ("boy", "girl") else "femaleshrill"
        right = now["voice"].split(" ")[0] == want and now["subtitle"].strip() == x[4]
        good &= right
        wrong_before += was["voice"] != want
        print(f"{'ok  ' if right else 'BAD '} {x[1]:26} was {was['voice'] or was['error'][:40]:18} now {now['voice'] or now['error']:20} ({x[6]}) loaded {now.get('loaded')} | {now.get('Piper reads')}")
    r = copies["with"].result
    good &= r[1].get("loaded") == 0 and "yahrl" in r[4].get("Piper reads", "").lower() and "veechee" in r[5].get("Piper reads", "").lower()
    print("with the fix:", "PASSED" if good else "FAILED", "| without it, wrong:", wrong_before, "of", len(CAST))
    return 0 if good and wrong_before >= 6 else 1


if __name__ == "__main__":
    sys.exit(main())
