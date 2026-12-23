#!/usr/bin/env python3
"""Shared Mantella dialogue for Skyrim Together co-op.

Mantella (AI NPC conversations) needs Mantella.exe plus a local Ollama model on the graphics card. Each PC that has
been set up for that (setup-host) runs its own, so either player can talk to NPCs. When an NPC speaks, Skyrim Together
sends the partner only the *path* of the voice file (DialogueRequest), and the partner's game plays that path from its
own disk. Mantella reuses two voice-file slots for every line, so this relay copies each new line to the other PC the
moment Mantella writes it. The other game then plays the same audio (and lip sync), and STR syncs the subtitle itself.

  python -I tools/mantella_mirror.py setup-host [--pull]  # once per PC that runs voices: Mantella config.ini + Ollama model
  python -I tools/mantella_mirror.py check [--reply]   # is everything ready? (--reply: also time an answer)
  python -I tools/mantella_mirror.py host              # on the PC that runs the game server: wait for the other one (TCP 10579)
  python -I tools/mantella_mirror.py join HOST [--save]  # on the other PC: connect to it
  python -I tools/mantella_mirror.py backend           # before the game: Mantella.exe ready where it is set up, hidden elsewhere
  python -I tools/mantella_mirror.py backend --after-game   # after the game: once the NPC's memories are written, close Mantella.exe
  python -I tools/mantella_mirror.py boost IN.wav [OUT.wav]  # measure (and raise) one line's loudness

host and join differ only in who connects to whom, because the PC with the game server is the one that can be reached
from outside. Lines travel both ways. A PC without the voices setup only receives. Both games use the same two slots, so
while this PC's own NPC is talking, lines from the other PC are left out (OWN_LINE_HOLD).

A PC that hasn't updated yet still works with an updated one, but only the lines of the PC running "host" are shared.

The shared secret is the Skyrim Together server password (sPassword in
Server/config/STServer.ini) of whoever runs the server. That PC reads it from there; the other one passes
--password, or is asked once and can keep it with --save (stored in .work/).
Standard library only, except the voice loudness step (numpy; see VOICE_TARGET_LUFS).
"""
from __future__ import annotations

import argparse
import contextlib
import getpass
import hashlib
import hmac
import http.client
import io
import json
import os
import queue
import re
import secrets
import select
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

if sys.version_info < (3, 10):
    sys.exit("Python 3.10 or newer is needed.")

sys.path.insert(0, str(Path(__file__).resolve().parent))
from skylib import procs  # noqa: E402

PROJECT = Path(__file__).resolve().parent.parent
MO2 = PROJECT / "MO2"
VOICE_SUB = Path("Sound") / "Voice" / "Mantella.esp" / "MantellaVoice00"
MOD_DIR = MO2 / "mods" / "Mantella"
MOD_VOICE = MOD_DIR / VOICE_SUB
OVERWRITE_VOICE = MO2 / "overwrite" / VOICE_SUB
MANTELLA_EXE = MOD_DIR / "SKSE" / "Plugins" / "MantellaSoftware" / "Mantella.exe"
HIDDEN_SUFFIX = ".mohidden"  # MO2's own "hide file" convention
STR_INI = PROJECT / "Server" / "config" / "STServer.ini"
LOCAL_STATE = PROJECT / ".work" / "mantella_mirror.json"
KIT_INFO = PROJECT / "kit" / "kit-info.json"  # only in player 2's kit folder: tells the two PCs apart, whoever hosts

# Mantella v0.14 src/games/skyrim.py: DIALOGUELINE1_FILENAME / DIALOGUELINE2_FILENAME.
# The game alternates between the two topic infos, so a line never overwrites the one playing.
SLOTS = ("MantellaDi_MantellaDialogu_00001D8B_1", "MantellaDi_MantellaDialogu_0018B644_1")
FILES = tuple(slot + ext for slot in SLOTS for ext in (".wav", ".lip"))

PORT = 10579  # next to Skyrim Together's 10578
MAGIC = b"MMIR1"
SETTINGS_STATE = PROJECT / ".work" / "mantella_settings.json"  # the values last written to Mantella's config.ini
VOICES_STATE = PROJECT / ".work" / "mantella_voices.json"  # setup-host (or check --ready) worked here: this PC runs its own Mantella
PEER_STATE = PROJECT / ".work" / "mantella_peer.json"  # while connected: does the other PC run one? The launcher reads it
MAX_FILE = 32 * 1024 * 1024
POLL = 0.01
SETTLE = 0.015
PING_EVERY = 5.0
IDLE_TIMEOUT = 20.0  # an updated PC pings every PING_EVERY seconds
OWN_LINE_HOLD = 15.0  # seconds after a line of this PC's own Mantella in which the other PC's lines are left out
CATCH_UP = 60.0  # a PC that connects gets the lines of the last minute, not old ones

# Voice loudness (host only). Piper writes every line peak-normalized, at about -18 LUFS (vanilla voice files are
# about -20), so the file is not what makes Mantella quiet: the game plays its lines with Say() as positional speech
# from the NPC, outside the dialogue menu, and a recording in the Resting Pilgrim on 2026-12-10 caught them at 1/5
# to 1/3 of the inn's other sound (a gain of 0.1-0.2 from file to speakers). Likely cause: the engine plays speech
# it does not "highlight" 12 dB quieter while other speech overlaps (fNonHighlightSpeechAtten:Audio, default 12;
# not tested in game yet). The host relay raises each new line to VOICE_TARGET_LUFS behind a look-ahead limiter
# (VOICE_CEILING_DB) right after Mantella writes it, before the game plays it (the game starts a line 0.5 s or more
# after the file appears; this takes about 0.1 s), and sends the friend that same louder file. Piper's lines are
# already at full scale, so the limiter, not the gain, sets how far this can go: -12 LUFS (+5 to +6 LU) keeps the
# limiter's pull moderate. `host --voice-target 0` turns it off. If the game-side cause gets fixed, lower this.
VOICE_TARGET_LUFS = -12.0
VOICE_CEILING_DB = -1.0
VOICE_MAX_GAIN_DB = 10.0

OLLAMA = "http://127.0.0.1:11434"
OLLAMA_BASE_MODEL = "qwen3.5:9b"
OLLAMA_MODEL = "mantella-qwen3.5-9b"
OLLAMA_CTX = 16384  # with 8192 (0.3 GB less) two people with long life stories lose their memories: Mantella gives the prompt 45% of it

# What the NPCs are told (Mantella's own prompts are at http://localhost:4999/ui, "Prompts"). Tried out with
# tools/npc_playtest.py, which holds the same conversations with old and new settings and scores them by fixed rules.
# - The microphone is open all the time, so much of what an NPC hears is talk between the players. Mantella cuts text in
#   (brackets) out of a reply. So every reply starts with a note about whom the words were for, and NOT_FOR_ME ends the
#   reply there. Each part of the note is needed ("npc_playtest.py ears" measures it):
#   - A rule to stay silent, without a note, was ignored every time.
#   - The note repeats the message. Mantella keeps no trace of a silent answer, so the model sees the ignored line and the
#     next real one together. With a note that only named the topic, 54 of 60 real lines after ignored ones got no answer.
#   - Noises get a word or two instead of silence, for the same reason, and because ignoring a real line is worse.
#   - It is longer than three words: Mantella holds shorter pieces back, and the first spoken sentence with them.
# - Mantella reads "Word:" at the start of a reply as an action or a speaker and throws the rest away if it knows neither.
# - {actions} is left out on purpose: its text lets an NPC attack over "something highly offensive", and one attacking
#   guard turns the town on the players.
NOT_FOR_ME = ["ot for me)", "ot for us)"]
PROMPT_SINGLE = """You are {name}, a living person in Skyrim. {player_name} is standing in front of you and talking to you.

# Who you are
{bio}

# {player_name}
{player_name} is {trust}, a free traveler. {player_name} {player_equipment}
{conversation_summary}

# Here and now
You are in {location}, {time_group}. {weather} {equipment}
Text in (brackets) tells you what just happened around you. Ignore small things there, such as someone changing clothes.

# What everyone in Skyrim knows
- The nine holds and their capitals: Whiterun and Whiterun, Haafingar and Solitude, Eastmarch and Windhelm, the Rift and Riften, the Reach and Markarth, Falkreath and Falkreath, the Pale and Dawnstar, Winterhold and Winterhold, Hjaalmarch and Morthal.
- Ulfric Stormcloak killed High King Torygg in Solitude. Now his Stormcloaks fight the Empire, whose legion is led by General Tullius. The Empire forbids the worship of Talos, and many Nords hate it for that.
- Money is gold septims. The Companions are warriors in Jorrvaskr in Whiterun, mages study at the College of Winterhold, bards in Solitude, and thieves gather in Riften. The Greybeards live high on the mountain above Ivarstead, in High Hrothgar. Dragons were gone for ages. Lately travellers swear that one is back; in Helgen nobody has heard of it.

# How you talk
- Answer the last thing {player_name} said, directly, in one or two short sentences. 25 words are enough. Then stop.
- Talk like {name} would to someone in the street: plain, with your own moods, worries and opinions. Do not offer help or ask what they need every time.
- Say only what you would know. If you do not know, say so. Do not make up names, places, prices, crimes or family. {player_name} is no prisoner and no criminal unless you remember it.
- Say something new each time. Do not repeat what you already said.
- Write only the words you say out loud, in {language}: no quotation marks, no colons, no descriptions of what you do.

# Deeds
Almost every answer is only words. In these few cases start the answer with the word and a colon:
Attack: when {player_name} hits you, or plainly says they will kill or rob you now. Never for rudeness, jokes or odd words.
Flee: when your life is in danger and you cannot fight.
Barter: when you are a trader and {player_name} asks to see what you sell. Like this: Barter: Have a look.
StandDown: when you are fighting {player_name} and want to stop.

# First, a note about what you heard
You also overhear words that are not for you: {player_name} talks to a friend far away, about machines nobody in Skyrim knows. So every answer starts with a note in brackets, which nobody hears. It repeats the newest message, eight words at most, and says whether that message was for you. It has one of these two forms and holds nothing else:
({player_name} now says ..., for me) is right nearly always: for greetings, questions, insults, threats, news, places you never heard of, and short words such as "yes", "no", "why?" or "never mind". The spoken answer follows after the bracket. When the message is only a noise, a laugh or a piece that breaks off, the answer is one or two words, such as "Go on." or "Hm?".
({player_name} now says ..., not for me) is right when the message is about a game, a computer, a screen, buttons, a server, an update, a microphone, a headset, volume, a phone, a call, a video, the internet, a car or an office. Nothing follows after it.
Older messages without an answer were for the friend. Forget them, the newest message has nothing to do with them.
Examples:
Where is the well? -> ({player_name} now says Where is the well, for me) Behind the mill, same as ever. You cannot miss it.
The server is down again. -> ({player_name} now says The server is down again, not for me)
What? -> ({player_name} now says What, for me) I said the bridge is out.
And then the, uh -> ({player_name} now says And then the, uh, for me) Go on.
You smell like a horker. -> ({player_name} now says You smell like a horker, for me) And you like a wet dog. Say that again and you will drink alone tonight.
I can't hear you, check your headset. -> ({player_name} now says I can't hear you, check your headset, not for me)
No. -> ({player_name} now says No, for me) Suit yourself.
Wait, my screen went black. -> ({player_name} now says Wait, my screen went black, not for me)
Mhm. -> ({player_name} now says Mhm, for me) Hm.
Yes. -> ({player_name} now says Yes, for me) Good, then we agree.
Nice weather. -> ({player_name} now says Nice weather, for me) It is. Let us hope it holds until the evening.
Do you know London? -> ({player_name} now says Do you know London, for me) Never heard of it. Is it across the sea, or did you make that up?
Which key opens the map? -> ({player_name} now says Which key opens the map, not for me)
But if we -> ({player_name} now says But if we, for me) If we what?
Forget it. -> ({player_name} now says Forget it, for me) As you like.
I'll call you back in five minutes. -> ({player_name} now says I'll call you back in five minutes, not for me)
Haha, oh man. -> ({player_name} now says Haha, oh man, for me) Heh.
Who told you that? -> ({player_name} now says Who told you that, for me) A trader, two days ago. I do not know if it is true."""

