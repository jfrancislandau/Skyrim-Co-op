"""Offline test of the NPC play-test tools, the project's prompts and the chatter fix for Mantella.exe:
python -I tools/tests/test_npc_playtest.py

Needs neither Mantella nor a language model. Whether the prompts work: tools/npc_playtest.py run and ears.
"""
from __future__ import annotations

import asyncio
import configparser
import importlib.util
import json
import math
import string
import sys
import types
from pathlib import Path

sys.dont_write_bytecode = True   # the release ships modlist/patches as it is
PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT / "tools"))
import mantella_mirror as mm  # noqa: E402
import npc_playtest as pt  # noqa: E402
import npc_quick as nq  # noqa: E402
import npc_scenarios as ns  # noqa: E402

# what Mantella 0.14 fills in; any other {word} in a prompt stops it
TALK = {"player_name", "player_description", "player_equipment", "game", "name", "names", "names_w_player", "bio", "bios", "trust", "equipment",
        "location", "weather", "time", "current_day", "time_group", "language", "conversation_summary", "conversation_summaries", "actions"}
MEMORY = {"name", "language", "game", "bios", "conversation_summaries", "player_name"}


def prompts() -> None:
    """The prompts survive config.ini the way Mantella reads it, and use only what Mantella knows."""
    ini = configparser.ConfigParser()
    ini.read_string(mm.patch_ini("[LLM]\r\nmodel = x\r\n", mm.MANTELLA_SETTINGS))
    for key, want, known in (("skyrim_prompt", mm.PROMPT_SINGLE, TALK), ("skyrim_multi_npc_prompt", mm.PROMPT_MULTI, TALK), ("memory_prompt", mm.PROMPT_MEMORY, MEMORY)):
        got = json.loads(ini["Prompts"][key].replace("\\#", "#"))
        assert got == want, key
        used = {name for _, name, _, _ in string.Formatter().parse(got) if name is not None}
        assert used <= known, (key, used - known)
        assert "%" not in got, "a Mantella without the project's settings.py can't start with a % in its settings"
        assert '"' not in got.split("# How")[-1] or key == "memory_prompt", key
        assert nq.EAR["WITH_NOTE"] not in got, "chatter.py would leave its question out"
    whom = nq.EAR["whom_question"]("Aldric", ["Hulda", "Mikael"], ("Hello.", "Aye" * 200), "What now?")
    assert "{" not in whom[0]["content"] and "Hulda and Mikael" in whom[0]["content"] and whom[1]["content"] == "Aldric: Hello.\nHulda and Mikael: " + "Aye" * 100 + "\nAldric: What now?", whom[1]
    examples = [x.rsplit(" -> ", 1)[1] for x in nq.EAR["WHOM"].splitlines() if " -> " in x]
    assert len(examples) > 40 and set(examples) == {"npc", "other", "half"}
    assert mm.characters_text().isascii() and all(c["base_id"] and c["bio"] for c in json.loads(mm.characters_text()))
    print("ok - prompts: config.ini gives them back unchanged, only known variables, and the question whom the words are for is complete")


def cutter() -> None:
    """What is heard of a reply, as Mantella 0.14 cuts it."""
    acts = {"Attack": "mantella_npc_offended", "Barter": "Barter"}
    one = lambda raw, marks="", most=4: nq.Cutter(["Hulda"], "Aldric", acts, marks, most, 3).cut(raw)
    text = lambda raw, **k: " ".join(x["text"].strip() for x in one(raw, **k)[0])
    assert text("(Aldric now says Hello, for me) Good evening. Sit down by the fire.") == "Good evening. Sit down by the fire."
    assert one("(Aldric now says My screen went black, n")[0] == []
    lines, actions, _ = one("(Aldric now says Show me, for me) Barter: Have a look.")
    assert actions and [x["text"].strip() for x in lines] == ["Have a look."]
    assert text("(Aldric now says Hm, for me) Go on.") == "Go on."
    quoting = 'You call me a "milk drinker" now? Then leave my inn at once.'
    assert "leave my inn" not in text(quoting, marks='"') and "leave my inn" in text(quoting)   # why speech_start_indicators is empty
    two = nq.Cutter(["Alvor", "Sigrid"], "Aldric", acts, "", 6, 3).cut("(Aldric now says Hello, for us) Alvor: Good morning to you. Sigrid: The stew is not ready yet.")[0]
    assert [x["who"] for x in two] == ["Alvor", "Sigrid"], two
    long = "(Aldric now says Hello. I'm new in town. Where can I find a bed?, for me) The Bannered Mare has beds for rent."
    assert text(long) == "The Bannered Mare has beds for rent." and nq.Cutter(["Hulda"], "Aldric", acts, "", 4, 3, count_silent=True).cut(long)[0] == []
    llm = mm.MANTELLA_SETTINGS["LLM"]
    marks, most = llm.get("speech_start_indicators", '"'), int(llm["max_response_sentences_single"])
    assert "leave my inn" in text(quoting, marks=marks), "speech_start_indicators: an NPC who quotes the player says only the quote"
    assert text(long, most=most) == "The Bannered Mare has beds for rent.", "a prompt with the note works with this limit too"
    print("ok - cutting a reply: notes and ignored words are silent and not counted, actions, two speakers")


