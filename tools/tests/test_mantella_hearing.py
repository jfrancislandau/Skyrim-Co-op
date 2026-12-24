"""Offline test of the speech recognition fix (modlist/patches/mantella/coop_mantella/hearing.py):
python -I tools/tests/test_mantella_hearing.py

Runs it against stand-ins: Mantella 0.14's way of listening, chunk by chunk (its stt.py, shortened), a voice detector that
goes by loudness, and a model of seven word pieces. How well the real model hears, and whether the real exe uses it:
tools/tests/mantella_hearing_exe_test.py. Needs numpy.
"""
from __future__ import annotations

import collections
import enum
import importlib.util
import logging
import sys
import tempfile
import threading
import time
import types
from pathlib import Path

import numpy as np

sys.dont_write_bytecode = True   # the release ships modlist/patches as it is
FIX = Path(__file__).resolve().parents[2] / "modlist" / "patches" / "mantella" / "coop_mantella" / "hearing.py"
CHUNK = 512
SECOND = 16000


class Vad:
    """Sure of a voice when the sound is loud, and it needs some loudness, as the real one does."""
    def __init__(self, rate=SECOND):
        pass

    def process(self, chunk):
        loud = float(np.sqrt(np.mean(chunk ** 2)))
        return 0.9 if loud > 0.02 else 0.3 if loud > 0.01 else 0.0


clock = [0.0]   # Mantella measures pauses by the clock: here it runs with the sound


class Transcriber:
    """The part of Mantella 0.14's stt.py that listens."""
    LOOKBACK_CHUNKS = 5

    def __init__(self, config):
        self.stt_service, self.language, self.loglevel = "moonshine", "en", 27
        self.pause_threshold, self.audio_threshold, self.listen_timeout = config.pause, 0.4, 30
        self.proactive_mic_mode, self._temporary_pause_override = False, None
        self.vad, self._lock = Vad(), threading.Lock()
        self._audio_buffer, self._speech_detected, self._last_update_time = np.zeros(0, np.float32), False, 0
        self._current_transcription, self._transcription_ready = "", threading.Event()
        self.small = []   # the sound that the small model got

    def moonshine_transcribe(self, audio):
        self.small.append(audio)
        return "small model."

    def ensure_sentence_ending(self, text):
        return text if not text or text[-1] in ".?!" else text.rstrip(",") + "."

    def start_listening(self, prompt=""):
        self._reset_state()

    def _finalize_transcription(self, *, transcribe=True, save=True):
        if transcribe:
            self._current_transcription = self.moonshine_transcribe(self._audio_buffer)
        self._transcription_ready.set()
        self._reset_state()

    def _process_vad_chunk(self, chunk, lookback_size, chunk_count):
        self._audio_buffer = np.concatenate((self._audio_buffer, chunk))
        if not self._speech_detected:
            self._audio_buffer = self._audio_buffer[-lookback_size:]
        p = self.vad.process(chunk)
        if p > self.audio_threshold:
            self._last_update_time = clock[0]
            self._speech_detected = True
        if p <= self.audio_threshold and self._speech_detected and clock[0] - self._last_update_time > (self._temporary_pause_override or self.pause_threshold):
            self._finalize_transcription()
        return chunk_count

    def _reset_state(self):
        self._speech_detected, self._audio_buffer, self.vad = False, np.zeros(0, np.float32), Vad()

    def get_latest_transcription(self, silence_timeout=0):
        return self.meanwhile()   # here it waits until the player has said something


Kind = enum.Enum("SentenceTypeEnum", "SPEECH NARRATION")


class AssistantMessage:
    """As in Mantella: what the NPC says is a list of sentences, and .text stays empty."""
    def __init__(self, config=None):
        self.text = ""
        self.__sentences = []

    def add_sentence(self, text, kind=Kind.SPEECH):
        self.__sentences.append(types.SimpleNamespace(text=text, sentence_type=kind))


def npc_says(*sentences, note=""):
    m = AssistantMessage()
    if note:
        m.add_sentence(note, Kind.NARRATION)
    for text in sentences:
        m.add_sentence(text)
    return m


class UserMessage:
    def __init__(self, text):
        self.text = text


