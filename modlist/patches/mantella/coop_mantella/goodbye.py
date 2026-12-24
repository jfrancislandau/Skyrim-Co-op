"""A goodbye that is not for the NPC doesn't end the talk. Written for Mantella 0.14.

Mantella ends a talk at any sentence with "bye" in it, before the model sees the words, so saying bye to each other ended
the NPC's talk too. Now
- a sentence that is nothing but a goodbye ends the talk at once, as before, and so does "goodbye" with more around it: that is
  what one says to people of Skyrim, in nearly every talk, and friends mostly say "bye"
- "bye" with more in it ("Okay, bye Sam, see you tomorrow"), and words about a goodbye ("He left without saying goodbye"), are
  taken to the model first: whom is this for? It is a question of its own that takes 0.1 to 0.2 seconds. The note that begins
  the model's answers (see chatter.py) got two of three such goodbyes wrong
- within a minute after words for the friend a bare goodbye is taken for theirs too, and the model is asked about "goodbye"
  with more around it
- a second goodbye, a few seconds after one that was taken for the friend's, always ends it. Speech recognition writes the
  names of Skyrim in many ways, and "Goodbye, Ellen" may have been "Goodbye, Eorlund"
- a question after a goodbye to the friend ("Okay, bye Sam. What is there to eat?") goes on to the NPC without the goodbye
"Goodbye" or "bye" and next to it the NPC's name, or a part of it, always ends it ("Good luck, Jon. Bye."). With the name farther away ("Bye Sam,
I'm staying here with Hulda") the model is asked. In doubt, and if the model says nothing useful or takes too long, it ends as before.
"""
import asyncio
import contextlib
import logging
import re
import time

from coop_mantella.chatter import called, named
from src.conversation.conversation import Conversation
from src.llm.client_base import ClientBase
from src.llm.message_thread import message_thread
from src.llm.messages import UserMessage

NOTHING_MORE = set("ok okay oh alright all right well so and then now for good my friend thanks thank you farewell".split())
TOLD = set("say says said saying tell tells telling told without".split())   # somebody's goodbye, not one said now
FRIEND, AGAIN = 60, 4   # seconds after words for the friend, and after a goodbye to them: those often come in twos
PATIENCE = 2   # seconds for the model's answer: until then the talk doesn't end when you walk away, either
# "npc_playtest.py ears --kind goodbye", "bye" and "heard" measure it. On 2026-12-23, on lines that it was not written on and as
# speech recognition wrote them, 263 of 296 goodbyes with the NPC's name in them ended the talk at the first try, and all 105
# without it. 108 of 132 to somebody else with "bye" in them let it go on
QUESTION = """{player} plays Skyrim and talks to {npc}, a person in that world. The open microphone also catches what {player} says to a friend, to family or on the phone.
Whom does {player} take leave of with this sentence? Write only one word, "npc" or "other".
It is "other", for somebody else, only with a sign of that:
- a "bye" to an ordinary first name of our time such as Kevin or Laura, or to mom, dude, honey or guys
- something of our time, such as a call, a chat, playing, logging off, a pizza, work or a weekend
- a question whether somebody else is leaving or going to bed
- a goodbye that is not said now but told of: somebody said it, says it, or did not say it, or is to be told it
- {npc} is only talked about, as "she", "he" or by name: {player} stays with {npc}, still has to talk to {npc}, or likes {npc}
Without such a sign it is "npc", also with thanks, good wishes, or a promise to come back. The names of Skyrim are often misspelled, so a strange name or word in the place of a name is {npc}. {player} says "goodbye" to people of Skyrim and only "bye" to friends, so "goodbye" to any name is "npc".
Examples:
I have to go. Goodbye. -> npc
Bye Kevin, talk to you later! -> other
Thank you for the food, bye. -> npc
Goodbye, Jardar. -> npc
Bye honey, I'll be home at six. -> other
It was a pleasure, goodbye. -> npc
They went home and nobody said bye. -> other
Goodbye, I will visit you again. -> npc
Okay, bye, see you online. -> other
Thank you, Cadillac. Goodbye. -> npc
Give them a bye from me. -> other
My wishes to your husband, goodbye. -> npc
Oh, are you off to bed? Bye then. -> other
I should leave now. Bye. -> npc
Bye buddy. -> other
Bye, Duffing. See you later. -> npc
Thanks for the ride home, bye. -> other
She said goodbye to me yesterday. -> other
Enough for today, goodbye. -> npc
I'll stay with {one} for a while. Bye! -> other
{one}, I really have to go. Bye. -> npc
Bye Kevin, I'm still talking to {one}. -> other
Thanks for the game, bye. -> other"""

log = logging.getLogger("Mantella")


def only_goodbye(said: str, keywords: list[str]) -> bool:
    return not set(re.findall(r"\w+", said.lower())) - NOTHING_MORE - set(re.findall(r"\w+", " ".join(keywords)))


