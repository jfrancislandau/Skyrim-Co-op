"""Words that are not for the NPC get no answer and leave no trace in the talk. Written for Mantella 0.14.

The microphone also hears the players talk to each other. So before each answer the model gets a short question of its own:
whom are these words for? It takes 0.1 to 0.3 seconds. For the friend, or only a noise: the NPC stays silent. In doubt he
answers: a real question without an answer is worse than an answer too many. Words that call the NPC by name or are about "my
friend" are always for him, and words said once more because no answer came nearly always.
Up to 2026-12-23 the prompt itself let every answer begin with a note, "(Name now says ..., not for me)", which nobody hears.
Its examples came back in the answers, a quarter of the chatter was answered, and nearly all talk about the game. A PC whose
prompt still has the note (WITH_NOTE) goes on with it, and the question is left out.

Mantella keeps words without an answer all the same, so the model reads them again with your next question, sometimes takes
both for chatter, and the NPC may remember them as part of the talk. Now they are left out of what the model reads, of the
memories and of the talk's log. What happened in the game meanwhile (a fight, nightfall) reaches the NPC once, with your next
words, whoever they were for. It is kept, and comes with the next words that are for the NPC.

With the note: now and then the model stops after it although the words were for the NPC, or takes your last words for the
ones before. Nothing has been said aloud by then, so it is asked once more. And Mantella counted the note's sentences as part
of the answer, which has a limit. Now only what is said aloud counts.
"""
import asyncio
import copy
import json
import logging
import math
import re
import time
import urllib.request

from src.llm.client_base import ClientBase
from src.llm.message_thread import message_thread
from src.llm.messages import AssistantMessage, UserMessage
from src.llm.output.max_count_sentences_parser import max_count_sentences_parser
from src.llm.sentence_content import SentenceTypeEnum
from src.output_manager import ChatManager

# All that is left of such an answer: the stop words "ot for me)" and "ot for us)" end it inside its note. The whole note
# comes from a model without them: a player who chose their own llm_params keeps those
NOTE = re.compile(r"\s*(?:[^\n(:]{1,40}:\s*)?\([^)]*,\s*n(?:ot for (?:me|us)\)?)?\s*")
ONLY_NOTE = re.compile(r"\s*(?:[^\n(:]{1,40}:\s*)?\([^)]*\)?\s*")

WITH_NOTE = "a note in brackets"   # in a prompt that lets every answer begin with that note

EVENTS = "_UserMessage__ingame_events"   # what happened in the game since the player's last words
MOST_EVENTS = 5   # with one line, like Mantella's own setting; the newest stay
INTERRUPTING = "Interrupting..."   # an event too: these words cut the NPC off. Says nothing about the next ones