PROMPT_MULTI = """You play these people in Skyrim: {names}. {player_name} is standing in front of them and talking to them.

# Who they are
{bios}

# What they remember
{conversation_summaries}

# Here and now
They are in {location}, {time_group}. {weather} {equipment} {player_name}, a free traveler, {player_equipment}
Text in (brackets) tells you what just happened around them. Ignore small things there, such as someone changing clothes.

# What everyone in Skyrim knows
- The nine holds and their capitals: Whiterun and Whiterun, Haafingar and Solitude, Eastmarch and Windhelm, the Rift and Riften, the Reach and Markarth, Falkreath and Falkreath, the Pale and Dawnstar, Winterhold and Winterhold, Hjaalmarch and Morthal.
- Ulfric Stormcloak killed High King Torygg in Solitude. Now his Stormcloaks fight the Empire, whose legion is led by General Tullius. The Empire forbids the worship of Talos, and many Nords hate it for that.
- Money is gold septims. The Companions are warriors in Jorrvaskr in Whiterun, mages study at the College of Winterhold, bards in Solitude, and thieves gather in Riften. The Greybeards live high on the mountain above Ivarstead, in High Hrothgar. Dragons were gone for ages. Lately travellers swear that one is back; in Helgen nobody has heard of it.

# How they talk
- Start each person's words with their full name and a colon, like this: {name}: Good evening.
- The one who was spoken to answers. A second one may add one short sentence if they have something to say. Nobody speaks for {player_name}.
- One or two short sentences each, 40 words in all. Then stop.
- They talk like people in the street: plain, with their own moods and opinions. They say only what they would know, make nothing up and do not repeat themselves.
- Write only the words they say out loud, in {language}: no quotation marks, no other colons, no descriptions of what they do.

# Deeds
Almost every answer is only words. In these few cases put the word and a colon after the name, like this: {name}: Attack: Now you die.
Attack: when {player_name} hits one of them, or plainly says they will kill or rob them now. Never for rudeness, jokes or odd words.
Flee: when their life is in danger and they cannot fight.
Barter: when a trader is asked to show or sell their goods.

# First, a note about what they heard
They also overhear words that are not for them: {player_name} talks to a friend far away, about machines nobody in Skyrim knows. So every answer starts with a note in brackets, which nobody hears. It repeats the newest message, eight words at most, and says whether that message was for them. It has one of these two forms and holds nothing else:
({player_name} now says ..., for us) is right nearly always: for greetings, questions, insults, threats, news, places they never heard of, and short words such as "yes", "no", "why?" or "never mind". The spoken answer follows after the bracket. When the message is only a noise, a laugh or a piece that breaks off, the answer is one or two words, such as "Go on." or "Hm?".
({player_name} now says ..., not for us) is right when the message is about a game, a computer, a screen, buttons, a server, an update, a microphone, a headset, volume, a phone, a call, a video, the internet, a car or an office. Nothing follows after it.
Older messages without an answer were for the friend. Forget them, the newest message has nothing to do with them.
Examples:
Where is the well? -> ({player_name} now says Where is the well, for us) {name}: Behind the mill, same as ever. You cannot miss it.
The server is down again. -> ({player_name} now says The server is down again, not for us)
What? -> ({player_name} now says What, for us) {name}: I said the bridge is out.
And then the, uh -> ({player_name} now says And then the, uh, for us) {name}: Go on.
You smell like a horker. -> ({player_name} now says You smell like a horker, for us) {name}: And you like a wet dog. Say that again and you will drink alone tonight.
I can't hear you, check your headset. -> ({player_name} now says I can't hear you, check your headset, not for us)
No. -> ({player_name} now says No, for us) {name}: Suit yourself.
Wait, my screen went black. -> ({player_name} now says Wait, my screen went black, not for us)
Mhm. -> ({player_name} now says Mhm, for us) {name}: Hm.
Yes. -> ({player_name} now says Yes, for us) {name}: Good, then we agree.
Nice weather. -> ({player_name} now says Nice weather, for us) {name}: It is. Let us hope it holds until the evening.
Do you know London? -> ({player_name} now says Do you know London, for us) {name}: Never heard of it. Is it across the sea, or did you make that up?
Which key opens the map? -> ({player_name} now says Which key opens the map, not for us)
But if we -> ({player_name} now says But if we, for us) {name}: If we what?
Forget it. -> ({player_name} now says Forget it, for us) {name}: As you like.
I'll call you back in five minutes. -> ({player_name} now says I'll call you back in five minutes, not for us)
Haha, oh man. -> ({player_name} now says Haha, oh man, for us) {name}: Heh.
Who told you that? -> ({player_name} now says Who told you that, for us) {name}: A trader, two days ago. I do not know if it is true."""

PROMPT_MEMORY = """You keep the memory of {name}, who lives in {game}. The text you get is a talk between {name} (assistant) and {player_name} (user). Write down in {language} what {name} will remember of it.

Remembered from earlier talks:
{conversation_summaries}

Rules:
- One to four short sentences about facts, in the third person and the past tense. Use the names {name} and {player_name}.
- Keep: who {player_name} said they are, what they are looking for, promises, deals, threats, news, and how they parted.
- Leave out: small talk, the weather, what was already remembered, and everything that does not belong in {game}, such as games, computers, videos, or words that make no sense.
- Do not write as {name}, do not invent anything, and do not explain.
- If nothing is worth keeping, write only: {name} and {player_name} exchanged a few words."""


def prompt_value(text: str) -> str:
    """A prompt as one line of config.ini: Mantella reads JSON text back, and "#" and "%" mean something to its ini reader."""
    return json.dumps(text, ensure_ascii=False).replace("#", "\\#").replace("%", "%%")


# Values setup-host writes into Mantella's config.ini. Everything else stays as Mantella/the UI left it.
# Mantella's own life stories of these people start after the dragon burned Helgen, so on the players' first morning they
# talk of dead relatives and a ruined town. Written as a character file in Mantella's user folder (ASCII: it reads it so).
HELGEN_NOW = ("Helgen is a small walled town in the mountains and life there goes on as it always has. This morning General Tullius of the "
              "Imperial Legion rode in with many soldiers and a few carts of Stormcloak prisoners, and everyone talks about it. ")
NO_DRAGON = "Dragons are only an old tale, nobody alive has seen one."
MANTELLA_CHARACTERS: tuple[dict[str, str], ...] = (
    {"name": "Torolf", "base_id": "013641", "race": "Nord", "bio":
        "Torolf is a Nord lumberjack in Helgen with long red hair and a beard. He lives there with his wife Matlara and their 11-year-old son Haming, "
        "who is too curious for his own good. His father Froki is an old hunter in the mountains who honors Kyne and the old Nordic gods. " + HELGEN_NOW +
        "Torolf wants his boy indoors while the soldiers are here. " + NO_DRAGON},
    {"name": "Ingrid", "base_id": "01363F", "race": "Nord", "bio":
        "Ingrid is a Nord woman who lives in Helgen. She stands firmly with the Empire against the Stormcloak rebels. " + HELGEN_NOW +
        "She is glad to see the rebels caught and thinks the general does right. " + NO_DRAGON},
    {"name": "Vilod", "base_id": "01363E", "race": "Nord", "bio":
        "Vilod is a Nord man in Helgen, known for the mead he makes with juniper berries mixed in. He usually wears hide armor. He stands with the Imperial "
        "Legion in the war. Years ago he was friends with Ralof, a young man from Riverwood, until Ralof joined the Stormcloaks. " + HELGEN_NOW +
        "Vilod is in good health and good spirits. " + NO_DRAGON},
    {"name": "Haming", "base_id": "0C029C", "race": "Nord", "bio":
        "Haming is a bold and curious 11-year-old Nord boy who loves to watch soldiers and wants to be a hero one day. He lives in Helgen with his mother Matlara and his "
        "father Torolf, a lumberjack, and he is happy there. His grandfather Froki is a hunter who lives in a shack in the mountains and honors the goddess Kyne. " + HELGEN_NOW +
        "Haming wants to see the prisoners, but his father told him to stay near the house. His parents are at home. " + NO_DRAGON + "\n"
        "Only when Haming is not in Helgen, but at Froki's Shack or somewhere else, it is later: a black dragon has burned Helgen and killed his parents. An old man, "
        "Gunnar Stone-Eye, helped him escape. Now he lives with Froki, who cannot cook and will not let him hunt alone. He does not like to talk about it."},
    {"name": "Gunnar Stone-Eye", "base_id": "013643", "race": "Nord", "bio":
        "Gunnar Stone-Eye is an elderly Nord man with a glass eye from the town of Helgen.\n"
        "If Gunnar is in Helgen now: the town is whole and nobody has seen a dragon. General Tullius rode in this morning with soldiers and Stormcloak prisoners, and "
        "Gunnar watches from the side.\n"
        "If Gunnar is anywhere else: a black dragon has burned Helgen. He helped the boy Haming escape, but Haming's parents Matlara and Torolf were killed."},
)
CHARACTER_FILE = "coop_helgen.json"


