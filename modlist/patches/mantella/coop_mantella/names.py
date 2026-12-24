"""NPCs say the names of Skyrim as the game's own actors do. Written for Mantella 0.14.

Piper gets every word as sounds from espeak, which doesn't know this world: Gerdur became "jerdewer" and Vici "vis-eye".
Here Piper reads such a name in another spelling. The subtitles, the lips and what the language model reads keep the right
one. SAY was made by measuring, not by ear. A recogniser of single sounds wrote down how the actors say each name in the
game's own lines, and how Mantella's voices do. A spelling is in here if it came closer to the actors twice, with different
voices and sentences, and if Whisper large-v3, which knows most of these names, didn't find the name less likely. Only Jarl
and Jarls were put in by hand: Piper began Jarl with a hard J in 16 of 48 lines, and in 2 with this.
What Whisper writes is no proof by itself: it writes "your vaskar" and "yorn" when the game's own actors say Jorrvaskr and
Jorn. For 13 names in doubt, what it and Moonshine write was therefore compared with what they write for the actors. The
whole list was then checked with 12 other voices and new sentences: 62 of the 64 names were nearer to the actors. Whiterun,
Riverwood, Stormcloak and Morthal need no other spelling.
"""
import re

from src.tts.piper import Piper

SAY = {
    "Adrianne": "aidryon", "Aetherium": "athayriam", "Aia": "i-ya", "Belethor": "bela-thor", "Boethiah": "boeethia",
    "Cicero": "sisaroh", "daedra": "daydruh", "Daedric": "daidric", "Dagon": "daigawn", "Dorthe": "doreth",
    "Dovahkiin": "doh-vah-keen", "Eastmarch": "east-march", "Elisif": "ellisif", "Faendal": "fayn-del",
    "Gerdur": "gurder", "Gulum-Ei": "gullum-eye", "Gunmar": "gunmahr", "Hjaalmarch": "yahl-march",
    "Hroggar": "hroagahr", "Hrongar": "ronggahr", "Hrothgar": "hrothcar", "Idgrod": "idd-grod",
    "Irileth": "ihri-leth", "Isran": "ees-ron", "Ivarstead": "iverss-ted", "Jarl": "yahrl", "Jarls": "yahrls",
    "Jorn": "yorn", "Jorrvaskr": "yor-vaskur", "Khajiit": "kuh-jeet", "Kuvar": "coovar", "Kynareth": "kinuh-reth",
    "Lisbet": "lizbet", "M'aiq": "my-eek", "Mauhulakh": "mahhoolak", "Maven": "maiven", "Mikael": "mik-ile",
    "Miraak": "mirack", "Mirabelle": "mirabel", "Mjoll": "mee-ohl", "Mogrul": "moagrel", "Molag": "moa-leg",
    "Mulush": "muh-lish", "Neloth": "nel-oth", "Nepos": "nepohs", "Orthjolf": "awtheeawlf",
    "Potema": "po-tayma", "Ralis": "ral-iss", "Ralof": "ray-lof", "Ri'saad": "rih-sahd", "Riften": "rifton",
    "Sepulcher": "sepalkur", "Siddgeir": "sid-gir", "Sithis": "si-thiss", "Skjor": "skee-or",
    "Solstheim": "soal-stym", "Sovngarde": "sovven-gard", "Thongvor": "thong-vor", "Thu'um": "thoo-um",
    "Tolan": "tolen", "Veleth": "velleth", "Viarmo": "vyarmo", "Vici": "veechee", "Ysgramor": "eezgramore",
}
NAME = re.compile(r"(?<!\w)(" + "|".join(sorted(map(re.escape, SAY), key=len, reverse=True)) + r")(?!\w)", re.IGNORECASE)
LOW = {k.lower(): v for k, v in SAY.items()}


def spoken(line: str) -> str:
    def other(m):
        say = LOW[m[1].lower()]
        return say[0].upper() + say[1:] if m[1][0].isupper() else say
    return NAME.sub(other, line.replace("\u2019", "'"))


def apply() -> None:
    synthesize = Piper.tts_synthesize   # an update that renamed it: change nothing

    def tts_synthesize(self, voiceline, *rest):
        return synthesize(self, spoken(voiceline), *rest)

    Piper.tts_synthesize = tts_synthesize
