"""Everybody speaks with a voice that suits them, children too. Written for Mantella 0.14.

Mantella has Piper voices for 68 of the game's voice types, and none of them is a child's. For all other types it guesses by
sex and race. But it only knows those of an NPC who greets you first: in a group, or when you speak first, it takes the sex
and race of the NPC before. So a boy spoke like a man, or like the woman you had talked to last.
- Boys and girls get voices of their own. They come out of an official Piper voice that was made from 904 people reading books
  aloud: a mix of two or three of them, who are nobody then, a little higher and with a shorter throat (RATE). No child and no
  actor was used for it. tools/mantella_mirror.py downloads that voice into the project's .work folder. Until it is there,
  children speak with one of Mantella's own voices, made higher the same way
- An NPC whose voice type has a voice gets that one. Mantella asks its own list of characters first, which gives 60 of them
  another one, a few of the wrong sex
- The types without a voice get the one that is most like the game's (LIKE), measured on the game's own lines
- Ghosts and princes are clear voices with an echo (ECHO)
- For what is left it is always the sex and race of the one who speaks
- A voice that Mantella had guessed was loaded again for every single line. Now only when it changes
- Mantella could not talk to 24 ghosts at all: their voice is an empty field in its list
"""
import json
import logging
import wave
from pathlib import Path

import numpy as np
import soxr
from src.games.skyrim import Skyrim
from src.output_manager import ChatManager
from src.tts.piper import Piper
from src.tts.ttsable import TTSable

LIKE = {
    "cruniqueodahviing": "crdragonvoice crdremoravoice specialmaleuniquetsun",
    "cruniquepaarthurnax": "crdragonpriestvoice",
    "femaledarkelf": "dlc1femalevampire",
    "femaleelfhaughty": "dlc2femaledarkelfcommoner",
    "femaleeventoned": "dlc1seranavoice",
    "femalekhajiit": "crhagravenvoice",
    "femaleshrill": "femalecoward specialfemaleuniquegormlaith",
    "femaleuniqueastrid": "dlc1femaleuniquevalerica",
    "femaleuniquekarliah": "dlc2femaleuniquefrea",
    "femaleyoungeager": "dlc1femaleuniquefura",
    "malecommander": "dlc1maleuniqueflorentius dlc1maleuniquegunmar",
    "maleelfhaughty": "dlc2maleuniqueadril",
    "maleeventoned": "dlc2maleuniquemodyn",
    "maleforsworn": "malewarlock",
    "maleguard": "specialmaleuniquehakon",
    "maleorc": "dlc1maleuniqueisran dlc2maleuniquestorn",
    "maleslycynical": "dlc1maleuniquevyrthur dlc2maledarkelfcynical dlc2maleuniqueneloth maleuniquesheogorath",
    "maleuniqueamaundmotierre": "dlc1maleuniquegaran",
    "maleuniqueesbern": "dlc1maleuniquedexion maleuniqueemperor",
    "maleuniquehadvar": "dlc1maleuniquegelebor dlc1malevampire",
    "maleuniquemercerfrey": "dlc1maleuniqueharkon",
    "maleuniqueseptimus": "specialmaleuniquefelldir",
}
# Ghosts and princes echo in the game. Mantella's own three voices for them learned the echo as part of the words, and more
# than half of their words can't be understood. So: a clear voice, and the echo afterwards
ECHO = {
    "femaleeventoned": "dlc1ld_femalenorduniquekatria femaleuniqueghost",
    "femaleuniqueastrid": "femaleuniqueazura femaleuniquemephala femaleuniquemeridia femaleuniquenamira femaleuniquenightmother femaleuniquenocturnal femaleuniquevaermina",
    "maleuniquekodlakwhitemane": "maleuniquehircine maleuniquemalacath maleuniquemgaugur",
    "maleuniquenazir": "maleuniquedbspectrallachance maleuniquehermaeusmora maleuniquemehrunesdagon maleuniquemolagbal",
    "maleuniquetullius": "dlc1maleuniquejiub dlc1maleuniquesnowelfghost maleuniqueclavicusvile maleuniquegallus maleuniqueghost maleuniqueghostsvaknir",
}
LIKE, ECHO = ({kind: voice for voice, kinds in table.items() for kind in kinds.split()} for table in (LIKE, ECHO))
FOLDER = "voices"                          # in the project's .work folder
SOURCE = "en_US-libritts_r-medium.onnx"    # mantella_mirror.py makes it, and its .json, when all of it is there
TABLE, NUMBERS = 36279468, 512             # where the 904 speakers are in that very file, and how many numbers each one is
MIX = {"boy": (60, 785), "girl": (587, 701, 820)}
RATE = {"boy": 1.08, "girl": 1.28}         # higher, the throat shorter, and faster
NOISE = {"noise_scale": 0.667, "length_scale": 1.0, "noise_w": 0.8}
UNTIL_THEN, RATE_THEN = "femaleshrill", 1.22   # Mantella's own highest voice
OUT = 16000                                # samples a second, as all of Mantella's voices