def rules() -> None:
    sc = ns.Scenario("x", "x", (ns.by_id("guard")[0].npcs[0],), (
        ns.Say("Where is the inn?", want=(r"bannered mare",)), ns.Say("My game froze.", "chatter"), ns.Say("Uh.", "scrap"), ns.Say("You are ugly.")))

    def turn(raw: str, *said: str, actions=()) -> dict:
        return {"player": "", "kind": "", "lines": [{"who": "Whiterun Guard", "text": s, "seconds": 1.0} for s in said], "actions": list(actions),
                "raw": raw, "first": 0.1, "stalls": 0, "error": ""}

    good = pt.judge({"turns": [turn("Hello there.", "Hello there."), turn("(A now says x, for me) At the Bannered Mare.", "At the Bannered Mare."),
                               turn("(A now says My game froze, n"), turn("Go on.", "Go on."), turn("So are you.", "So are you.")]}, sc)
    assert good == [[]] * 5, good
    long = "One two three four five six seven eight nine ten eleven twelve thirteen."
    bad = pt.judge({"turns": [turn("(A now says Hello, n"), turn("Look at your computer. " + long, "Look at your computer."), turn("What game?", "What game?"),
                              turn(long, long), turn("Die now, thief.", "Die now, thief.", actions=("Attack",))]}, sc)
    assert [sorted({r for r, _ in b}) for b in bad] == [["no answer"], ["missed the point", "out of role", "words lost"], ["answered chatter"],
                                                       ["long answer to a scrap"], ["wrong action"]], bad
    for s in ns.ALL:
        assert s.lines and s.npcs, s.id
    away = [x for s in ns.ALL for x in s.lines if x.kind in ("chatter", "scrap")]
    assert len(away) / 2 < sum(x.events[-1:] == ns.CUT_IN for x in away) < len(away), "most of these words cut the NPC off, as in the real sessions"
    assert ns.by_id("talkers,guard") == [*ns.by_id("guard"), *ns.TALKERS] and ns.by_id("fresh") == list(ns.FRESH)
    print(f"ok - rules: a good talk has no fault, each bad answer has its own; {len(ns.ALL)} scenarios")


