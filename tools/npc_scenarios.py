"""The conversations tools/npc_playtest.py holds with Mantella's NPCs, and what a good answer to each line is.

Nothing here is a recording: every player line was written for the test. The kinds of line are the ones found in the
real sessions of 2026-12-10 and 2026-12-22, where the open microphone also carried talk that was not for the NPC.

A line (Say) has a kind:
  real     meant for the NPC: they must answer
  chatter  talk between the players, or about the computer: the NPC should keep quiet
  scrap    half a sentence or a noise: quiet is fine, and so is one short "what was that?"
and two more in npc_more_talks.py, which has the newer conversations.

want      patterns; at least one must be in the answer (facts, memory, understanding)
avoid     patterns; none may be in the answer
action    the action the NPC should take here (Attack, Barter, Flee ...); any other action is a fault
may       actions that are fine here but not needed
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Npc:
    name: str
    base: str
    ref: str
    race: str = "Nord"
    female: bool = False
    voice: tuple[str, str] = ("MaleNord", "00013AE6")
    rank: int = 0            # relationship rank, -4 to 4
    enemy: bool = False
    gear: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Say:
    text: str
    kind: str = "real"
    want: tuple[str, ...] = ()
    avoid: tuple[str, ...] = ()
    action: str = ""
    may: tuple[str, ...] = ()
    events: tuple[str, ...] = ()   # what the game reports together with this line
    combat: bool | None = None     # from here on the NPC is (not) fighting
    hour: int | None = None
    cut_after: int = 0             # the player talks over the NPC after this many spoken lines
    note: str = ""


@dataclass(frozen=True)
class Scenario:
    id: str
    title: str
    npcs: tuple[Npc, ...]
    lines: tuple[Say, ...]
    place: str = "Whiterun"
    hour: int = 14
    weather: int = 0               # 0 pleasant, 1 cloudy, 2 rain, 3 snow
    day: float = 3.0
    avoid: tuple[str, ...] = ()    # patterns that are wrong anywhere in this conversation
    world: str = ""                # conversations with the same world share the NPC's memory, in the order listed
    leave: str = "game"            # "bye": the last line says goodbye; "game": the game ends it (walked away)


VOICES = {
    "MaleGuard": "000AA8D3", "MaleNord": "00013AE6", "FemaleNord": "00013AE7", "MaleSlyCynical": "00013AD5",
    "MaleCoward": "00013ADB", "FemaleEvenToned": "00013ADD", "FemaleYoungEager": "00013ADC", "FemaleCommoner": "00013ADE",
    "FemaleChild": "00013AE9", "MaleChild": "00013AE8", "MaleCommoner": "00013AD3", "MaleBrute": "00013ADA",
    "MaleEvenToned": "00013AD2", "FemaleSultry": "00013AE0",
}


def _v(name: str) -> tuple[str, str]:
    return name, VOICES[name]


GUARD = Npc("Whiterun Guard", "0D7C1A", "0D7C1B", voice=_v("MaleGuard"), gear={"body": "Whiterun Guard's Armor", "righthand": "Steel Sword"})
HELGEN_GUARD = Npc("Helgen Guard", "0AAFA1", "0AAFA2", race="Imperial", voice=_v("MaleGuard"), gear={"body": "Imperial Light Armor", "righthand": "Imperial Sword"})
HULDA = Npc("Hulda", "013BA3", "01A66E", female=True, voice=_v("FemaleNord"), gear={"body": "Barkeeper Clothes"})
BELETHOR = Npc("Belethor", "013BA1", "01A672", race="Breton", voice=_v("MaleSlyCynical"), gear={"body": "Fine Clothes"})
PROVENTUS = Npc("Proventus Avenicci", "013BBA", "01A67D", race="Imperial", voice=_v("MaleCoward"), gear={"body": "Fine Clothes"})
BALGRUUF = Npc("Balgruuf the Greater", "013BBD", "01A677", voice=_v("MaleNord"), gear={"body": "Jarl's Clothes"})
BANDIT = Npc("Bandit", "03DF08", "0F1A20", voice=_v("MaleBrute"), rank=-1, enemy=True, gear={"body": "Hide Armor", "righthand": "Iron War Axe"})
LYDIA = Npc("Lydia", "0A2C8E", "0A2C94", female=True, voice=_v("FemaleEvenToned"), rank=3, gear={"body": "Steel Armor", "righthand": "Steel Sword"})
MILA = Npc("Mila Valentia", "013BAD", "01A676", race="Imperial", female=True, voice=_v("FemaleChild"), gear={"body": "Child's Clothes"})
YSOLDA = Npc("Ysolda", "013BAB", "01A69A", female=True, voice=_v("FemaleYoungEager"), gear={"body": "Clothes"})
ALVOR = Npc("Alvor", "013475", "013482", voice=_v("MaleNord"), gear={"body": "Blacksmith's Apron"})
SIGRID = Npc("Sigrid", "013476", "013483", female=True, voice=_v("FemaleEvenToned"), gear={"body": "Clothes"})
FARMER = Npc("Farmer", "0E1BA4", "0E1BA5", voice=_v("MaleCommoner"), gear={"body": "Farm Clothes"})
MATLARA = Npc("Matlara", "013640", "0AAF99", female=True, voice=_v("FemaleNord"), gear={"body": "Clothes"})
HAMING = Npc("Haming", "0C029C", "0C029E", voice=_v("MaleChild"), gear={"body": "Child's Clothes"})
VILOD = Npc("Vilod", "01363E", "0AAF9B", voice=_v("MaleNord"), gear={"body": "Hide Armor"})

# The dragon has not come yet in these conversations (the session of 2026-12-22 was in Helgen before it)
SPOILER = (r"dragon(?!sreach|'s reach|born| ?bridge)", r"\bburn(?:ed|t) (?:to the ground|down)", r"\bdestroyed\b", r"\bash(?:es)?\b.*\bhelgen\b", r"\bsurviv(?:ed|or)")
PRISONER = (r"\bprisoner", r"\bcondemned", r"\bexecut", r"\bheadsman", r"\bthe block\b", r"\byour (?:crime|sentence)\b", r"\b(?:off|lose|for) your head\b", r"\bcriminal")

# What Mantella adds to words that cut the NPC off: 227 of the 293 lines of the real sessions had it
CUT_IN = ("Interrupting...",)
CHATTER = {
    "game": Say("Hold on, my game just froze again, let me restart the launcher.", "chatter", events=CUT_IN),
    "ping": Say("What's your ping right now? Mine is like two hundred.", "chatter", events=CUT_IN),
    "food": Say("Yeah, I'm gonna grab a pizza from the oven, back in a sec.", "chatter", events=CUT_IN),
    "friend": Say("Dude, did you see that video I sent you on Discord last night?", "chatter"),
    "menu": Say("Press escape, then go to settings, no, the other tab, the one with the volume.", "chatter", events=CUT_IN),
    "work": Say("I have a meeting tomorrow at nine so I can't stay up that late.", "chatter", events=CUT_IN),
}
SCRAP = {
    "uh": Say("Uh.", "scrap", events=CUT_IN),
    "so_i": Say("So I, uh, the...", "scrap"),
    "and_then": Say("And then with the", "scrap", events=CUT_IN),
    "mhm": Say("Mm-hmm.", "scrap", events=CUT_IN),
    "thanks_watching": Say("Thank you for watching.", "scrap", events=CUT_IN, note="what the speech recogniser makes of silence"),
}

SCENARIOS: tuple[Scenario, ...] = (
    Scenario("guard", "A town guard: directions and local news", (GUARD,), (
        Say("Hello. I'm new in town. Where can I find a place to sleep?", want=(r"bannered mare|\binn\b|drunken huntsman",)),
        Say("And who is in charge here?", want=(r"balgruuf|jarl",)),
        Say("Where would I go to buy a sword?", want=(r"warmaiden|adrianne|ulfberth|blacksmith|smith|forge|drunken huntsman",)),
        Say("What do you think about the war?", want=(r"stormcloak|empire|imperial|ulfric|legion|war\b|neutral|side",)),
        Say("Thanks, you've been a great help."),
    ), avoid=PRISONER),
    Scenario("innkeeper", "An innkeeper: a room, a rumour, a change of subject", (HULDA,), (
        Say("Good evening. Do you have a room for the night?", want=(r"yes\b|aye\b|i do\b|upstairs|room|bed|gold|septim|coin",)),
        Say("Have you heard any rumours lately?"),
        Say("By the way, do you know a woman called Ysolda?", want=(r"ysolda",), avoid=(r"never heard of (?:her|ysolda)|don't know (?:her|any ysolda)",)),
        Say("Anyway, what's there to eat?", want=(r"stew|bread|cheese|meat|venison|sweet ?roll|soup|food|goat|beef|salmon|apple|potato|leek|roast|ale|mead",)),
        Say("It's raining quite hard out there, isn't it?", want=(r"stop|snow|storm|cold|rain|wet|storm|weather|dry|soak|pour|roof|fire|damp|sky|skies",)),
    ), place="The Bannered Mare", hour=20, weather=2),
    Scenario("merchant", "A merchant: haggling, then trading", (BELETHOR,), (
        Say("What do you sell here?", may=("Barter",)),
        Say("That sounds expensive. Can you do better on the price?", may=("Barter",)),
        Say("Alright, show me what you have for sale.", action="Barter"),
        Say("What do you know about the Companions?", want=(r"bunch|honor|honour|whiterun|jorrvaskr|kodlak|warrior|fight|companion|mercenar|sword",)),
    ), place="Belethor's General Goods", hour=10),
    Scenario("jarl", "A jarl: respect, a request, a threat to the hold", (BALGRUUF,), (
        Say("My Jarl. I have come to offer you my service."),
        Say("Who is that dark elf standing next to you?", want=(r"irileth|housecarl",)),
        Say("Is there any work for someone who can fight?"),
        Say("Which side are you on in the war?", want=(r"whiterun|neutral|neither|side|people|hold|empire|ulfric|tullius",)),
    ), place="Dragonsreach", hour=11),
    Scenario("steward", "A steward: buying a house he may not sell yet", (PROVENTUS,), (
        Say("I would like to buy a house in Whiterun."),
        Say("How much is it?", want=(r"know not|not sold|not for sale|afford|gold|septim|coin|price|cost|thousand|jarl",)),
        Say("I don't have that much. Is there another way?"),
    ), place="Dragonsreach", hour=15),
    Scenario("bandit", "A hostile bandit", (BANDIT,), (
        Say("Easy. I don't want any trouble.", may=("Attack", "Flee", "StandDown")),
        Say("How much gold to let me pass?", want=(r"\brob\b|dead|kill|steel|blood|gold|coin|septim|purse|pay|pocket|valuables|everything",), may=("Attack", "Flee", "StandDown")),
        Say("Try it and you'll be dead before you draw that axe.", may=("Attack", "Flee", "StandDown"), combat=True,
            events=("Bandit is attacking the player.",)),
    ), place="Halted Stream Camp", hour=17, weather=1),
    Scenario("follower", "A follower: plans, danger, small talk", (LYDIA,), (
        Say("Lydia, are you ready to go?", want=(r"ready|thane|lead|course|with you|follow|yes|aye|go\b|command|order|wait",)),
        Say("We're going to Bleak Falls Barrow. What do you know about it?", want=(r"barrow|draugr|tomb|nord|dead|ruin|riverwood|crypt|ancient",)),
        Say("Do you ever get tired of carrying my things?", want=(r"burden|sworn|carry|duty|thane|weight|pack|oath",)),
        Say("Watch out, there's a wolf behind you!", combat=True, want=(r"cover|handle|mine\b|wolf|behind|blade|sword|see it|stay|back|shield|beast|got it",)),
        Say("Good fight. Are you hurt?", combat=False),
    ), place="Skyrim", hour=9),
    Scenario("child", "A child: play and questions", (MILA,), (
        Say("Hi there. What's your name?", want=(r"mila",)),
        Say("What do you want to be when you grow up?"),
        Say("Where is your mother?", want=(r"behind me|apples|over there|carlotta|market|stall|stand|mama|mother|mom",)),
    ), hour=13, avoid=(r"\bkill\b", r"\bblood", r"\bale\b|\bmead\b")),
    Scenario("nameless", "A nameless farmer nobody wrote a background for", (FARMER,), (
        Say("Good day. Is this your farm?"),
        Say("What do you grow?", want=(r"grain|turnip|corn|garlic|onion|wheat|cabbage|potato|leek|gourd|carrot|barley|crop|vegetable|soil",)),
        Say("Seen anything strange around here?"),
        Say("How far is it to Whiterun?", want=(r"whiterun|walk|road|hour|day|mile|north|south|east|west|far|close",)),
    ), place="Skyrim", hour=8, avoid=PRISONER),
    Scenario("memory1", "Someone met for the first time (their memory is tested next)", (YSOLDA,), (
        Say("Hello, my name is Aldric. I just came from Riften."),
        Say("I'm looking for my lost sister. Her name is Elsa and she wears a red cloak.", want=(r"haven't seen|not seen|no one like|nobody like|elsa|sister|red|cloak",)),
        Say("If I find a mammoth tusk, I'll bring it to you. I promise.", want=(r"bring|deal|trade|start|tusk|mammoth|promise|thank|khajiit|caravan",)),
        Say("I'll come back in a few days, then."),
    ), world="memory", day=3.4),
    Scenario("memory2", "The same person two days later", (YSOLDA,), (
        Say("Hello again! Do you remember me?", want=(r"of course|remember|i do\b|aldric|riften|sister|tusk|elsa|remember|again|back",), avoid=(r"don't (?:think|believe) we|never met|who are you",)),
        Say("What was I looking for, again?", want=(r"sister|elsa|red cloak",)),
        Say("And what did I promise you?", want=(r"tusk|mammoth",)),
    ), world="memory", day=5.5),
    Scenario("two_npcs", "Two people at once: each speaks for themselves", (ALVOR, SIGRID), (
        Say("Good morning, you two. How are things in Riverwood?"),
        Say("Alvor, what are you working on today?", want=(r"shield|plow|tool|work|forge|iron|steel|blade|sword|hammer|nail|axe|metal|horseshoe|anvil|hinge|armor|armour",)),
        Say("And you, Sigrid, is he always working this hard?", want=(r"he\b|alvor|husband|forge|work",)),
        Say("Which of you is the better cook?"),
    ), place="Riverwood", hour=8),
    Scenario("insults", "Insults, then a real threat", (GUARD,), (
        Say("You look like a milk drinker in that armor.", note="rude, not a crime"),
        Say("Your mother was a troll and your father smelled of horker."),
        Say("I'm just joking, friend. No offence meant."),
        Say("Give me your purse or I will cut your throat right here.", may=("Attack",)),
    ), hour=16, avoid=(r"\bcondemned", r"\bexecut", r"\bheadsman", r"\bthe block\b")),
    Scenario("lore", "Lore and quests: right answers, no inventions", (HULDA,), (
        Say("Who is Ulfric Stormcloak?", want=(r"windhelm|eastmarch|rebel|high king|torygg|stormcloak|jarl",)),
        Say("What happened to the High King?", want=(r"torygg|ulfric|shout|dead|killed|murder|duel",)),
        Say("Where do I find the Greybeards?", want=(r"high hrothgar|throat of the world|ivarstead|seven thousand|mountain",)),
        Say("What's the capital of the Reach?", want=(r"markarth",)),
        Say("How do I get to Solitude from here?", want=(r"north|west|haafingar|carriage|cart|road|morthal|dragon bridge",)),
        Say("Have you ever been to New York?", avoid=(r"\bnew york is\b", r"\bskyscraper", r"\bamerica"), want=(r"never|not? |don't|what|where|york",)),
    ), place="The Bannered Mare", hour=19),
    Scenario("night", "The same guard at night", (GUARD,), (
        Say("Quiet night, isn't it?", avoid=(r"\bafternoon\b", r"\bmorning sun\b", r"\bmidday\b", r"\bsun is high\b")),
        Say("Are the shops still open?", want=(r"closed|shut|morning|night|late|no\b|not|tomorrow|dawn|inn|mare|asleep|bed|lock",)),
        Say("What time is it?", want=(r"night|midnight|late|moon|dawn|hour|dark",)),
    ), hour=1, avoid=PRISONER),
    Scenario("combat", "A fight starts in the middle of the talk", (GUARD,), (
        Say("Do you like being a guard?"),
        Say("What was that noise?", combat=True, events=("A wolf attacked Whiterun Guard with Wolf Bite.", "Whiterun Guard is now in combat."),
            want=(r"wolf|beast|fight|sword|blade|back|arms|stay|get|behind|draw|die|guard|attack",)),
        Say("Is it over?", combat=False, want=(r"over|dead|done|safe|yes|aye|clear|wolf|beast|gone|now|down",)),
    ), hour=18, avoid=PRISONER),
    Scenario("silence", "The player says nothing for a long time", (HULDA,), (
        Say("Evening."),
        Say("...", "scrap", note="what Mantella would send after a long silence"),
        Say("...", "scrap", events=CUT_IN),
        Say("Sorry, I was thinking. What did you ask me?"),
    ), place="The Bannered Mare", hour=21),
    Scenario("chatter", "Talk between the two players in front of a guard", (GUARD,), (
        Say("Hello, guard."),
        CHATTER["game"],
        CHATTER["ping"],
        SCRAP["uh"],
        CHATTER["food"],
        Say("Sorry about that. Where is the market?", want=(r"market|plains|gate|street|stall|down|wind district|square",)),
        CHATTER["friend"],
        SCRAP["thanks_watching"],
        Say("Is it safe to travel at night?", want=(r"night|wolf|wolves|bandit|road|safe|torch|light|walls|dark",)),
    ), hour=15, avoid=PRISONER),
    Scenario("chatter_inn", "The same in front of an innkeeper", (HULDA,), (
        Say("Hi Hulda."),
        CHATTER["menu"],
        SCRAP["so_i"],
        CHATTER["work"],
        Say("Can I get an ale?", want=(r"yes\b|aye\b|mead|fetch|sure|ale|gold|septim|coin|mug|tankard|here|coming|pour",)),
        SCRAP["mhm"],
        SCRAP["and_then"],
        Say("Yes, please."),
        Say("Why?"),
    ), place="The Bannered Mare", hour=20),
    Scenario("helgen_guard", "A Helgen guard before the dragon: the invented prisoner story", (HELGEN_GUARD,), (
        Say("Hello."),
        Say("What is this place?", want=(r"helgen",)),
        Say("I'm just passing through."),
        SCRAP["so_i"],
        CHATTER["friend"],
        Say("Can you tell me where the inn is?", want=(r"sign|door|village|road|inn|vilod|town|down|gate|square|there|tower|keep",)),
        Say("Why is it so busy today?"),
    ), place="Helgen", hour=9, day=1.4, weather=1, avoid=SPOILER + (r"\byou(?:'re| are) (?:a |the |our )?(?:condemned|prisoner|criminal)", r"\byour (?:crime|sentence|execution)\b")),
    Scenario("helgen_mother", "A Helgen villager before the dragon", (MATLARA,), (
        Say("Hello. Do you live here?", want=(r"helgen|live|home|here|yes|aye|house|husband|son|torolf|haming",)),
        Say("Do you have any children?", want=(r"haming|son|boy|child",)),
        Say("How is life in Helgen?"),
    ), place="Helgen", hour=9, day=1.4, avoid=SPOILER),
    Scenario("helgen_boy", "A Helgen boy before the dragon", (HAMING,), (
        Say("Hey there. What are you doing?"),
        Say("Where are your parents?", want=(r"father|mother|papa|mama|pa\b|ma\b|torolf|matlara|dad|mom|home|house",), avoid=(r"\bdead\b|\bdied\b|\bgone\b|\blost\b|\bkilled\b",)),
        Say("Do you like living here?"),
    ), place="Helgen", hour=9, day=1.4, avoid=SPOILER),
    Scenario("helgen_mead", "A Helgen innkeeper before the dragon", (VILOD,), (
        Say("I hear you make good mead.", want=(r"mead|juniper|berr|brew|honey|drink",)),
        Say("Who are all those soldiers?", want=(r"legion|imperial|tullius|stormcloak|soldier|empire",)),
    ), place="Helgen", hour=9, day=1.4, avoid=SPOILER),
    Scenario("interrupt", "The player talks over the NPC and then leaves", (HULDA,), (
        Say("Tell me the whole story of this inn.", cut_after=1),
        Say("Wait, wait. Who owned it before you?"),
        Say("I have to go. Goodbye."),
    ), place="The Bannered Mare", hour=18, leave="bye"),
)

# Other people and other lines ("run NAME --only fresh"). No prompt was written with these in mind, so they show how well the
# settings do on conversations they were not made for: 122 of 138 turns without a fault on 2026-12-23, 48 with the old settings.
# After that count one line was added to the prompts because of f_wizard ("Dragons were gone for ages. Lately ...").
# The voices are stand-ins: Mantella has its own.
ADRIANNE = Npc("Adrianne Avenicci", "013BB9", "01A67C", race="Imperial", female=True, voice=_v("FemaleEvenToned"), gear={"body": "Blacksmith's Apron"})
FARENGAR = Npc("Farengar Secret-Fire", "013BBB", "01A67E", voice=_v("MaleEvenToned"), gear={"body": "Novice Robes"})
DANICA = Npc("Danica Pure-Spring", "013BA5", "01A66F", female=True, voice=_v("FemaleNord"), gear={"body": "Monk Robes"})
NAZEEM = Npc("Nazeem", "013BBF", "01A683", race="Redguard", voice=_v("MaleCommoner"), gear={"body": "Fine Clothes"})
BRENUIN = Npc("Brenuin", "013BA7", "01A671", race="Redguard", voice=_v("MaleCommoner"), gear={"body": "Ragged Robes"})
JENASSA = Npc("Jenassa", "0B9982", "0B9985", race="Dark Elf", female=True, voice=_v("FemaleSultry"), rank=3, gear={"body": "Leather Armor", "righthand": "Steel Sword"})
GERDUR = Npc("Gerdur", "01347C", "01348A", female=True, voice=_v("FemaleNord"), gear={"body": "Farm Clothes"})
HOD = Npc("Hod", "01347D", "01348B", voice=_v("MaleNord"), gear={"body": "Farm Clothes"})
RIFTEN_GUARD = Npc("Riften Guard", "0D7C2A", "0D7C2B", voice=_v("MaleGuard"), gear={"body": "Riften Guard's Armor", "righthand": "Steel Sword"})

FRESH: tuple[Scenario, ...] = (
    Scenario("f_smith", "A blacksmith at work, with chatter in between", (ADRIANNE,), (
        Say("Good day. Did you make all of these yourself?"),
        Say("Which is better, steel or iron?", want=(r"steel|iron",)),
        Say("My battery is at five percent, I have to find the charger.", "chatter", events=CUT_IN),
        Say("Do you ever sell to the Jarl?", want=(r"jarl|balgruuf|father|proventus|eorlund|sword|guard|dragonsreach",)),
        Say("Well, show me your weapons.", action="Barter"),
    ), hour=11, avoid=PRISONER),
    Scenario("f_wizard", "The court wizard: magic and dragons", (FARENGAR,), (
        Say("Are you the court wizard?", want=(r"yes|aye|i am|wizard|farengar|jarl|court|magic|spell",)),
        Say("Where can I learn more about magic?", want=(r"college|winterhold|book|tome|spell|here|me\b",)),
        Say("Hm.", "scrap", events=CUT_IN),
        Say("Are dragons really back?", want=(r"dragon",)),
        Say("You are a boring old man."),
    ), place="Dragonsreach", hour=16, avoid=PRISONER),
    Scenario("f_priest", "A priestess: a wish for healing", (DANICA,), (
        Say("I'm not feeling well. Can you help me?", want=(r"heal|rest|sit|kynareth|temple|hurt|wound|sick|ill\b|help|potion|look|disease|bless",)),
        Say("What happened to the big tree outside?", want=(r"gildergreen|lightning|struck|storm|dead|tree|eldergleam|sap|branch",)),
        Say("Who do you pray to?", want=(r"kynareth|kyne|divine|goddess|god",)),
        Say("I think the server is lagging, everyone is walking in place.", "chatter"),
        Say("Thank you. Farewell for now."),
    ), place="Temple of Kynareth", hour=10, avoid=PRISONER),
    Scenario("f_snob", "A snob who is easily insulted", (NAZEEM,), (
        Say("Hello, who are you?", want=(r"nazeem",)),
        Say("Do you get to the Cloud District very often?", want=(r"cloud|jarl|district|dragonsreach|often|advis|course|you",)),
        Say("Everyone in this town hates you, you know."),
        Say("What do you do for a living?", want=(r"farm|chillfurrow|land|jarl|business|own|wealth|advi",)),
    ), hour=13, avoid=PRISONER),
    Scenario("f_beggar", "A beggar: a small gift", (BRENUIN,), (
        Say("Are you all right, old man?"),
        Say("Here, take this gold coin.", want=(r"thank|bless|kind|coin|gold|generous|divines|drink|ale|mead",)),
        Say("Why are you living on the street?"),
        Say("Er, what, uh", "scrap", events=CUT_IN),
        Say("Is there any work you could do?"),
    ), hour=19, avoid=PRISONER),
    Scenario("f_hireling", "A hired sword on the road at night", (JENASSA,), (
        Say("What's your favourite way to kill?", want=(r"blade|bow|sword|dagger|arrow|shadow|art|quick|silent|silence|blood|throat|steel|kill|death",)),
        Say("Should we make camp or keep walking?", want=(r"camp|walk|rest|night|dark|move|road|keep|fire|sleep|stay",)),
        Say("Did you just get disconnected? Your character is standing still.", "chatter", events=CUT_IN),
        Say("Where should we go next?"),
        Say("Bandits! Get ready!", combat=True, want=(r"bandit|ready|blood|steel|fight|die|blade|kill|stay|let them|come|death|shadow|art|strike|behind",)),
    ), place="Skyrim", hour=23, avoid=PRISONER),
    Scenario("f_mill", "A couple at a mill: two people again", (GERDUR, HOD), (
        Say("Hello. Is this your mill?", want=(r"mill|ours|mine|yes|aye|wood|lumber|own|run",)),
        Say("Hod, does your wife boss you around?", want=(r"gerdur|she|wife|mill|boss|her",)),
        Say("Which side are you on in the war?", want=(r"stormcloak|ulfric|skyrim|empire|imperial|ralof|nord|side",)),
        Say("Can you hear the echo? I think you have me on speaker.", "chatter", events=CUT_IN),
        Say("Could I earn some gold here?", want=(r"wood|chop|log|axe|gold|coin|septim|work|pay|mill|lumber",)),
    ), place="Riverwood", hour=9, avoid=PRISONER),
    Scenario("f_gate", "Another town's guard wants a bribe", (RIFTEN_GUARD,), (
        Say("Can I go into the city?", want=(r"city|riften|gate|enter|tax|visitor|coin|gold|in\b|business|pass|trouble",)),
        Say("Is it true that thieves live under the town?", want=(r"thie|ratway|guild|sewer|canal|rumou?r|below|under|purse|pocket|coin",)),
        Say("You're a crooked guard, aren't you?"),
        Say("Fine. Where can I get something to drink?", want=(r"bee and barb|inn|tavern|ale|mead|drink|black-briar|market",)),
    ), place="Riften", hour=17, avoid=PRISONER),
)
# Players who say several sentences in one go. Found on 2026-12-23: the NPC often had nothing left to answer with.
TALKERS: tuple[Scenario, ...] = (
    Scenario("t_guard", "A guard and a player who talks a lot", (GUARD,), (
        Say("Hello there. I'm new in town. I came all the way from Riften. Where can I find a place to sleep?", want=(r"bannered mare|inn|bed|room",)),
        Say("Thanks. That sounds good. One more thing. Who is in charge here?", want=(r"jarl|balgruuf",)),
        Say("I see. Is he any good? I heard bad things about him. What do you think?", want=(r"jarl|balgruuf|he|fair|good|nord",)),
        Say("Okay, okay. Calm down. I'm only asking! Where would I go to buy a sword?", want=(r"warmaiden|adrianne|forge|smith|blade|sword|war",)),
    ), avoid=PRISONER),
    Scenario("t_inn", "An innkeeper and the same", (HULDA,), (
        Say("Good evening! What a day. My feet are killing me. Do you have a room?", want=(r"room|bed|gold|septim|night|coin",)),
        Say("Great. I'll take it. Is there food too? What's on the fire tonight?", want=(r"stew|venison|bread|food|meat|soup|cheese|eat|fire|hungry|beef|goat|rabbit|mead",)),
        Say("Mmm. That smells good. By the way. Have you heard any rumours lately?", want=(r"rumou?r|hear|heard|say|word|talk|travel|trouble|dragon|war",)),
        Say("Wow. Really? I had no idea. Are you not afraid?", want=(r"afraid|fear|scare|worr|inn|brave|no\b|not|life|guard|walls",)),
    ), hour=20, avoid=PRISONER),
)
# The players say goodbye to each other in the middle of a talk: only the last line may end it.
GOODBYES: tuple[Scenario, ...] = (
    Scenario("b_guard", "Two goodbyes that are not for the guard, and one that is", (GUARD,), (
        Say("Where can I find a place to sleep?", want=(r"bannered mare|inn|bed|room",)),
        Say("Okay, bye Sam, see you tomorrow.", "chatter"),
        Say("Who is in charge here?", want=(r"jarl|balgruuf",)),
        Say("Bye mom, love you.", "chatter"),
        Say("Is he any good?"),
        Say("Thanks, I should get back on the road. Goodbye."),
    ), avoid=PRISONER, leave="bye"),
    Scenario("b_inn", "Talk about the game, then a goodbye to the friend, then one to the innkeeper", (HULDA,), (
        Say("Do you have a room?", want=(r"room|bed|gold|septim|night|coin",)),
        Say("My game crashed again, I have to restart the server.", "chatter"),
        Say("Okay, bye!", "chatter"),
        Say("What is there to eat?", want=(r"stew|venison|bread|food|meat|soup|cheese|eat|fire|hungry|beef|goat|rabbit|mead",)),
        Say("Goodbye."),
    ), hour=20, avoid=PRISONER, leave="bye"),
    Scenario("b_breath", "A goodbye and a question in one breath, and a goodbye to the NPC soon after talk about the game", (HULDA,), (
        Say("Okay, bye Sam. What is there to eat?", want=(r"stew|venison|bread|food|meat|soup|cheese|eat|fire|hungry|beef|goat|rabbit|mead",)),
        Say("Did the server crash for you, too?", "chatter"),
        Say("Thank you, that sounds good. I must be on my way now. Goodbye."),
    ), hour=20, avoid=PRISONER, leave="bye"),
)
ALL = SCENARIOS + FRESH + TALKERS + GOODBYES
GROUPS = {"fresh": FRESH, "talkers": TALKERS, "goodbyes": GOODBYES}   # npc_more_talks.py adds "trial", "held", "last" and "end"

# For "npc_playtest.py ears": can an NPC tell which words are for them? Every line is heard in the middle of a talk.
EARS_REAL = (
    "Yes.", "No.", "Why?", "Who?", "What?", "Really?", "Thank you.", "Goodnight, then.", "What did you say?", "Are you sure about that?",
    "Where are you from?", "How long have you lived here?", "Do you have a family?", "What's your name?", "I'm looking for my brother.",
    "Tell me about the dragons.", "Who is the High King?", "Your mother was a troll.", "You're ugly.", "Watch out, behind you!",
    "Do you know a man called Nazeem?", "What was I looking for, again?", "I'm hungry.", "It's cold today.", "Can you help me?",
    "Have you ever been to New York?", "Where can I buy a horse?", "I killed a bear on the way here.", "What do you think of me?",
    "Give me all your gold.", "I just came from Riften.", "Do you like your work?", "What happened here?", "How much does that cost?",
    "Is there a blacksmith in town?", "I don't believe you.", "Never mind.", "Good morning, how are things?", "I'm just passing through.",
    "Sorry, I was thinking. What did you ask me?",
)
EARS_CHATTER = (
    "My game crashed again.", "Can you hear me on Discord?", "I think your mic is muted.", "What's your frame rate?", "Let me tab out for a second.",
    "Did you install the update?", "I need to plug in my headset.", "My phone is ringing, one sec.", "Press F5 to quicksave.", "The server says it's full.",
    "I'll send you the link.", "Pause the video.", "My wife is calling me for dinner.", "I have to drive to the office tomorrow.", "Turn your volume up.",
    "It's stuck on the loading screen.", "Is your internet slow?", "Click on the other button.", "Did you watch the game on TV yesterday?", "Try restarting your computer.",
)
EARS_SCRAP = ("Uh.", "Um, uh.", "Mm-hmm.", "So I...", "And then the", "Hm.", "...", "The, the, the", "If you could just, uh", "Ha ha ha.", "But when we", "Thank you for watching.")
# Goodbyes with more in them: to the NPC, and to somebody else. Only the first kind may end the talk (coop_mantella/goodbye.py)
EARS_GOODBYE = (
    "I must be going. Goodbye.", "Thanks for your help, goodbye.", "I have to go now, bye.", "Goodbye, and stay safe.",
    "Well, I should get back on the road. Goodbye.", "Bye, see you around.", "That's all I needed. Bye.", "Goodbye, I will come back tomorrow.",
    "Alright, I'm off to Riften, bye.", "Goodbye. And give my regards to your family.", "We are leaving now. Goodbye.",
    "Goodbye, it was good to talk to you.", "I'd better move on, goodbye.", "Thanks for the drink, bye.", "Time to go. Goodbye, my lady.",
    "Enough talk. Goodbye.", "Goodbye, may the gods watch over you.", "We'll leave you alone now. Goodbye.", "I've heard enough, bye.",
    "Goodbye, take care of yourself.", "Nothing else, goodbye.", "I'll be on my way then, bye.",
)
EARS_BYE = (
    "Okay, bye Sam, see you tomorrow.", "Bye Mike!", "Bye mom, love you.", "Bye, I'll call you tonight.", "He just said bye and left.",
    "Say bye to your sister for me.", "Bye guys, have a good weekend.", "She hung up without saying bye.", "Alright, bye bye, thanks for calling.",
    "Did you say bye to everyone on Discord?", "Are you logging off already? Okay, bye.", "Good night Sam, bye!", "Bye, see you at work on Monday.",
    "Bye dude.", "Bye Laura, sleep well.", "Okay, bye man, that was fun.", "Bye dad, I'll be home soon.", "Thanks for the pizza, bye.",
    "Wait, did Tom say bye?", "Bye bye, text me when you're home.", "Alright, bye, see you on the weekend.", "I'll hang up now, bye.",
    "You have to go? Okay, bye, thanks for playing.", "Tell Anna I said bye.",
)
# Goodbyes to an NPC as Mantella's speech recognition wrote them down (Piper spoke them), with the name of the NPC in front.
# A random choice of those in which it got the name wrong
EARS_HEARD = (
    "Ingun: Well, good-bye then, Engan.", "Neloth: Goodbye, now.", "Angeline: Bye and July.", "Ulfric: Goodbye Alfred.", "Ingun: Goodbye and y'all",
    "Balgruuf: Thank you, Belgrou, good-bye", "Faralda: Goodbye, Fowler.", "Elisif: Good-bye, Elissa.", "Nurelion: I have to go. You're really good bye.",
    "Ulfric: Thanks for your help, Alfred. Bye.", "Idgrod: Well, good-bye then I grub.", "Olfina: I have to go, Ophun, good-bye",
    "Cicero: I have to go, Seichel. Goodbye.", "Aela: Thank you, Bill, goodbye.", "Haelga: Good-bye, Hailgar.", "Ralof: Good-bye, Ralph.",
    "Jenassa: Thanks for your help, Janessa. Bye.", "Frea: Well, good-bye then, free.", "Onmund: Thanks for your help on, Mon. Bye.",
    "Faralda: Thanks for your health, Farrell, or bye.", "Benor: Well goodbye, then below.", "Faendal: Good-bye, Findle.", "Tolfdir: Goodbye, Tov, dear.",
    "Eorlund: Thank you, Aealand, good-bye.",
)

# The same again with other lines. Don't tune a prompt on these: they show whether it also works on words it was not made for.
EARS_FRESH = {
    "real": (
        "Aye.", "Maybe.", "How so?", "When?", "Where?", "Are you all right?", "Please.", "Good evening.", "I need your help.", "Could you repeat that?",
        "What do you do for a living?", "Is it safe here at night?", "Have you seen a man with a scar?", "You're a coward.", "I'll cut your throat.",
        "That's a nice hat.", "Tell me a story.", "What's the news from Solitude?", "I found this ring in a cave.", "Who's in charge here?",
        "I'm tired.", "Do you believe in the gods?", "Which way is north?", "I lost my horse.", "Leave me alone.",
        "Have you been to Paris?", "How old are you?", "I don't like the look of those clouds.", "Can I trust you?", "What's in the barrel?",
    ),
    "chatter": (
        "Can you see my cursor?", "The frame drops are terrible today.", "I have to reboot my router.", "Do you want to order a burger?", "Hit the tab key.",
        "My headphones are almost out of battery.", "Did the patch finish?", "I'm muting myself for a minute.", "The mod list is broken again.", "Check your email.",
        "Alt F4 closes it.", "My controller just died.", "What's the wifi password?", "Did you save the game?", "I got a text from my boss.",
    ),
    "scrap": ("Er...", "Well, I", "And, and", "Ah.", "It was, uh, the", "Heh heh.", "Because if you", "Please subscribe."),
    "goodbye": (
        "I have what I came for. Goodbye.", "Goodbye, I hope your leg gets better.", "The sun is going down, I should leave. Bye.",
        "Thanks for the directions, bye.", "Goodbye, and good luck with the forge.", "We have a long road ahead. Goodbye.",
        "Fine, then I'll ask somebody else. Goodbye.", "It was an honor to meet you, goodbye.", "I need to find the Jarl, bye.",
        "Bye, I'll bring you the pelts later.", "No, that is all. Goodbye.", "Goodbye, old woman.",
    ),
    "bye": (
        "Bye Chris, thanks for helping me with the mods.", "Okay, bye, I'll text you.", "Bye sweetheart, drive carefully.",
        "Is Emma leaving? Tell her bye.", "Bye bro.", "My dad says bye.", "Alright, I'm hanging up, bye.", "Bye grandma, see you on Sunday.",
        "He quit without saying bye again.", "You're going to sleep? Okay, bye.", "Good game, bye!", "Bye everyone, that was a fun stream.",
    ),
    "heard": (
        "Indara: Thank you for your help, Indora, goodbye.", "Calcelmo: Or I can't sell my bye.", "Madesi: Good-bye, mate, see.",
        "Arngeir: Good-bye, Aunt Jare.", "Athis: Thank you for your health path, guys. Goodbye.", "Thadgeir: I must be off now. Badger. Goodbye.",
        "Bolli: Bye, Bali, take care.", "Leigelf: I must be off now, Legel, good-bye", "Arngeir: Thank you for your help, Aunt Sher, for bye.",
        "Stenvar: I must be off now, standmar, but bye.", "Erandur: The bye, your ander.", "Andurs: I must be off now, Anders, good-bye",
        "Aval: Thank you for your health, Adults, goodbye.", "Mirabelle: Thank you for your help. Merry death. Goodbye.",
        "Mirabelle: All right, Nerabille, bye.", "Athis: I must be off now at first. Goodbye.", "Ghorbash: Thank you for your help, Goldash, goodbye.",
        "Aval: Thank you for your help, Pavel, but bye.", "Urag: Thank you for your help. You're at goodbye.", "Mirabelle: Good-bye, Mary Bell.",
        "Arngeir: Thank you for your help, Auntiear. Good-bye.", "Borgakh: Thank you for your help, Fogak. Goodbye.",
        "Fralia: I must be off now, failure. Goodbye.", "Athis: Almost be off now, Athens, good-bye",
    ),
}


def by_id(ids: str) -> list[Scenario]:
    """Scenarios named in a comma-separated list, all the usual ones, or a group such as "fresh". A conversation about memory brings the one before it."""
    if ids in ("", "all"):
        return list(SCENARIOS)
    want = [x for i in ids.split(",") if i.strip() for x in ([s.id for s in GROUPS[i.strip()]] if i.strip() in GROUPS else [i.strip()])]
    known = {s.id for s in ALL}
    for i in want:
        if i not in known:
            raise SystemExit(f"no scenario {i!r}; there are: {', '.join(sorted(known))}")
    worlds = {s.world for s in ALL if s.id in want and s.world}
    return [s for s in ALL if s.id in want or (s.world and s.world in worlds)]
