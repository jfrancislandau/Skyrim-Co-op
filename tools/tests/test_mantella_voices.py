"""Offline test of who speaks with which voice, and of how names are said, inside Mantella.exe (coop_mantella/voices.py and names.py):
python -I tools/tests/test_mantella_voices.py [folder with MO2]

Mantella's classes are small stand-ins here that choose a voice as Mantella 0.14 does. With the real ones:
tools/tests/mantella_voices_exe_test.py. With Mantella installed, the names of its voices are checked too.
"""
import importlib.util
import json
import re
import sys
import tempfile
import types
import wave
from pathlib import Path
from types import SimpleNamespace as Some

import numpy as np

sys.dont_write_bytecode = True   # the release ships modlist/patches as it is
PROJECT = Path(__file__).resolve().parents[2]
FIXES = PROJECT / "modlist" / "patches" / "mantella" / "coop_mantella"
MODELS = "MO2/mods/Mantella/SKSE/Plugins/MantellaSoftware/piper/models/skyrim/low"
HAVE = ["malenord", "femalenord", "femaleshrill", "femaleeventoned", "malecommoner", "femalecommoner", "maleforsworn", "maleeventoned", "femaleuniqueghost"]
MANTELLA = r'''
import wave
import numpy as np

class TTSable:
    def synthesize(self, voice, voiceline, in_game_voice, csv_in_game_voice, voice_accent, synth_options, advanced_voice_model=None):
        if self._last_voice == '' or self._last_voice.lower() not in {isinstance(v, str) and v.lower() for v in (voice, in_game_voice, csv_in_game_voice, advanced_voice_model)}:
            self.change_voice(voice, in_game_voice, csv_in_game_voice, advanced_voice_model, voice_accent)
        self.tts_synthesize(voiceline, self.file, synth_options)
        self.lips = voiceline
        self.called = voice
        return self.file

class Piper(TTSable):
    def __init__(self, folder, have, game):
        self._config, self._Piper__available_models, self._Piper__game = type("C", (), {"mod_path": str(folder / "MO2/mods/Mantella/Sound/Voice/Mantella.esp")}), have, game
        self._last_voice, self._Piper__selected_voice, self._Piper__waiting_for_voice_load = "", None, False
        self._current_actor_gender = self._current_actor_race = None
        self.file, self.loaded, self.said = str(folder / "out.wav"), [], []

    def _select_voice_type(self, voice, in_game_voice, csv_in_game_voice, advanced_voice_model, voice_gender, voice_race):
        for v in (advanced_voice_model, voice, in_game_voice, csv_in_game_voice):
            if v and str(v).lower().replace(' ', '') in self._Piper__available_models:
                return str(v).lower().replace(' ', '')
        return self._Piper__game.find_best_voice_model(voice_race, voice_gender, in_game_voice, library_search=False).lower().replace(' ', '')

    def change_voice(self, voice, in_game_voice=None, csv_in_game_voice=None, advanced_voice_model=None, voice_accent=None, voice_gender=None, voice_race=None):
        if voice_gender is not None: self._current_actor_gender = voice_gender
        if voice_race is not None: self._current_actor_race = voice_race
        if self._Piper__waiting_for_voice_load:
            self._check_voice_changed()
        else:
            self._Piper__selected_voice = self._select_voice_type(voice, in_game_voice, csv_in_game_voice, advanced_voice_model, self._current_actor_gender, self._current_actor_race)
            self.loaded.append(self._Piper__selected_voice)
            self._Piper__waiting_for_voice_load = True

    def _check_voice_changed(self):
        self._last_voice, self._Piper__waiting_for_voice_load = self._Piper__selected_voice, False

    def tts_synthesize(self, voiceline, final_voiceline_file, synth_options):
        if self._Piper__waiting_for_voice_load:
            self._check_voice_changed()
        self.said.append((self._last_voice, voiceline))
        rate = 22050 if "+" in self._last_voice else 16000
        t = np.arange(rate) / rate   # half a second of a hum with overtones at 200 Hz, then the noise of a room
        sound = sum(np.sin(2 * np.pi * 200 * k * t) / k for k in range(1, 8)) * (t < 0.5) * 0.4 + np.random.default_rng(1).normal(0, 0.0015, rate)
        with wave.open(final_voiceline_file, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
            w.writeframes((sound / np.abs(sound).max() * 32767).astype("<i2").tobytes())

class Skyrim:
    def find_best_voice_model(self, actor_race, actor_sex, ingame_voice_model, library_search=True):
        if library_search and ingame_voice_model == "FemaleUniqueGhost":
            return float("nan")   # the empty field
        return "Female Nord" if actor_sex == 1 else "Male Nord"

class ChatManager:
    def __init__(self, tts): self.tts = tts
    def generate_sentence(self, content):
        c = content.speaker
        return self.tts.synthesize(c.tts_voice_model, content.text, c.in_game_voice_model, c.csv, "en", None, c.advanced_voice_model)
'''