class Conversation:
    def __init__(self, people=(), near=(), place="Whiterun", messages=()):
        self.__messages = list(messages)
        npcs = [types.SimpleNamespace(name=n, bio=b) for n, b in people]
        crowd = types.SimpleNamespace(get_all_names_w_nearby=lambda player, nearby: ["Aldric", *[c.name for c in npcs], *near], get_non_player_characters=lambda: npcs)
        self.__context = types.SimpleNamespace(npcs_in_conversation=crowd, location=place)
        self.last_sentence_start_time, self.last_sentence_audio_length = time.time(), 0

    def continue_conversation(self):
        return "mantella_player_talk", None

    def __get_mic_prompt(self):
        return "This is a conversation"


ORIGINAL = {c: dict(vars(c)) for c in (Transcriber, Conversation)}


def module(name, **members):
    m = sys.modules[name] = types.ModuleType(name)
    m.__dict__.update(members)


for name in ("src", "src.conversation", "src.stt", "src.llm"):
    module(name)
module("src.conversation.conversation", Conversation=Conversation)
module("src.llm.messages", AssistantMessage=AssistantMessage)
module("src.llm.sentence_content", SentenceTypeEnum=Kind)
module("src.stt.stt", Transcriber=Transcriber)
module("onnxruntime", InferenceSession=object, SessionOptions=object)
said_in_log = []
handler = logging.Handler()
handler.emit = lambda r: said_in_log.append(r.getMessage())
logging.getLogger("Mantella").addHandler(handler)
logging.getLogger("Mantella").setLevel(1)
logging.getLogger("Mantella").propagate = False


def fix():
    """hearing.py, freshly loaded and applied."""
    for c, members in ORIGINAL.items():
        for name, m in members.items():
            if callable(m):
                setattr(c, name, m)
    spec = importlib.util.spec_from_file_location("hearing", FIX)
    h = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(h)
    said_in_log.clear()
    h.apply()
    return h


class Script:
    """A model that writes down the words whose sound it got: words = [(seconds of sound until the word is complete, word)]."""

    def __init__(self, words, takes=0.0, sure=-0.2, comma=-1.0):
        self.words, self.takes, self.sure, self.comma, self.jobs, self.fails = words, takes, sure, comma, [], False
        self.pieces = types.SimpleNamespace(text=" ".join)

    def names(self, groups):
        self.expected = groups

    def write(self, sound, names, draft=(), stop=lambda: False):
        voice = np.flatnonzero(np.abs(sound) > 0.02)
        self.jobs.append((len(sound), list(draft)))
        time.sleep(self.takes)
        if self.fails:
            raise RuntimeError("out of memory")
        spoken = (voice[-1] - voice[0]) / SECOND if len(voice) else 0
        return [w for until, w in self.words if spoken >= until - 0.05], not stop(), self.sure, self.comma


def tone(seconds, loud=0.1):
    return np.full(int(seconds * SECOND), loud, np.float32) * np.where(np.arange(int(seconds * SECOND)) % 2, 1, -1)


def silence(seconds, noise=0.001):
    return tone(seconds, noise)


def hear(stt, *parts, wait=True):
    """The first words that Mantella gets, and how long after the last sound, or None: as from the microphone, only faster."""
    sound = np.concatenate(parts).astype(np.float32)
    voice = np.flatnonzero(np.abs(sound) > 0.005)
    end = (voice[-1] + 1) / SECOND if len(voice) else 0
    stt._transcription_ready.clear()
    for i in range(0, len(sound) - CHUNK + 1, CHUNK):
        clock[0] += CHUNK / SECOND
        with stt._lock:
            stt._process_vad_chunk(sound[i:i + CHUNK], stt.LOOKBACK_CHUNKS * CHUNK, 0)
        ear = getattr(stt, "ear", None)
        if ear and wait:   # here the sound is faster than the model
            until = time.monotonic() + 5
            while not ear.free() and time.monotonic() < until:
                time.sleep(0.001)
        if stt._transcription_ready.is_set():
            return stt._current_transcription, (i + CHUNK) / SECOND - end
    return None


