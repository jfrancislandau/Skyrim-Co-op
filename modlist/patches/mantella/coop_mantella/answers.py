"""An NPC's answer always comes to an end. Written for Mantella 0.14.

When a spoken line can't be made, for example because its sound file is still open in another program (voice.py takes care
of the usual cause), the thread that makes the answer stops in the middle, and Mantella waits for the rest of that answer
for ever: no NPC says a word until Mantella is started again. Now the line is tried again. If it can't be made at all, the
game says so and the conversation ends, and the next one works.

An error while Piper speaks, also voice.py's after its own second try, never gets here: Mantella answers that one with the
same message itself. What does get here is an error in what Mantella does with the finished sound file.
"""
import logging
import time

from src.llm.sentence import Sentence
from src.llm.sentence_content import SentenceContent
from src.output_manager import ChatManager

log = logging.getLogger("Mantella")


def apply() -> None:
    make = ChatManager.generate_sentence

    def generate_sentence(self, content):
        for wait in (0.1, 0.5, 0):
            try:
                return make(self, content)
            except Exception as e:
                problem = e
                log.warning(f"A voice line failed ({type(e).__name__}: {e})")
                time.sleep(wait)
        return Sentence(SentenceContent(content.speaker, content.text, content.sentence_type, True), "", 0, f"Text-to-Speech Error: {problem}")

    ChatManager.generate_sentence = generate_sentence
