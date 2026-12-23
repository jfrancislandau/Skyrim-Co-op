"""Offline test of the co-op fixes inside Mantella.exe (modlist/patches/mantella/coop_mantella):
python -I tools/tests/test_mantella_patches.py [folder with MO2]

Runs them against small stand-ins for uvicorn, FastAPI and Mantella's Conversation, Transcriber and request handler,
which block and keep the microphone open the way Mantella 0.14's do, and for what reads and writes its config.ini and
talks to the language model. With Mantella installed it also checks that the
recipe's text to patch is there. Whether the real exe loads and obeys them: tools/tests/mantella_exe_test.py.
"""
from __future__ import annotations

import asyncio
import configparser
import json
import logging
import re
import shutil
import sys
import tempfile
import threading
import time
import types
from pathlib import Path

sys.dont_write_bytecode = True   # the release ships modlist/patches as it is
PROJECT = Path(__file__).resolve().parents[2]
PATCHES = PROJECT / "modlist" / "patches" / "mantella"


def module(name: str, **members):
    m = types.ModuleType(name)
    m.__dict__.update(members)
    sys.modules[name] = m
    return m


class Route:
    def __init__(self, path, endpoint):
        self.path, self.endpoint = path, endpoint


class FastAPI:
    def __init__(self):
        self.router = types.SimpleNamespace(routes=[])

    def post(self, path):
        return lambda f: self.router.routes.append(Route(path, f)) or f


class Transcriber:
    def __init__(self):
        self._transcription_ready, self._current_transcription, self._speech_detected = threading.Event(), "", False
        self.is_listening = False

    @property
    def has_player_spoken(self):
        return self._speech_detected

    def start_listening(self):
        self.is_listening = True

    def stop_listening(self):
        self.is_listening = self._speech_detected = False

    def hear(self, words):   # what the microphone's own thread does
        self._current_transcription = words
        self._transcription_ready.set()

    def get_latest_transcription(self):
        self._transcription_ready.wait(timeout=None)
        self._transcription_ready.clear()
        words, self._current_transcription = self._current_transcription, ""
        return words


class Context:
    """The part of context.py and conversation.py that collects what happens in the game until you say something."""

    def __init__(self):
        self.pending, self.near = [], set()

    def update_context(self, nearby, happened):
        if nearby and set(nearby) != self.near:
            self.pending.append("Characters nearby (from nearest to furthest): " + ", ".join(nearby))
            self.near = set(nearby)
        self.pending.extend(happened)

    def get_context_ingame_events(self):
        return self.pending


class UserMessage:
    def __init__(self, config, text, *events):
        self.text, self.is_system_generated_message = text, False
        self.__ingame_events = list(events)

    def get_ingame_events_text(self):
        return "".join(f"({e})\n" for e in self.__ingame_events)

    def get_formatted_content(self):
        return self.get_ingame_events_text() + self.text


class AssistantMessage(UserMessage):
    pass


class message_thread:
    def __init__(self, config, prompt=None):
        self.__messages = [UserMessage(config, prompt)] if prompt else []

    def __getitem__(self, i):
        return self.__messages[i]

    def add_message(self, m):
        self.__messages.append(m)

    def get_last_message(self):
        return self.__messages[-1]

    def get_openai_messages(self):
        return message_thread.transform_to_openai_messages(self.__messages)

    @staticmethod
    def transform_to_openai_messages(messages):
        return [{"role": "user", "content": m.get_formatted_content()} for m in messages]

    @staticmethod
    def transform_to_dict_representation(messages):
        return "".join(m.get_formatted_content() for m in messages)

    transform_to_text = transform_to_dict_representation


class ClientBase:
    """The language model. model(what it reads last) is its answer; like Ollama it stops before the end of "not for me)"."""
    stops = True
    model = staticmethod(lambda said: f"(Aldric now says {said}, for me) Aye.")
    judge = staticmethod(lambda said: "npc")
    read, streams, asked, thinks = [], 0, 0, 0   # thinks: seconds before it answers the question about a goodbye

    async def streaming_call(self, messages, is_multi_npc, tools=None):
        ClientBase.streams += 1
        try:
            ClientBase.read = [m["content"] for m in messages.get_openai_messages()]
            ClientBase.asked += 1
            answer = ClientBase.model(ClientBase.read[-1])
            if "npc" in ClientBase.read[0]:   # the question about a goodbye
                ClientBase.question = ClientBase.read
                await asyncio.sleep(ClientBase.thinks)
                answer = ClientBase.judge(ClientBase.read[-1])
            if ClientBase.stops:
                answer = re.split(r"ot for (?:me|us)\)", answer)[0]
            for word in re.findall(r"\S+\s*", answer):
                yield "content", word
        finally:
            ClientBase.streams -= 1