log = logging.getLogger("Mantella")
made = {}   # what Piper calls a child's voice (its path without .onnx) -> "boy" or "girl"


def plain(name) -> str:
    return name.lower().replace(" ", "") if isinstance(name, str) else ""


def child(kind: str, race, gender) -> str | None:
    if "child" not in kind and "child" not in plain(race) and kind != "maleuniqueaventusaretino":
        return None
    return "girl" if "female" in kind or "male" not in kind and gender == 1 else "boy"


def make(folder: Path, who: str) -> str | None:
    """The boy's or the girl's voice as a file of its own: Piper always takes the first speaker, and that is the mix here."""
    source, voice = folder / SOURCE, folder / f"{who} {'+'.join(map(str, MIX[who]))}"
    target = Path(f"{voice}.onnx")
    if not target.exists():
        if not source.exists():
            return None
        data = bytearray(source.read_bytes())
        row = NUMBERS * 4
        mix = np.mean([np.frombuffer(data, "<f4", NUMBERS, TABLE + n * row) for n in MIX[who]], axis=0, dtype="<f4")
        data[TABLE:TABLE + row] = mix.tobytes()
        about = json.loads(Path(f"{source}.json").read_text(encoding="utf-8"))
        about["inference"] = NOISE
        Path(f"{target}.json").write_text(json.dumps(about), encoding="utf-8")
        part = target.with_suffix(".part")
        part.write_bytes(data)
        part.replace(target)
        log.info(f"Made the voice of a {who}")
    made[str(voice)] = who
    return str(voice)


def quiet(sound):
    """The books were read in rooms that one hears in the pauses, as a low hum and a hiss. The game's own lines have silence there."""
    long = len(sound) + OUT // 5   # with room for the echo of the filter: else the end's would be heard at the beginning
    pitch = np.fft.rfftfreq(long, 1 / OUT)
    deep = 0.5 - 0.5 * np.cos(np.pi * np.clip((pitch - 70) / 70, 0, 1))   # nothing below 70 Hz, all from 140 on
    sound = np.fft.irfft(np.fft.rfft(sound, long) * deep, long)[:len(sound)]
    n = OUT // 100
    padded = np.pad(sound, (n, n + -len(sound) % n))
    level = 20 * np.log10(np.sqrt(np.convolve(padded ** 2, np.ones(2 * n) / (2 * n), "same"))[::n] + 1e-9)   # every 10 ms
    less = np.clip((level - np.percentile(level, 85) + 30) * 2, -45, 0)   # in dB, for what is 30 dB below the speech
    less = np.max([np.roll(less, k) for k in range(-2, 4)], axis=0)       # but not right before and after a word
    less = np.convolve(np.pad(less, 2, "edge"), np.hanning(7)[1:-1] / 3, "valid")
    return sound * 10 ** (np.interp(np.arange(len(sound)) + n, np.arange(len(less)) * n, less) / 20)