# Whom are the words for? A question of its own to the model before each answer. Its first word is not taken as it is: the model
# also says how sure it is of each word that it could have written, and only "other" with a high share of that is ignored.
# For somebody who travels with the player "Wait here!" and "Let's go to Morthal" are orders. For everybody else they are for the friend.
WHOM = """{player} and a friend play Skyrim together, each on a PC at home, and talk to each other over an open microphone all the time. Now {player} stands in front of {npc}, a person in the world of the game, who {side}can hear the microphone too. {npc} should answer what is meant for {npc}, and overlook what {player} says to the friend, to family at home or on the phone.
You get the last thing that was said to {npc} and the answer, and then the new sentence of {player}. Whom is the new sentence for? Write only one word: "npc", "other" or "half".

npc - it can be said to a person who lives in Skyrim: a question, an answer, small talk, thanks, a joke, an insult, a threat, a story, a trade, a wish, a plea for help. It may be short, odd, modern in tone or have wrong names in it. It may be about what both can see, hear or feel around them: the weather, a noise, the people, the food. It may ask {npc} about work, family, plans or the way, or tell {npc} about "my friend".{orders} It may ask a trader for goods in a player's words: inventory, loot, level, mana, stats. Whatever fits as a reply to the last answer of {npc} is npc.
other - it only makes sense between two people of today, or between two players: it is about machines, sound, news, sports, school, office work, bills, shopping, family and chores at home, neighbors, food from a shop, a drive, plans for the week; or about the game as a game: saves, menus, buttons, perks, quests, markers, bugs, health or magic running out, falling down and getting up again{guiding}
half - it breaks off before it says anything, or it is only a noise or a laugh.

Where can I sleep tonight? -> npc
Hold on, my mouse died. -> other
Can I see your inventory? -> npc
I'm looking for my sister. -> npc
- Did you take the sword from the chest? -> other
Let me check my inventory. -> other
If we could just, um -> half
My horse ran away. -> npc
Do you have any mana potions? -> npc
+ Go around the back, I'll take the front. -> npc
- I'm over here, by the stairs. -> other
You smell of fish. -> npc
I'm out of mana. -> other
The bus was late again this morning. -> other
My friend here is hungry. -> npc
I have some loot to sell. -> npc
We need eggs, I'll go shopping later. -> other
I haven't eaten all day. -> npc
- Did you get any loot? -> other
+ Wait at the gate for me. -> npc
- Drink a potion, quick! -> other
Uh. -> half
What's in your inventory? -> npc
Can we have two beds? -> npc
- There's nothing in this chest. -> other
Are you an NPC? -> npc
Are you afraid of the dark? -> npc
My sister called, I have to pick her up later. -> other
What level do I need for that sword? -> npc
+ Use your axe! -> npc
Not really. -> npc
- Go around the back, I'll take the front. -> other
What level are you now? -> other
Never mind, forget it. -> npc
Is this quest bugged? -> other
My brother is staying with us this weekend. -> other
A wolf bit me on the way here. -> npc
- I put the helmet on the floor for you, take it. -> other
I have to be up at six tomorrow. -> other
+ Let's go to Morthal next. -> npc
What does the Jarl want from us? -> npc
Everybody at work is sick. -> other
The neighbors are so loud today. -> other
Do you have to work tomorrow? -> npc
Who won yesterday? -> other
Is your brother always like that? -> npc
Do you have work for us? -> npc
- Shoot him from up there. -> other
- Take whatever you want from this body. -> other
+ I'll sell these swords, you stay here. -> npc
It's cold out there. -> npc
Lovely evening, isn't it? -> npc
I can't find my key. -> npc
Did you hear that howling? -> npc
They said on the radio that it will snow. -> other
- Should we go to Riften now? -> other
My friend thinks you are lying. -> npc
- You look funny in that armor, take it off. -> other
Can we speak of something else? -> npc
+ Careful, a trap! -> npc
Ha ha ha. -> half
I need new boots. -> npc
- We should sell these scales. -> other
- Let's meet at the gate. -> other
We were on the road for three days. -> npc
Something is creaking in here. -> npc
Help me up, I'm down again. -> other
That's a lot of gold for a room. -> npc
Which skill do you level? -> other
+ Did you save before the fight? -> other
Your voice is lagging. -> other
What did you say? -> npc
Is this the road to the lake? -> npc
The kids are finally asleep. -> other
And then he -> half
- Do you want the bow or the shield? -> other
I'm sorry, I didn't mean that. -> npc
I'll be right back, I have to get the door. -> other
Can you make me a helmet? -> npc
+ Did you take the sword from the chest? -> npc
We'll come by again tomorrow. -> npc
- There are three of them behind the door, careful. -> other
- I'm following you, go on. -> other
My daughter is studying abroad now. -> other
How old is your daughter? -> npc
What do you think of the Jarl? -> npc
Shall we get tacos tonight? -> other
What is there to eat tonight? -> npc
- What did he say? -> other
+ Press the button next to it. -> other
The washing machine is done. -> other
Where did I put my headphones? -> other
I should get some sleep, it's past eleven. -> other
Where did I put my purse? -> npc
We're out of milk again. -> other
Do you own a map of Skyrim? -> npc
I'm worn out. -> npc
I slept badly, the kids were up all night. -> other
- We're almost there, over the bridge. -> other
+ How many arrows do you have left? -> npc
Why is it so noisy here? -> npc
You're much too quiet, turn yourself up. -> other
You talk too loud. -> npc
There was a rat under my bed. -> npc
- How many arrows do you have left? -> other
Which perk do you take next? -> other
- There's a chest behind that door. -> other
What's behind that door? -> npc
My companion is stuck again. -> other
+ What did you put your points into? -> other
Get me up, I'm on the floor! -> other
- This dungeon takes for ever. -> other
Which way is it to Morthal? -> npc
- Let's go to Morthal next. -> other
- I'll sell these swords, then I'm coming. -> other
I'd like to sell these swords. -> npc
- Careful, a trap! -> other
- Your sword does more damage than mine. -> other
Is that a good sword? -> npc
Everything costs more than last year. -> npc
See you around. -> npc
Tell me more. -> npc"""   # "- ": only for somebody who stays where they are, "+ ": only for a follower
STAYS = {"side": "", "orders": "", "guiding": """; or it guides or asks the other player: wait for me, come here, where are you, stay behind, pick that up, use your shout, who takes what, let's split up, should we go to another town, we should sell this, I'm going to sell my things first. {npc} lives here and doesn't travel along."""}
FOLLOWS = {"side": "travels and fights at the side of {player} and ", "guiding": ".",
           "orders": " It may be an order, a warning or a plan on the road: wait here, follow me, go left, stay behind, attack, carry this, let's go home."}