def listener(words, pause=0.25, talk=None, **more):
    h = fix()
    h.folder = lambda folder: None
    stt = Transcriber(types.SimpleNamespace(pause=pause, save_folder="."))
    h.Ear.model = model = Script(words, **more)
    if talk:
        talk._Conversation__get_mic_prompt()
    stt.start_listening()
    stt.waits = True   # for the player's words
    return h, stt, model


SLOW = [(0.4, "I"), (0.8, "was"), (1.0, "looking"), (1.2, "for"), (2.8, "my"), (3.0, "brother.")]
SAID = silence(1), tone(1.2), silence(0.8), tone(1.0), silence(2)   # a pause in the middle of the sentence


def test_a_pause_does_not_cut_you_off():
    for c, members in ORIGINAL.items():
        for name, m in members.items():
            if callable(m):
                setattr(c, name, m)
    before = Transcriber(types.SimpleNamespace(pause=0.25))
    assert hear(before, *SAID)[1] < -1 and len(before.small[0]) < 1.8 * SECOND, "Mantella alone stops at the pause: the stand-in does too"
    h, stt, model = listener(SLOW)
    text, wait = hear(stt, *SAID)
    assert text == "I was looking for my brother." and not stt.small
    assert h.DONE <= wait < h.DONE + 0.1, f"a whole sentence doesn't wait longer: {wait}"


def test_when_it_is_over():
    say = lambda text: [(0, word) for word in text.split()]
    for text, comma, wait in (("Yes.", -1, 0.7), ("I need a room.", -1, 0.9), ("Where is it?", -1, 0.55), ("I need a room.", -7, 0.55), ("", 0, 0.7),
                              ("I think the", -1, 1.2), ("Well,", -1, 1.2), ("What if.", -7, 1.2), ("I know I'm.", -7, 1.2),
                              ("Hello there.", -7, 1.2), ("Hey, Lydia!", -1, 1.2), ("Good morning.", -1, 1.2), ("Hello, are you?", -1, 0.55),
                              ("Hello, I need a room.", -7, 0.55), ("Hide.", -1, 0.7)):
        h, stt, _ = listener(say(text), comma=comma)
        _, took = hear(stt, silence(1), tone(0.5), silence(3))
        assert wait <= took < wait + 0.1, (text, comma, took)
    _, stt, _ = listener([(0, "Yes.")], pause=1.5)
    assert 1.5 <= hear(stt, silence(1), tone(0.5), silence(3))[1] < 1.6, "somebody who chose a longer pause keeps it"
    _, stt, _ = listener([(0, "Yes.")])
    stt._temporary_pause_override = 2.0   # Mantella's Listen action
    assert 2.0 <= hear(stt, silence(1), tone(0.5), silence(3))[1] < 2.1
    _, stt, _ = listener([])
    assert hear(stt, silence(1), tone(0.5), silence(3))[0] == "", "only noise: Mantella gets nothing, as before"


def test_goes_on():
    h = fix()
    for text in ("I was looking for", "And then the", "Well,", "Could you...", "If you.", "I think I'm.", "Is it, um.", 'He said "the.'):
        assert h.goes_on(text) == (text != "If you."), text
    for text in ("Yes.", "Where is it?", "Goodbye, Lydia.", 'He said "no."', "Come here!", "", "What is that?"):
        assert not h.goes_on(text), text
    assert h.once("Well, well hm hm hm hm hm hm hm") == "Well, well hm" and h.once("No, no, no!") == "No, no, no!"
    assert h.once("very, very good") == "very, very good"


def test_first_sounds_and_quiet_voices():
    h, stt, model = listener([(0, "Yes.")])
    soft = tone(0.3, 0.008)   # the "h" of a word, before the detector is sure
    assert hear(stt, silence(1), soft, tone(0.4), silence(1))[0] == "Yes."
    assert model.jobs[-1][0] >= (0.38 + 0.4 + h.LOOK) * SECOND, "it is part of what the model hears"
    # a microphone that is turned down: the voice is as loud as that "h"
    _, stt, _ = listener([(0, "Yes.")])
    assert hear(stt, silence(1, 0.0003), tone(0.5, 0.008), silence(1, 0.0003))[0] == "Yes."
    # and in a loud room nothing is made louder
    assert h.louder(collections.deque([0.008]), silence(0.032, 0.008)).max() < 0.009
    # once it is sure, less is enough: the voice falls at the end
    _, stt, _ = listener([(0, "Yes.")])
    assert 0.7 <= hear(stt, silence(1), tone(0.4, 0.05), tone(1.0, 0.015), silence(2))[1] < 0.8