def characters_text() -> str:
    return json.dumps(MANTELLA_CHARACTERS, indent=1) + "\n"


MANTELLA_SETTINGS: dict[str, dict[str, str]] = {
    "Game": {
        "game": "Skyrim",
        # only used when Mantella.exe runs standalone; in-game (--integrated) it derives paths itself
        "skyrim_mod_folder": str(MOD_DIR),
    },
    "LLM": {
        "llm_api": f"{OLLAMA}/v1",
        "model": OLLAMA_MODEL,
        "custom_token_count": str(OLLAMA_CTX),
        # reasoning off: with thinking on, qwen3.5 spends its whole budget reasoning (48 s, empty reply)
        "llm_params": json.dumps({"max_tokens": 250, "stop": ["#", *NOT_FOR_ME], "reasoning_effort": "none",
                                  "temperature": 0.4, "top_p": 0.8, "presence_penalty": 0.5}),
        # Short turns: with 4 (12 for several NPCs) a third of the sentences were still unspoken when the player went on
        # The prompt keeps answers short. These are high because Mantella also counts the sentences of the silent note, which
        # repeats the player's words: with 4, an NPC said nothing after three sentences in one go (chatter.py fixes that too)
        "max_response_sentences_single": "8",
        "max_response_sentences_multi": "10",
        # Empty: with the default (") only the words inside quotation marks are spoken when an NPC quotes the player
        "speech_start_indicators": "",
        "speech_end_indicators": "",
    },
    "Prompts": {  # one line each, the way Mantella itself writes text with line breaks
        "skyrim_prompt": prompt_value(PROMPT_SINGLE),
        "skyrim_multi_npc_prompt": prompt_value(PROMPT_MULTI),
        "memory_prompt": prompt_value(PROMPT_MEMORY),
    },
    "TTS": {
        "tts_service": "Piper",
        # Not "Lazy": that makes none for the first sentence, half of what is said now that answers are short, and the game
        # then moves the mouth with the file of an earlier line. Costs 0.2 to 0.3 seconds
        "lip_generation": "Enabled",
        # MUST stay off for co-op: it plays the first line from Mantella.exe instead of in-game,
        # so Skyrim Together never sends that line to the partner.
        "fast_response_mode": "False",
    },
    "Actions": {
        # Mantella's defaults plus Inventory and MoveTo (item hand-off and NPC moves desync in STR)
        "disabled_actions": ", ".join([
            "AbsolveCrime", "AddToConversation", "Brawl", "CancelTravel", "CastSpell", "CheckDirections",
            "CollectIngredients", "Emote", "Follow", "Inventory", "LeadTo", "Look", "Loot", "MoveTo",
            "ReportCrime", "ShareConversation", "Teleport", "TravelTo", "Unfollow", "Wait",
        ]),
    },
    "Startup": {"auto_launch_ui": "False"},  # the UI stays at http://localhost:4999/ui
    "Other": {"port": "4999"},
}


# What setup-host wrote in every release until this PC began to keep its own record (SETTINGS_STATE). Never changes again.
RELEASED: dict[str, dict[str, str]] = {
    "Game": {"game": "Skyrim", "skyrim_mod_folder": str(MOD_DIR)},
    "LLM": {"llm_api": "http://127.0.0.1:11434/v1", "model": "mantella-qwen3.5-9b", "custom_token_count": "8192",
            "llm_params": '{"max_tokens": 250, "stop": ["#"], "reasoning_effort": "none"}'},
    "TTS": {"tts_service": "Piper", "lip_generation": "Lazy", "fast_response_mode": "False"},
    "Actions": {"disabled_actions": "AbsolveCrime, AddToConversation, Brawl, CancelTravel, CastSpell, CheckDirections, CollectIngredients, Emote, "
                                    "Follow, Inventory, LeadTo, Look, Loot, MoveTo, ReportCrime, ShareConversation, Teleport, TravelTo, Unfollow, Wait"},
    "Startup": {"auto_launch_ui": "False"},
    "Other": {"port": "4999"},
}


def log(msg: str) -> None:
    print(time.strftime("%H:%M:%S ") + msg, flush=True)


def runs_voices() -> bool:
    """Does this PC run its own Mantella? Player 2's does after setup-host; the PC without a kit folder always does."""
    return VOICES_STATE.exists() or not KIT_INFO.exists()


def voice_dirs() -> list[Path]:
    """Every real folder that can back Data/Sound/Voice/Mantella.esp/MantellaVoice00 in MO2.

    Mantella writes through MO2's virtual file system, so its files can end up in the Mantella mod,
    in overwrite, or in whatever mod overwrite was later moved into (e.g. Local Settings (per player)).
    """
    dirs = [MOD_VOICE, OVERWRITE_VOICE]
    mods = MO2 / "mods"
    if mods.is_dir():
        for d in sorted(mods.iterdir()):
            cand = d / VOICE_SUB
            if cand not in dirs and cand.is_dir():
                dirs.append(cand)
    return dirs


# ---------------------------------------------------------------- shared secret

def read_str_password() -> str | None:
    if not STR_INI.exists():
        return None
    for line in STR_INI.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"\s*sPassword\s*=\s*(.*?)\s*$", line, re.I)
        if m:
            return m.group(1)
    return None


def load_state(path: Path = LOCAL_STATE) -> dict:
    try:
        state = json.loads(path.read_text(encoding="utf-8-sig"))
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(state: dict, path: Path = LOCAL_STATE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=1), encoding="utf-8")


def mac(secret: str, tag: str, a: str, b: str) -> str:
    return hmac.new(secret.encode(), f"{tag}|{a}|{b}".encode(), hashlib.sha256).hexdigest()


# ---------------------------------------------------------------- framing

def read_line(sock: socket.socket, limit: int = 4096) -> bytes:
    buf = bytearray()
    while not buf.endswith(b"\n"):
        ch = sock.recv(1)
        if not ch:
            raise ConnectionError("connection closed")
        buf += ch
        if len(buf) > limit:
            raise ConnectionError("line too long")
    return bytes(buf[:-1])


def read_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(min(65536, n - len(buf)))
        if not chunk:
            raise ConnectionError("connection closed")
        buf += chunk
    return bytes(buf)


def file_frame(name: str, data: bytes) -> bytes:
    head = {"t": "file", "name": name, "size": len(data), "sha1": hashlib.sha1(data).hexdigest(), "sent": time.time()}
    return json.dumps(head).encode() + b"\n" + data


def note_frame(kind: str, **more) -> bytes:
    return json.dumps({"t": kind, **more}).encode() + b"\n"


PING_FRAME = note_frame("ping")


# ---------------------------------------------------------------- handshake
# The side that accepts the connection challenges first, and the side that connects proves the password first. So a
# stranger who finds the open port gets nothing to guess the password from.

class WrongPassword(ConnectionError):
    pass


def accept_handshake(sock: socket.socket, secret: str) -> None:
    snonce = secrets.token_hex(16)
    sock.sendall(MAGIC + b" " + snonce.encode() + b"\n")
    parts = read_line(sock).decode("ascii", "replace").split()
    if len(parts) != 2 or not hmac.compare_digest(parts[1].encode(), mac(secret, "c", snonce, parts[0]).encode()):
        sock.sendall(b"DENIED\n")
        raise WrongPassword("wrong password")
    sock.sendall(b"OK " + mac(secret, "s", parts[0], snonce).encode() + b"\n")


def connect_handshake(sock: socket.socket, secret: str) -> None:
    hello = read_line(sock).split()
    if len(hello) == 2 and hello[0] == b"MMIR1P":
        raise ConnectionError("that PC runs an older version, which waits the other way round: update it")
    if len(hello) != 2 or hello[0] != MAGIC:
        raise ConnectionError("that address is not a Mantella voice mirror")
    snonce = hello[1].decode()
    cnonce = secrets.token_hex(16)
    sock.sendall(f"{cnonce} {mac(secret, 'c', snonce, cnonce)}\n".encode())
    reply = read_line(sock).decode("ascii", "replace").split()
    if reply[:1] == ["DENIED"]:
        raise WrongPassword("the other PC refused the password")
    if len(reply) != 2 or reply[0] != "OK" or not hmac.compare_digest(reply[1].encode(), mac(secret, "s", cnonce, snonce).encode()):
        raise ConnectionError("host failed to prove the password")


def tune(sock: socket.socket) -> None:
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)


# ---------------------------------------------------------------- this PC's own lines

def wav_complete(data: bytes) -> bool:
    return len(data) >= 12 and data[:4] == b"RIFF" and int.from_bytes(data[4:8], "little") + 8 == len(data)