FOLLOWER = 3   # the relationship to the player from which on somebody may be a follower: the game sets it when they join
# How sure it has to be that words are for the friend, and right after others that were. Measured with 1500 lines (2026-12-23): 0.8 keeps
# 81% of the chatter quiet and loses 1% of the words for the NPC, 0.6 85% and 3%. Said a second time, because no answer came: nearly certain.
# With the NPC's name in it the model is surer: 0.16 at most when it was to her ("They told me to ask for Hulda")
FRIEND_FROM, FRIEND_AGAIN, SAID_TWICE, FRIEND_NAMED = 0.8, 0.6, 0.95, 0.5
AGAIN_WITHIN = 20   # seconds
# Words of today and of games, which nobody has for a person in Skyrim. The model alone often takes "Did you order the burger?" for a
# guest's question. With one of these, a small doubt is enough. Kept out: words that the life stories of Skyrim's people use too, such as
# college, menu and quest, and what players also say to traders and followers: inventory, loot, level, mana, stamina, equip. "_" is a space
OURS = re.compile(r"\b(?:" + "|".join(r"""
computers? laptops? pc desktop keyboard touch_?pad touch_?screen screens? webcam cameras? headsets? headphones? earbuds? microphones? mic speakers charger charging_cable batter(?:y|ies) bluetooth
wi-?fi internet router modem ethernet usb hdmi cables? (?:un)?plug(?:ged)? printer hard_drive ssd cpu gpu graphics software apps? browser websites? url cursor
(?:down|up)load(?:s|ed|ing)? (?:un|re)?install(?:s|ed|ing)? reboot(?:ed|ing)? restart(?:ed|ing)? updat(?:e|es|ed|ing) password login log(?:ged)?_in username e-?mails? spam inbox online offline servers? lag(?:s|gy|ging)? ping
latency bandwidth fps frame_(?:rate|drop)s? pixels? glitch(?:es|ed|y)? bug(?:gy|ged)? unmute subtitles hotkeys? discord zoom skype youtube netflix twitch tiktok instagram facebook twitter spotify google amazon
phones? smartphone text(?:ed|ing) voicemail selfie screenshots? videos? podcast playlist streamer episodes? movies? films? cinema trailer tv television radio soundtrack spoilers?
homework semester exams? midterms? campus kindergarten maths? chemistry diploma essay textbook roommate spreadsheet deadline overtime commute payroll invoice mortgage credit_card atm insurance tax_return
electric(?:ity)? gas_station supermarket grocer(?:y|ies) mall delivery_guy mailman coupon cars? bus subway airport airplane traffic taxi uber highway parking garage truck motorcycle bikes? bicycle
fridge freezer microwave dishwasher washing_machine dryer toaster vacuum blender air_conditioner light_switch toilet sofa couch doorbell diapers? stroller babysitter
pizzas? burgers? fries tacos? sushi ramen pasta spaghetti noodles coffee coke cola soda ketchup popcorn sandwich(?:es)? cereal chocolate ice_cream cookies take-?out takeaway leftovers barbecue snacks?
dentist vaccine x-?ray hospital antibiotics vet gym workout yoga jogging football soccer basketball baseball hockey tennis golf playoffs touchdown sneakers hoodie jeans t-?shirt sunglasses weekend vacation forecast president elections? elevator
looting (?:re)?spawn(?:s|ed|ing)? reviv(?:e|ed|ing) (?:quick|auto)_?sav(?:e|ed|ing) sav(?:e|ed)_(?:file|game) checkpoint loading fast_travel level(?:ed|ing)?(?:_up)?_(?:cap|your|my) xp perks? skill_(?:point|tree)s?
(?:quest|map)_(?:marker|log) (?:main|side)_quests? marker minimap hud crosshair (?:over)?encumbered unequip(?:ped)? aggro dps (?:de)?buff(?:s|ed)? cooldown health_bar crouch(?:ing)? controller buttons?
kids? grandmas? grandpas? doctor vitamins road_trips? preheat(?:ed)? trash series fifty_fifty quest_items? boss_fights?
mod(?:s|ded|ding)? dlc co-?op multiplayer single_?player gam(?:er|ing|eplay) tutorial achievements? playthrough hp points_into
    """.split()).replace("_", " ") + r")\b")