def mantella(*fixes: str) -> dict:
    """Mantella's classes with these fixes on."""
    env: dict = {}
    exec(MANTELLA, env)
    for name, member in (("src", None), ("src.tts", None), ("src.tts.piper", "Piper"), ("src.tts.ttsable", "TTSable"), ("src.games", None),
                         ("src.games.skyrim", "Skyrim"), ("src.output_manager", "ChatManager"), ("soxr", None)):
        sys.modules[name] = types.ModuleType(name)
        if member:
            setattr(sys.modules[name], member, env[member])

    def resample(x, came, to):   # the real one is in Mantella.exe
        n = int(len(x) * to / came)
        return np.interp(np.arange(n) * came / to, np.arange(len(x)), x)
    sys.modules["soxr"].resample = resample
    for name in fixes:
        spec = importlib.util.spec_from_file_location(name, FIXES / f"{name}.py")
        env[name] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(env[name])
        env[name].apply()
    return env


class Talk:
    def __init__(self, folder: Path, *fixes: str):
        self.m = mantella(*fixes)
        self.piper = self.m["Piper"](folder, HAVE, self.m["Skyrim"]())
        self.manager = self.m["ChatManager"](self.piper)

    def say(self, voice: str, sex: int, text: str = "Hello there.", race: str = "[Race <NordRace (00013746)>]", first: str = "", csv: str = "", advanced="", player=False) -> str:
        who = Some(gender=sex, race=race, in_game_voice_model=voice, tts_voice_model=first, csv=csv, advanced_voice_model=advanced, is_player_character=player)
        self.manager.generate_sentence(Some(speaker=who, text=text))
        return Path(self.piper.said[-1][0]).name


CHILD = "[Race <NordRaceChild (0002C65C)>]"


def children(root: Path) -> None:
    folder = root / "children"
    folder.mkdir()
    old, new = Talk(folder), Talk(folder, "voices")
    v = new.m["voices"]
    old.piper._current_actor_gender = new.piper._current_actor_gender = 1   # the last talk was with a woman who greeted first
    assert old.say("MaleChild", 0, race=CHILD) == "femalenord", "the stand-in doesn't have the fault"
    assert new.say("MaleChild", 0, race=CHILD) == v.UNTIL_THEN and new.piper.coop_change == (v.younger, v.RATE_THEN), "without the download: a makeshift voice"

    place = folder / ".work" / "voices"
    place.mkdir(parents=True)
    v.TABLE, row = 1000, v.NUMBERS * 4
    speakers = np.random.default_rng(2).normal(0, 1, (904, v.NUMBERS)).astype("<f4")
    source = place / v.SOURCE
    whole = b"\1" * 1000 + speakers.tobytes() + b"\2" * 500
    source.with_name(source.name + ".part").write_bytes(whole[:5000])
    assert new.say("FemaleChild", 1, race=CHILD) == v.UNTIL_THEN, "a download that isn't finished"
    source.with_name(source.name + ".json").write_text(json.dumps({"inference": {"noise_scale": 0.3}, "num_speakers": 904}))
    source.write_bytes(whole)
    for voice, sex, race, who in (("MaleChild", 0, CHILD, "boy"), ("FemaleChild", 1, CHILD, "girl"), ("MaleUniqueAventusAretino", 0, CHILD, "boy"),
                                  ("MaleCommoner", 0, CHILD, "boy"), ("FemaleCommoner", 1, "[Race <SomeModChildRace (01000800)>]", "girl")):
        name = new.say(voice, sex, race=race)
        assert name.startswith(who + " ") and new.piper.coop_change == (v.younger, v.RATE[who]), (voice, name)
        file = place / f"{name}.onnx"
        made = file.read_bytes()
        mix = np.mean([speakers[n] for n in v.MIX[who]], axis=0)
        assert np.allclose(np.frombuffer(made, "<f4", v.NUMBERS, 1000), mix, atol=1e-5), "its first speaker is the mix"
        assert made[:1000] == whole[:1000] and made[1000 + row:] == whole[1000 + row:]
        assert json.loads(Path(f"{file}.json").read_text()) == {"inference": v.NOISE, "num_speakers": 904}
    assert new.piper.called == "girl", "Mantella names the sound file after it, and that name has only 150 letters"
    before = len(new.piper.loaded)
    new.say("FemaleChild", 1, race=CHILD), new.say("FemaleChild", 1, "Bye!", race=CHILD)
    assert len(new.piper.loaded) == before, "no loading while the same one speaks"
    new.piper.change_voice(new.piper._last_voice)   # what voice.py does after Piper was restarted
    assert Path(new.piper.loaded[-1]).name.startswith("girl ")
    assert not list(place.glob("boy*.part")) and len(list(place.glob("*.onnx"))) == 3
    print("ok - boys and girls have voices of their own, a makeshift one before the download is complete")