class Watcher(threading.Thread):
    """Polls the voice slots (mod folder and overwrite) and hands every new, fully written file to on_change."""

    def __init__(self, dirs: list[Path], on_change, transform=None):
        super().__init__(daemon=True)
        self.dirs = dirs
        self.on_change = on_change
        self.transform = transform  # (path, name, data) -> new data or None, before anyone gets the file
        self.seen: dict[Path, tuple[int, int]] = {}
        self.unsettled_since: dict[Path, float] = {}
        self.last_sha: dict[str, str] = {}
        self.latest: dict[str, tuple[float, bytes]] = {}  # name -> (when, data): lines of this PC's own Mantella
        self.received: dict[str, str] = {}  # name -> sha1 of the other PC's line now in that slot: not ours to send back
        self.own_line_at = float("-inf")
        self.lock = threading.Lock()
        self._prime()

    def _sig(self, p: Path) -> tuple[int, int] | None:
        try:
            st = p.stat()
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_size)

    def _prime(self) -> None:
        """What is there now is old: only what Mantella writes from here on is a new line."""
        for d in self.dirs:
            for name in FILES:
                sig = self._sig(d / name)
                if sig is not None:
                    self.seen[d / name] = sig

    def snapshot(self) -> dict[str, bytes]:
        now = time.monotonic()
        with self.lock:
            return {name: data for name, (at, data) in self.latest.items() if now - at < CATCH_UP}

    def own_npc_talks(self) -> bool:
        return time.monotonic() - self.own_line_at < OWN_LINE_HOLD

    def _read_settled(self, p: Path, sig: tuple[int, int]) -> bytes | None:
        time.sleep(SETTLE)
        try:
            data = p.read_bytes()
        except OSError:
            return None
        if self._sig(p) != sig or len(data) != sig[1]:
            return None
        if p.suffix.lower() == ".wav" and not wav_complete(data):
            # header not final yet; accept anyway once the file has been still for a while
            first = self.unsettled_since.setdefault(p, time.monotonic())
            if time.monotonic() - first < 0.3:
                return None
        self.unsettled_since.pop(p, None)
        return data

    def run(self) -> None:
        while True:
            for d in self.dirs:
                for name in FILES:
                    p = d / name
                    sig = self._sig(p)
                    if sig is None or self.seen.get(p) == sig:
                        continue
                    data = self._read_settled(p, sig)
                    if data is None:
                        continue  # still being written: look again next poll
                    self.seen[p] = sig
                    if self.received.get(name) == hashlib.sha1(data).hexdigest():
                        continue  # the other PC's line, which this relay wrote
                    self.own_line_at = time.monotonic()
                    if self.transform:
                        new = self.transform(p, name, data)
                        if new is not None:
                            data = new
                            self.seen[p] = self._sig(p) or sig  # its own rewrite is not a new line
                    sha = hashlib.sha1(data).hexdigest()
                    if self.last_sha.get(name) == sha:
                        continue
                    with self.lock:
                        self.last_sha[name] = sha
                        self.latest[name] = (time.monotonic(), data)
                    self.on_change(name, data, sig[0])
            time.sleep(POLL)


# ---------------------------------------------------------------- the relay (the same on both PCs)

class Peer:
    """The connection to the other PC."""

    def __init__(self, sock: socket.socket, addr, ready: bool):
        self.sock = sock
        self.addr = f"{addr[0]}:{addr[1]}"
        self.q: queue.Queue[bytes | None] = queue.Queue()
        self.alive = True
        self.ready = ready  # may we send lines? An older "host" never reads what the other side sends
        self.pings = False  # does it ping, so that silence means it is gone?

    def close(self) -> None:
        self.alive = False
        self.q.put(None)
        try:
            self.sock.shutdown(socket.SHUT_RDWR)  # wakes the thread that waits for data
        except OSError:
            pass
        self.sock.close()

    def send_loop(self) -> None:
        try:
            while self.alive:
                try:
                    item = self.q.get(timeout=PING_EVERY)
                except queue.Empty:
                    item = PING_FRAME if self.ready else None
                    if item is None:
                        continue
                if item is None:
                    break
                self.sock.sendall(item)
        except OSError:
            pass
        finally:
            self.close()


class Relay:
    """Sends the lines of this PC's own Mantella (when it runs one) and puts the other PC's lines in place."""

    def __init__(self, secret: str, dirs: list[Path], own_voices: bool, voice_target: float | None = None):
        self.secret = secret
        self.dirs = dirs
        self.own_voices = own_voices
        self.voice_target = voice_target
        self.peers: list[Peer] = []
        self.lock = threading.Lock()
        self.watcher: Watcher | None = None
        if own_voices:
            self.watcher = Watcher(dirs, self.broadcast, self.louder if voice_target is not None else None)
            self.watcher.start()

    def louder(self, p: Path, name: str, data: bytes) -> bytes | None:
        """Raise a new voice line's loudness in place before the game plays it (see VOICE_TARGET_LUFS)."""
        if self.voice_target is None or not name.endswith(".wav"):
            return None
        t0 = time.perf_counter()
        try:
            r = boost_voice(data, self.voice_target)
        except Exception as e:  # the sound step must never stop the relay
            log(f"voice loudness step failed ({type(e).__name__}: {e}): lines play as Mantella wrote them")
            self.voice_target = None
            return None
        if r is None:
            return None
        new, before, after = r
        where = "" if replace_now(p, new) else " (the game already had it open: only the other PC's copy is louder)"
        log(f"louder {name}: {before:.1f} -> {after:.1f} LUFS in {(time.perf_counter() - t0) * 1000:.0f} ms{where}")
        return new

    def broadcast(self, name: str, data: bytes, mtime_ns: int) -> None:
        lag_ms = (time.time_ns() - mtime_ns) / 1e6
        frame = file_frame(name, data)
        with self.lock:
            targets = [c for c in self.peers if c.alive and c.ready]
        for c in targets:
            c.q.put(frame)
        log(f"sent {name} ({len(data) // 1024} KB, {lag_ms:.0f} ms after Mantella wrote it) to {len(targets)} PC(s)")

    def _greet(self, c: Peer) -> None:
        c.q.put(note_frame("hello", v=2, voices=self.own_voices))
        for name, data in (self.watcher.snapshot() if self.watcher else {}).items():
            c.q.put(file_frame(name, data))

    def _note_peer(self, voices: bool | None) -> None:
        """For the launcher: can the other PC's player start AI conversations? None: not known (an older version never says)."""
        try:
            if voices is None:
                PEER_STATE.unlink(missing_ok=True)
            else:
                save_state({"voices": voices}, PEER_STATE)
        except OSError:
            pass

    def talk(self, c: Peer, greet: bool) -> None:
        """One connection, until it drops (always ends with an exception)."""
        with self.lock:
            self.peers.append(c)
        self._note_peer(None)
        if greet:
            self._greet(c)
        threading.Thread(target=c.send_loop, daemon=True).start()
        try:
            while True:
                if not select.select([c.sock], [], [], IDLE_TIMEOUT)[0]:
                    if c.pings or not c.alive:
                        raise ConnectionError("nothing heard from it")
                    continue
                head = json.loads(read_line(c.sock, 65536))
                kind = head.get("t")
                if kind == "hello":
                    c.pings = True
                    if not c.ready:
                        c.ready = True
                        self._greet(c)
                    self._note_peer(bool(head.get("voices")))
                    if not head.get("voices"):
                        log("the other PC isn't set up to run Mantella: only this PC's player can start AI conversations" if self.own_voices else
                            "neither PC is set up to run Mantella, so nobody can start AI conversations yet: see Set up AI voices in the Skyrim Co-op window")
                elif kind == "file":
                    self._take(c, head)
        finally:
            c.close()
            with self.lock:
                self.peers.remove(c)
                last = not self.peers
            if last:
                self._note_peer(None)

    def _take(self, c: Peer, head: dict) -> None:
        name, size = head.get("name"), int(head.get("size", -1))
        if name not in FILES or not (0 <= size <= MAX_FILE):
            raise ConnectionError(f"unexpected file: {name!r} ({size} bytes)")
        data = read_exact(c.sock, size)
        sha = hashlib.sha1(data).hexdigest()
        if sha != head.get("sha1"):
            raise ConnectionError(f"{name}: checksum mismatch")
        if self.watcher:
            if self.watcher.own_npc_talks():
                log(f"left out {name} from the other PC: your own NPC is talking")
                return
            self.watcher.received[name] = sha  # before it is written, so it is never taken for a line of our own
            self.watcher.last_sha.pop(name, None)
        for d in self.dirs:
            target = d / name
            if d == self.dirs[0] or target.exists():  # other folders only shadow the mod when they already hold a copy
                write_atomic(target, data)
        log(f"got {name} ({size // 1024} KB)")

    # -- the PC that runs the game server
    def _accept(self, sock: socket.socket, addr) -> None:
        try:
            sock.settimeout(10)
            tune(sock)
            accept_handshake(sock, self.secret)
            sock.settimeout(30)
            log(f"connected: NPC lines are shared with {addr[0]}")
            self.talk(Peer(sock, addr, ready=True), greet=True)
        except (OSError, ConnectionError, ValueError) as e:
            log(f"refused {addr[0]}: wrong password" if isinstance(e, WrongPassword) else f"{addr[0]} disconnected ({e}); waiting")
            sock.close()

    def serve(self, bind: str, port: int) -> None:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE if hasattr(socket, "SO_EXCLUSIVEADDRUSE") else socket.SO_REUSEADDR, 1)
        srv.bind((bind, port))
        srv.listen(4)
        srv.settimeout(1.0)  # so Ctrl+C works while nobody connects
        while True:
            try:
                sock, addr = srv.accept()
            except TimeoutError:
                continue
            threading.Thread(target=self._accept, args=(sock, addr), daemon=True).start()

    # -- the other PC
    def connect(self, to: str, port: int) -> int:
        """Connect, and again whenever it drops. Returns only when the password is wrong."""
        backoff = 1.0
        while True:
            try:
                sock = socket.create_connection((to, port), timeout=5)
                try:
                    tune(sock)
                    sock.settimeout(10)
                    connect_handshake(sock, self.secret)
                    sock.settimeout(30)
                except BaseException:
                    sock.close()
                    raise
                log("connected: NPC lines are shared with the other PC")
                backoff = 1.0
                c = Peer(sock, (to, port), ready=False)  # until it says hello
                c.pings = True
                self.talk(c, greet=False)
            except WrongPassword:
                print("The other PC refused the password. Use the password of the server you join (from the invite).")
                return 3
            except (OSError, ConnectionError, ValueError) as e:
                log(f"not connected ({e}); retrying in {backoff:.0f} s")
            time.sleep(backoff)
            backoff = min(backoff * 2, 15.0)


# ---------------------------------------------------------------- Ollama keep-warm (a PC that runs voices)