FRIEND_OURS = 0.2
PATIENCE = 4   # seconds for the answer: a model that is loaded needs 0.3 at most
NOISE_FROM, NOISE_WORDS = 0.8, 3   # the same for a noise or a piece of a sentence, and how long that can be
NO_NAME = set("""whiterun haafingar solitude eastmarch windhelm rift riften reach markarth falkreath pale dawnstar winterhold hjaalmarch morthal
    helgen riverwood the and legion stormcloak""".split())   # in what an NPC is called, but said of others too
# Parts of names that are ordinary words. "Secret-Fire" is a name only as a whole, "captain" only when somebody is spoken to: "Captain, wait!"
ORDINARY = set("""agent alchemist ancient anger anvil apprentice arch archer arm assassin assistant author axe bandit bar bard battle bear beard beast beautiful beggar big black
    blade blind blood blossom boar bodyguard born bouncer bounty brand brandy briar bright brother butler can candy captain carriage cat cattle cave champion chef chief child city clean client
    cold collector college commander companion cook corrupt count courier cow cruel crusher cups dark daughter dawn dead deaf dealer deep desperate disciple doubt dragon drunk dummy eagle early
    east elder elf emperor empire engineer even eye eyed face fair fallen familiar far farmer fellow female finger fire first fish fisherman fist flame fleet foreign fort free friend from
    frost frozen fur gambler general ghost giant girl gold golden gray great greater green grey grim guard guardian hammer hand handy hard head heart hero high hired his honey honored horse
    hungry hunter ice imperial innocent insane iron jail jailer jarl keeper kill killer kind king knight lady lash law leaf legate letters liar light lightning like lion lioness little load
    lone lonely long lookout loom lord lost love lucky mad maid maiden male man mane many master mate mercenary merchant mind miner mining minute misty moth mother mountain mug nervous night
    noble nose not novice oak oath officer old once one only orc outlaw party pass pilgrim pine pit player plow poor pouch priest priestess princess prisoner pure queen quick quiet red
    refuge regular removed ring robber rock roots sable sailor salt salty scar scout sea secret seed self servant seven shack shade shadow shady shatter shield shoes shop silent silver singer
    six skeleton sky slave smith snow soldier song soul soup spider spirit spring star steady steel stone storm strong student summer sun sung swan swift sword tale tea the thief toned tooth
    town trader traveler tree two uncle unlucky vampire victim visiting voice waiter war warden warrior watchman water wave wet white wicked wide wild wind wine winter wise wizard wolf woman
    woodcutter worker young younger""".split())
EARLIER = 300   # characters of the NPC's last answer that the model gets with the question