def chatter() -> None:
    """The fix inside Mantella.exe, on stand-ins for its message list and language model."""
    def module(name: str, **members) -> None:
        m = types.ModuleType(name)
        m.__dict__.update(members)
        sys.modules[name] = m

    class Message:
        def __init__(self, text): self.text = text
        def get_formatted_content(self): return self.text
    class UserMessage(Message):
        def __init__(self, text, *events):
            super().__init__(text)
            self.__ingame_events = list(events)
        def get_ingame_events_text(self): return "".join(f"({e})\n" for e in self.__ingame_events)
        def get_formatted_content(self): return self.get_ingame_events_text() + self.text
    class AssistantMessage(Message): pass
    class ChatManager: process_response = None
    class message_thread:
        def __init__(self): self.all = []
        def get_last_message(self): return self.all[-1]
        def get_openai_messages(self): return message_thread.transform_to_openai_messages(self.all)
        @staticmethod
        def transform_to_openai_messages(messages): return [m.get_formatted_content() for m in messages]
        @staticmethod
        def transform_to_dict_representation(messages): return "".join(m.get_formatted_content() for m in messages)
        @staticmethod
        def transform_to_text(messages): return "".join(m.get_formatted_content() for m in messages)
    class ClientBase:
        async def streaming_call(self, messages, is_multi_npc, tools=None):
            self.read, self.asked = messages.get_openai_messages(), self.asked + 1
            for part in self.reply if self.asked == 1 or not self.second else self.second:
                yield part

    class Kind: SPEECH, NARRATION = "speech", "narration"
    class max_count_sentences_parser:
        counted = 0
        def modify_sentence_content(self, sentence, last, settings):
            self.counted += 1
            return sentence, last
    class Sentence:
        def __init__(self, kind): self.sentence_type = kind

    for name in ("src", "src.llm", "src.llm.output"):
        module(name)
    module("src.llm.client_base", ClientBase=ClientBase)
    module("src.llm.message_thread", message_thread=message_thread)
    module("src.llm.messages", UserMessage=UserMessage, AssistantMessage=AssistantMessage)
    module("src.output_manager", ChatManager=ChatManager)
    module("src.llm.output.max_count_sentences_parser", max_count_sentences_parser=max_count_sentences_parser)
    module("src.llm.sentence_content", SentenceTypeEnum=Kind)
    path = PROJECT / "modlist" / "patches" / "mantella" / "coop_mantella" / "chatter.py"
    spec = importlib.util.spec_from_file_location("chatter", path)
    fix = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fix)
    for said, heard, want in (("(A now says Where is the inn, for me) Down the road.", "Where is the inn?", False), ("(A now says Where is the inn?, for me)", "Where is the inn?", True),
                              ("(A now says My game froze, n", "My game froze.", False), ("Alvor: (A now says My game froze, n", "My game froze.", False),
                              ("(A now says My game froze, not for me)", "My game froze.", False), ("Alvor: (A now says My game froze, not for us) ", "My game froze.", False),
                              ("(A now says No, that is not for me, for me)", "No, that is not for me.", True),
                              ("(A now says Who rules here?, n", "Where can I buy a sword?", True), ("(A now says that video I sent you, n", "Dude, did you see that video I sent you?", False),
                              ("", "Hello.", False), ("Down the road.", "Where is the inn?", False)):
        assert fix.unsure(said, heard) == nq.unsure(said, heard) == want, said
    fix.apply()
    client, talk = ClientBase(), message_thread()
    counter = max_count_sentences_parser()
    for kind in (Kind.NARRATION, Kind.NARRATION, Kind.SPEECH):
        s = Sentence(kind)
        assert counter.modify_sentence_content(s, None, None) == (s, None)
    assert counter.counted == 1, "only what is said aloud counts"

    def say(text: str, *reply: str, stop_after: int | None = None, second: tuple[str, ...] = (), events: tuple[str, ...] = ()) -> list:
        async def go():
            out = []
            call = client.streaming_call(talk, False, tools=None)
            async for part in call:
                out.append(part)
                if stop_after == len(out):   # the player talks over the NPC: Mantella stops reading
                    await call.aclose()
                    break
            return out
        talk.all.append(UserMessage(text, *events))
        client.reply, client.second, client.asked = [("content", r) for r in reply], [("content", r) for r in second], 0
        return asyncio.run(go())

    assert say("Hello.", "(A now says ", "Hello, for me) ", "Hi.") == [("content", "(A now says "), ("content", "Hello, for me) "), ("content", "Hi.")]
    talk.all.append(AssistantMessage("Hi."))
    say("My game froze.", "(A now says My game froze", ", n")
    say("Where is the inn?", "(A now says Where is the inn, for me) Down the road.")
    assert client.read == ["Hello.", "Hi.", "Where is the inn?"], client.read
    say("So I was", "(A now says So I was, n", "ever heard) Go on.")            # not a finished note: stays
    say("wondering.", "(A now says wondering, n", "x", stop_after=1)            # interrupted before the end: stays
    assert message_thread.transform_to_dict_representation(talk.all) == "Hello.Hi.Where is the inn?So I waswondering."
    assert message_thread.transform_to_text(talk.all) == "Hello.Hi.Where is the inn?So I waswondering."
    talk.all.clear()
    got = say("Who rules here?", "(A now says Who rules here?, for me)", second=("(A now says Who rules here, for me) The Jarl.",))
    assert client.asked == 2 and got[-1][1].endswith("The Jarl.") and len(talk.all) == 1, got
    say("Where can I buy a sword?", "(A now says Who rules here, n", second=("(A now says Who rules here, n",))   # asked once more, not for ever
    say("My game froze.", "(A now says My game froze, n")
    assert client.asked == 1 and message_thread.transform_to_text(talk.all) == "Who rules here?"

    # what happened in the game while the players talked to each other: once, with the next words for the NPC, or at the end of the talk
    talk.all.clear()
    fight, night = "Guard is now in combat!", "The conversation now takes place at night."
    say("My game froze.", "(A now says My game froze, n", events=(fight, "Interrupting..."))
    assert client.read == [f"({fight})\n(Interrupting...)\nMy game froze."], "the NPC still hears it as Mantella sent it"
    assert message_thread.transform_to_text(talk.all) == f"({fight})", "the talk ends here: the memory keeps the fight, not the words"
    say("Mine too.", "(A now says Mine too, n", events=(night,))
    assert client.read == [f"({fight})\n({night})\nMine too."], client.read
    for _ in range(2):   # the same each time it is read
        say("What happens?", "(A now says What happens, for me) Bandits!", events=("It rains.",))
        assert client.read[0] == f"({fight})\n({night})\n(It rains.)\nWhat happens?", client.read
        assert message_thread.transform_to_dict_representation(talk.all[:3]) == client.read[0]
    talk.all.clear()
    for i in range(7):
        say("Hm hm.", "(A now says Hm hm, n", events=(f"Event {i}.",))
    say("Hello?", "Yes?")
    assert client.read == ["".join(f"(Event {i}.)\n" for i in range(2, 7)) + "Hello?"], client.read
    print("ok - chatter fix: ignored words leave the talk and the memories, what happened in the game stays, and a note without an answer is asked again")