class ChatManager:
    end_conversation_requested = False

    def set_end_conversation_requested(self):
        self.end_conversation_requested = True

    def clear_end_conversation_requested(self):
        self.end_conversation_requested = False


class Conversation:
    def __init__(self, stt, events, output_manager=None):
        self.stt, self.events, self.context, self.output_manager = stt, events, Context(), output_manager or ChatManager()
        self.__messages, self.__end_conversation_keywords = message_thread(None), ["goodbye", "bye", "good bye", "good to buy"]
        people = [types.SimpleNamespace(name=n) for n in ("Aldric", "Hulda", "Mikael")]
        self.context.config = None
        self.context.npcs_in_conversation = types.SimpleNamespace(get_player_character=lambda: people[0], get_non_player_characters=lambda: people[1:])
        self.start_conversation()

    def start_conversation(self):
        self.__messages.add_message(UserMessage(None, "Hello Hulda."))

    def __has_conversation_ended(self, text):
        return bool(set(re.sub(r"[^\w\s]", "", text.lower()).split()) & set(self.__end_conversation_keywords))

    def typed(self, text, *events):
        """What Mantella does with your words: what the NPC says, or how the talk ends."""
        self.__messages.add_message(new := UserMessage(None, text, *events))
        if self.__has_conversation_ended(text):
            new.is_system_generated_message = True
            return "END at once"

        async def answer():
            return "".join([part[1] async for part in ClientBase().streaming_call(self.__messages, False)])
        said = re.sub(r"(?:\w+: )?\([^)]*\)?", "", asyncio.run(answer())).strip()
        assert ClientBase.streams == 0, "the model goes on talking"
        if said:
            self.__messages.add_message(AssistantMessage(None, said))
        elif self.output_manager.end_conversation_requested:   # Mantella looks at it when there is nothing more to say
            self.output_manager.clear_end_conversation_requested()
            return "END"
        return said

    def remembered(self):
        return message_thread.transform_to_text([m for m in self.__messages if not m.is_system_generated_message])

    def process_player_input(self, player_text):
        self.stt.start_listening()
        words = self.stt.get_latest_transcription()
        told = self.context.pending[-5:]   # max_count_events
        self.context.pending.clear()
        return {"heard": words, **({"events": told} if told else {})}

    def end(self, end_timestamp=None):
        self.events.append(f"summary, mic {'open' if self.stt.is_listening else 'closed'}")
        time.sleep(0.3)


ran = []
module("uvicorn", run=lambda app, **kw: ran.append((app, kw)))
module("fastapi", Request=object)
for name in ("src", "src.conversation", "src.stt", "src.llm", "src.llm.output"):
    module(name)
module("src.llm.client_base", ClientBase=ClientBase)
module("src.llm.message_thread", message_thread=message_thread)
module("src.llm.messages", UserMessage=UserMessage)
module("src.llm.output.max_count_sentences_parser", max_count_sentences_parser=type("max_count_sentences_parser", (), {"modify_sentence_content": None}))
module("src.llm.sentence_content", SentenceTypeEnum=types.SimpleNamespace(NARRATION=2))
module("src.conversation.conversation", Conversation=Conversation)
module("src.stt.stt", Transcriber=Transcriber)