def whom_question(player: str, names: list[str], last: tuple[str, str] | None, heard: str, follower: bool = False) -> list[dict]:
    """The messages of the question. last: what the player said to the NPC before, and the answer. follower: is the NPC one, or one of them?"""
    npc = " and ".join(names)
    told = f"{player}: {last[0]}\n{npc}: {last[1][:EARLIER]}\n" if last else ""
    question = re.sub(r"^[+-] ", "", re.sub(r"^- .*\n" if follower else r"^\+ .*\n", "", WHOM, flags=re.M), flags=re.M)
    for part, text in (*(FOLLOWS if follower else STAYS).items(), ("player", player), ("npc", npc)):
        question = question.replace("{" + part + "}", text)
    return [{"role": "system", "content": question},
            {"role": "user", "content": f"{told}{player}: {heard}"}]


def shares(choice: dict) -> tuple[float, float]:
    """How sure the model is of "other" and of "half", from 0 to 1. choice: the first one of its answer."""
    found = {"npc": 0.0, "other": 0.0, "half": 0.0}
    first = ((choice.get("logprobs") or {}).get("content") or [{}])[0].get("top_logprobs") or []
    for t in first or [{"token": (choice.get("message") or {}).get("content") or "", "logprob": 0.0}]:   # a service without these numbers
        word = t["token"].strip().lower()
        for k in found:
            if word and k.startswith(word):
                found[k] += math.exp(t["logprob"])
    whole = sum(found.values()) or 1
    return found["other"] / whole, found["half"] / whole


def called(names: list[str]) -> tuple[list[str], list[str]]:
    """What the NPCs are called in one or two words: names, and ordinary words such as "captain" or "guard"."""
    whole, only_as_address = [], []
    for part in " ".join(names).lower().split():
        words = [w for w in re.findall(r"\w{3,}", part) if w not in NO_NAME]
        rare = [w for w in words if w not in ORDINARY]
        pieces = re.findall(r"\w+", part)
        if len(pieces) > 1 and (rare or len(words) > 1):
            whole.append(r"\W?".join(pieces))   # "J'zargo" and "Secret-Fire", which speech recognition writes "secret fire", too
        whole += rare
        if len(words) == 1 and not rare:
            only_as_address += words
    return whole, only_as_address


BEFORE_NAME = r"(?:(?:hey|hi|hello|oh|ok|okay|so|well|yes|no|sorry|please|thanks|thank you|listen|excuse me|and|you|mister|miss|lady|captain|jarl|old|dear|good \w+)\W+)*"
ABOUT_HER = r"(?:'s\b|\W+(?:is|was|has|had|said|says|told|tells|and|will|would|did|didn't|does|doesn't|just|also|still|looks|sounds|never|always|really|won't|keeps|wants|needs|thinks|gave|gives)\b)"


def named(heard: str, names: list[str]) -> bool:
    """Is one of the NPCs spoken to by name? "Hulda, wait!" is for her. "I'm still talking to Hulda" may be for the friend: the model finds that out."""
    whole, words = called(names)
    heard = heard.lower()
    return any(re.search(rf"(?:^|[,.!?])\W*{BEFORE_NAME}{w}\s*(?:[,.!?]|$)", heard) for w in whole + words) or any(
        re.search(rf"^\W*{BEFORE_NAME}{w}\b(?!{ABOUT_HER})", heard) for w in whole)


def surely(heard: str, names: list[str]) -> bool:
    """Words that nobody says to the friend. The model needn't be asked."""
    return named(heard, names) or "my friend" in heard.lower()


def said_again(heard: str, before: str) -> bool:
    """The same words once more: whoever got no answer from the NPC does that. Not for a short "wait, wait"."""
    a, b = set(re.findall(r"\w+", heard.lower())), set(re.findall(r"\w+", before.lower()))
    return len(a) > 2 and 5 * len(a & b) >= 4 * max(len(a), len(b))


def for_whom(choice: dict, heard: str, names: list[str], before: str, lately: bool) -> str:
    """"npc", "friend" or "noise". before: the words just before, if they were for the friend; lately: that was a moment ago."""
    if surely(heard, names):
        return "npc"
    other, half = shares(choice)
    about = any(re.search(rf"\b{w}\b", heard.lower()) for w in called(names)[0])
    if other > (SAID_TWICE if said_again(heard, before) else FRIEND_OURS if OURS.search(heard.lower()) else FRIEND_NAMED if about else FRIEND_AGAIN if lately else FRIEND_FROM):
        return "friend"
    return "noise" if half > NOISE_FROM and len(heard.split()) <= NOISE_WORDS else "npc"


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


