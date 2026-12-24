"""NPCs understand you better, and let you finish. Written for Mantella 0.14.

- A larger speech recognition model, Moonshine Medium Streaming (2026, MIT licence), takes the place of Moonshine Tiny once
  tools/mantella_mirror.py has downloaded it into the project's .work folder. Until then, or if it doesn't work, Tiny goes on
- It is told which names to expect: who is in the talk and near, the place, the names an NPC has just said or knows, and the
  cities, peoples and gods of Skyrim. A name gets a bonus piece by piece while the sound is written down, so it is only
  written when the sound fits it
- Mantella took every pause of a quarter of a second for the end, and closed the microphone: the rest of the sentence was
  lost. Now it writes down what there is at each pause, and waits longer if that is no whole sentence. That costs about 0.3
  seconds before each answer. It would be more if it didn't write along while you speak, and end questions and what is surely
  over sooner than the rest
- Other people who talk softly in the background don't keep it waiting: a voice much softer than yours counts half as silence
- The first sound of a word is kept: 0.4 seconds from before the moment in which a voice was noticed, not 0.16
- A quiet microphone is made louder for the voice detector, which missed one in six short words there. Not while an NPC speaks:
  its own voice comes back softly out of the headphones, and any voice stops it
- Music, animals and crowds from loudspeakers make the larger model write "Thank you." now and then. If there was hardly a
  voice in the sound and the model isn't sure of its first word, nothing was said
- Whoever chooses Whisper or another language on Mantella's page gets that, without any of this
"""
import contextlib
import json
import logging
import math
import os
import re
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np
import onnxruntime
from src.conversation.conversation import Conversation
from src.llm.messages import AssistantMessage
from src.llm.sentence_content import SentenceTypeEnum
from src.stt.stt import Transcriber

MODEL = "moonshine-medium-streaming-en-26_11_07"   # the folder in .work/hearing: mantella_mirror.py makes it when all of it is there
RATE, CHUNK = 16000, 512   # Mantella's sound: 32 ms at a time
LOOKBACK = 12              # chunks from before the voice was noticed
LOOK = 0.2                 # seconds of silence after which it writes down what there is
# Seconds of silence that end what you say: a question or what is surely over, one or two words, any other whole sentence, and one that goes on
OVER, BRIEF, DONE, OPEN = 0.55, 0.7, 0.9, 1.2
# Only a greeting: the question often comes after a breath. As long as for a sentence that goes on
GREETING = re.compile(r"\W*(hello|hi|hey|greetings|excuse me|pardon me|well met|good (morning|day|afternoon|evening))\b(\W+[\w'\u2019-]+){0,2}[^\w?]*", re.I)
COMMA = -4.5               # it is surely over if a comma in the place of its last mark is less likely than this (a logarithm)
ALONG = 1.5                # while you speak: write along after so many more seconds
FLOOR, LOUDER = 0.0016, 8  # a room quieter than this is made louder for the voice detector, so many times at most
ECHO = 0.4                 # seconds after an NPC's line in which its voice may still come out of the headphones
SILENT, HALF = 0.05, 0.5   # the detector is sure of silence below this. Between that and a voice, time counts half: it may be a word in noise
SOFT = 10 ** (-16 / 20)    # the same for a voice so much softer than the player's: other people talk, or it dies away
SURE = 1.0                 # log(1 + chunks with a clear voice) + log(how likely the first word piece is): less than this is noise
MADE_UP = [(re.compile(rf"\W*({words})\W*", re.I | re.S), sure) for words, sure in (   # what it likes to write for noise, which has to be surer
    (r"thank you for watching|i'm (not )?(going to|a good man)\b.*|i am the one who\b.*", 3.2),
    (r"you|(thank|fuck) you|fuck|oh|i don't know|i'm sorry|i'm not alone|(i'm )?(?P<name>\w{3,})\w*(\W+(?P=name)\w*)+", 2.2),   # the last one: a name again and again
    (r"bye", 1.5))]