class Mantella:
    """The server with its one request handler, as in mantella_route.py and game_manager.py."""

    def __init__(self):
        self.app, self.events, self.stt, self.talk, self.busy = FastAPI(), [], None, None, 0
        self.app.post("/other")(None)
        self.app.post("/mantella")(self.handle)
        self.app.post("/ui")(None)

    async def handle(self, request):
        data = await request.json()
        kind = data["mantella_request_type"].removeprefix("mantella_")
        self.busy += 1
        assert self.busy == 1, "two requests at once"
        try:
            self.events.append(kind)
            if "mantella_actors" in data:   # as __update_context in game_manager.py: a None is an error, others leave
                self.people = [a["mantella_actor_name"] for a in data["mantella_actors"] if "mantella_actor_baseid" in a]
            if kind == "start_conversation":
                if self.talk:   # as game_manager.py does when the game and Mantella are out of step
                    self.talk.end()
                self.stt = self.stt or Transcriber()
                self.talk = Conversation(self.stt, self.events)
            elif kind == "player_input":
                self.talk.context.update_context(data.get("nearby"), data.get("happened", []))
                return self.talk.process_player_input("")
            elif kind == "continue_conversation":
                if self.stt.has_player_spoken:
                    return {"interrupted": True}
            elif kind == "end_conversation" and self.talk:
                self.talk.end(1.0)
                self.talk = None
            return {"mantella_reply_type": "mantella_" + kind}
        finally:
            self.busy -= 1

    def ask(self, kind, **more):
        """Send a request; returns a function that waits for the reply. Its hang_up() is what a game that closes does."""
        data = {"mantella_request_type": "mantella_" + kind, **more}
        endpoint = next(r.endpoint for r in self.app.router.routes if r.path == "/mantella")
        gone = []

        async def json():
            return data

        async def is_disconnected():
            return bool(gone)
        future = asyncio.run_coroutine_threadsafe(endpoint(types.SimpleNamespace(json=json, is_disconnected=is_disconnected)), loop)

        def reply():
            return future.result(5)
        reply.hang_up = lambda: gone.append(True)
        return reply


loop = asyncio.new_event_loop()
threading.Thread(target=loop.run_forever, daemon=True).start()
logging.getLogger("Mantella").addHandler(logging.NullHandler())
logging.getLogger("Mantella").propagate = False
IGNORED = {"mantella_reply_type": "mantella_init_completed"}
PATCHED = {c: dict(vars(c)) for c in (Transcriber, Conversation, message_thread, ClientBase, ChatManager)}


def start(folder: Path = PATCHES) -> Mantella:
    """Mantella as the exe starts it: gradio imports the loader, then Mantella starts its web server."""
    for c, members in PATCHED.items():
        for name, m in members.items():
            if not name.startswith("__") or name == "__init__":
                setattr(c, name, m)
    for name in [n for n in sys.modules if n.split(".")[0] == "coop_mantella"]:
        del sys.modules[name]
    sys.modules["uvicorn"].run = lambda app, **kw: ran.append((app, kw))
    ran.clear()
    sys.path.insert(0, str(folder))
    try:
        import coop_mantella  # noqa: F401
        m = Mantella()
        sys.modules["uvicorn"].run(m.app, port=4999)
    finally:
        sys.path.remove(str(folder))
    assert ran == [(m.app, {"port": 4999})], "the server starts once, as Mantella asked"
    return m


def test_end_does_not_wait_for_your_words():
    m = start()
    assert [r.path for r in m.app.router.routes] == ["/other", "/mantella", "/ui"]
    m.ask("start_conversation")()
    words = m.ask("player_input")
    time.sleep(0.2)
    assert m.stt.is_listening
    t = time.monotonic()
    assert m.ask("end_conversation")() == {"mantella_reply_type": "mantella_end_conversation"}
    assert time.monotonic() - t < 1.0
    assert words() == IGNORED
    assert m.events[-1] == "summary, mic closed" and not m.stt.is_listening


def test_next_conversation_hears_only_new_words():
    m = start()
    m.ask("start_conversation")()
    m.stt.start_listening()
    m.stt.hear("said while walking away")
    m.ask("end_conversation")()
    m.ask("start_conversation")()
    words = m.ask("player_input")
    time.sleep(0.2)
    m.stt.hear("hello there")
    assert words() == {"heard": "hello there"}
    assert m.ask("continue_conversation")() == {"mantella_reply_type": "mantella_continue_conversation"}
    m.stt._speech_detected = True
    assert m.ask("continue_conversation")() == {"interrupted": True}, "interrupting an NPC still works"


def test_one_end_is_enough():
    m = start()
    m.ask("start_conversation")()
    ends = [m.ask("end_conversation") for _ in range(3)]
    assert [e() for e in ends] == [{"mantella_reply_type": "mantella_end_conversation"}, IGNORED, IGNORED]
    assert m.events.count("end_conversation") == 1
    assert m.ask("end_conversation")() != IGNORED, "a later one is answered: the game may be out of step with the server"


def test_in_order():
    m = start()
    kinds = ["initialize", "start_conversation", "continue_conversation", "continue_conversation", "end_conversation"]
    for reply in [m.ask(k) for k in kinds]:
        reply()
    assert [e for e in m.events if "summary" not in e] == kinds