def test_a_soft_voice_while_the_npc_speaks():
    """The NPC's own voice comes back softly out of the headphones: Mantella stops an NPC as soon as it notices a voice."""
    soft = silence(1, 0.0003), tone(1, 0.008), silence(1, 0.0003)
    talk = Conversation([("Hulda", "")])
    h, stt, _ = listener([(0, "Yes.")], talk=talk)
    stt.waits = False   # Mantella gets the next lines ready
    assert hear(stt, *soft) is None and "Speech detected" not in said_in_log
    assert hear(stt, tone(1), silence(1))[0] == "Yes.", "who speaks up still interrupts it"
    # the game asks for the player's words when the NPC's last line begins, not when it ends
    talk.last_sentence_start_time, talk.last_sentence_audio_length = time.time() + 1, 0.3
    begin = time.monotonic()
    assert talk.continue_conversation() == ("mantella_player_talk", None)
    said_in_log.clear()
    heard = []
    stt.meanwhile = lambda: heard.append((stt.waits, hear(stt, *soft))) or "words"
    assert stt.get_latest_transcription() == "words" and not stt.waits
    assert heard == [(True, None)] and "Speech detected" not in said_in_log and time.monotonic() - begin < 0.3 + h.ECHO, "it is still being said"
    talk.continue_conversation()   # the same line: it isn't said again
    time.sleep(max(0, begin + 0.35 + h.ECHO - time.monotonic()))
    stt.get_latest_transcription()
    assert heard[1][1][0] == "Yes.", "now it is the player, with a microphone that is turned down"
    stt.meanwhile = lambda: 1 / 0   # the conversation ends while it waits
    try:
        stt.get_latest_transcription()
    except ZeroDivisionError:
        pass
    assert not stt.waits


def test_other_people_talk():
    """Somebody else talks all the time, much softer than the player."""
    h, stt, _ = listener([(0, "Yes.")])
    others = tone(6, 0.012)
    text, wait = hear(stt, silence(1), tone(1), others)
    assert text == "Yes." and 2 * h.BRIEF - 6 <= wait < 2 * h.BRIEF - 5.8, f"their time counts half: {wait}"
    # a key or a cough, much louder than the voice, says nothing about the voice
    for bang in (0.03, 0.064):
        _, stt, _ = listener([(0, "Yes.")])
        text, wait = hear(stt, silence(1), tone(0.6), tone(bang, 0.9), tone(4), silence(2))
        assert h.BRIEF <= wait < h.BRIEF + 0.1, f"the voice goes on after it: {wait}"
    # and the next one who speaks may be softer
    _, stt, _ = listener([(0, "Yes.")], sure=0.0)
    hear(stt, silence(1), tone(0.6, 0.9), silence(2))
    assert h.BRIEF <= hear(stt, silence(1), tone(2, 0.03), silence(2))[1] < h.BRIEF + 0.1


def test_whisper_is_a_choice():
    """Another service or language on Mantella's page: from then on the words come from there."""
    for change in ({"stt_service": "whisper"}, {"language": "de"}):
        h, stt, model = listener([(0, "Yes.")])
        stt.__dict__.update(change)
        text, wait = hear(stt, silence(1), tone(0.5), silence(2))
        assert text == "small model." and not model.jobs and wait < 0.35, (change, text, wait)
        assert stt.moonshine_transcribe(tone(1)) == "small model." and not model.jobs


