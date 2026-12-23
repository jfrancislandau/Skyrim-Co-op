"""Words that were not for the NPC leave no trace in the talk. Written for Mantella 0.14.

The microphone also hears the players talk to each other. The project's prompt (tools/mantella_mirror.py) lets an NPC
answer that with nothing but a note, "(Name now says ..., not for me)", which nobody hears. Mantella keeps the words all
the same, so the model reads them again with your next question, sometimes takes both for chatter, and the NPC may
remember them as part of the talk. Now they are left out of what the model reads, of the memories and of the talk's log.
What happened in the game meanwhile (a fight, nightfall) reaches the NPC once, with your next words, whoever they were for.
It is kept, and comes with the next words that are for the NPC.

Now and then the model stops after its note although the words were for the NPC, or takes your last words for the ones
before. Nothing has been said aloud by then, so it is asked once more.

The note repeats your words, and Mantella counted its sentences as part of the answer, which has 4 at most. After you said
three sentences in one go the NPC had nothing left to answer with. Now only what is said aloud counts.
"""
import copy
import logging
import re
import time

from src.llm.client_base import ClientBase
from src.llm.message_thread import message_thread
from src.llm.messages import UserMessage
from src.llm.output.max_count_sentences_parser import max_count_sentences_parser
from src.llm.sentence_content import SentenceTypeEnum

# All that is left of such an answer: the stop words "ot for me)" and "ot for us)" end it inside its note. The whole note
# comes from a model without them: a player who chose their own llm_params keeps those
NOTE = re.compile(r"\s*(?:[^\n(:]{1,40}:\s*)?\([^)]*,\s*n(?:ot for (?:me|us)\)?)?\s*")
ONLY_NOTE = re.compile(r"\s*(?:[^\n(:]{1,40}:\s*)?\([^)]*\)?\s*")

EVENTS = "_UserMessage__ingame_events"   # what happened in the game since the player's last words
MOST_EVENTS = 5   # with one line, like Mantella's own setting; the newest stay
INTERRUPTING = "Interrupting..."   # an event too: these words cut the NPC off. Says nothing about the next ones

log = logging.getLogger("Mantella")


class OnlyEvents(UserMessage):
    """What happened in the game while the player said something that was not for the NPC."""
    def get_formatted_content(self) -> str:
        return self.get_ingame_events_text().strip()


def without_ignored(messages: list) -> list:
    """The talk without the words that were not for the NPC. What happened meanwhile moves to the player's next words."""
    talk, waiting, ignored = [], [], None
    for m in messages:
        if getattr(m, "not_for_npc", False):
            waiting, ignored = waiting + [e for e in getattr(m, EVENTS) if e != INTERRUPTING], m
        elif waiting and isinstance(m, UserMessage):
            m, own = copy.copy(m), getattr(m, EVENTS)
            setattr(m, EVENTS, (waiting + own)[-max(MOST_EVENTS, len(own)):])
            waiting = []
            talk.append(m)
        else:
            talk.append(m)
    if waiting:   # the talk ended before the player spoke to the NPC again
        rest = copy.copy(ignored)
        rest.__class__ = OnlyEvents
        setattr(rest, EVENTS, waiting[-MOST_EVENTS:])
        talk.append(rest)
    return talk


def unsure(said: str, heard: str) -> bool:
    """The answer is only its note, and the note doesn't settle it: it says "for me", or it repeats other words than the last ones."""
    if not ONLY_NOTE.fullmatch(said):
        return False
    if not NOTE.fullmatch(said):
        return True
    noted = set(re.findall(r"\w+", said.split(" says ", 1)[-1].rsplit(",", 1)[0].lower()))
    return 2 * len(noted & set(re.findall(r"\w+", heard.lower()))) < len(noted)


def apply() -> None:
    ask, count = ClientBase.streaming_call, max_count_sentences_parser.modify_sentence_content

    async def streaming_call(self, messages, *args, **kwargs):
        heard = messages.get_last_message() if isinstance(messages, message_thread) else None
        for last_try in (False, True):
            said = ""
            async for part in ask(self, messages, *args, **kwargs):
                if isinstance(part, tuple) and part[0] == "content":
                    said += part[1]
                yield part
            if last_try or not isinstance(heard, UserMessage) or not unsure(said, heard.text):
                break
            log.info("Only a note and no answer: asking once more")
        if isinstance(heard, UserMessage) and NOTE.fullmatch(said):
            heard.not_for_npc = time.monotonic()   # goodbye.py asks when
            log.info("Not for the NPC: the last words are left out of the talk")

    def count_spoken(self, sentence, last, settings):
        return (sentence, last) if sentence.sentence_type == SentenceTypeEnum.NARRATION else count(self, sentence, last, settings)

    def without_chatter(name: str) -> None:
        whole = getattr(message_thread, name)
        setattr(message_thread, name, staticmethod(lambda messages: whole(without_ignored(messages))))

    ClientBase.streaming_call = streaming_call
    max_count_sentences_parser.modify_sentence_content = count_spoken
    for name in ("transform_to_openai_messages", "transform_to_dict_representation", "transform_to_text"):
        without_chatter(name)