def waiting_for_words():
    m = start()
    m.ask("start_conversation")()
    words = m.ask("player_input")
    time.sleep(0.2)
    assert m.stt.is_listening
    return m, words


def until(what, seconds=3.0):
    t = time.monotonic()
    while not what():
        assert time.monotonic() - t < seconds, "nothing happened"
        time.sleep(0.02)


def test_game_closes_while_the_npc_waits():
    m, words = waiting_for_words()
    words.hang_up()   # closed or crashed
    until(lambda: m.talk is None)
    assert words() == IGNORED and not m.stt.is_listening
    assert m.events[-1] == "summary, mic closed", "the NPC keeps the memory"
    # the launcher asks this before it closes Mantella, until the memory is written: then it gets another reply than IGNORED
    until(lambda: m.ask("end_conversation")() == {"mantella_reply_type": "mantella_end_conversation"})


def test_new_conversation_ends_the_wait_of_the_old_one():
    m, words = waiting_for_words()   # another save was loaded, or the game was started again: the old request still waits
    old = m.talk
    replies = m.ask("initialize"), m.ask("start_conversation")
    assert words() == IGNORED
    assert replies[0]() == {"mantella_reply_type": "mantella_initialize"}
    assert replies[1]() == {"mantella_reply_type": "mantella_start_conversation"}
    assert m.talk is not old and m.events.count("summary, mic closed") == 1
    words = m.ask("player_input")
    time.sleep(0.2)
    m.stt.hear("hello there")
    assert words() == {"heard": "hello there"}, "the new conversation gets its answer"


def test_silence_asks_the_game_again():
    m = start()
    sys.modules["coop_mantella.proximity"].QUIET_SECONDS = 0.4
    m.ask("start_conversation")()
    for _ in range(3):   # a game that is still there asks again, and the microphone stays open
        assert m.ask("player_input")() == {"mantella_reply_type": "mantella_npc_talk"}
        assert m.stt.is_listening
        m.ask("continue_conversation")()
    words = m.ask("player_input")
    time.sleep(0.2)
    m.stt._speech_detected = True   # you have just begun to speak: no interruption, however long it takes
    time.sleep(0.6)
    m.stt.hear("a long story")
    assert words() == {"heard": "a long story"}
    m.stt._speech_detected = False
    assert m.ask("player_input")() == {"mantella_reply_type": "mantella_npc_talk"}
    until(lambda: not m.stt.is_listening)   # another save was loaded: the game asks nothing any more
    assert m.talk, "a game that was only paused goes on where it was"


def test_a_new_game_ends_the_wait_of_the_old_one():
    m, words = waiting_for_words()
    t = time.monotonic()
    assert m.ask("initialize")() == {"mantella_reply_type": "mantella_initialize"}, "the game was started again; nobody is talked to yet"
    assert words() == IGNORED and time.monotonic() - t < 1.0


def test_silence_keeps_what_happened():
    m = start()
    sys.modules["coop_mantella.proximity"].QUIET_SECONDS = 0.2
    m.ask("start_conversation")()
    streets = [["Nazeem", "Ysolda"], ["Ysolda", "Carlotta"], ["Carlotta"], ["Mila", "Carlotta"], ["Olfina"], ["Jon", "Olfina"], ["Heimskr"]]
    happened = {1: ["You picked up Amulet of Arkay."], 3: ["The weather is now rainy.", "Lydia is now in combat!"]}
    for i, nearby in enumerate(streets[:-1]):   # nobody speaks, the market goes on
        assert m.ask("player_input", nearby=nearby, happened=happened.get(i, []))() == {"mantella_reply_type": "mantella_npc_talk"}
    words = m.ask("player_input", nearby=streets[-1])
    time.sleep(0.1)
    m.stt.hear("what is this amulet")
    told = words()
    assert told["heard"] == "what is this amulet"
    assert told["events"] == ["You picked up Amulet of Arkay.", "The weather is now rainy.", "Lydia is now in combat!",
                              "Characters nearby (from nearest to furthest): Jon, Olfina",
                              "Characters nearby (from nearest to furthest): Heimskr"], told["events"]
    words = m.ask("player_input", nearby=["Nazeem"])
    time.sleep(0.1)
    m.stt.hear("and now")
    assert words()["events"] == ["Characters nearby (from nearest to furthest): Nazeem"], "said once"