def says_goodbye(said: str) -> bool:
    """"Goodbye" and not only "bye", said now and not told about."""
    return bool(re.search(r"\bgood\W?bye?\b", said.lower())) and not TOLD & set(re.findall(r"\w+", said.lower()))


def question_after(said: str, keywords: list[str], names: list[str]) -> str:
    """What follows a goodbye, if it asks something or calls the NPC: in "Okay, bye Sam. What is there to eat?" the second sentence."""
    after = re.search(rf".*\b(?:{'|'.join(map(re.escape, keywords))})\b[^.!?]*[.!?]+\s*(.*)", said, re.I | re.S)
    return after[1] if after and ("?" in after[1] or named(after[1], names)) else ""


def with_name(said: str, keywords: list[str], names: list[str]) -> bool:
    """Does the goodbye itself name the NPC ("Bye, Hulda", "Good luck, Jon. Bye")? "Bye Sam, I'm staying here with Hulda" doesn't."""
    whole, words = called(names)
    name, bye = f"(?:{'|'.join(whole + words) or '(?!)'})", f"(?:{'|'.join(map(re.escape, keywords))})"
    after = rf"\b{bye}\b\W+(?:(?:{bye}|to you|now|then|for now|my|dear|old|mister|lady|captain|jarl)\W+){{0,3}}{name}\b"
    spoken_to = r"(?:^|[,.!?;]\s*|\b(?:night|day|evening|luck|care|thanks|thank you|okay|ok|well|right|hey|dear|captain|jarl)\W+)"
    before = rf"{spoken_to}{name}(?:\W+{name})?\W+(?:(?:and|so|well|then|now|okay|ok|good|night|{bye})\W+){{0,2}}{bye}\b"
    return bool(re.search(after, said.lower()) or re.search(before, said.lower()))


def apply() -> None:
    is_goodbye, start = Conversation._Conversation__has_conversation_ended, Conversation.start_conversation
    ask = ClientBase.streaming_call
    unclear = []   # a goodbye, the question to the model about it, and what ends the talk

    def has_conversation_ended(self, text):
        if not is_goodbye(self, text):
            return False
        talk, keywords = self._Conversation__messages, self._Conversation__end_conversation_keywords   # the last message holds these words
        names = [c.name for c in self.context.npcs_in_conversation.get_non_player_characters()]
        if with_name(text, keywords, names):
            return True
        before, now = next((m for m in talk[-2::-1] if isinstance(m, UserMessage)), None), time.monotonic()
        ignored = getattr(before, "not_for_npc", None)
        lately = ignored and now - ignored < FRIEND
        if lately:
            again = is_goodbye(self, before.text)
            if again and now - ignored >= AGAIN:
                return True
            # "Uh" says nothing about the friend
            if again or only_goodbye(text, keywords) and len(before.text.split()) > 2:
                talk[-1].not_for_npc = ignored if again else now   # counted from the first: you can't be ignored for long
                log.info("A goodbye right after words that were not for the NPC: the talk goes on")
                return False
        if only_goodbye(text, keywords) or says_goodbye(text) and not lately:
            return True
        config, people = self.context.config, self.context.npcs_in_conversation
        question = message_thread(config, QUESTION.format(player=people.get_player_character().name, npc=" and ".join(names), one=names[0].split()[0]))
        question.add_message(UserMessage(config, text))
        unclear[:] = talk[-1], question, question_after(text, keywords, names), self.output_manager.set_end_conversation_requested
        return False

    def start_conversation(self):
        self.output_manager.clear_end_conversation_requested()   # from the last talk, if you walked away at that moment
        return start(self)

    async def streaming_call(self, messages, *args, **kwargs):
        heard = messages.get_last_message() if isinstance(messages, message_thread) else None
        if unclear and heard is unclear[0]:
            _, question, more, end_talk = unclear
            said = ""
            try:
                async with asyncio.timeout(PATIENCE), contextlib.aclosing(ask(self, question, False)) as answer:
                    async for part in answer:
                        said += part[1] if isinstance(part, tuple) and part[0] == "content" else ""
                        if len(said) > 20:
                            break
            except Exception as e:
                log.warning(f"The model didn't say whom a goodbye was for ({type(e).__name__}: {e})")
            if "other" not in said.lower():
                heard.is_system_generated_message = True   # as Mantella does with a goodbye: not a part of the memories
                end_talk()   # Mantella looks at this when the NPC has no more to say
                return
            log.info("A goodbye, but not for the NPC: the talk goes on")
            if more:   # is that for the NPC? The model decides, as with all other words
                heard.text = more
            else:
                heard.not_for_npc = time.monotonic()
        if getattr(heard, "not_for_npc", None):
            return   # silence
        async with contextlib.aclosing(ask(self, messages, *args, **kwargs)) as answer:
            async for part in answer:
                yield part

    Conversation._Conversation__has_conversation_ended = has_conversation_ended
    Conversation.start_conversation = start_conversation
    ClientBase.streaming_call = streaming_call