TALK, HERE, WORLD, BYE = 5.0, 3.0, 2.0, 2.0   # the bonus for who is in the talk, for names that are near or were just said, for those of Skyrim, and for a goodbye
SAID, KNOWN = 12, 40       # names out of what an NPC has just said, and out of its life story, at most
LORE = """Skyrim, Tamriel, Whiterun, Riverwood, Solitude, Windhelm, Riften, Markarth, Falkreath, Dawnstar, Winterhold, Morthal, Helgen, Ivarstead,
Rorikstead, Karthwasten, Dragon Bridge, High Hrothgar, Haafingar, Eastmarch, Hjaalmarch, Dragonsreach, Jorrvaskr, Bleak Falls Barrow, Blackreach,
Sovngarde, Cyrodiil, Morrowind, Hammerfell, High Rock, Elsweyr, Black Marsh, Solstheim, Stormcloak, Stormcloaks, Thalmor, Talos, Ulfric, Tullius,
Greybeards, Dragonborn, Alduin, Jarl, Thane, housecarl, draugr, Falmer, Dwemer, Khajiit, Argonian, Nord, Nords, Breton, Redguard, Altmer, Bosmer, Dunmer,
Imperial, Orsimer, Forsworn, septims, skooma, Daedra, Divines, Arkay, Mara, Dibella, Kynareth, Akatosh, Stendarr, Zenithar, Azura, Hircine, skeever,
horker, mudcrab, frostbite spider""".replace("\n", " ").split(", ")
SMALL = set("the of and a an in to for with from".split())
# Fewer than one in fifty of these words end a sentence in the game's own lines
GOES_ON = set("""the to i a an of and but or so if when while as than because until my your our his their its some any every these those such we they
she he who how was were been has would could should may might at only just very it's that's there's he's she's what's let's um uh er hmm""".split())

log = logging.getLogger("Mantella")


class Names:
    """The names to expect, as a tree of the model's word pieces: each piece that goes on with one gets a bonus."""

    def __init__(self, groups):
        self.nodes, self.depth, self.bonus = [{}], [0], [0.0]
        for words, bonus in groups:
            for pieces in words:
                n = 0
                for t in pieces:
                    if t not in self.nodes[n]:
                        self.nodes[n][t] = len(self.nodes)
                        self.nodes.append({})
                        self.depth.append(self.depth[n] + 1)
                        self.bonus.append(0.0)
                    n = self.nodes[n][t]
                    self.bonus[n] = max(self.bonus[n], bonus)
        self.active = [0]

    def add_to(self, scores) -> None:
        best = {}
        for n in self.active:
            deeper = 1 + math.log(self.depth[n] + 1)
            for t, m in self.nodes[n].items():
                best[t] = max(best.get(t, 0), self.bonus[m] * deeper)
        for t, b in best.items():
            scores[t] += b

    def wrote(self, t: int) -> None:
        self.active = [0] + [self.nodes[n][t] for n in self.active if t in self.nodes[n]]


class Pieces:
    """The model's 32768 word pieces (tokenizer.bin)."""

    def __init__(self, path: Path):
        data = path.read_bytes()
        at, self.pieces = 0, []
        while at < len(data):
            n = data[at]
            at += 1
            if n >= 128:
                n = data[at] * 128 + n - 128
                at += 1
            self.pieces.append(data[at:at + n])
            at += n
        self.bytes = next(i for i in range(len(self.pieces) - 256) if all(self.pieces[i + k] == bytes([k]) for k in (0, 1, 2, 65, 255)))
        self.ids = {}
        for i in range(self.bytes + 256, len(self.pieces)):
            self.ids.setdefault(self.pieces[i], i)
        self.known = {}

    def split(self, text: str) -> list[int]:
        if text not in self.known:
            parts = [c.encode() for c in text.replace(" ", "\u2581")]
            while pairs := [(self.ids[a + b], i) for i, (a, b) in enumerate(zip(parts, parts[1:])) if a + b in self.ids]:
                i = min(pairs)[1]
                parts[i:i + 2] = [parts[i] + parts[i + 1]]
            self.known[text] = [t for p in parts for t in ([self.ids[p]] if p in self.ids else [self.bytes + c for c in p])]
        return self.known[text]

    def text(self, tokens) -> str:
        parts = [self.pieces[t] for t in tokens]
        return b"".join(p for p in parts if not (len(p) > 2 and p[:1] == b"<" and p[-1:] == b">")).decode("utf-8", "replace").replace("\u2581", " ").strip()