def test_half_a_list_of_people():
    m = start()
    me, a, b = ({"mantella_actor_baseid": i, "mantella_actor_name": n} for i, n in enumerate(("Me", "Lydia", "Ysolda")))
    to_come = {"mantella_request_type": "mantella_continue_conversation"}   # what the game really sends: no id in it
    for half in ([me, None], [me, to_come]):
        m.ask("start_conversation", mantella_actors=half)()
        assert m.people == ["Me"]
    m.ask("continue_conversation", mantella_actors=[me, a])()
    assert m.people == ["Me", "Lydia"]
    for half in ([me, a, None], [me, None, None], [None, None, None], [me, a, to_come], [me, to_come, to_come],
                 [to_come, to_come], [{}, {}], []):   # somebody is being added
        for kind in ("continue_conversation", "player_input"):
            words = m.ask(kind, mantella_actors=half)
            if kind == "player_input":
                time.sleep(0.1)
                m.stt.hear("hello")
            words()
            assert m.people == ["Me", "Lydia"], "nobody leaves, and it is no error"
    m.ask("continue_conversation", mantella_actors=[me, a, b])()
    assert m.people == ["Me", "Lydia", "Ysolda"]


def test_is_it_still_saving():
    m = start()
    ask = lambda: m.ask("initialize", coop_question="saving?")()
    assert ask() == {**IGNORED, "coop_saving": "no"}
    m.ask("start_conversation")()
    words = m.ask("player_input")
    time.sleep(0.1)
    t = time.monotonic()
    assert ask() == {**IGNORED, "coop_saving": "no"} and time.monotonic() - t < 0.2, "at once, and nothing ends by it"
    assert m.stt.is_listening
    end = m.ask("end_conversation")
    time.sleep(0.05)
    assert ask()["coop_saving"] == "yes"
    end(), words()
    assert ask()["coop_saving"] == "yes", "the game has not closed its side yet"
    m.ask("initialize")()
    assert ask()["coop_saving"] == "no", "a new one has begun, though the game is still collecting who is there"
    m.ask("start_conversation")()
    assert ask()["coop_saving"] == "no"


def test_mic_closes_when_the_game_is_gone():
    m = start()
    sys.modules["coop_mantella.proximity"].QUIET_SECONDS = 0.3
    m.ask("start_conversation")()
    m.stt.start_listening()   # Mantella leaves it open while the NPC answers
    time.sleep(0.1)
    m.ask("continue_conversation")()
    time.sleep(0.2)
    assert m.stt.is_listening, "each request starts the wait again"
    time.sleep(0.4)
    assert not m.stt.is_listening


def test_a_broken_fix_is_left_out():
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copytree(PATCHES / "coop_mantella", Path(tmp) / "coop_mantella", ignore=shutil.ignore_patterns("__pycache__"))
        (Path(tmp) / "coop_mantella" / "broken.py").write_text("import nothing_like_this\n")
        m = start(Path(tmp))
    assert m.ask("initialize")() == {"mantella_reply_type": "mantella_initialize"}
    before = Conversation.end
    del sys.modules["src.stt.stt"].Transcriber   # as after an update that moved it
    try:
        m = start()
        assert Conversation.end is PATCHED[Conversation]["end"] is not before, "nothing half done"
        assert m.ask("initialize")() == {"mantella_reply_type": "mantella_initialize"}
    finally:
        sys.modules["src.stt.stt"].Transcriber = Transcriber


class ConfigFileWriter:
    """As config_file_writer.py writes a value: "#" is escaped, and text with line breaks becomes JSON."""
    @staticmethod
    def escape_hash_symbols(text):
        return text.replace("#", "\\#")

    @staticmethod
    def write(file, values):
        lines = ["[Prompts]"]
        for k, v in values.items():
            lines += [f";   default = {v}".splitlines()[0], f"{k} = {ConfigFileWriter.escape_hash_symbols(json.dumps(v) if chr(10) in v else v)}", ""]
        file.write_text("\n".join(lines), encoding="utf-8", newline="\r\n")


def read_settings(file) -> dict:
    """As config_loader.py: Mantella does this when it starts. It takes configparser from its own module."""
    config, values = sys.modules["src.config.config_loader"].configparser.ConfigParser(), {}
    config.read(file, encoding="utf-8")
    for section in config.sections():
        for k, v in config.items(section):
            v = v.replace("\\#", "#")
            values[k] = json.loads(v) if v.startswith('"') else v
    return values


