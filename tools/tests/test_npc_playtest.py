"""Offline test of the NPC play-test tools, the project's prompts and the chatter fix for Mantella.exe:
python -I tools/tests/test_npc_playtest.py

Needs neither Mantella nor a language model. Whether the prompts work: tools/npc_playtest.py run and ears.
"""
from __future__ import annotations

import asyncio
import configparser
import importlib.util
import json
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
        assert '"' not in got.split("# First, a note")[0].split("# How")[-1] or key == "memory_prompt", key
    stop = json.loads(ini["LLM"]["llm_params"])["stop"]
    for prompt, who in ((mm.PROMPT_SINGLE, "me"), (mm.PROMPT_MULTI, "us")):
        examples = prompt.split("Examples:\n")[1].splitlines()
        assert len(examples) > 12 and all(" -> ({player_name} now says " in x for x in examples)
        for x in examples:   # each example ends the way the stop words expect, or goes on with an answer
            note = x.split(" -> ")[1]
            cut = min((note.find(s) for s in stop if s in note), default=-1)
            assert (cut > 0 and nq.NOTE.fullmatch(note[:cut])) if f"not for {who})" in note else (cut < 0 and f", for {who}) " in note), x
    assert mm.characters_text().isascii() and all(c["base_id"] and c["bio"] for c in json.loads(mm.characters_text()))
    print("ok - prompts: config.ini gives them back unchanged, only known variables, every example fits the stop words")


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
    print(f"ok - rules: a good talk has no fault, each bad answer has its own; {len(ns.ALL)} scenarios")


def chatter() -> None:
    """The fix inside Mantella.exe, on stand-ins for its message list and language model."""
    def module(name: str, **members) -> None:
        m = types.ModuleType(name)
        m.__dict__.update(members)
        sys.modules[name] = m

    class Message:
        def __init__(self, text): self.text = text
    class UserMessage(Message): pass
    class AssistantMessage(Message): pass
    class message_thread:
        def __init__(self): self.all = []
        def get_last_message(self): return self.all[-1]
        def get_openai_messages(self): return message_thread.transform_to_openai_messages(self.all)
        @staticmethod
        def transform_to_openai_messages(messages): return [m.text for m in messages]
        @staticmethod
        def transform_to_dict_representation(messages): return "".join(m.text for m in messages)
        @staticmethod
        def transform_to_text(messages): return "".join(m.text for m in messages)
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
    module("src.llm.messages", UserMessage=UserMessage)
    module("src.llm.output.max_count_sentences_parser", max_count_sentences_parser=max_count_sentences_parser)
    module("src.llm.sentence_content", SentenceTypeEnum=Kind)
    path = PROJECT / "modlist" / "patches" / "mantella" / "coop_mantella" / "chatter.py"
    spec = importlib.util.spec_from_file_location("chatter", path)
    fix = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fix)
    assert (fix.NOTE.pattern, fix.ONLY_NOTE.pattern) == (nq.NOTE.pattern, nq.ONLY_NOTE.pattern), "npc_quick.py and chatter.py must agree"
    for said, heard, want in (("(A now says Where is the inn, for me) Down the road.", "Where is the inn?", False), ("(A now says Where is the inn?, for me)", "Where is the inn?", True),
                              ("(A now says My game froze, n", "My game froze.", False), ("Alvor: (A now says My game froze, n", "My game froze.", False),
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

    def say(text: str, *reply: str, stop_after: int | None = None, second: tuple[str, ...] = ()) -> list:
        async def go():
            out = []
            call = client.streaming_call(talk, False, tools=None)
            async for part in call:
                out.append(part)
                if stop_after == len(out):   # the player talks over the NPC: Mantella stops reading
                    await call.aclose()
                    break
            return out
        talk.all.append(UserMessage(text))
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
    print("ok - chatter fix: ignored words leave the talk and the memories, everything else stays, and a note without an answer is asked again")


def main() -> int:
    for test in (prompts, cutter, rules, chatter):
        test()
    print("all passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