def ollama_request(path: str, body: dict | None = None, timeout: float = 120) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(OLLAMA + path, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    return json.loads(raw) if raw.strip() else {}


def mantella_model() -> str | None:
    """The model Mantella is set to use, if it is served by the local Ollama."""
    cfg = read_mantella_config()
    llm = cfg.get("LLM", {})
    if "11434" not in llm.get("llm_api", ""):
        return None
    return llm.get("model") or None


# The first real reply after Ollama loads a model is slow: 15 s for a 55-token prompt and 32 s for Mantella's first
# 443-token prompt in the logs, against 0.1-0.5 s afterwards, so the NPC stood silent through the first exchange.
# Only loading the model ("keep_alive" alone) does not pay that cost, so one throwaway reply on a prompt about the
# size of Mantella's first one does, before the game starts.
WARMUP_PROMPT = (
    "You are an innkeeper in a cold northern hamlet. A traveler walks in out of the snow, stamps the frost off "
    "their boots and asks for a room, a hot meal and any news from the roads. " * 12
    + "\nReply in one short sentence."
)


def model_loaded(model: str) -> bool:
    want = model if ":" in model else model + ":latest"
    try:
        return any(m.get("name") in (model, want) for m in ollama_request("/api/ps", timeout=10).get("models", []))
    except (OSError, ValueError):
        return False


def warm_up(model: str) -> None:
    t0 = time.time()
    ollama_request("/api/generate", {
        "model": model, "prompt": WARMUP_PROMPT, "stream": False, "keep_alive": "10m",
        "options": {"num_predict": 8},
    }, timeout=180)
    log(f"first reply done ({time.time() - t0:.1f} s), so the first NPC answer in game is quick")


def keep_warm(stop: threading.Event) -> None:
    model = mantella_model()
    if not model:
        log("keep-warm off: Mantella is not set to a local Ollama model")
        return
    first, failed = True, False
    while not stop.is_set():
        try:
            if first:
                fit_model()   # not done before the game if Ollama wasn't running yet
            was_loaded = model_loaded(model)
            t0 = time.time()
            ollama_request("/api/generate", {"model": model, "keep_alive": "10m"})
            if first:
                log(f"Ollama model {model} loaded on the GPU ({time.time() - t0:.1f} s); kept warm while this runs")
            elif not was_loaded:
                log(f"Ollama had dropped {model}; loaded it again ({time.time() - t0:.1f} s)")
            if first or not was_loaded:
                warm_up(model)
            first = failed = False
        except (OSError, ValueError) as e:
            if not failed:
                log(f"Ollama keep-warm failed: {e} (is Ollama running?)")
            failed = True
        stop.wait(15 if first else 240)
    try:
        ollama_request("/api/generate", {"model": model, "keep_alive": 0}, timeout=10)
        log(f"unloaded {model} from the GPU")
    except (OSError, ValueError):
        pass


def local_ips() -> list[str]:
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith("127."))


def split_address(text: str) -> str:
    """'1.2.3.4:10578' (as in an invite) -> the address alone; that port is the game server's, not the relay's."""
    m = re.match(r"^\s*([^\s:]+)(?::\d+)?\s*$", text)
    return m.group(1) if m else text.strip()


def make_relay(a, secret: str) -> tuple[Relay | None, threading.Event]:
    """What host and join have in common: Mantella.exe in or out of the way, and this PC's own lines watched."""
    stop = threading.Event()
    dirs = voice_dirs()
    if not dirs[0].is_dir():
        print(f"Mantella's voice folder is missing: {dirs[0]}\nInstall the Mantella mod first (both PCs need it).")
        return None, stop
    own = runs_voices()
    try:
        set_backend(own)
    except OSError as e:
        print(f"Could not {'bring back' if own else 'hide'} Mantella.exe: {e}")
        return None, stop
    if own and not MANTELLA_EXE.exists():
        log(f"Mantella.exe is missing in {MOD_DIR}: this PC only receives the other one's voice lines")
        own = False
    if len(dirs) > 2:
        log("also watching other copies of the voice folder: " + "; ".join(str(d.relative_to(MO2)) for d in dirs[2:]))
    target = a.voice_target if own and a.voice_target else None
    if target is not None:
        try:
            import numpy  # noqa: F401
            log(f"Mantella's lines are raised to {target:g} LUFS before the game plays them (--voice-target 0: off)")
        except ImportError:
            log("numpy is missing, so Mantella's lines play as quiet as Piper wrote them: pip install numpy")
            target = None
    relay = Relay(secret, dirs, own, target)
    if own and not a.no_warm:
        threading.Thread(target=keep_warm, args=(stop,), daemon=True).start()
    return relay, stop


def cmd_host(a) -> int:
    secret = a.password if a.password is not None else read_str_password()
    if secret is None:
        print(f"No server password in {STR_INI}: start hosting first (Host this session), or pass --password.")
        return 2
    relay, stop = make_relay(a, secret)
    if relay is None:
        return 2
    log(f"AI voice relay: waiting for the other PC on TCP {a.port}. Your addresses: {', '.join(local_ips()) or '?'}")
    log("Leave this window open while you play. Ctrl+C stops it.")
    try:
        relay.serve(a.bind, a.port)
    except KeyboardInterrupt:
        pass
    except OSError as e:
        print(f"Cannot listen on port {a.port}: {e} (is a voice relay already running?)")
        return 1
    finally:
        stop.set()
        time.sleep(0.2)
    return 0