def settings_modules():
    module("src.config")
    sys.modules["src.config"].config_loader = module("src.config.config_loader", configparser=configparser)
    module("src.config.config_file_writer", ConfigFileWriter=type("ConfigFileWriter", (ConfigFileWriter,), {}))
    return sys.modules["src.config.config_file_writer"].ConfigFileWriter


def test_percent_in_a_setting():
    texts = ["50% off", "100%", "%", "%%", "%%%", "%(name)s", "%d and %s", "# 5 % of\nall #\n%%", "no such sign"]
    with tempfile.TemporaryDirectory() as tmp:
        ini = Path(tmp) / "config.ini"
        ConfigFileWriter.write(ini, {"skyrim_prompt": "Prices are 50% higher."})   # by the page of a Mantella without the fix
        broken = ini.read_bytes()
        settings_modules()
        try:
            read_settings(ini)
            raise AssertionError("the stand-in doesn't have Mantella's fault")
        except configparser.InterpolationSyntaxError:
            pass
        writer = settings_modules()
        start()
        assert read_settings(ini) == {"skyrim_prompt": "Prices are 50% higher."} and ini.read_bytes() == broken
        for how, want in (("50%% higher", "50% higher"), ("5% or 10%% more", "5% or 10% more"), ('"5%% of\\n\\#1"', "5% of\n#1"), ("%(name)s", "%(name)s")):
            ini.write_text(f"[Prompts]\nskyrim_prompt = {how}\n", encoding="utf-8")
            assert read_settings(ini)["skyrim_prompt"] == want, how
        for _ in range(3):   # saved on the page, and Mantella started again
            sys.modules["src.config.config_file_writer"].ConfigFileWriter.escape_hash_symbols = writer.escape_hash_symbols
            lines = ["[Prompts]"] + [f"t{i} = {writer.escape_hash_symbols(json.dumps(x) if chr(10) in x else x)}" for i, x in enumerate(texts)]
            ini.write_text("\n".join(lines), encoding="utf-8")
            assert list(read_settings(ini).values()) == texts
        old = configparser.ConfigParser()   # a Mantella without the fix, after "undo"
        old.read(ini, encoding="utf-8")
        assert old["Prompts"]["t0"] == "50% off" and old["Prompts"]["t3"] == "%%"
    assert sys.modules["src.config.config_loader"].configparser is not configparser and configparser.ConfigParser()._interpolation.__class__ is configparser.BasicInterpolation, \
        "only Mantella's own settings are read this way"


def test_settings_come_first():
    """Mantella reads config.ini before it starts its web server, which is when the other fixes run."""
    settings_modules()
    for name in [n for n in sys.modules if n.split(".")[0] == "coop_mantella"]:
        del sys.modules[name]
    sys.path.insert(0, str(PATCHES))
    try:
        import coop_mantella  # noqa: F401
    finally:
        sys.path.remove(str(PATCHES))
    assert sys.modules["src.config.config_loader"].configparser is not configparser
    assert "coop_mantella.proximity" not in sys.modules
    said = []
    seen = logging.Handler()
    seen.emit = lambda r: said.append((r.levelname, r.getMessage()))
    logging.getLogger("Mantella").addHandler(seen)
    logging.getLogger("Mantella").setLevel(logging.INFO)
    try:
        start()
        assert ("INFO", "Co-op fix on: settings") in said and ("INFO", "Co-op fix on: goodbye") in said, said
        said.clear()
        del sys.modules["src.config.config_file_writer"].ConfigFileWriter, sys.modules["src.config.config_loader"].configparser   # an update that moved them
        m = start()
        assert m.ask("initialize")() == {"mantella_reply_type": "mantella_initialize"}
        assert [x for x in said if "settings" in x[1]] == [("ERROR", "Co-op fix NOT on: settings. Mantella works without it.")], said
    finally:
        logging.getLogger("Mantella").removeHandler(seen)


def model(friend: str):
    """A model that takes these words for the friend's, and everything else for the NPC's."""
    def answer(read: str) -> str:
        said = re.sub(r"^\(.*\)$", "", read, flags=re.M).strip()   # without what happened in the game
        return f"(Aldric now says {said}, " + ("not for me)" if re.search(friend, said) else "for me) Aye, that is so.")
    ClientBase.model, ClientBase.asked = staticmethod(answer), 0
    ClientBase.judge = staticmethod(lambda said: "other" if re.search(friend, said) else "npc")