def test_noise_is_not_speech():
    """Music from the loudspeakers: hardly a voice in it, and the model guesses."""
    click = silence(1), tone(0.03), silence(2)
    thanks = [(0, "Thank"), (0, "you.")]
    _, stt, _ = listener(thanks, sure=-1.1)
    assert hear(stt, *click)[0] == "" and "That was probably no voice" in said_in_log
    _, stt, _ = listener(thanks, sure=-1.1)
    assert hear(stt, silence(1), tone(0.9), silence(2))[0] == "Thank you.", "a clear voice counts, however strange the words are"
    _, stt, _ = listener([(0, "Yes.")], sure=-0.1)
    assert hear(stt, silence(1), tone(0.1), silence(2))[0] == "Yes.", "and a short word that the model is sure of"
    for words, heard in ((thanks, ""), ([(0, "Bye.")], "Bye.")):
        _, stt, _ = listener(words, sure=-0.4)
        assert hear(stt, silence(1), tone(0.2), silence(2))[0] == heard, "what it often writes for noise needs more of a voice"
    _, stt, _ = listener(thanks, sure=-1.1)
    hear(stt, silence(1), tone(0.6), silence(2))
    assert hear(stt, *click)[0] == "", "the voice before doesn't count"
    # as measured: what it wrote for the game's music and animals, and what players say (chunks with a clear voice, sureness)
    h = fix()
    for text, voice, sure in (("Fuck you.", 12, -0.43), ("I'm Nilaan Nila", 12, -0.93), ("Oh", 21, -1.03), ("I don't know.", 9, -0.58), ("Thank you for watching!", 19, -0.55), ("Bye.", 5, -0.4),
                              ("I'm going to show you how to do it. I'm going to show you", 33, -0.94), ("I am the one who has the power to change the world.", 42, -1.0)):
        assert not h.believable(text, voice, sure), text
    for text, voice, sure in (("Fuck you.", 18, -0.3), ("I don't know.", 20, -0.3), ("Thank you.", 14, -0.2), ("No, no, no.", 20, -0.1), ("I'm going to Whiterun.", 40, -0.1), ("Bye.", 6, -0.1), ("Nazeem?", 6, -0.8)):
        assert h.believable(text, voice, sure), text


def test_it_writes_along():
    _, stt, model = listener([(i, str(i)) for i in range(1, 7)])
    hear(stt, silence(1), tone(6.1), silence(1))
    assert len(model.jobs) >= 4 and [len(d) for _, d in model.jobs] == sorted(len(d) for _, d in model.jobs), "each look begins with what was written before"
    assert model.jobs[-1][1], "at the end nearly all of it is there already"
    # the model needs longer than the pause: it is waited for, and nothing is lost
    _, stt, model = listener([(0, "Yes.")], takes=0.3)
    assert hear(stt, silence(1), tone(0.5), silence(0.8), wait=False) is None
    time.sleep(0.5)
    assert hear(stt, silence(0.04), wait=False)[0] == "Yes."
    # a new sentence begins without the old words
    _, stt, model = listener([(0, "Yes.")])
    hear(stt, silence(1), tone(0.5), silence(1))
    hear(stt, silence(1), tone(0.5), silence(1))
    assert model.jobs[-1][1] == []


def test_the_small_model_takes_over():
    h, stt, model = listener([(0, "Yes.")])
    model.fails = True
    text, _ = hear(stt, silence(1), tone(0.5), silence(2))
    assert text == "small model." and len(stt.small[-1]) > 0.5 * SECOND and h.Ear.model is None
    assert any("small one" in x for x in said_in_log)
    assert hear(stt, silence(1), tone(0.5), silence(2))[0] == "small model."
    # nothing downloaded yet: Mantella works as without the fix
    h = fix()
    h.folder = lambda folder: None
    stt = Transcriber(types.SimpleNamespace(pause=0.25, save_folder="."))
    stt.start_listening()
    assert hear(stt, silence(1), tone(0.5), silence(2))[0] == "small model."