def change(file: str, how, *more) -> None:
    with wave.open(file) as w:
        came, sound = w.getframerate(), np.frombuffer(w.readframes(w.getnframes()), np.int16)
    sound = how(sound / 32768, came, *more)
    sound *= 0.98 / max(0.98, np.abs(sound).max())
    with wave.open(file, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(OUT)
        w.writeframes((sound * 32767).astype("<i2").tobytes())


def younger(sound, came: int, rate: float):
    return quiet(soxr.resample(sound, came * rate, OUT))


def echo(sound, came: int):
    """A hall of stone: noise that dies away, 6 dB below the voice."""
    n = came * 6 // 5
    hall = np.fft.rfft(np.random.default_rng(7).normal(size=n) * np.exp(np.arange(n) / came / -0.3))
    pitch = np.fft.rfftfreq(n, 1 / came)
    hall = np.fft.irfft(hall * np.clip(pitch / 200 - 1, 0, 1) * np.clip(2 - pitch / 3000, 0, 1), n)
    hall[:came // 50] = 0
    hall *= 0.5 / np.sqrt(np.sum(hall ** 2))
    hall[0] = 1   # the voice itself
    long = len(sound) + n
    return np.fft.irfft(np.fft.rfft(sound, long) * np.fft.rfft(hall, long), long)[:long - n // 2]


def apply() -> None:
    # An update that renamed one of these: change nothing
    choose, speak, sound = Piper._select_voice_type, TTSable.synthesize, Piper.tts_synthesize
    sentence, guess, _ = ChatManager.generate_sentence, Skyrim.find_best_voice_model, Piper._check_voice_changed

    def generate_sentence(self, content):
        who, tts = content.speaker, self.tts
        tts._current_actor_gender, tts._current_actor_race = who.gender, who.race
        tts.coop_player = who.is_player_character   # the player chooses a voice in Mantella's settings
        return sentence(self, content)

    def select_voice_type(self, voice, in_game_voice, csv_in_game_voice, advanced_voice_model, voice_gender, voice_race):
        for name in (voice, in_game_voice):
            if name in made:   # chosen before
                return name
        have, kind = self._Piper__available_models, plain(in_game_voice)
        wish = plain(advanced_voice_model)
        if wish not in have and not self.coop_player:
            if who := child(kind, voice_race, voice_gender):
                try:
                    return make(Path(self._config.mod_path).parents[5] / ".work" / FOLDER, who) or UNTIL_THEN
                except (OSError, ValueError, IndexError) as e:
                    log.warning(f"The voice of a {who} could not be made: {e}")
                    return UNTIL_THEN
            wish = ECHO.get(kind) or (kind if kind in have else LIKE.get(kind))
            if voice_gender in (0, 1) and kind.startswith(("male", "female")) and kind.startswith("female") != bool(voice_gender):
                wish = plain(self._Piper__game.find_best_voice_model(voice_race, voice_gender, "", False))   # women of some mods have a man's voice type
        return choose(self, voice, in_game_voice, csv_in_game_voice, wish or advanced_voice_model, voice_gender, voice_race)

    def synthesize(self, voice, voiceline, in_game_voice, csv_in_game_voice, voice_accent, synth_options, advanced_voice_model=None):
        name = self._select_voice_type(voice, in_game_voice, csv_in_game_voice, advanced_voice_model, self._current_actor_gender, self._current_actor_race)
        kind, self.coop_change = plain(in_game_voice), None
        if name in made:
            self.coop_change = younger, RATE[made[name]]
        elif not self.coop_player and name == UNTIL_THEN and child(kind, self._current_actor_race, self._current_actor_gender):
            self.coop_change = younger, RATE_THEN
        elif not self.coop_player and name == ECHO.get(kind):
            self.coop_change = echo,
        if self._last_voice != name and self._Piper__waiting_for_voice_load:
            self._check_voice_changed()   # the voice of an NPC who then said nothing: Mantella would take it for this one
        return speak(self, made.get(name) or name, voiceline, name, name, voice_accent, synth_options, name)

    def tts_synthesize(self, voiceline, final_voiceline_file, synth_options):
        sound(self, voiceline, final_voiceline_file, synth_options)
        if self.coop_change:
            change(final_voiceline_file, *self.coop_change)

    def find_best_voice_model(self, actor_race, actor_sex, ingame_voice_model, library_search=True):
        found = guess(self, actor_race, actor_sex, ingame_voice_model, library_search)
        return found if isinstance(found, str) else guess(self, actor_race, actor_sex, ingame_voice_model, False)

    Piper.coop_player, Piper.coop_change = False, None
    ChatManager.generate_sentence = generate_sentence
    Piper._select_voice_type = select_voice_type
    Piper.synthesize = synthesize
    Piper.tts_synthesize = tts_synthesize
    Skyrim.find_best_voice_model = find_best_voice_model