def sound(root: Path) -> None:
    folder = root / "sound"
    folder.mkdir()
    new = Talk(folder, "voices")
    v = new.m["voices"]
    new.say("MaleNord", 0)
    plain = Path(new.piper.file).read_bytes()
    new.say("MaleNord", 0)
    assert Path(new.piper.file).read_bytes() == plain and len(plain) > 30000, "a grown-up's sound stays as Piper made it"
    new.say("MaleChild", 0, race=CHILD)
    with wave.open(new.piper.file) as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (16000, 1, 2)
        x = np.frombuffer(w.readframes(w.getnframes()), "<i2") / 32768
    assert abs(len(x) - 16000 / v.RATE_THEN) < 5, "shorter"
    part = np.abs(np.fft.rfft(x[:6000] * np.hanning(6000)))
    pitch = np.argmax(part) * 16000 / 6000
    assert abs(pitch - 200 * v.RATE_THEN) < 4, pitch
    assert 0.9 < np.abs(x).max() < 0.99, "as loud as it can be, without clipping"
    level = lambda a: 20 * np.log10(np.sqrt(np.mean(a ** 2)) + 1e-9)
    assert level(x[-4000:]) < level(x[:6000]) - 70, "silence after the words"
    new.piper._last_voice = ""
    new.piper.change_voice("MaleNord")   # the same sound for a ghost
    v.ECHO["femaleuniqueghost"] = "malenord"
    new.say("FemaleUniqueGhost", 1)
    with wave.open(new.piper.file) as w:
        y = np.frombuffer(w.readframes(w.getnframes()), "<i2") / 32768
    assert 24000 < len(y) < 28000 and level(y[:7000]) - 25 < level(y[9000:12000]) < level(y[:7000]) - 6, "it dies away after the words"
    assert level(y[-1000:]) < level(y[:7000]) - 25 and np.abs(y).max() < 0.99
    print("ok - a child's sound is higher and shorter, with silence in the pauses; a ghost's echoes")


def grown_ups(root: Path) -> None:
    folder = root / "grown"
    folder.mkdir()
    old, new = Talk(folder), Talk(folder, "voices")
    v = new.m["voices"]
    assert old.say("MaleForsworn", 0, first="Male Even Toned") == "maleeventoned" and new.say("MaleForsworn", 0, first="Male Even Toned") == "maleforsworn", "his own voice exists"
    assert old.say("MaleCommoner", 0, first="FemaleCommoner") == "femalecommoner" and new.say("MaleCommoner", 0, first="FemaleCommoner") == "malecommoner"
    assert new.say("MaleNord", 0, advanced="FemaleShrill") == "femaleshrill", "somebody chose this one for him, in Mantella's own list"
    assert new.say("MaleNord", 0, advanced=float("nan")) == "malenord"
    assert new.say("MaleNord", 0, first="Female Nord", player=True) == "femalenord", "the player's own choice"
    assert old.say("MaleCommoner", 1) == "malecommoner" and new.say("MaleCommoner", 1) == "femalenord", "a woman of a mod that gave her a man's voice type"
    # somebody without a voice in any table, after somebody of the other sex
    for t, right in ((old, False), (new, True)):
        t.piper.change_voice("x", "FemaleNord", voice_gender=1, voice_race="NordRace")
        t.say("FemaleNord", 1)
        assert (t.say("SomeModVoice", 0) == "malenord") is right
        before = len(t.piper.loaded)
        t.say("SomeModVoice", 0), t.say("SomeModVoice", 0)
        assert (len(t.piper.loaded) == before) is right, "a guessed voice was loaded again for every line"
    # the voice of an NPC who then said nothing isn't taken for the next one's
    for t, right in ((old, False), (new, True)):
        t.piper.change_voice("Female Even Toned", "FemaleEvenToned", voice_gender=1, voice_race="NordRace")
        assert (t.say("MaleForsworn", 0) == "maleforsworn") is right
    for t, right in ((old, False), (new, True)):
        assert isinstance(t.m["Skyrim"]().find_best_voice_model("NordRace", 1, "FemaleUniqueGhost"), str) is right, "Mantella could not talk to her"
    assert new.say("FemaleUniqueGhost", 1) == "femaleeventoned" and new.piper.coop_change == (v.echo,), "Mantella's own voice for ghosts can't be understood"
    assert new.say("FemaleEvenToned", 1) == "femaleeventoned" and new.piper.coop_change is None, "an echo for somebody alive"
    print("ok - grown-ups: the voice of their own type first, then one by their own sex and race, loaded once")