def test_goodbye():
    start()
    talk = lambda: Conversation(None, [])
    model("Sam|call|server")
    for bare in ("Goodbye.", "Bye!", "Okay, bye bye.", "Well then, goodbye, my friend.", "Thank you. Good-bye!"):
        assert talk().typed(bare) == "END at once" and not ClientBase.asked, bare
    t = talk()
    assert t.typed("How is the mead?") == "Aye, that is so." and ClientBase.asked == 1, "words without a goodbye go the usual way"
    assert t.typed("Okay, bye Sam, see you tomorrow.", "Guard is now in combat!") == "" and ClientBase.asked == 2
    assert ClientBase.question[1:] == ["Okay, bye Sam, see you tomorrow."] and "Aldric plays Skyrim and talks to Hulda and Mikael" in ClientBase.question[0]
    assert t.typed("Another one, please.") == "Aye, that is so."
    assert ClientBase.read[-1] == "(Guard is now in combat!)\nAnother one, please." and "Sam" not in "".join(ClientBase.read)
    assert t.typed("I must be going, bye.") == "END" and ClientBase.asked == 4
    assert "Sam" not in t.remembered() and "going" not in t.remembered() and "please" in t.remembered()
    assert t.typed("A word more.") == "Aye, that is so.", "the end is asked for once"


def test_goodbye_to_a_name_that_was_misheard():
    """"Goodbye" is what one says to an NPC: with any name it ends the talk at once. Not when it's only told about, or right after words for the friend."""
    start()
    model("Sam|Duffing|server")
    for said in ("Good-bye, Duffing.", "Thank you, Duffing, goodbye.", "I must be going. Goodbye.", "Good bye Duffing, I will be back."):
        assert Conversation(None, []).typed(said) == "END at once" and not ClientBase.asked, said
    for said in ("Sam left without saying goodbye.", "Did you say goodbye to Sam?", "Bye, Duffing."):
        ClientBase.asked = 0
        assert Conversation(None, []).typed(said) == "" and ClientBase.asked == 1, said
    t = Conversation(None, [])
    assert t.typed("The server is down.") == t.typed("Goodbye Sam, see you tomorrow.") == ""
    assert "Sam" not in t.remembered()


def test_goodbye_after_words_for_the_friend():
    start()
    now = [1000.0]
    for name in ("chatter", "goodbye"):
        sys.modules[f"coop_mantella.{name}"].time = types.SimpleNamespace(monotonic=lambda: now[0])
    model("Sam|call|server")
    t = Conversation(None, [])
    assert t.typed("The server is down.") == "" and ClientBase.asked == 1
    assert t.typed("Okay, bye!") == t.typed("Bye bye!") == "" and ClientBase.asked == 1, "the model isn't asked"
    assert "bye" not in t.remembered().lower()
    now[0] += 3
    assert t.typed("Goodbye.") == ""
    now[0] += 3
    assert t.typed("Goodbye.") == "END at once", "the NPC didn't react, so you say it again"
    t = Conversation(None, [])
    assert t.typed("Bye Sam!") == ""
    now[0] += 5
    assert t.typed("Goodbye.") == "END at once", "the same if it was the model that took it for the friend's"
    t = Conversation(None, [])
    assert t.typed("The server is down.") == "" and t.typed("Where were we?") == "Aye, that is so."
    assert t.typed("Goodbye.") == "END at once", "you spoke to the NPC again"
    t = Conversation(None, [])
    assert t.typed("The server is down.") == ""
    now[0] += 50
    assert t.typed("Goodbye.") == ""
    t = Conversation(None, [])
    assert t.typed("The server is down.") == ""
    now[0] += 65
    assert t.typed("Goodbye.") == "END at once", "long ago"
    t = Conversation(None, [])
    assert t.typed("The server is down.") == "" and ClientBase.streams == 0
    now[0] += 30
    ClientBase.asked = 0
    assert t.typed("Thank you for your help, Hulda. I must be on my way now. Goodbye.") == "END" and ClientBase.asked == 1, "it says itself whom it is for"
    t = Conversation(None, [])
    assert t.typed("The server is down.") == t.typed("Okay, bye Sam, see you tomorrow.") == "", "and this one, too"
    model("Uh")
    t = Conversation(None, [])
    assert t.typed("Uh.") == "" and t.typed("Goodbye.") == "END at once", "a scrap of sound is no talk with the friend"


