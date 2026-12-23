"""Offline test of the co-op fixes inside Mantella.exe (modlist/patches/mantella/coop_mantella):
python -I tools/tests/test_mantella_patches.py [folder with MO2]

Runs them against small stand-ins for uvicorn, FastAPI and Mantella's Conversation, Transcriber and request handler,
which block and keep the microphone open the way Mantella 0.14's do. With Mantella installed it also checks that the
recipe's text to patch is there. Whether the real exe loads and obeys them: tools/tests/mantella_exe_test.py.
"""
from __future__ import annotations

import asyncio
import json
import logging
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


class Conversation:
    def __init__(self, stt, events):
        self.stt, self.events, self.context = stt, events, Context()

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
for name in ("src", "src.conversation", "src.stt"):
    module(name)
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
ORIGINAL = (Transcriber.__init__, Transcriber.has_player_spoken, Conversation.end, Conversation.process_player_input)


def start(folder: Path = PATCHES) -> Mantella:
    """Mantella as the exe starts it: gradio imports the loader, then Mantella starts its web server."""
    Transcriber.__init__, Transcriber.has_player_spoken, Conversation.end, Conversation.process_player_input = ORIGINAL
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
        assert Conversation.end is ORIGINAL[2] is not before, "nothing half done"
        assert m.ask("initialize")() == {"mantella_reply_type": "mantella_initialize"}
    finally:
        sys.modules["src.stt.stt"].Transcriber = Transcriber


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
