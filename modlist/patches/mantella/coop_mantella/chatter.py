"""Words that were not for the NPC leave no trace in the talk. Written for Mantella 0.14.

The microphone also hears the players talk to each other. The project's prompt (tools/mantella_mirror.py) lets an NPC
answer that with nothing but a note, "(Name now says ..., not for me)", which nobody hears. Mantella keeps the words all
the same, so the model reads them again with your next question, sometimes takes both for chatter, and the NPC may
remember them as part of the talk. Now they are left out of what the model reads, of the memories and of the talk's log.
"""
import logging
import re

from src.llm.client_base import ClientBase
from src.llm.message_thread import message_thread
from src.llm.messages import UserMessage

# All that is left of such an answer: the stop words "ot for me)" and "ot for us)" end it inside its note
NOTE = re.compile(r"\s*(?:[^\n(:]{1,40}:\s*)?\([^)]*,\s*n\s*")

log = logging.getLogger("Mantella")


def apply() -> None:
    ask = ClientBase.streaming_call

    async def streaming_call(self, messages, *args, **kwargs):
        heard, said = messages.get_last_message() if isinstance(messages, message_thread) else None, ""
        async for part in ask(self, messages, *args, **kwargs):
            if isinstance(part, tuple) and part[0] == "content":
                said += part[1]
            yield part
        if isinstance(heard, UserMessage) and NOTE.fullmatch(said):
            heard.not_for_npc = True
            log.info("Not for the NPC: the last words are left out of the talk")

    def without_chatter(name: str) -> None:
        whole = getattr(message_thread, name)
        setattr(message_thread, name, staticmethod(lambda messages: whole([m for m in messages if not getattr(m, "not_for_npc", False)])))

    ClientBase.streaming_call = streaming_call
    for name in ("transform_to_openai_messages", "transform_to_dict_representation", "transform_to_text"):
        without_chatter(name)