def test_goodbye_said_again():
    """You say "Bye, Delphine", and speech recognition writes something else each time."""
    start()
    now = [1000.0]
    sys.modules["coop_mantella.goodbye"].time = types.SimpleNamespace(monotonic=lambda: now[0])
    model("Duffing|Dolphin|Sam")
    t = Conversation(None, [])
    assert t.typed("How is the mead?") == "Aye, that is so."
    assert t.typed("Bye, Duffing.") == "" and ClientBase.asked == 2
    now[0] += 2
    assert t.typed("Bye bye, Sam!") == "", "goodbyes to the friend often come in twos"
    now[0] += 3
    assert t.typed("I said bye, Dolphin.") == "END at once" and ClientBase.asked == 2, "whatever the model thinks of it"
    t = Conversation(None, [])
    assert t.typed("Bye Sam!") == ""
    now[0] += 61
    assert t.typed("Bye Sam, sleep well!") == "" and ClientBase.asked == 4, "that is no second try"


def test_goodbye_and_a_question_in_one_breath():
    start()
    model("Sam|Tom")
    ClientBase.model = staticmethod(lambda read: f"(Aldric now says {read}, " + ("not for me)" if "server" in read else "for me) We have stew."))
    t = Conversation(None, [])
    assert t.typed("Okay, bye Sam. Hulda, what is there to eat?") == "We have stew." and ClientBase.asked == 2
    assert "Hulda, what is there to eat?" in t.remembered() and "Sam" not in t.remembered()
    assert t.typed("Bye Sam! Is the server still up?") == "" and ClientBase.asked == 4 and "server" not in t.remembered(), "the NPC decides"
    assert t.typed("Bye bye, Sam... Oh, bye Tom! Well, Hulda. What else?") == "We have stew." and ClientBase.read[-1] == "Well, Hulda. What else?"
    for said in ("Bye Sam. See you tomorrow.", "Did Tom say bye?", "You're leaving, Sam? Okay, bye!"):
        ClientBase.asked = 0
        assert Conversation(None, []).typed(said) == "" and ClientBase.asked == 1, said


def test_goodbye_when_the_model_is_no_help():
    start()
    model("Sam")

    def broken(said):
        raise ConnectionError("no model")
    for judge in (lambda said: "", lambda said: "I can't tell that, because the sentence doesn't say it. Other people", lambda said: "NPC", broken):
        ClientBase.judge = staticmethod(judge)
        assert Conversation(None, []).typed("Well, bye Sam, take care.") == "END", "as without the fix"
    ClientBase.judge = staticmethod(lambda said: " Other.")
    assert Conversation(None, []).typed("Well, bye Sam, take care.") == ""
    rules = sys.modules["coop_mantella.goodbye"]   # Ollama is loading the model, or the game needs the graphics card
    assert rules.PATIENCE <= 2
    rules.PATIENCE, ClientBase.thinks, began = 0.2, 10, time.monotonic()
    try:
        assert Conversation(None, []).typed("Well, bye Sam, take care.") == "END" and time.monotonic() - began < 5
    finally:
        ClientBase.thinks = 0


def test_goodbye_left_over():
    """You walk away just when the model has said that the goodbye was for the NPC."""
    start()
    model("Sam")
    manager = ChatManager()
    Conversation(None, [], manager)
    manager.set_end_conversation_requested()
    assert Conversation(None, [], manager).typed("How is the mead?") == "Aye, that is so." and not manager.end_conversation_requested


def test_recipe():
    mods = json.loads((PROJECT / "modlist" / "install.json").read_text(encoding="utf-8"))["mods"]
    steps = next(m for m in mods if m.get("id") == "mantella")["patches"]
    copied = {s["to"].rsplit("/", 1)[1] for s in steps if "copy" in s}
    assert copied == {p.name for p in (PATCHES / "coop_mantella").glob("*.py")}, "every file has its copy step"
    assert all((PROJECT / s["copy"]).is_file() for s in steps if "copy" in s)
    edit = next(s for s in steps if "edit" in s)
    installed = Path(sys.argv[1] if len(sys.argv) > 1 else PROJECT) / "MO2" / "mods" / "Mantella" / edit["edit"]
    if not installed.is_file():
        return "Mantella isn't installed here"
    text = installed.read_text(encoding="utf-8")
    assert text.count(edit["replace"]) == 1 or text.count(edit["find"]) == 1
    return None


if __name__ == "__main__":
    for test, run in list(globals().items()):
        if test.startswith("test_"):
            note = run()
            print("ok  ", test, f"({note})" if note else "")