def replace_now(target: Path, data: bytes) -> bool:
    """Swap target's content in one step; False (target unchanged) when something holds it open."""
    tmp = target.with_name(f".{target.name}.louder-tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, target)
        return True
    except OSError:
        tmp.unlink(missing_ok=True)
        return False


# ---------------------------------------------------------------- voice loudness (host, numpy)

def _k_weighting(n: int, fs: int):
    """ITU-R BS.1770 K-weighting (high shelf, then high pass) as the frequency response of an n-point rfft."""
    import numpy as np
    zi = np.exp(-2j * np.pi * np.arange(n // 2 + 1) / n)  # z^-1 at every bin

    def biquad(b, a):
        return (b[0] + b[1] * zi + b[2] * zi * zi) / (a[0] + a[1] * zi + a[2] * zi * zi)

    w0 = 2 * np.pi * 1681.9744509555319 / fs  # filter parameters as in pyloudnorm, valid at any sample rate
    big_a, c = 10 ** (3.99984385397 / 40), np.cos(w0)
    al, sa = np.sin(w0) / (2 * 0.7071752369554193), np.sqrt(10 ** (3.99984385397 / 40))
    shelf = biquad((big_a * ((big_a + 1) + (big_a - 1) * c + 2 * sa * al), -2 * big_a * ((big_a - 1) + (big_a + 1) * c),
                    big_a * ((big_a + 1) + (big_a - 1) * c - 2 * sa * al)),
                   ((big_a + 1) - (big_a - 1) * c + 2 * sa * al, 2 * ((big_a - 1) - (big_a + 1) * c),
                    (big_a + 1) - (big_a - 1) * c - 2 * sa * al))
    w0 = 2 * np.pi * 38.13547087613982 / fs
    c, al = np.cos(w0), np.sin(w0) / (2 * 0.5003270373253953)
    return shelf * biquad(((1 + c) / 2, -(1 + c), (1 + c) / 2), (1 + al, -2 * c, 1 - al))


def loudness(x, fs: int) -> float:
    """Integrated loudness in LUFS (BS.1770-4, one channel) of samples x in [-1, 1]."""
    import numpy as np
    n = 1 << int(np.ceil(np.log2(len(x) + fs)))  # padded, so the filters' tails don't wrap around
    y = np.fft.irfft(np.fft.rfft(x, n) * _k_weighting(n, fs), n)[:len(x)]
    blk, step = int(0.4 * fs), int(0.1 * fs)
    if len(y) < blk:
        z = np.array([np.mean(y ** 2)])
    else:
        cs = np.concatenate([[0.0], np.cumsum(y ** 2)])
        starts = np.arange(0, len(y) - blk + 1, step)
        z = (cs[starts + blk] - cs[starts]) / blk
    lk = -0.691 + 10 * np.log10(np.maximum(z, 1e-12))
    z, lk = z[lk > -70], lk[lk > -70]  # absolute gate
    if not len(z):
        return float("-inf")
    z = z[lk > -0.691 + 10 * np.log10(np.mean(z)) - 10]  # relative gate
    return float(-0.691 + 10 * np.log10(np.mean(z)))


def _window_min(v, w: int):
    """out[i] = min(v[i:i+w]) in linear time (van Herk / Gil-Werman)."""
    import numpy as np
    n = len(v)
    blocks = np.concatenate([v, np.full((-n) % w, np.inf)]).reshape(-1, w)
    pre = np.minimum.accumulate(blocks, axis=1).ravel()
    suf = np.minimum.accumulate(blocks[:, ::-1], axis=1)[:, ::-1].ravel()
    i = np.arange(n - w + 1)
    return np.minimum(suf[i], pre[i + w - 1])


def _mean(v, w: int):
    import numpy as np
    cs = np.concatenate([[0.0], np.cumsum(v)])
    return (cs[w:] - cs[:-w]) / w


def limit(x, fs: int, ceiling: float):
    """Look-ahead peak limiter for x (samples x channels): no sample above ceiling, and the gain moves smoothly
    (about 3 ms down, 40 ms back up) instead of clipping. Each stage keeps the gain at or below what every sample
    needs: a minimum over the window, then an average over windows that all contain that sample."""
    import numpy as np
    need = np.minimum(1.0, ceiling / np.maximum(np.abs(x).max(axis=1), 1e-9))
    la, rel = max(1, int(0.003 * fs)), max(1, int(0.040 * fs))
    g = _window_min(np.concatenate([need, np.ones(la - 1)]), la)  # min of the next la samples
    g = _mean(np.concatenate([np.full(la - 1, g[0]), g]), la)  # mean of the last la of those
    g = _window_min(np.concatenate([np.full(rel - 1, g[0]), g]), rel)  # min of the last rel
    g = _mean(np.concatenate([g, np.full(rel - 1, g[-1])]), rel)  # mean of the next rel of those
    return np.clip(x * g[:, None], -ceiling, ceiling)


def _ceiling_sample() -> int:
    return round(10 ** (VOICE_CEILING_DB / 20) * 32767)


def boost_voice(data: bytes, target: float = VOICE_TARGET_LUFS) -> tuple[bytes, float, float] | None:
    """A 16-bit PCM wav raised to target LUFS behind the limiter: (new wav, LUFS before, after). None when it is
    not 16-bit PCM, silent, already within 0.5 LU of target, or already raised: a raised line peaks exactly at
    the limiter's ceiling (Piper's peak at full scale), so a line is never raised twice."""
    import io
    import wave
    import numpy as np
    try:
        with wave.open(io.BytesIO(data)) as w:
            ch, sw, fs, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
            if sw != 2 or n == 0:
                return None
            pcm = np.frombuffer(w.readframes(n), dtype="<i2")
    except (wave.Error, EOFError, ValueError):
        return None
    if len(pcm) == 0 or len(pcm) % ch or int(np.abs(pcm.astype(np.int32)).max()) == _ceiling_sample():
        return None
    x = pcm.astype(np.float64).reshape(-1, ch) / 32768.0
    before = loudness(x.mean(axis=1), fs)
    if not np.isfinite(before) or before >= target - 0.5:
        return None
    ceiling = 10 ** (VOICE_CEILING_DB / 20)
    gain_db = min(target - before, VOICE_MAX_GAIN_DB)
    for _ in range(4):  # the limiter takes some loudness back: add it again until within 0.2 LU, or the cap
        y = limit(x * 10 ** (gain_db / 20), fs, ceiling)
        after = loudness(y.mean(axis=1), fs)
        if abs(target - after) < 0.2 or gain_db >= VOICE_MAX_GAIN_DB:
            break
        gain_db = min(gain_db + target - after, VOICE_MAX_GAIN_DB)
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(ch)
        w.setsampwidth(2)
        w.setframerate(fs)
        w.writeframes(np.round(y * 32767).astype("<i2").tobytes())  # y within +-ceiling: peaks at _ceiling_sample
    return out.getvalue(), before, after


def cmd_boost(a) -> int:
    import numpy as np
    data = Path(a.input).read_bytes()
    r = boost_voice(data, a.target)
    if r is None:
        print(f"{a.input}: not changed (not 16-bit PCM, silent, or already at {a.target:g} LUFS or louder)")
        return 0
    new, before, after = r
    peak = lambda b: 20 * np.log10(max(1, np.abs(np.frombuffer(b[44:], dtype="<i2").astype(int)).max()) / 32768)
    print(f"{a.input}: {before:.1f} LUFS, peak {peak(data):.1f} dBFS -> {after:.1f} LUFS, peak {peak(new):.1f} dBFS")
    if a.output:
        Path(a.output).write_bytes(new)
    return 0


# ---------------------------------------------------------------- the other PC's lines, and Mantella.exe

def write_atomic(target: Path, data: bytes) -> None:
    tmp = target.with_name(f".{target.name}.mirror-tmp")
    tmp.write_bytes(data)
    deadline = time.monotonic() + 2.0
    while True:
        try:
            os.replace(tmp, target)
            return
        except PermissionError:
            # the game may still hold the old line open; it finishes within a moment
            if time.monotonic() > deadline:
                try:
                    with open(target, "r+b") as f:
                        f.write(data)
                        f.truncate()
                    tmp.unlink(missing_ok=True)
                    return
                except OSError:
                    tmp.unlink(missing_ok=True)
                    raise
            time.sleep(0.02)


def show_backend() -> bool:
    """Bring Mantella.exe back on a PC that runs its own voices. True when it was hidden."""
    hidden = MANTELLA_EXE.with_name(MANTELLA_EXE.name + HIDDEN_SUFFIX)
    if not hidden.exists():
        return False
    if MANTELLA_EXE.exists():   # an update reinstalled it: the hidden one is the old copy
        hidden.unlink()
        return False
    hidden.rename(MANTELLA_EXE)
    log("brought Mantella.exe back: this PC runs its own AI voices")
    return True


def hide_backend() -> None:
    hidden = MANTELLA_EXE.with_name(MANTELLA_EXE.name + HIDDEN_SUFFIX)
    if MANTELLA_EXE.exists():
        if hidden.exists():
            hidden.unlink()
        MANTELLA_EXE.rename(hidden)
        log("hid Mantella.exe on this PC (the AI voices are not set up here; outside the co-op fingerprint)")


def set_backend(own: bool) -> None:
    if own:
        show_backend()
    else:
        hide_backend()


ASK_WAIT = 5       # seconds for one answer from Mantella
PLAY_WAIT = 20     # before Play, when Mantella answers nothing at all
SAVING_WAIT = 120  # after the game, and as long as Mantella answers that it is still saving


def finish_conversation(seconds: float) -> bool:
    """Have Mantella write the NPC's memories of a conversation that the game left open, and wait for that: so many seconds
    for an answer, longer while it answers that it is still writing. False if it didn't get done."""
    port = read_mantella_config().get("Other", {}).get("port", "4999")
    body = json.dumps({"mantella_request_type": "mantella_end_conversation"}).encode()
    ask = urllib.request.Request(f"http://127.0.0.1:{port}/mantella", body, {"Content-Type": "application/json"})
    start = time.monotonic()
    while (left := start + seconds - time.monotonic()) > 0 and not procs.running():
        try:
            with urllib.request.urlopen(ask, timeout=min(left, ASK_WAIT)) as r:
                reply = json.load(r)
        except (OSError, ValueError, http.client.HTTPException) as e:
            if isinstance(getattr(e, "reason", e), TimeoutError):
                continue   # busy with it, or it hangs: the next question tells
            return True   # its server isn't up, so no conversation is either
        if not isinstance(reply, dict) or reply.get("mantella_reply_type") != "mantella_init_completed":
            return True   # done, or there was nothing to write
        seconds = max(seconds, SAVING_WAIT)   # it is writing them already
        time.sleep(0.5)
    return False


def stop_mantella(seconds: float, dry_run: bool = False) -> None:
    """Close this install's own Mantella.exe when no game runs. It outlives the game: it would go on listening, and the
    next game would use it again as it is, without what an update changed."""
    if not procs.close_mantella(MOD_DIR, dry_run=True):
        return
    saved = dry_run or finish_conversation(seconds)
    if procs.running():   # also when it has started in the meantime
        print("a game runs: Mantella.exe is left alone")
        return
    closed = procs.close_mantella(MOD_DIR, dry_run)
    if closed:
        print(f"{'would close' if dry_run else 'closed'} the Mantella.exe of an earlier game (pid {', '.join(map(str, closed))})")
        if not saved:
            print("it had not finished saving: the NPC may not remember the last conversation, or not all of it")


def update_mantella() -> None:
    """Settings that a project update changed reach a PC that is already set up. Never a reason to stop the game.

    config.ini is outside the project folder, one for the whole PC. A second copy of the project (a test, a worktree) must
    leave it and the model alone: only setup-host, or moving the whole folder, makes them belong to another one."""
    if not settings_are_ours():
        theirs = read_mantella_config().get("Game", {}).get("skyrim_mod_folder")
        print(f"Mantella's settings belong to another folder ({theirs or 'none'}) and stay as they are. setup-host changes that.")
        return
    try:
        if changed := write_mantella_settings(everything=False):
            print("Mantella settings updated: " + ", ".join(changed))
        fit_model()
    except OSError as e:
        print(f"Could not update Mantella's settings: {e}")


def cmd_backend(a) -> int:
    if not a.log:
        return prepare_backend(a)
    said = io.StringIO()   # not the whole time open: the launcher writes to the same log
    with contextlib.redirect_stdout(said):
        code = prepare_backend(a)
    with open(a.log, "a", encoding="utf-8") as f:
        f.write(said.getvalue())
    return code


def prepare_backend(a) -> int:
    """Before every game start: an update that reinstalls Mantella brings Mantella.exe back, also where it can't work."""
    try:
        # the person waits for the game to start: longer only while Mantella says that it is saving
        stop_mantella(SAVING_WAIT if a.after_game else PLAY_WAIT, a.dry_run)
    except OSError as e:
        print(f"Could not close the Mantella.exe of an earlier game: {e}")
    if a.after_game or a.dry_run:
        return 0
    own = runs_voices()
    try:
        set_backend(own)
    except OSError as e:
        print(f"Could not {'bring back' if own else 'hide'} Mantella.exe: {e}")
        return 1
    if own:
        print("Mantella.exe is ready on this PC" if MANTELLA_EXE.exists() else "Mantella is not installed on this PC")
        if MANTELLA_EXE.exists() and mantella_config_path().exists():
            update_mantella()
    else:
        print("the AI voices are not set up on this PC: Mantella.exe is out of the way")
    return 0


def cmd_join(a) -> int:
    state = load_state()
    hostname = split_address(a.host) if a.host else state.get("host")
    if not hostname:
        print("Give the address of the PC that runs the server: python -I tools/mantella_mirror.py join 1.2.3.4")
        return 2
    secret = a.password if a.password is not None else (state.get("password") if state.get("host") == hostname else None)
    if secret is None:
        secret = getpass.getpass("Skyrim Together server password (same one you connect with): ")
    port = a.port or state.get("port") or PORT
    if a.save:
        save_state({"host": hostname, "password": secret, "port": a.port})
        log(f"saved the address and password to {LOCAL_STATE} (next time just run: join)")
    relay, stop = make_relay(a, secret)
    if relay is None:
        return 2
    log(f"AI voice relay: connecting to {hostname}:{port} ... leave this window open while you play. Ctrl+C stops it.")
    try:
        return relay.connect(hostname, port)
    except KeyboardInterrupt:
        return 0
    finally:
        stop.set()
        time.sleep(0.2)


# ---------------------------------------------------------------- Mantella config (a PC that runs voices)

def documents_dir() -> Path:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders") as k:
            return Path(winreg.QueryValueEx(k, "Personal")[0])
    except (ImportError, OSError):
        return Path.home() / "Documents"


def mantella_user_folder() -> Path:
    """Same lookup as Mantella: custom_user_folder.ini next to the exe, else Documents/My Games/Mantella."""
    ini = MANTELLA_EXE.parent / "custom_user_folder.ini"
    if ini.exists():
        for line in ini.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"\s*custom_user_folder\s*=\s*(.+?)\s*$", line)
            if m:
                return Path(m.group(1))
    return documents_dir() / "My Games" / "Mantella"


def mantella_config_path() -> Path:
    return mantella_user_folder() / "config.ini"


def parse_config(text: str) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, str]]]:
    """The values in a config.ini, and Mantella's own defaults, which its settings page writes above each value as a comment."""
    values: dict[str, dict[str, str]] = {}
    defaults: dict[str, dict[str, str]] = {}
    section, key, note = "", None, None   # note: the lines of the default; None: no comment above this value
    for line in text.splitlines():
        if m := re.match(r"\[(.+)\]\s*$", line):
            section, key, note = m[1], None, None
            values.setdefault(section, {})
        elif line.startswith(";"):
            key = None
            if m := re.match(r";   default = ?(.*)", line):
                note = [m[1]]
            else:
                note = note + [line[4:]] if note else []
        elif section and (m := re.match(r"([A-Za-z0-9_]+)\s*=\s*(.*)$", line)):
            key = m[1]
            values[section][key] = m[2].strip()
            if note is not None:
                defaults.setdefault(section, {})[key] = "\n".join(note)
            note = None
        elif key and line[:1] in (" ", "\t") and line.strip():
            values[section][key] += "\n" + line.strip()
        elif not line.strip():
            note = None
    return values, defaults


