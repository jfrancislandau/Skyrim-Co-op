"""All that the model writes for the voice is heard, up to a length that somebody listens to. Written for Mantella 0.14.

Mantella takes a word before a colon for a speaker or an action. If it knows neither, it throws the rest of the answer
away: "Chain Lightning: that keeps them off" was silence. Now such a colon becomes a comma. With several NPCs, "Braith
Battle-Born:" (the wrong family) stopped the answer too: a first name that belongs to one of them is enough.
A last sentence that trails off ("bad for one's health...") or has no full stop was never spoken either: now it gets one.
Quotation marks are left out: the voice doesn't speak them, and the game's subtitles showed them in halves.
The prompt asks for 20 words, or 30 from several NPCs, and with three of them everybody gave a speech all the same. So the
answer ends with the sentence that reaches ENOUGH, after 10 to 15 seconds of speech. Lower limits (20 and 28) were tried: the talks got worse.
Two NPCs who talk to each other without the player have no such limit: there one answer of the model is the whole talk.
"""
import re

from src.llm.client_base import ClientBase
from src.output_manager import ChatManager

ENOUGH = 28, 34   # words of one NPC, and of several, to a player
HOLD = 45   # characters that wait for a possible name at the start of each line, with several NPCs only


class Tidy:
    """The answer, piece by piece as it comes. names: the NPCs and the player. words: what an action is called, such as "Barter"."""

    def __init__(self, names: list[str], words: list[str], many: bool, marks: str = '"\u201c\u201d', to_player: bool = True):
        self.full, self.many, self.marks = names, many, marks
        self.enough = ENOUGH[many] if to_player else 10 ** 6
        self.known = [w.lower() for n in names for w in (n, *n.split())] + [w.lower() for w in words] + ["player"]
        self.said, self.done = "", False   # without names and notes; done: the rest is left out
        self.dots = ""   # full stops wait for the next word: is it the end?
        self.line, self.held, self.depth = "", "", 0   # the line so far, what waits, and open brackets: nobody hears what is in them

    def feed(self, text: str) -> str:
        out = ""
        for c in text:
            if c in ".\u2026" or self.dots and c.isspace():
                self.dots += c
            else:
                out += self.waiting() + self.one(c)
        return out

    def waiting(self) -> str:
        dots, self.dots = self.dots, ""
        return "".join(self.one(c) for c in dots)

    def end(self) -> str:
        """What is left when the model has finished."""
        if self.dots or not self.depth and re.search(r"[\w,]\s*$", self.said):
            self.dots = "."
        return self.waiting() + self.rest()

    def one(self, c: str) -> str:
        ended = re.search(r"(?:^|[^.])[.!?]\)?$", self.line)   # but not "Ah..."
        self.done = self.done or bool(c.isspace() and not self.depth and ended and len(self.said.split()) >= self.enough)
        self.depth = max(0, self.depth + (c in "([") - (c in ")]"))
        if self.done or c in self.marks:
            return ""
        if not self.depth and c != ")":
            self.said += c
        if c == "\n":
            out, self.line = self.rest() + c, ""
            return out
        if c == ":" and not self.depth:
            name = self.whose(self.line)
            if name or self.is_known(self.line):
                self.said = self.said[:-len(self.line) - 1]   # nobody speaks "Braith:"
            if name and self.held:
                out, self.line, self.held = name + ":", "", ""
                return out
            c = ":" if self.is_known(self.line) else ","
            out = self.rest() + c
            self.line = "" if c == ":" else self.line + c
            return out
        start = not self.line.strip()
        self.line += c
        if self.many and not self.depth and (self.held or start) and len(self.held) < HOLD and c not in ".!?,;)":
            self.held += c
            return ""
        return self.rest() + c

    def rest(self) -> str:
        out, self.held = self.held, ""
        return out

    def is_known(self, before: str) -> bool:
        return any(before.strip().lower().endswith(w) for w in self.known)

    def whose(self, before: str) -> str:
        """The full name for "Braith Battle-Born", if Braith is here and nobody of that whole name is."""
        said = before.split()
        if not self.many or not 1 < len(said) < 5 or before.strip().lower() in [n.lower() for n in self.full]:
            return ""
        mine = [n for n in self.full if n.split()[0].lower() == said[0].lower()]
        return mine[0] if len(mine) == 1 else ""


def apply() -> None:
    ask, respond = ClientBase.streaming_call, ChatManager.process_response

    async def process_response(self, active_character, blocking_queue, messages, characters, actions, *args, **kwargs):
        config = self._ChatManager__config
        names = [c.name for c in characters.get_all_characters()]
        messages.tidy = lambda: Tidy(names, [a.keyword for a in actions or []], characters.contains_multiple_npcs(),
                                     "" if any(config.speech_start_indicators) or any(config.speech_end_indicators) else Tidy.__init__.__defaults__[0],
                                     characters.contains_player_character())
        await respond(self, active_character, blocking_queue, messages, characters, actions, *args, **kwargs)

    async def streaming_call(self, messages, *args, **kwargs):
        tidy = messages.tidy() if hasattr(messages, "tidy") else None
        answer = ask(self, messages, *args, **kwargs)
        async for part in answer:
            if tidy and isinstance(part, tuple) and part[0] == "content":
                part = (part[0], tidy.feed(part[1]))
            if not isinstance(part, tuple) or part[1]:
                yield part
            if tidy and tidy.done:
                await answer.aclose()   # the model needn't write the rest
                return
        if tidy and (rest := tidy.end()):
            yield "content", rest

    ChatManager.process_response = process_response
    ClientBase.streaming_call = streaming_call