class Model:
    """Moonshine's streaming models. Follows core/moonshine-streaming-model.cpp in Moonshine's own code (MIT)."""

    STEP = 1280   # samples: the model takes its sound in pieces of 80 ms

    def __init__(self, folder: Path, threads: int):
        self.shape = json.loads((folder / "streaming_config.json").read_text())
        how = onnxruntime.SessionOptions()
        how.intra_op_num_threads, how.inter_op_num_threads = threads, 1
        how.add_session_config_entry("session.intra_op.allow_spinning", "0")   # the game needs the processor more
        self.front, weights, self.encoder, self.adapter, self.cross, self.decoder = (
            onnxruntime.InferenceSession(str(folder / f"{n}.ort"), how, providers=["CPUExecutionProvider"])
            for n in ("frontend.model", "frontend.weights", "encoder", "adapter", "cross_kv", "decoder_kv"))
        self.start = dict(zip([o.name for o in weights.get_outputs()], weights.run(None, {})))
        for name, size in self.shape["frontend_state_shapes"].items():
            self.start[name] = np.zeros(size, np.int64 if name in ("sample_len", "frame_count") else np.float32)
        self.cache = {i.name: np.zeros(i.shape, np.float32) for i in self.encoder.get_inputs()[1:]}
        self.pieces = Pieces(folder / "tokenizer.bin")
        self.comma = self.pieces.split(",")[-1]

    def names(self, groups) -> Names:
        """groups: (words, bonus). A name can come first in a sentence or after a space."""
        return Names([([self.pieces.split(before + w) for w in words for before in ("", " ")], bonus) for words, bonus in groups])

    def write(self, sound: np.ndarray, names: Names, draft=(), stop=lambda: False) -> tuple[list[int], bool, float, float]:
        """What is said in it, in word pieces, whether that is all of it (stop() can end it early), how sure it is of
        the beginning (the logarithm of the best probability), and how likely a comma was in the place of the last piece.

        draft: what was written for a shorter part of the same sound. It is checked in one go, which takes far less time."""
        sound = np.pad(sound, (0, -len(sound) % self.STEP)).astype(np.float32)
        heard = self.front.run(None, {"audio_chunk": sound[None], **self.start})[0]
        if stop():
            return list(draft), False, 0.0, 0.0
        heard = self.encoder.run(["encoded"], {"features": heard, **self.cache})[0]
        if stop():
            return list(draft), False, 0.0, 0.0
        heard = self.adapter.run(None, {"encoded": heard, "pos_offset": np.zeros(1, np.int64)})[0]
        k, v = self.cross.run(None, {"memory": heard})
        c = self.shape
        own_k = own_v = np.zeros((c["depth"], 1, c["nheads"], 0, c["head_dim"]), np.float32)
        most = math.ceil(len(sound) / RATE * 6.5)   # nobody speaks faster: if it repeats itself, it stops there
        names.active, out, first, last, new = [0], [], None, None, [c["bos_id"], *list(draft)[:most]]
        logarithm = lambda s, x: float(x - s.max() - np.log(np.exp(s - s.max()).sum()))   # of a probability, before the names get their bonus
        while True:
            scores, own_k, own_v = self.decoder.run(["logits", "out_k_self", "out_v_self"], {
                "token": np.array([new], np.int64), "k_self": own_k, "v_self": own_v, "out_k_cross": k, "out_v_cross": v})
            for i, s in enumerate(scores[0]):
                if first is None:
                    first = logarithm(s, s.max())
                plain, s = s, s.copy()
                names.add_to(s)
                t = int(s.argmax())
                if t == c["eos_id"] or len(out) >= most:
                    return out, True, first, logarithm(last, last[self.comma]) if out else 0.0
                out.append(t)
                last = plain
                names.wrote(t)
                if i + 1 < len(new) and new[i + 1] != t:   # the draft was wrong from here on
                    keep = own_k.shape[3] - len(new) + i + 1
                    own_k, own_v = own_k[:, :, :, :keep], own_v[:, :, :, :keep]
                    break
            if stop():
                return out, False, first, 0.0
            new = [t]


def capitals(text: str) -> list[str]:
    """Names in a text: words with a capital letter that don't begin a sentence."""
    found = re.findall(r"(?<=[a-z,;:] )[A-Z][\w'\u2019-]+(?: (?:of |the )*[A-Z][\w'\u2019-]+)*", text)
    return list(dict.fromkeys(re.sub(r"['\u2019]s?$", "", f) for f in found if f != "I" and not f.startswith(("I'", "I\u2019"))))