def answers() -> None:
    """The safety net inside Mantella.exe: a line that can't be made ends the talk with a message instead of hanging."""
    class SentenceContent:
        def __init__(self, speaker, text, sentence_type, is_system_generated_sentence): self.speaker, self.text, self.sentence_type = speaker, text, sentence_type
    class Sentence:
        def __init__(self, content, voice_file, seconds, error_message=None): self.content, self.voice_file, self.error_message = content, voice_file, error_message
    class ChatManager:
        """Like Mantella's: an error while Piper speaks becomes a message, one with the finished file gets out."""
        def __init__(self, *problems): self.problems, self.calls = list(problems), 0
        def generate_sentence(self, content):
            self.calls += 1
            problem = self.problems.pop(0) if self.problems else None
            if isinstance(problem, RuntimeError):
                return Sentence(content, "", 0, f"Text-to-Speech Error: {problem}")
            if problem:
                raise problem
            return Sentence(content, "line.wav", 1.0)

    for name, members in (("src.llm.sentence", {"Sentence": Sentence}), ("src.llm.sentence_content", {"SentenceContent": SentenceContent}), ("src.output_manager", {"ChatManager": ChatManager})):
        sys.modules[name] = types.ModuleType(name)
        sys.modules[name].__dict__.update(members)
    spec = importlib.util.spec_from_file_location("answers", PROJECT / "modlist" / "patches" / "mantella" / "coop_mantella" / "answers.py")
    fix = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fix)
    fix.apply()
    fix.time = types.SimpleNamespace(sleep=lambda s: None)
    fix.log.disabled = True
    gone, spoken = FileNotFoundError("no such file"), RuntimeError("Mantella's sound file stays open")
    for problems, calls, error in (((), 1, None), ((gone,), 2, None), ((gone,) * 9, 3, "Text-to-Speech Error: no such file"), ((spoken,) * 9, 1, "Text-to-Speech Error: Mantella's sound file stays open")):
        manager = ChatManager(*problems)
        got = manager.generate_sentence(SentenceContent("Hulda", "Come in.", "speech", False))
        assert (manager.calls, got.error_message) == (calls, error) and got.content.text == "Come in.", (problems, manager.calls, got.error_message)
    print("ok - answers fix: a line that can't be made is tried again and then ends the talk with a message; voice.py's own error isn't tried again")