def table(have: set[str]) -> None:
    v = mantella("voices")["voices"]
    assert v.LIKE and v.UNTIL_THEN in have
    assert not set(v.LIKE) & set(v.ECHO)
    for kind, voice in (v.LIKE | v.ECHO).items():
        assert voice in have, f"Mantella has no {voice}"
        assert kind not in have or kind in v.ECHO, f"{kind} has a voice of its own"
        assert kind == re.sub(r"[^a-z0-9_]", "", kind)
        if kind.startswith(("male", "female", "dlc", "special")) and kind != "dlc1seranavoice":
            assert ("female" in kind) == ("female" in voice), (kind, voice)
    print(f"ok - {len(v.LIKE)} other voice types, and {len(v.ECHO)} of ghosts and princes, have one of Mantella's {len(have)} voices, of the same sex")


def names(root: Path) -> None:
    folder = root / "names"
    folder.mkdir()
    new = Talk(folder, "names", "voices")   # in the order of Mantella's start
    n = new.m["names"]
    name, other = next((a, b) for a, b in n.SAY.items() if a.isalpha() and a[0].isupper())
    cap = other[0].upper() + other[1:]
    line = f"Ask {name}, or {name}'s brother. {name}ish is no name, and {name.upper()}!"
    new.say("MaleNord", 0, line)
    assert new.piper.said[-1][1] == f"Ask {cap}, or {cap}'s brother. {name}ish is no name, and {cap}!", new.piper.said[-1][1]
    assert new.piper.lips == line, "only Piper gets the other spelling: the subtitle and the lips keep the right one"
    marks = [a for a in n.SAY if "'" in a]
    for a in marks:
        assert n.spoken(a.replace("'", "\u2019")) == n.spoken(a) != a
    for a, b in n.SAY.items():
        assert re.fullmatch(r"[A-Za-z][A-Za-z' -]*", b) and a.lower() != b.lower(), (a, b)
        assert n.spoken(f"{a}.").lower() == f"{b}.".lower(), a
    text = "Hello there, traveler. It is a long way, and the wolves are hungry. Will you buy a sweetroll, or a horse?"
    assert n.spoken(text) == text
    print(f"ok - {len(n.SAY)} names are spoken in another spelling, and still written in the right one")


def steps() -> None:
    entry = next(m for m in json.loads((PROJECT / "modlist" / "install.json").read_text(encoding="utf-8"))["mods"] if m.get("id") == "mantella")
    copied = {p["copy"] for p in entry["patches"] if "copy" in p}
    for f in FIXES.glob("*.py"):
        assert f.relative_to(PROJECT).as_posix() in copied, f"the recipe doesn't install {f.name}"
    print("ok - the recipe installs every one of them")


def main() -> None:
    install = Path(sys.argv[1]) if len(sys.argv) > 1 else PROJECT
    have = {p.stem for p in (install / MODELS).glob("*.onnx")}
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        children(root)
        sound(root)
        grown_ups(root)
        table(have) if have else print("skipped - the names of Mantella's voices: it isn't installed here")
        names(root)
    steps()


if __name__ == "__main__":
    main()