def around(talk) -> tuple[list[str], list[str], list[str]]:
    """The names of the NPCs in the talk, those that are near or that an NPC has just said, and those that the NPCs know."""
    def parts(names):   # "Eorlund Gray-Mane" is also Eorlund
        names = [n for n in names if n]
        return list(dict.fromkeys(names + [w for n in names for w in n.split() if len(w) > 3 and w.lower() not in SMALL]))
    context = talk._Conversation__context
    people = context.npcs_in_conversation
    npcs = people.get_non_player_characters()
    here = [*people.get_all_names_w_nearby(True, True), context.location]
    # what was said aloud: the note before it holds the player's own words, which may be misheard
    said = [s.text for m in list(talk._Conversation__messages)[-6:] if isinstance(m, AssistantMessage)
            for s in m._AssistantMessage__sentences if s.sentence_type == SentenceTypeEnum.SPEECH]
    here = parts([*here, *[n for t in reversed(said) for n in capitals(t)][:SAID]])
    known = [n for c in npcs for n in capitals(c.bio or "")]
    return parts([c.name for c in npcs]), here, [n for n in dict.fromkeys(known) if n not in here][:KNOWN]


def goes_on(text: str) -> bool:
    """Is it likely that there is more to come?"""
    text = text.lower().replace("\u2019", "'").rstrip("'\" ")
    last = re.search(r"([\w']+)\W*$", text)
    return bool(last) and (text[-1] not in ".?!" or text.endswith("..") or last[1] in GOES_ON or bool(re.search("'(m|re|ll|ve)$", last[1])))


def patience(text: str, comma: float) -> float:
    """How many seconds of silence end it."""
    if goes_on(text) or GREETING.fullmatch(text):
        return OPEN
    if len(text.split()) <= 2:
        return BRIEF
    return OVER if comma < COMMA or text.rstrip("'\" ")[-1:] in "?!" else DONE


ASTRAY = re.compile(r"\b(\w[\w' -]{0,40}?)(?:[ ,.:!?]+\1\b){2}|^\W*\w[\w' -]{0,40}:", re.I)   # "Ysolda: Ysolda: Ysolda", or "Ysolda: Well met"


def believable(text: str, voice: float, sure: float) -> bool:
    """Has somebody said this? voice: chunks with a clear voice, sure: how sure the model is of its first word."""
    return math.log1p(voice) + sure >= next((s for words, s in MADE_UP if words.fullmatch(text)), SURE)


def once(text: str) -> str:
    """The model can hang on a word: "Well, well hm hm hm hm hm hm"."""
    return re.sub(r"\b(\w[\w' ]{0,40}?)(?:[ ,.!]+\1\b){3,}", r"\1", text)


class Ear:
    """Writes down what one Transcriber hears, on a thread of its own: listening goes on meanwhile."""

    model = None
    loading = threading.Lock()
    talk = None   # the conversation that listens
    line = 0      # when Mantella sent off the NPC's last line, and until when the NPC says it
    speaks_until = 0

    def __init__(self):
        self.turn = threading.Condition()
        self.job = None       # sound that waits to be written down, with its number
        self.busy = False
        self.number = 0       # of the last job
        self.sentence = 0
        self.done = 0, "", 0.0, 0.0   # the number of the last job that was finished, its text, and what else Model.write says
        self.draft = []
        threading.Thread(target=self.work, name="hearing", daemon=True).start()

    def ask(self, sound: np.ndarray) -> int:
        with self.turn:
            self.number += 1
            self.job = self.number, sound
            self.turn.notify_all()
            return self.number

    def forget(self) -> None:
        """What was said is over: the next sound is another sentence."""
        with self.turn:
            self.number += 1
            self.sentence += 1
            self.job, self.draft = None, []

    def free(self) -> bool:
        return not self.busy and not self.job

    def names(self) -> Names:
        talk, here, known = [], [], []
        try:
            if Ear.talk:
                talk, here, known = around(Ear.talk)
        except Exception as e:   # the talk changes at this moment
            log.debug(f"No names for the speech recognition: {e}")
        return self.model.names(((talk, TALK), (here, HERE), (known, WORLD), (LORE, WORLD), (("goodbye", "Goodbye", "Bye"), BYE)))

    def work(self) -> None:
        while True:
            with self.turn:
                self.busy = False
                self.turn.wait_for(lambda: self.job)
                (number, sound), self.job, self.busy = self.job, None, True
                draft, sentence = self.draft, self.sentence
            begin, text, sure, comma = time.monotonic(), "", 0.0, 0.0
            try:
                tokens, whole, sure, comma = self.model.write(sound, self.names(), draft, lambda: self.number != number)
                text = self.model.pieces.text(tokens)
                if whole and ASTRAY.search(text):   # one line in 500: a name leads it round in circles
                    tokens, whole, sure, comma = self.model.write(sound, self.model.names([]), (), lambda: self.number != number)
                    text = self.model.pieces.text(tokens)
                text = once(text)
            except Exception as e:
                log.error("The larger speech recognition model stopped working: Mantella goes on with the small one", exc_info=e)
                Ear.model, tokens, whole = None, [], True
            with self.turn:
                if sentence == self.sentence:
                    self.draft = tokens
                if whole and number == self.number:
                    self.done = number, text, sure, comma
                    self.turn.notify_all()
            log.debug(f"{len(sound) / RATE:.1f} s of speech written down in {time.monotonic() - begin:.2f} s")

    def now(self, sound: np.ndarray) -> str:
        """Write it down and wait for it."""
        number = self.ask(sound)
        with self.turn:
            self.turn.wait_for(lambda: self.done[0] == number or self.number != number, 30)
            return self.done[1] if self.done[0] == number else ""