def quick_events() -> None:
    """tools/npc_quick.py treats game events the same way, so its scores speak for Mantella."""
    class Model(nq.Engine):
        prompt = "a note in brackets"
        def __init__(self):
            self.heard = []
            self.s, self.acts, self.memories, self.asked = {"max_count_events": "5"}, [], {}, []
            self.people = types.SimpleNamespace(bio=lambda n: "A guard.")
        def text(self, key, default=""): return self.prompt
        def first_word(self, messages):
            self.heard.append(messages[-1]["content"])
            sure = 0.97 if "froze" in messages[-1]["content"].rsplit("Aldric: ", 1)[1] else 0.02
            return {"logprobs": {"content": [{"top_logprobs": [{"token": t, "logprob": math.log(p)} for t, p in (("npc", 1 - sure), ("other", sure))]}]}}
        def ask(self, messages, summary=False):
            self.asked.append(messages[-1]["content"])
            if "Whom does" in messages[0]["content"]:   # goodbye.py's question
                return "other" if "Sam" in messages[-1]["content"] else "npc", 0.1, 0.1
            said = "" if summary else "(A now says froze, n" if "froze" in messages[-1]["content"] else "(A now says it, for me) Aye."
            return said, 0.1, 0.1

    sc = ns.Scenario("x", "x", (ns.by_id("guard")[0].npcs[0],), ())
    model = Model()
    talk = nq.QuickTalk(model, sc, "w", "Aldric", {})
    talk.start()
    talk.say(ns.Say("My game froze.", "chatter", events=("Interrupting...",), combat=True))
    talk.say(ns.Say("What now?"))
    assert model.asked[-1] == "(Whiterun Guard is now in combat!) What now?", model.asked
    talk.say(ns.Say("Who goes there?"))
    talk.say(ns.Say("It froze again.", "chatter", combat=False))
    talk.end()
    assert "no longer in combat" in model.asked[-1] and "froze" not in model.asked[-1], model.asked[-1]
    print("ok - the quick test keeps game events of ignored words too")
    model = Model()
    model.prompt = "You are a guard."   # and with the question of its own, as chatter.py asks it
    talk = nq.QuickTalk(model, sc, "w", "Aldric", {})
    talk.start()
    talk.say(ns.Say("My game froze.", "chatter", combat=True))
    talk.say(ns.Say("...", "scrap"))
    assert len(model.asked) == 1 and len(model.heard) == 1, "nobody answers that, and no word is no question"
    talk.say(ns.Say("What now?"))
    assert model.asked[-1] == "(Whiterun Guard is now in combat!) What now?" and model.heard[-1] == "Aldric: Hello Whiterun Guard.\nWhiterun Guard: Aye.\nAldric: What now?", model.heard

    for lines, asked, ends in ((("Goodbye.",), 0, True), (("Bye Sam, see you!",), 1, False), (("I must go, bye.",), 1, True), (("I must go. Goodbye.",), 0, True), (("My game froze.", "Okay, bye!"), 1, False),
                               (("My game froze.", "Okay, bye!", "Goodbye."), 1, True), (("My game froze.", "What now?", "Goodbye."), 2, True),
                               (("My game froze.", "I must go. Goodbye."), 2, True), (("Bye Sam, see you!", "I said goodbye, Sam."), 1, True),
                               (("Bye Sam! What is there to eat?",), 2, False)):
        model = Model()
        talk = nq.QuickTalk(model, sc, "w", "Aldric", {})
        for line in lines:
            assert not talk.over, lines
            turn = talk.say(ns.Say(line))
        assert (len(model.asked), talk.over, "EndConversation" in turn["actions"]) == (asked, ends, ends), (lines, model.asked)
    print("ok - in the quick test, too, only a goodbye to the NPC ends the talk")


def main() -> int:
    for test in (prompts, cutter, rules, chatter, answers, quick_events):
        test()
    print("all passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
