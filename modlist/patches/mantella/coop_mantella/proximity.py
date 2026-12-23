"""Ending a conversation works at once and closes the microphone. Written for Mantella 0.14.

The game ends a conversation when you walk away (the Co-op Mantella Range mod), but Mantella handles the game's requests
one at a time, and the one for your words waits until you say something. "End the conversation" waited behind it, and
afterwards nothing closed the microphone: it went on listening until the next conversation. Now:
- the game's requests run on a thread of their own, still one at a time and in order, so a new one is seen when it arrives
- "end" stops the waiting for your words; the request that waited gets a reply that the game ignores. So does the start
  of a new conversation, whatever became of the old one
- a conversation that ends closes the microphone first, then writes the NPC's memories, and what was half heard is lost
- when the game closes or crashes while a request waits, the conversation ends the same way
- when the game has asked nothing for 30 seconds, the microphone closes too. If the game was only paused, Mantella opens
  it again by itself with the next request
- after 30 seconds of silence the waiting request gets Mantella's normal reply with nothing to say, and the game asks
  again at once. A game that has loaded a save from before the conversation doesn't ask, and then the microphone closes
- each time the game asks, Mantella notes who is near if that has changed, and the NPC gets only the last 5 events with
  your next words. So after a silence only the newest of these notes stays, or they would push out what really happened
- the Co-op Mantella Range mod can ask whether the last conversation is still being saved
- while the game adds somebody it can send its list of who talks half done: those still to come have no id in it, or are
  None. Mantella takes them, and even the NPC who already talks, for gone; with nobody left the AI makes up a narrator,
  and with a None the conversation ends. Such a list is left out: the game sends the whole one next
"""
import asyncio
import itertools
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from fastapi import Request
from src.conversation.conversation import Conversation
from src.stt.stt import Transcriber

import coop_mantella

INIT = "mantella_initialize"   # the first request of a new conversation. The next comes when the game has collected who is there
START, END = "mantella_start_conversation", "mantella_end_conversation"
OVER = {INIT, START, END}   # after one of these, nobody waits for an older conversation's words
IGNORED = {"mantella_reply_type": "mantella_init_completed"}   # the game does nothing with this reply
NOTHING_TO_SAY = {"mantella_reply_type": "mantella_npc_talk"}  # what Mantella replies to your words; the game goes on asking
QUESTION, SAVING = "coop_question", "coop_saving"   # see CoopMantellaRange.psc
PEOPLE, ID = "mantella_actors", "mantella_actor_baseid"
QUIET_SECONDS = 30.0
GONE_SECONDS = 0.5   # how often to look whether the game is still there
NEARBY = "Characters nearby"   # how Mantella's notes about who is near begin (context.py)

log = logging.getLogger("Mantella")


class Turn:
    """The game's requests by number, in the order in which they arrive."""
    running = 0     # the one being handled
    over = 0        # older ones than this one stop waiting for the player
    since = 0.0     # when the running one began


class Left(Exception):
    """The conversation is over: stop waiting for the player."""


class Silence(Exception):
    """Nobody has said anything for a while."""


def check_left() -> None:
    if Turn.running < Turn.over:
        raise Left


class Words(threading.Event):
    """Mantella's "the player has said something" event, but the wait ends when the conversation does."""

    def __init__(self, stt):
        super().__init__()
        self.stt = stt

    def wait(self, timeout=None):
        until = None if timeout is None else time.monotonic() + timeout
        while True:
            check_left()
            left = 0.1 if until is None else min(0.1, until - time.monotonic())
            if left <= 0:
                return self.is_set()
            if super().wait(left):
                return True
            if until is None and time.monotonic() - Turn.since > QUIET_SECONDS and not self.stt._speech_detected and not self.is_set():
                raise Silence


class Body:
    """What Mantella's own request handler needs of a request that has already been read."""

    def __init__(self, data):
        self.data = data

    async def json(self):
        return self.data