def last_words(messages: message_thread) -> tuple[str, str] | None:
    """What the player said to the NPC before the newest words, and the answer to it."""
    said = None
    for m in without_ignored(list(messages)[:-1])[::-1]:
        if isinstance(m, AssistantMessage) and said is None:
            said = m.get_formatted_content()
        elif isinstance(m, UserMessage) and said:
            return m.text, " ".join(said.split())
    return None


def ask_whom(client: ClientBase, messages: message_thread, before: str, lately: bool) -> str:
    """The question to the model: one word for an answer. If anything goes wrong, the words are for the NPC."""
    player, names, follower = messages.listeners
    heard = messages.get_last_message().text
    if not re.search(r"\w", heard):
        return "noise"   # "...": speech recognition heard something and wrote no word
    if surely(heard, names):
        return "npc"
    params = {k: v for k, v in (client._request_params or {}).items() if k in ("reasoning_effort", "keep_alive")}
    asked = {"model": client.model_name, "messages": whom_question(player, names, last_words(messages), heard, follower), "max_tokens": 1, "temperature": 0,
             "logprobs": True, "top_logprobs": 12, **params}
    try:
        request = urllib.request.Request(f"{str(client._base_url).rstrip('/')}/chat/completions", json.dumps(asked).encode(),
                                         {"Content-Type": "application/json", "Authorization": f"Bearer {client.api_key}"})
        with urllib.request.urlopen(request, timeout=PATIENCE) as r:
            return for_whom(json.load(r)["choices"][0], heard, names, before, lately)
    except Exception as e:
        log.warning(f"The model didn't say whom the words were for ({type(e).__name__}: {e})")
        return "npc"


def apply() -> None:
    ask, count, answer = ClientBase.streaming_call, max_count_sentences_parser.modify_sentence_content, ChatManager.process_response

    async def process_response(self, active_character, blocking_queue, messages, characters, *args, **kwargs):
        player = characters.get_player_character()
        npcs = characters.get_non_player_characters()
        follower = any((getattr(c, "relationship_rank", 0) or 0) >= FOLLOWER for c in npcs)
        messages.listeners = (player.name, [c.name for c in npcs], follower) if player else None
        await answer(self, active_character, blocking_queue, messages, characters, *args, **kwargs)

    def is_new(messages, heard) -> bool:
        """The player's own words, not asked about yet, in a talk whose prompt doesn't settle it."""
        return (getattr(messages, "listeners", None) and isinstance(heard, UserMessage) and not heard.is_system_generated_message
                and not hasattr(heard, "for_whom") and WITH_NOTE not in messages[0].text)

    async def streaming_call(self, messages, *args, **kwargs):
        heard = messages.get_last_message() if isinstance(messages, message_thread) else None
        if is_new(messages, heard):
            before = next((m for m in messages[-2::-1] if isinstance(m, UserMessage)), None)
            lately = time.monotonic() - (getattr(before, "not_for_npc", None) or -math.inf) < AGAIN_WITHIN
            for_friend = before.text if getattr(before, "for_whom", "") == "friend" else ""
            heard.for_whom = await asyncio.to_thread(ask_whom, self, messages, for_friend, lately)
            if heard.for_whom != "npc":
                heard.not_for_npc = time.monotonic() if heard.for_whom == "friend" else -math.inf   # goodbye.py asks when. A noise was for nobody
                log.info(f"Not for the NPC ({heard.for_whom}): the last words are left out of the talk")
        if getattr(heard, "not_for_npc", None):
            return   # silence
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

    ChatManager.process_response = process_response
    ClientBase.streaming_call = streaming_call
    max_count_sentences_parser.modify_sentence_content = count_spoken
    for name in ("transform_to_openai_messages", "transform_to_dict_representation", "transform_to_text"):
        without_chatter(name)