def test_it_loads_when_it_is_there():
    with tempfile.TemporaryDirectory() as t:
        project, h = Path(t), fix()
        (project / "user").mkdir()
        (project / "user" / "config.ini").write_text(f"[Game]\ngame = Skyrim\nskyrim_mod_folder = {project / 'MO2' / 'mods' / 'Mantella'}\n")
        loaded = []
        h.Model = lambda where, threads: loaded.append((where, threads)) or Script([(0, "Yes.")])
        stt = Transcriber(types.SimpleNamespace(pause=0.25, save_folder=str(project / "user")))
        stt.start_listening()
        time.sleep(0.2)
        assert not loaded and hear(stt, silence(1), tone(0.5), silence(2))[0] == "small model."
        model = project / ".work" / "hearing" / (h.MODEL + ".part")
        model.mkdir(parents=True)
        (model / "streaming_config.json").write_text("{}")
        stt.start_listening()
        time.sleep(0.2)
        assert not loaded, "not before all of it is there"
        model.rename(model.with_suffix(""))
        stt.start_listening()   # the next conversation
        until = time.monotonic() + 5
        while not h.Ear.model and time.monotonic() < until:
            time.sleep(0.01)
        assert loaded == [(project / ".work" / "hearing" / h.MODEL, loaded[0][1])] and 2 <= loaded[0][1] <= 4
        assert hear(stt, silence(1), tone(0.5), silence(2))[0] == "Yes."
        # one that doesn't load is not tried again and again
        h = fix()
        tries = []

        def broken(where, threads):
            tries.append(where)
            raise RuntimeError("not a model")
        h.Model = broken
        stt = Transcriber(types.SimpleNamespace(pause=0.25, save_folder=str(project / "user")))
        for _ in range(3):
            stt.start_listening()
            time.sleep(0.1)
        assert len(tries) == 1 and hear(stt, silence(1), tone(0.5), silence(2))[0] == "small model."
        assert model.is_dir() and not model.with_suffix("").exists(), "the next Play checks its files (mantella_mirror.py)"
    # mantella_mirror.py makes that folder
    text = (Path(__file__).resolve().parents[1] / "mantella_mirror.py").read_text(encoding="utf-8")
    assert f'HEARING_MODEL = "{h.MODEL}"' in text and '".work" / "hearing"' in text


def test_names():
    talk = Conversation([("Eorlund Gray-Mane", "He is the smith of the Skyforge in Whiterun and likes Kodlak Whitemane, the leader of the Companions.")], ["Vignar Gray-Mane", "Whiterun Guard"],
                        "Skyforge", [npc_says("Speak to Farengar's friend Irileth first.", "Then come back to Jarl Balgruuf.", note="Aldric now says I met the smith Duffing, for me"),
                                     UserMessage("I met Bob in Paris.")])
    h, stt, model = listener([(0, "Yes.")], talk=talk)
    hear(stt, silence(1), tone(0.5), silence(1))
    names = [set(words) for words, bonus in model.expected]
    bonus = [b for _, b in model.expected]
    everybody = set().union(*names)
    assert {"Eorlund Gray-Mane", "Eorlund", "Gray-Mane", "Vignar Gray-Mane", "Vignar", "Skyforge", "Aldric", "Whiterun"} <= everybody
    assert {"Kodlak Whitemane", "Farengar", "Irileth", "Balgruuf"} <= everybody, everybody
    assert not everybody & {"Speak", "Then", "He", "Paris", "Bob", "Duffing"}, "no first words of a sentence, and nothing out of the player's own words: they may be misheard"
    assert bonus[0] > bonus[1] > bonus[2] and "Eorlund" in names[0]
    assert {"Vignar", "Irileth", "Balgruuf"} <= names[1] and "Kodlak Whitemane" in names[2], "you are likely to ask about somebody the NPC has just named"
    # a talk that ends at this moment is no reason to hear nothing
    talk._Conversation__context = None
    assert hear(stt, silence(1), tone(0.5), silence(1))[0] == "Yes."


def test_a_name_that_leads_it_astray():
    for astray in ("Ysolda: Ysolda: Ysolda: Yso", "Ysolda: Well met.", "Well Ysolda Ysolda Ysolda Ysolda"):
        h, stt, model = listener([(0, "Well"), (0, "met.")], talk=Conversation([("Ysolda", "")]))
        write = model.write
        model.write = lambda sound, names, draft=(), stop=lambda: False: write(sound, names, draft, stop) if not names else ([astray], True, -0.2, -1.0)
        assert hear(stt, silence(1), tone(0.5), silence(2))[0] == "Well met.", "it is written down again, without names"
    h = fix()
    assert not any(h.ASTRAY.search(t) for t in ("No, no! Wait.", "Hello, Ysolda. How are you?", "What time is it? It's 10:30.", "Come here, Gray-Mane."))