def read_mantella_config() -> dict[str, dict[str, str]]:
    p = mantella_config_path()
    return parse_config(p.read_text(encoding="utf-8", errors="replace"))[0] if p.exists() else {}


def plain(value: str | None):
    """What a value says, however it is written: Mantella's settings page turns "#" into "\\#" and text with line breaks into JSON."""
    if value is None:
        return None
    value = value.replace("\\#", "#").replace("%%", "%")
    while isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return "\n".join(x.rstrip() for x in value.strip().splitlines())
    return value


def same(a: str | None, b: str | None) -> bool:
    return plain(a) == plain(b)


def settings_are_ours() -> bool:
    """config.ini is one for the whole PC: does it belong to this copy of the project? Also when the copy was moved since it
    wrote them: the folder they name is the one it noted then (its notes moved along), and nothing is there any more."""
    def folder(settings: dict) -> str:
        return os.path.normcase(os.path.normpath(settings.get("Game", {}).get("skyrim_mod_folder", "")))
    theirs = folder(read_mantella_config())
    return theirs == folder(MANTELLA_SETTINGS) or (theirs == folder(load_state(SETTINGS_STATE)) != folder({}) and not os.path.exists(theirs))


def settings_are_own() -> bool:
    """Is config.ini that of a Mantella outside the co-op? Any copy of the project writes the name of its own model."""
    now = read_mantella_config()
    return bool(now) and now.get("LLM", {}).get("model") != OLLAMA_MODEL and not settings_are_ours()


def patch_ini(text: str, settings: dict[str, dict[str, str]]) -> str:
    """Set section/key values in Mantella's config.ini, keeping its comments and every other value."""
    lines = text.splitlines()
    out: list[str] = []
    section = None
    done: set[tuple[str, str]] = set()
    skip_continuation = False

    def flush_missing(sec: str | None) -> None:
        if sec in settings:
            for k, v in settings[sec].items():
                if (sec, k) not in done:
                    out.append(f"{k} = {v}")
                    done.add((sec, k))

    for line in lines:
        if skip_continuation:
            if line[:1] in (" ", "\t") and line.strip() and not line.lstrip().startswith(";"):
                continue  # old multi-line value
            skip_continuation = False
        m = re.match(r"\[(.+)\]\s*$", line)
        if m:
            flush_missing(section)
            section = m.group(1)
            out.append(line)
            continue
        m = re.match(r"([A-Za-z0-9_]+)\s*=", line)
        if m and section in settings and m.group(1) in settings[section]:
            key = m.group(1)
            out.append(f"{key} = {settings[section][key]}")
            done.add((section, key))
            skip_continuation = True
            continue
        out.append(line)
    flush_missing(section)
    for sec, kv in settings.items():
        missing = [(k, v) for k, v in kv.items() if (sec, k) not in done]
        if missing:
            out.append(f"[{sec}]")
            out.extend(f"{k} = {v}" for k, v in missing)
    return "\r\n".join(out) + "\r\n"


def ollama_models() -> dict[str, dict]:
    return {m["name"]: m for m in ollama_request("/api/tags", timeout=10).get("models", [])}


def pull_base_model(progress: bool = False) -> bool:
    """Download the base model through Ollama's API: the ollama command may not be on PATH right after its install.

    progress: for tools/voices-setup.ps1, "@pull <bytes here> <bytes in all>" twice a second instead of every 10%."""
    print(f"Downloading {OLLAMA_BASE_MODEL} (6.6 GB) through Ollama ...")
    req = urllib.request.Request(OLLAMA + "/api/pull", data=json.dumps({"model": OLLAMA_BASE_MODEL}).encode(),
                                 headers={"Content-Type": "application/json"})
    shown, told = -10, 0.0
    why = "Ollama closed the connection"   # Ollama was closed, or crashed: its answer just ends, maybe in the middle of a line
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            for raw in r:
                msg = json.loads(raw)
                if "error" in msg:
                    print(f"Ollama could not download it: {msg['error']}")
                    return False
                total, now = msg.get("total") or 0, msg.get("completed") or 0
                if progress:
                    if total > 1e9 and (now >= total or time.monotonic() - told >= 0.5):
                        told = time.monotonic()
                        print(f"@pull {now} {total}", flush=True)
                elif total > 1e9 and 100 * now / total >= shown + 10:
                    shown = int(100 * now / total)
                    print(f"  {shown}%", flush=True)
                if msg.get("status") == "success":
                    return True
    except (ConnectionError, ValueError, http.client.HTTPException):
        pass
    except OSError as e:
        why = e
    print(f"The download stopped: {why}. Run setup-host --pull again: it continues where it stopped.")
    return False


def model_context() -> int | None:
    """How many tokens Ollama gives the model. None: it doesn't say."""
    now = re.search(r"^num_ctx\s+(\d+)", ollama_request("/api/show", {"model": OLLAMA_MODEL}, timeout=10).get("parameters", ""), re.M)
    return int(now[1]) if now else None


def fit_context(want: int = OLLAMA_CTX) -> None:
    """A model made by an older version has another context than config.ini promises Mantella: write it again.

    That only rewrites Ollama's few lines about the model. Nothing is downloaded."""
    try:
        now = model_context()
        if now and now != want:
            ollama_request("/api/create", {"model": OLLAMA_MODEL, "from": OLLAMA_MODEL, "parameters": {"num_ctx": want}, "stream": False})
            print(f"Ollama model {OLLAMA_MODEL}: context {now} -> {want} tokens", flush=True)
    except (OSError, ValueError) as e:
        print(f"Ollama model {OLLAMA_MODEL}: could not check its context ({e})", flush=True)


def fit_model() -> None:
    """The project's own model gets the context that this project's config.ini promises Mantella."""
    llm = read_mantella_config().get("LLM", {})
    want = llm.get("custom_token_count", "")
    if llm.get("model", "").split(":")[0] == OLLAMA_MODEL and want.isdigit() and settings_are_ours():
        fit_context(int(want))


def due(is_: str | None, was: str | None, new: str, default: str | None = None) -> bool:
    """Does an update of the project change this setting? is_: its value now, was: what the project wrote last time.

    Not if the person chose the value: then it is neither what was written nor, for a setting the project never wrote
    before, Mantella's own default, which the settings page fills in everywhere. And not if a value that was written is
    gone: then somebody put an older file back."""
    if same(is_, new):
        return False
    if is_ is None:
        return not same(was, new)
    return same(is_, default if was is None else was)


def write_mantella_settings(everything: bool) -> list[str]:
    """Bring config.ini and the character file up to date; returns the names of the settings that changed.

    everything (setup-host): every project value. Otherwise (before each game start) only what an update of the project
    changed, so a value the player changed in Mantella's own settings page stays."""
    p = mantella_config_path()
    text = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
    now, defaults = parse_config(text)
    record = load_state(SETTINGS_STATE)
    last = record or RELEASED
    new: dict[str, dict[str, str]] = {}
    for section, kv in MANTELLA_SETTINGS.items():
        for k, v in kv.items():
            is_, was = now.get(section, {}).get(k), last.get(section, {}).get(k)
            if is_ is None and not record:
                was = None   # an older setup-host may not have known this one: nobody took it out
            if not same(is_, v) if everything else due(is_, was, v, defaults.get(section, {}).get(k)):
                new.setdefault(section, {})[k] = v
    if new:
        p.parent.mkdir(parents=True, exist_ok=True)
        if text:
            # the person's own file, from a Mantella outside the co-op, or our own before its last change
            p.with_name("config.ini.before-coop" if settings_are_own() else "config.ini.before-update").write_bytes(p.read_bytes())
        p.write_text(patch_ini(text, new), encoding="utf-8", newline="")
    people = mantella_user_folder() / "data" / "Skyrim" / "character_overrides" / CHARACTER_FILE
    is_ = people.read_text(encoding="utf-8", errors="replace") if people.exists() else None
    ours = {CHARACTER_FILE: text_id(characters_text())}
    if is_ != characters_text() and (everything or due(is_ and text_id(is_), record.get("files", {}).get(CHARACTER_FILE), ours[CHARACTER_FILE])):
        people.parent.mkdir(parents=True, exist_ok=True)
        people.write_text(characters_text(), encoding="ascii")
        new.setdefault("", {})[CHARACTER_FILE] = ""
    if record != (state := {**MANTELLA_SETTINGS, "files": ours}):
        save_state(state, SETTINGS_STATE)
    return [k for kv in new.values() for k in kv]


def text_id(text: str) -> str:
    return "sha256 " + hashlib.sha256(text.encode()).hexdigest()