def folder(stt_folder: str) -> Path | None:
    """Where mantella_mirror.py puts the model. Mantella's settings say where the project is."""
    try:
        text = (Path(stt_folder) / "config.ini").read_text(encoding="utf-8", errors="replace")
        mod = re.search(r"^skyrim_mod_folder\s*=\s*(\S.*?)\s*$", text, re.M)
        found = Path(mod[1]).parents[2] / ".work" / "hearing" / MODEL
        return found if (found / "streaming_config.json").exists() else None
    except (OSError, IndexError, TypeError):
        return None


def load(where: Path) -> None:
    if Ear.model or not Ear.loading.acquire(blocking=False):
        return
    try:
        begin = time.monotonic()
        model = Model(where, max(2, min(4, (os.cpu_count() or 8) // 4)))
        model.write(np.zeros(RATE, np.float32), model.names([(LORE, WORLD)]))   # the first time is the slow one
        Ear.model = model
        log.info(f"Speech recognition: {MODEL}, loaded in {time.monotonic() - begin:.1f} s")
    except Exception as e:
        log.error("The larger speech recognition model doesn't load: Mantella goes on with the small one", exc_info=e)
        failed.add(where)
        with contextlib.suppress(OSError):   # to the name of a download that isn't finished: the next Play checks every file of it
            where.rename(where.with_name(where.name + ".part"))
    finally:
        Ear.loading.release()


failed = set()


def louder(room: deque, chunk: np.ndarray) -> np.ndarray:
    """The sound for the voice detector: a quiet microphone in a quiet room is made louder. room: how loud the last three seconds were."""
    floor = sorted(room)[len(room) // 10]
    return np.clip(chunk * min(LOUDER, max(1.0, FLOOR / max(floor, 1e-6))), -1, 1).astype(np.float32)


def apply() -> None:
    made, start, process, reset = Transcriber.__init__, Transcriber.start_listening, Transcriber._process_vad_chunk, Transcriber._reset_state
    small, prompt = Transcriber.moonshine_transcribe, Conversation._Conversation__get_mic_prompt
    latest, go_on = Transcriber.get_latest_transcription, Conversation.continue_conversation
    _ = Transcriber._finalize_transcription, Transcriber.ensure_sentence_ending, onnxruntime.InferenceSession, AssistantMessage()._AssistantMessage__sentences

    def init(self, config, *args, **kwargs):
        self.ear, self.settings_folder = Ear(), config.save_folder
        self.room = deque(maxlen=94)   # how loud the last three seconds were
        self.quiet, self.asked, self.pause = 0, 0, 0   # chunks since the last voice, samples at the last look, number of the look at this pause
        self.clear = 0         # chunks with a clear voice
        self.loudest = []      # how loud the three loudest of them were
        self.waits = False     # Mantella waits for the player's words
        made(self, config, *args, **kwargs)
        get_ready(self)

    def ours(self) -> bool:
        """Not if the player has chosen Whisper or another language on Mantella's page."""
        return self.stt_service == "moonshine" and self.language == "en"

    def get_ready(self):
        if ours(self) and not Ear.model:
            where = folder(self.settings_folder)
            if where and where not in failed:
                threading.Thread(target=load, args=(where,), daemon=True).start()

    def start_listening(self, *args, **kwargs):
        get_ready(self)   # the download may have finished since the last talk
        return start(self, *args, **kwargs)

    def get_mic_prompt(self):
        Ear.talk = self
        return prompt(self)

    def continue_conversation(self):
        """The game asks for the next line as soon as the last one begins, and for the player's words while it is still being said."""
        if self.last_sentence_start_time != Ear.line:
            Ear.line, Ear.speaks_until = self.last_sentence_start_time, time.monotonic() + self.last_sentence_audio_length
        return go_on(self)

    def get_latest_transcription(self, *args, **kwargs):
        self.waits = True
        try:
            return latest(self, *args, **kwargs)
        finally:
            self.waits = False

    def moonshine_transcribe(self, audio):
        if Ear.model and ours(self):
            text = self.ensure_sentence_ending(self.ear.now(audio))
            if text or Ear.model:
                return text
        return small(self, audio)

    def _reset_state(self):
        reset(self)
        self.ear.forget()
        self.quiet = self.asked = self.pause = self.clear = 0
        self.loudest = []

    def _process_vad_chunk(self, chunk, lookback_size, chunk_count):
        """As Mantella's own, but a pause ends what you say only if that is a whole sentence, or if it is long."""
        lookback_size = LOOKBACK * CHUNK
        if self.proactive_mic_mode or not Ear.model or not ours(self):
            return process(self, chunk, lookback_size, chunk_count)
        self._audio_buffer = np.concatenate((self._audio_buffer, chunk))
        if not self._speech_detected:
            self._audio_buffer = self._audio_buffer[-lookback_size:]
        loud = float(np.sqrt(np.mean(chunk ** 2)))
        self.room.append(loud)
        # while an NPC speaks its own voice may come back softly out of the headphones, and any voice stops it
        alone = self.waits and time.monotonic() > Ear.speaks_until + ECHO
        voice = self.vad.process(louder(self.room, chunk) if alone else chunk)
        if voice > 0.5:
            self.clear += 1
            self.loudest = sorted([*self.loudest, loud])[-3:]
        soft = self.loudest and loud < SOFT * self.loudest[0]   # the third loudest: the first may be a key or a cough
        # as the makers of the detector advise: once somebody speaks, less is enough
        if voice > (max(0.1, self.audio_threshold - 0.15) if self._speech_detected else self.audio_threshold) and not soft:
            if not self._speech_detected:
                log.log(self.loglevel, "Speech detected")
                self._speech_detected = True
            self.quiet = self.pause = 0
        elif self._speech_detected:
            self.quiet += 1 if voice < SILENT else HALF
        if not self._speech_detected:
            return chunk_count
        silence, length = self.quiet * CHUNK / RATE, len(self._audio_buffer)
        if silence >= LOOK and not self.pause:
            self.pause, self.asked = self.ear.ask(self._audio_buffer), length
        elif not self.pause and length - self.asked > ALONG * RATE and self.ear.free():
            self.ear.ask(self._audio_buffer)
            self.asked = length
        number, text, sure, comma = self.ear.done
        if length > self.listen_timeout * RATE:
            log.warning(f"Listen timeout of {self.listen_timeout} seconds reached. Processing mic input...")
            self._finalize_transcription()
        elif self.pause and number == self.pause:
            enough = self._temporary_pause_override or max(self.pause_threshold, patience(text, comma))
            if silence >= enough:
                log.log(self.loglevel, "Speech ended")
                if text and not believable(text, self.clear, sure):
                    log.log(self.loglevel, "That was probably no voice")
                    text = ""
                self._current_transcription = self.ensure_sentence_ending(text)
                self._finalize_transcription(transcribe=False)
        return chunk_count + 1

    Transcriber.__init__ = init
    Transcriber.start_listening = start_listening
    Transcriber.get_latest_transcription = get_latest_transcription
    Transcriber.moonshine_transcribe = moonshine_transcribe
    Transcriber._reset_state = _reset_state
    Transcriber._process_vad_chunk = _process_vad_chunk
    Conversation._Conversation__get_mic_prompt = get_mic_prompt
    Conversation.continue_conversation = continue_conversation