def only_whole_lists(data: dict) -> None:
    people = data.get(PEOPLE)
    if not isinstance(people, list):
        return
    whole = [p for p in people if p and ID in p]
    if whole and len(whole) == len(people):
        return
    log.info("The game is still adding somebody to the conversation")
    if data.get("mantella_request_type") == START:   # it needs somebody to talk to
        data[PEOPLE] = whole
    else:   # not a part of it: Mantella lets those go who aren't on the list
        del data[PEOPLE]


def forget_passers_by(events: list) -> None:
    """Of Mantella's notes about who is near, keep only the newest; everything else stays, in order."""
    notes = [i for i, e in enumerate(events) if e.startswith(NEARBY)]
    for i in reversed(notes[:-1]):
        del events[i]


def close_mic(stt) -> None:
    stt.stop_listening()   # does nothing if it is closed
    stt._current_transcription = ""
    stt._transcription_ready.clear()


def apply() -> None:
    routes = coop_mantella.app.router.routes
    route = next(r for r in routes if getattr(r, "path", None) == "/mantella")
    handler = route.endpoint
    made, spoken, finish = Transcriber.__init__, Transcriber.has_player_spoken.fget, Conversation.end
    listen = Conversation.process_player_input
    mic = []   # Mantella's one Transcriber, once there is one
    game = ThreadPoolExecutor(1, "game")
    numbers = itertools.count(1)
    ending = threading.Event()   # an "end" is waiting or being handled
    ended = threading.Event()    # the last conversation is over, or about to be, and no new one has started
    quiet = [threading.Timer(0, print)]
    Turn.running = Turn.over = 0

    def init(self, *args, **kwargs):
        made(self, *args, **kwargs)
        self._transcription_ready = Words(self)
        mic[:] = [self]

    def has_player_spoken(self) -> bool:
        check_left()
        return spoken(self)

    def process_player_input(self, *args, **kwargs):
        try:
            return listen(self, *args, **kwargs)
        except Silence:
            forget_passers_by(self.context.get_context_ingame_events())
            raise

    def end(self, *args, **kwargs):
        if self.stt:
            close_mic(self.stt)
        return finish(self, *args, **kwargs)

    def nobody_there():
        if mic and mic[0].is_listening:
            log.info("Nothing from the game for a while: closing the microphone")
            close_mic(mic[0])

    def answer(number: int, data, is_end: bool):
        quiet[0].cancel()
        Turn.running, Turn.since = number, time.monotonic()
        try:
            return asyncio.run(handler(Body(data)))
        except Left:
            return IGNORED
        except Silence:
            return NOTHING_TO_SAY
        finally:
            if is_end:
                ending.clear()
            quiet[0] = threading.Timer(QUIET_SECONDS, game.submit, (nobody_there,))
            quiet[0].daemon = True
            quiet[0].start()

    def take(data):
        """Put a request in the queue; None if it is an "end" too many."""
        kind = data.get("mantella_request_type") if isinstance(data, dict) else None
        number = next(numbers)
        if kind == END:
            if ending.is_set():   # walked away while the goodbye was still being handled: one end is enough
                return None
            ending.set()
            ended.set()
        elif kind in (INIT, START):
            ended.clear()
        if kind in OVER:
            Turn.over = number
        return asyncio.get_running_loop().run_in_executor(game, answer, number, data, kind == END)

    async def mantella(request: Request):
        data = await request.json()
        if isinstance(data, dict) and data.get(QUESTION) == "saving?":
            return {**IGNORED, SAVING: "yes" if ended.is_set() else "no"}
        if isinstance(data, dict):
            only_whole_lists(data)
        reply = take(data)
        if not reply:
            return IGNORED
        while not (await asyncio.wait({reply}, timeout=GONE_SECONDS))[0]:
            if await request.is_disconnected():
                log.info("The game is gone: ending the conversation")
                take({"mantella_request_type": END})
                return IGNORED
        return reply.result()

    Transcriber.__init__ = init
    Transcriber.has_player_spoken = property(has_player_spoken)
    Conversation.end = end
    Conversation.process_player_input = process_player_input
    place = routes.index(route)
    coop_mantella.app.post("/mantella")(mantella)
    routes[place] = routes.pop()