def ensure_ollama_model(pull: bool = False, progress: bool = False) -> bool:
    try:
        models = ollama_models()
    except (OSError, ValueError) as e:
        print(f"Ollama is not reachable at {OLLAMA} ({e}). Start Ollama, then re-run setup-host.")
        return False
    if any(n.split(":")[0] == OLLAMA_MODEL for n in models):
        fit_context()
        print(f"Ollama model {OLLAMA_MODEL}: present")
        return True
    if not any(n == OLLAMA_BASE_MODEL or n == OLLAMA_BASE_MODEL + ":latest" for n in models):
        if not pull:
            print(f"Ollama has no {OLLAMA_BASE_MODEL}. Run setup-host --pull (a 6.6 GB download).")
            return False
        if not pull_base_model(progress):
            return False
    try:
        ollama_request("/api/create", {"model": OLLAMA_MODEL, "from": OLLAMA_BASE_MODEL,
                                       "parameters": {"num_ctx": OLLAMA_CTX}, "stream": False})
    except (OSError, ValueError) as e:
        print(f"Ollama could not create {OLLAMA_MODEL}: {e}")
        return False
    print(f"Ollama model {OLLAMA_MODEL}: created ({OLLAMA_BASE_MODEL} with a {OLLAMA_CTX}-token context)")
    return True


def runs_voices_now() -> None:
    save_state({"ready": True}, VOICES_STATE)   # the launchers read this: hosting here now includes the voices


def cmd_setup_host(a) -> int:
    if not ensure_ollama_model(a.pull, a.progress):
        return 1   # and config.ini stays as it is: it may be the one of a Mantella that this person uses in another Skyrim
    changed = write_mantella_settings(everything=True)
    print(f"Mantella config {'written' if changed else 'already set'}: {mantella_config_path()}")
    if a.untested:
        print("Next: check --reply --ready")
    else:
        runs_voices_now()
        print("This PC can run the AI voices.")
    return 0


def cmd_whose(a) -> int:
    print("own" if settings_are_own() else "coop" if read_mantella_config() else "none")
    return 0


def running_model(model: str) -> dict:
    return next((m for m in ollama_request("/api/ps", timeout=10).get("models", []) if m["name"].split(":")[0] == model.split(":")[0]), {})


def gpu_share(run: dict) -> float:
    return 100 * run.get("size_vram", 0) / run["size"] if run.get("size") else 0


UNLOAD_WAIT = 15


def unload_partial(model: str) -> None:
    """Ollama keeps a model the way it once loaded it. One that didn't fit then would stay partly on the CPU, however much
    graphics memory has become free since."""
    run = running_model(model)
    if run and gpu_share(run) <= 99:
        ollama_request("/api/generate", {"model": model, "keep_alive": 0}, timeout=30)
        end = time.monotonic() + UNLOAD_WAIT
        while running_model(model) and time.monotonic() < end:
            time.sleep(0.5)


def reply_test(model: str) -> tuple[bool, str]:
    """Load the model and time one short answer, as Mantella asks for it. The first one after a load is the slow one."""
    try:
        unload_partial(model)
        warm_up(model)
        t0 = time.time()
        out = ollama_request("/v1/chat/completions", {
            "model": model, "max_tokens": 40, "reasoning_effort": "none",
            "messages": [{"role": "user", "content": "You are an innkeeper in Skyrim. Greet a traveler in one short sentence."}]})
        took = time.time() - t0
        said = out["choices"][0]["message"]["content"].strip()
        run = running_model(model)
    except (OSError, ValueError, KeyError, IndexError) as e:
        return False, f"the model did not answer: {e}"
    share = gpu_share(run)
    if share <= 99:   # too slow to be of use: the game gets the memory back at once, not after ten minutes
        with contextlib.suppress(OSError, ValueError):
            ollama_request("/api/generate", {"model": model, "keep_alive": 0}, timeout=30)
    text = f"answered in {took:.1f} s, {share:.0f}% on the GPU, {run.get('size_vram', 0) / 1e9:.1f} GB of graphics memory: {said[:120]!r}"
    return bool(said) and share > 99, text


def cmd_check(a) -> int:
    problems = 0

    def bad(msg: str) -> None:
        nonlocal problems
        problems += 1
        print("  PROBLEM " + msg)

    print("Mantella voices check")
    if MANTELLA_EXE.exists():
        print("  ok      Mantella.exe present")
    elif KIT_INFO.exists() and MANTELLA_EXE.with_name(MANTELLA_EXE.name + HIDDEN_SUFFIX).exists():
        print("  ok      Mantella.exe present (hidden until the next Play)")
    else:
        bad(f"Mantella.exe missing or hidden: {MANTELLA_EXE}")
    for name in FILES:
        if not (MOD_VOICE / name).exists():
            bad(f"voice slot missing: {MOD_VOICE / name}")
    cfg = read_mantella_config()
    if not cfg:
        bad(f"no Mantella config at {mantella_config_path()}: run setup-host")
    for sec, kv in MANTELLA_SETTINGS.items():
        for k, want in kv.items():
            have = cfg.get(sec, {}).get(k)
            if cfg and not same(have, want) and k != "skyrim_mod_folder":
                level = "PROBLEM" if k in ("fast_response_mode", "llm_api", "model") else "note   "
                if level == "PROBLEM":
                    bad(f"[{sec}] {k} = {have!r}, expected {want!r}")
                else:
                    print(f"  note    [{sec}] {k} = {str(have)[:60]!r} (setup-host would set {want[:60]!r})")
    if cfg.get("TTS", {}).get("fast_response_mode") == "False":
        print("  ok      Fast Response Mode off (every line plays in-game, so STR syncs it)")
    try:
        models = ollama_models()
        model = cfg.get("LLM", {}).get("model", OLLAMA_MODEL)
        if any(n == model or n.split(":")[0] == model for n in models):
            print(f"  ok      Ollama up, model {model} present")
            want = cfg.get("LLM", {}).get("custom_token_count", "")
            if model.split(":")[0] == OLLAMA_MODEL and want.isdigit() and (have := model_context()) and have != int(want):
                said = f"the model has room for {have} tokens and Mantella counts on {want}: start the game once while Ollama runs, or run setup-host"
                bad(said) if have < int(want) else print(f"  note    {said}")
            if a.reply or a.ready:
                good, said = reply_test(model)
                print(f"  ok      {said}") if good else bad(said)
        else:
            bad(f"Ollama has no model {model}: run setup-host")
    except (OSError, ValueError):
        bad(f"Ollama not reachable at {OLLAMA}")
    if read_str_password() is None and KIT_INFO.exists():
        print("  note    no server on this PC yet: Start hosting makes it, with its password")
    elif read_str_password() is None:
        bad(f"no Skyrim Together password in {STR_INI} (the mirror uses it as its shared secret)")
    try:
        import numpy  # noqa: F401
        print(f"  ok      voice loudness step ready (lines raised to {VOICE_TARGET_LUFS:g} LUFS by the relay)")
    except ImportError:
        print("  note    numpy missing: the relay can't raise Mantella's quiet lines (pip install numpy)")
    modlist = MO2 / "profiles" / "Coop" / "modlist.txt"
    if modlist.exists():
        enabled = {l[1:].strip() for l in modlist.read_text(encoding="utf-8", errors="replace").splitlines() if l.startswith("+")}
        for need in ("Mantella", "UIExtensions", "FonixData Lip Sync Fix", "Spell Perk Item Distributor"):
            if need in enabled:
                print(f"  ok      {need} enabled in Coop")
            else:
                bad(f"{need} is not enabled in the Coop profile")
    if a.ready and not problems:
        runs_voices_now()
    print("all good" if not problems else f"{problems} problem(s)")
    return 0 if not problems else 1


# ---------------------------------------------------------------- main

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("setup-host", help="set this PC up to run voices: Mantella's config.ini and the Ollama model")
    s.add_argument("--pull", action="store_true", help=f"download {OLLAMA_BASE_MODEL} (6.6 GB) if Ollama doesn't have it")
    s.add_argument("--progress", action="store_true", help="with --pull: say all the time how far the download is (for tools/voices-setup.ps1)")
    s.add_argument("--untested", action="store_true", help="don't let this PC run voices yet: check --reply --ready does, once an answer was good")
    s.set_defaults(fn=cmd_setup_host)
    s = sub.add_parser("whose", help="whose settings are in Mantella's config.ini: none, coop, or own (of a Mantella outside the co-op; setup-host replaces them)")
    s.set_defaults(fn=cmd_whose)
    s = sub.add_parser("check", help="check Mantella, Ollama and the profile on this PC")
    s.add_argument("--reply", action="store_true", help="also load the model, time one answer and see that it fits the GPU")
    s.add_argument("--ready", action="store_true", help="like --reply, and when all is good, this PC runs voices from now on (after setup-host --untested)")
    s.set_defaults(fn=cmd_check)
    s = sub.add_parser("host", help="on the PC that runs the game server: share voice lines with the other PC")
    s.add_argument("--port", type=int, default=PORT)
    s.add_argument("--password", help="defaults to sPassword from Server/config/STServer.ini")
    s.add_argument("--bind", default="0.0.0.0", help="address to listen on (127.0.0.1 for a local test)")
    s.set_defaults(fn=cmd_host)
    j = sub.add_parser("join", help="on the other PC: connect to it and share voice lines")
    j.add_argument("host", nargs="?", help="address of the PC that runs the server (none: the saved one)")
    j.add_argument("--port", type=int, default=None)
    j.add_argument("--password", help="the Skyrim Together server password (asked if missing)")
    j.add_argument("--save", action="store_true", help=f"remember address and password in {LOCAL_STATE.relative_to(PROJECT)}")
    j.set_defaults(fn=cmd_join)
    for s in (s, j):
        s.add_argument("--no-warm", action="store_true", help="don't keep the Ollama model loaded")
        s.add_argument("--voice-target", type=float, default=VOICE_TARGET_LUFS,
                       help=f"raise each new line to this loudness in LUFS before the game plays it (default {VOICE_TARGET_LUFS:g}; 0 = off)")
    s = sub.add_parser("backend", help="before the game: Mantella.exe ready where the voices are set up, hidden elsewhere")
    s.add_argument("--after-game", action="store_true", help="only close Mantella.exe, once the NPC's memories are written")
    s.add_argument("--dry-run", action="store_true", help="only say which Mantella.exe it would close")
    s.add_argument("--log", help="add what it says to this file instead")
    s.set_defaults(fn=cmd_backend)
    s = sub.add_parser("boost", help="measure one voice line's loudness and write a louder copy (testing)")
    s.add_argument("input")
    s.add_argument("output", nargs="?")
    s.add_argument("--target", type=float, default=VOICE_TARGET_LUFS)
    s.set_defaults(fn=cmd_boost)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
