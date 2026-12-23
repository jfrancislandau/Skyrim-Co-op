"""Ending a conversation works at once and closes the microphone. Written for Mantella 0.14.

The game ends a conversation when you walk away (the Co-op Mantella Range mod), but Mantella handles the game's requests
one at a time, and the one for your words waits until you say something. "End the conversation" waited behind it, and
afterwards nothing closed the microphone: it went on listening until the next conversation. Now:
- the game's requests run on a thread of their own, still one at a time and in order, so "end" is seen when it arrives
- "end" stops the waiting for your words; the request that waited gets a reply that the game ignores
- a conversation that ends closes the microphone first, then writes the NPC's memories, and what was half heard is lost
- when the game has asked nothing for 30 seconds (you closed it or loaded another save), the microphone closes too.
  If the game was only paused, Mantella opens it again by itself with the next request.
"""
import asyncio
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from fastapi import Request
from src.conversation.conversation import Conversation
from src.stt.stt import Transcriber

import coop_mantella

END = "mantella_end_conversation"
IGNORED = {"mantella_reply_type": "mantella_init_completed"}   # the game does nothing with this reply
QUIET_SECONDS = 30.0

log = logging.getLogger("Mantella")
leaving = threading.Event()   # "end" has arrived, and an older request may still be waiting for the player's words


class Left(Exception):
    """The conversation is ending: stop waiting for the player."""


class Words(threading.Event):
    """Mantella's "the player has said something" event, but the wait ends when the conversation does."""

    def wait(self, timeout=None):
        until = None if timeout is None else time.monotonic() + timeout
        while True:
            if leaving.is_set():
                raise Left
            left = 0.1 if until is None else min(0.1, until - time.monotonic())
            if left <= 0:
                return self.is_set()
            if super().wait(left):
                return True


class Body:
    """What Mantella's own request handler needs of a request that has already been read."""

    def __init__(self, data):
        self.data = data

    async def json(self):
        return self.data


def close_mic(stt) -> None:
    stt.stop_listening()   # does nothing if it is closed
    stt._current_transcription = ""
    stt._transcription_ready.clear()


def apply() -> None:
    routes = coop_mantella.app.router.routes
    route = next(r for r in routes if getattr(r, "path", None) == "/mantella")
    handler = route.endpoint
    made, spoken, finish = Transcriber.__init__, Transcriber.has_player_spoken.fget, Conversation.end
    mic = []   # Mantella's one Transcriber, once there is one
    game = ThreadPoolExecutor(1, "game")
    ending = threading.Event()   # an "end" is waiting or being handled
    quiet = [threading.Timer(0, print)]

    def init(self, *args, **kwargs):
        made(self, *args, **kwargs)
        self._transcription_ready = Words()
        mic[:] = [self]

    def has_player_spoken(self) -> bool:
        if leaving.is_set():
            raise Left
        return spoken(self)

    def end(self, *args, **kwargs):
        if self.stt:
            close_mic(self.stt)
        return finish(self, *args, **kwargs)

    def nobody_there():
        if mic and mic[0].is_listening:
            log.info("Nothing from the game for a while: closing the microphone")
            close_mic(mic[0])

    def answer(data, is_end: bool):
        quiet[0].cancel()
        if is_end:
            leaving.clear()
        try:
            return asyncio.run(handler(Body(data)))
        except Left:
            return IGNORED
        finally:
            if is_end:
                ending.clear()
            quiet[0] = threading.Timer(QUIET_SECONDS, game.submit, (nobody_there,))
            quiet[0].daemon = True
            quiet[0].start()

    async def mantella(request: Request):
        data = await request.json()
        is_end = isinstance(data, dict) and data.get("mantella_request_type") == END
        if is_end:
            if ending.is_set():   # walked away while the goodbye was still being handled: one end is enough
                return IGNORED
            ending.set()
            leaving.set()
        return await asyncio.get_running_loop().run_in_executor(game, answer, data, is_end)

    Transcriber.__init__ = init
    Transcriber.has_player_spoken = property(has_player_spoken)
    Conversation.end = end
    place = routes.index(route)
    coop_mantella.app.post("/mantella")(mantella)
    routes[place] = routes.pop()