class Pretend:
    """The six parts of the model. What it hears is given: for each place in the sentence the scores of some word pieces."""

    STEP = 1280

    def __init__(self, h, scores):
        self.scores, self.fed = scores, []
        self.shape = {"depth": 1, "nheads": 1, "head_dim": 1, "bos_id": 1, "eos_id": 2}
        self.start, self.cache, self.comma = {}, {}, 0
        self.front = self.encoder = self.adapter = types.SimpleNamespace(run=lambda *a: [np.zeros((1, 50, 1))])
        self.cross = types.SimpleNamespace(run=lambda *a: (0, 0))
        self.decoder = types.SimpleNamespace(run=self.decode)

    def decode(self, _, given):
        tokens, k = given["token"][0], given["k_self"]
        before = k.shape[3]
        self.fed.append(len(tokens))
        out = np.full((1, len(tokens), 9), -9.0)
        for i in range(len(tokens)):
            for t, s in self.scores[min(before + i, len(self.scores) - 1)].items():
                out[0, i, t] = s
        k = np.zeros((1, 1, 1, before + len(tokens), 1))
        return out, k, k


def test_writing():
    h = fix()
    sound = np.zeros(SECOND * 2, np.float32)
    none = h.Names([])
    #         good            I             sold      her                         end
    heard = [{3: 5.0}, {4: 5.0, 7: 3.0}, {5: 4.0, 8: 3.5}, {6: 4.0, 2: 1.0}, {2: 5.0}]

    def write(names, draft=()):
        p = Pretend(h, heard)
        tokens, whole, sure, comma = h.Model.write(p, sound, names, draft)
        assert -0.01 < sure < 0, f"how sure it is of its first word, without the bonus of the names: {sure}"
        assert -14 < comma < -13, f"and how likely a comma was instead of the last one: {comma}"
        return (tokens, whole), p.fed
    assert write(none) == (([3, 4, 5, 6], True), [1, 1, 1, 1, 1])
    assert write(none, [3, 4, 5, 6]) == (([3, 4, 5, 6], True), [5]), "a right draft: one look"
    assert write(none, [3, 4]) == (([3, 4, 5, 6], True), [3, 1, 1])
    assert write(none, [3, 7, 5, 6])[0] == ([3, 4, 5, 6], True), "a wrong one changes nothing"
    # a name that sounds nearly like it: "Ysolda" = 7 8. The sound decides, and the bonus only when it is close
    assert write(h.Names([([[7, 8]], 3.0)]))[0][0][:3] == [3, 7, 8]
    assert write(h.Names([([[7, 8]], 1.0)]))[0][0] == [3, 4, 5, 6]
    assert write(h.Names([([[8, 7]], 3.0)]))[0][0][:2] == [3, 4], "nobody said that"
    assert write(h.Names([([[7, 8]], 3.0)]), [3, 4, 5, 6])[0][0][:3] == [3, 7, 8], "also against the draft"
    p = Pretend(h, [{3: 5.0}])
    assert len(h.Model.write(p, sound, none)[0]) == 13, "a model that repeats itself stops"
    stopped = []
    assert h.Model.write(Pretend(h, heard), sound, none, [3], lambda: stopped.append(1) or len(stopped) > 1)[:2] == ([3], False)


def test_word_pieces():
    h = fix()
    with tempfile.TemporaryDirectory() as t:
        pieces = [b"<unk>", b"<s>", b"</s>", *[bytes([i]) for i in range(256)], *[x.encode() for x in ("\u2581", "h", "e", "l", "o", "he", "ll", "hell", "\u2581hell")], b"x" * 130]
        data = b"".join((bytes([len(p)]) if len(p) < 128 else bytes([128 + len(p) % 128, len(p) // 128])) + p for p in pieces)
        (Path(t) / "tokenizer.bin").write_bytes(data)
        p = h.Pieces(Path(t) / "tokenizer.bin")
    assert p.pieces == pieces
    assert [p.pieces[i].decode() for i in p.split(" hello")] == ["\u2581hell", "o"]
    assert p.text([1, *p.split(" hello"), *p.split("\u00e9!"), 2]) == "hello\u00e9!"


if __name__ == "__main__":
    for test, run in list(globals().items()):
        if test.startswith("test_"):
            run()
            print("ok  ", test)
