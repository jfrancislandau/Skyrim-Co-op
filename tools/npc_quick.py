"""A stand-in for Mantella's own reply handling, for tools/npc_playtest.py --quick.

It fills the prompt, sends the messages to Ollama and cuts the reply into spoken lines the way Mantella v0.14 does
(src/conversation/context.py, src/llm/output/*.py), without voices. So prompts and models can be compared while the
real Mantella may not run (game lock), and a run takes a fraction of the time. The real thing decides: run the same
scenarios without --quick before keeping a change. tools/tests/test_npc_playtest.py holds the two next to each other.
"""
from __future__ import annotations

import ast
import csv
import dataclasses
import json
import math
import re
import time
import urllib.request
from pathlib import Path

import npc_scenarios as ns

DEFAULT_PROMPT = """# Overview
You are {name} in Skyrim. You are talking with {player_name} (the player). The player {player_equipment} {equipment}

# Background
{bio}

# History
{conversation_summary}

# Current Scene
You are now in {location}. The time is {time} {time_group} on Day {current_day}. {weather}

# Rules
{actions}
Use tools to perform actions where appropriate.
Output ONLY spoken dialogue. No narration, no descriptions, no thoughts.
Do not use quotation marks.
Stay in character.

Respond as {name} now in {language}."""
DEFAULT_MULTI = """# Overview
The following is a conversation in Skyrim between {names_w_player} (the player). The player {player_equipment} {equipment}

# Background
{bios}

# History
{conversation_summaries}

# Current Scene
The location is now {location}. The time is {time} {time_group} on Day {current_day}. {weather}

# Rules
{actions}
Use tools to perform actions where appropriate.
You are tasked with providing the responses for the NPCs. Begin your response with an indication of who you are speaking as, for example: '{name}: Good evening.'.
Use your own discretion to decide who should speak in a given situation (sometimes responding with all NPCs is suitable).
Output ONLY spoken dialogue. No narration, no descriptions, no thoughts.
Do not use quotation marks.
Stay in character.

Remember, you can only respond as {names}. Ensure to use their full name when responding. Respond now in {language}."""
DEFAULT_MEMORY = """You are tasked with summarizing the conversation between {name} and {player_name} (and any other characters present). These conversations take place in {game}.

Here are the character bios for context:
{bios}

Here are the previous conversation summaries for context:
{conversation_summaries}

It is not necessary to comment on any mixups in communication such as mishearings. Text contained within brackets state in-game events.
Please summarize the conversation into a single paragraph in {language}."""

WEATHER = ("The weather is pleasant.", "The sky is cloudy.", "It is rainy.", "It is snowing.")
SECONDS_PER_WORD = 0.37  # Piper's pace in the real sessions


def time_group(hour: int) -> str:
    for last, name in ((4, "at night"), (7, "in the early morning"), (11, "in the morning"), (14, "in the afternoon"),
                       (19, "in the early evening"), (21, "in the late evening")):
        if hour <= last:
            return name
    return "at night"


def listing(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1] if items else ""


def equipment(name: str, gear: dict) -> str:
    wears = listing([gear[k] for k in ("body", "head", "hands", "feet", "amulet") if k in gear])
    uses = listing([gear[k] for k in ("righthand", "lefthand") if k in gear])
    parts = ([f"wears {wears}"] if wears else []) + ([f"uses {uses}"] if uses else [])
    return re.sub(r"\s+", " ", f"{name} {' and '.join(parts)}.").strip() if parts else ""


class People:
    """Backgrounds from Mantella's character table, with the character files that override it."""

    def __init__(self, software: Path, overrides: Path | None):
        csv.field_size_limit(10 ** 8)
        with open(software / "data" / "Skyrim" / "skyrim_characters.csv", encoding="utf-8-sig", newline="") as f:
            self.rows = [r for r in csv.DictReader(f) if r.get("name")]
        for p in sorted(overrides.glob("*.json")) if overrides and overrides.is_dir() else []:
            data = json.loads(p.read_text(encoding="utf-8"))
            for o in data if isinstance(data, list) else [data]:
                match = [r for r in self.rows if r["name"].lower() == o["name"].lower()
                         and (not o.get("base_id") or r["base_id"].lstrip("0").lower() == o["base_id"].lstrip("0").lower())]
                for r in match:
                    r.update(o)
                if not match:
                    self.rows.append(dict(o))

    def bio(self, n: ns.Npc) -> str:
        same = [r for r in self.rows if r["name"].lower() == n.name.lower()]
        for test in (lambda r: (r.get("base_id") or "").lstrip("0").lower() == n.base.lstrip("0").lower(),
                     lambda r: (r.get("race") or "").lower() == n.race.lower(), lambda r: True):
            got = [r for r in same if test(r)]
            if len(got) == 1:
                return got[0]["bio"]
        return f"You are a {'female' if n.female else 'male'} {n.race} {n.name}."


class Cutter:
    """Mantella's parser chain on a finished reply: character changes, narration, sentences, actions, length."""

    def __init__(self, npcs: list[str], player: str, actions: dict[str, str], speech_marks: str, max_sentences: int, min_words: int,
                 count_silent: bool = False):
        self.names: dict[str, str] = {}
        for n in [*npcs, player]:
            if n == player:
                self.names["player"] = n
            self.names[n] = n
        for n in list(self.names.values()):
            for part in n.split() if " " in n else []:
                self.names.setdefault(part, n)
        self.npcs, self.player, self.actions = npcs, player, actions
        self.open, self.close, self.quote = "*([", "*)]", speech_marks
        self.max, self.min_words, self.count_silent = max_sentences, min_words, count_silent   # silent text counts without chatter.py
        marks = "".join(re.escape(c) for c in dict.fromkeys(":" + self.open + self.close + self.quote + "?!;"))
        self.piece = re.compile(rf"^.*?\w.*?(?:(?<!\.)\.(?!\.)|[{marks}])+")
        self.sentence = re.compile(r"^.*?(?:(?<!\.)\.(?!\.)|[?!;])+")

    def _narration(self, text: str):
        """(kind, sentence, rest) when the text changes between speech and stage directions, else (None, None, text)."""
        text = text.lstrip()
        def upto(chars: str):
            return re.match("^.*?[" + re.escape(chars) + "]", text) if chars else None
        while True:
            m = None
            if self.state == "plain":
                if (m := upto(self.open)):
                    self.state, self.kind, self.unmarked = "stage", "stage", "speech"
                elif (m := upto(self.quote)):
                    self.state, self.kind, self.unmarked = "quoted", "speech", "stage"
            elif self.state == "quoted":
                if (m := upto(self.quote)):
                    self.state, self.kind, self.unmarked = "plain", "stage", "stage"
                elif (m := upto(self.open)):
                    self.state, self.kind, self.unmarked = "stage", "stage", "speech"
            else:
                if (m := upto(self.close)):
                    self.state, self.kind, self.unmarked = "plain", "speech", "speech"
                elif (m := upto(self.quote)):
                    self.state, self.kind, self.unmarked = "quoted", "speech", "stage"
            if not m:
                return None, None, text
            got = m.group()
            text = text[len(got):]
            if len(got) == 1:
                continue
            return ("speech" if self.kind == "stage" else "stage"), got[:-1], text

    def cut(self, raw: str) -> tuple[list[dict], list[str], str]:
        """(spoken lines, actions, the part of the reply Mantella would have let the model write)"""
        text = re.sub(r"[\r\n]+", " ", raw).replace("[", "(").replace("]", ")").replace("{", "(").replace("}", ")").replace("**", "*")
        text = re.sub(r"(?<!\w)\*([A-Za-z'-]+)\*", r"\1", text)
        whole = text
        who, self.state, self.kind, self.unmarked = self.npcs[-1], "plain", "speech", "speech"
        held: dict | None = None
        out: list[dict] = []
        count, stop, rest = 0, False, ""
        while not stop and (m := self.piece.match(text)):
            text = text[len(m.group()):]
            now = rest + m.group()
            made = None
            if ":" in now:
                before, after = now.split(":", 1)
                for name, full in self.names.items():
                    if before.lower().endswith(name.lower()):
                        lead = before[:-len(name)].strip()
                        if lead:
                            made, now = (self.kind, lead), f"{name}:{after}"
                        elif full == self.player:
                            stop = True
                        else:
                            who, self.kind, self.state, now = full, self.unmarked, "plain", after
                        break
                else:
                    if before.strip() and before.strip().lower() not in {a.lower() for a in self.actions}:
                        stop = True
                if stop:
                    break
            if not made:
                kind, piece, now = self._narration(now)
                if kind:
                    made = (kind, piece)
            if not made and (s := self.sentence.match(now)):
                made, now = (self.kind, s.group()), now[len(s.group()):]
            rest = now
            if not made:
                continue
            line = {"who": who, "kind": made[0], "text": made[1], "actions": []}
            for word, name in self.actions.items():
                if word + ":" in line["text"]:
                    line["text"] = line["text"].replace(word + ":", "").strip()
                    line["actions"].append(name)
            short = len(line["text"].split()) < self.min_words
            if held is None:
                if short:
                    held = line
                    continue
                done = line
            elif (short or len(held["text"].split()) < self.min_words) and held["who"] == line["who"] and held["kind"] == line["kind"]:
                held["text"] += " " + line["text"]
                held["actions"] += line["actions"]
                done, held = held, None
            else:
                done, held = held, line
            count += self.count_silent or done["kind"] == "speech"
            stop = count >= self.max
            out.append(done)
        if held:
            out.append(held)
        out = [x for x in out if x["kind"] == "speech"]
        lines = [x for i, x in enumerate(out) if len(x["text"].strip()) >= 3 and not (i and "assist" in x["text"])]
        return lines, [a for x in out for a in x["actions"]], whole[:len(whole) - len(text)] if stop else whole


class Engine:
    """Same calls as a private Mantella copy for one worker; memories are kept in this object."""

    def __init__(self, settings: dict, software: Path, overrides: Path | None):
        self.s = {k: v for kv in settings.values() for k, v in kv.items()}
        self.people = People(software, overrides)
        self.memories: dict[tuple[str, str], str] = {}
        off = {a.strip() for a in self.s.get("disabled_actions", "").split(",")}
        self.acts = [d for p in sorted((software / "data" / "actions").glob("*.json"))
                     if (d := json.loads(p.read_text(encoding="utf-8")))["name"] not in off and "skyrim" in d.get("allowed_games", [])]

    forget = True   # Mantella with the project's chatter fix: ignored words are left out of the talk

    def text(self, key: str, default: str) -> str:
        v = self.s.get(key, "").replace("%%", "%").replace("\\#", "#")
        if v.startswith('"'):
            v = json.loads(v)
        return v or default

    def number(self, key: str, default: int) -> int:
        return int(self.s.get(key, default))

    def ask(self, messages: list[dict], summary: bool = False) -> tuple[str, float | None, float]:
        """(reply, seconds to the end of the first sentence, seconds in all)"""
        pre = "summary_" if summary and self.s.get("summary_llm_enabled") == "True" else ""
        body = {"model": self.s[pre + "llm" if pre else "model"], "messages": messages, "stream": True, **json.loads(self.s.get(pre + "llm_params", "{}"))}
        req = urllib.request.Request(self.s["llm_api"].rstrip("/") + "/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        t0, first, out = time.time(), None, ""
        with urllib.request.urlopen(req, timeout=300) as r:
            for raw in r:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:") or line.endswith("[DONE]"):
                    continue
                choices = json.loads(line[5:]).get("choices") or [{}]
                out += (choices[0].get("delta") or {}).get("content") or ""
                if first is None and re.search(r"\w[.?!)]", out):
                    first = time.time() - t0
        return out.strip(), first, time.time() - t0

    def first_word(self, messages: list[dict]) -> dict:
        """The model's answer of one word, with the numbers on how sure it was; as in chatter.py."""
        params = json.loads(self.s.get("llm_params", "{}"))
        body = {"model": self.s["model"], "messages": messages, "max_tokens": 1, "temperature": 0, "logprobs": True, "top_logprobs": 12,
                **{k: v for k, v in params.items() if k == "reasoning_effort"}}
        req = urllib.request.Request(self.s["llm_api"].rstrip("/") + "/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=300) as r:
            return json.load(r)["choices"][0]


def rules(name: str, wanted: set[str]) -> dict:
    """The questions and small rules of a file in coop_mantella, which itself runs only inside Mantella."""
    path = Path(__file__).resolve().parents[1] / "modlist" / "patches" / "mantella" / "coop_mantella" / name
    out: dict = {"re": re, "math": math}
    tree = ast.parse(path.read_text(encoding="utf-8"))
    tree.body = [x for x in tree.body if getattr(x, "name", "") in wanted or isinstance(x, ast.Assign)
                 and wanted & {t.id for y in x.targets for t in ast.walk(y) if isinstance(t, ast.Name)}]
    exec(compile(tree, str(path), "exec"), out)
    return out


GOODBYE = re.compile(r"\b(?:goodbye|bye|good-bye|good bye|good-by|good by)\b")
BYE = rules("goodbye.py", {"QUESTION", "NOTHING_MORE", "TOLD", "only_goodbye", "says_goodbye", "question_after", "with_name"})
EAR = rules("chatter.py", {"NOTE", "ONLY_NOTE", "unsure", "WITH_NOTE", "WHOM", "STAYS", "FOLLOWS", "FOLLOWER", "FRIEND_FROM", "FRIEND_AGAIN", "SAID_TWICE", "FRIEND_NAMED", "OURS", "FRIEND_OURS", "NOISE_FROM", "NOISE_WORDS", "NO_NAME", "ORDINARY", "BEFORE_NAME", "ABOUT_HER", "EARLIER",
                           "whom_question", "shares", "called", "named", "surely", "said_again", "for_whom"})
BYE["named"], BYE["called"] = EAR["named"], EAR["called"]
NOTE, unsure = EAR["NOTE"], EAR["unsure"]
TIDY = rules("spoken.py", {"ENOUGH", "HOLD", "Tidy"})["Tidy"]
KEYWORDS = ["goodbye", "bye", "good by"]


class QuickTalk:
    """One conversation; the same methods as npc_playtest.Talk."""

    def __init__(self, engine: Engine, sc: ns.Scenario, world: str, player: str, player_gear: dict):
        self.e, self.sc, self.world, self.player, self.gear = engine, sc, world, player, player_gear
        self.over, self.combat, self.many = False, False, len(sc.npcs) > 1
        self.names = [n.name for n in sc.npcs]
        self.events: list[str] = []
        self.group = time_group(sc.hour)
        self.enemy = any(n.enemy for n in sc.npcs)
        self.history: list[dict] = []
        self.ignored = ""   # the last words, if they were not for the NPC
        self.system = self.prompt()

    def prompt(self) -> str:
        sc, e = self.sc, self.e
        acts = "".join(a["prompt"].format(key=a["key"]) + "\n" for a in e.acts if a.get("prompt") and a["multi-npc" if self.many else "one-on-one"])
        if acts and self.many:
            acts += "Both the action prefix and NPC name need colons to be valid, e.g. 'CharacterName: Action: Lead the way.'\n"
        bios = [e.people.bio(n) for n in sc.npcs]
        memory = [(n, self.memory(n)) for n in self.names]
        memory = [(n, m) for n, m in memory if m]
        told = "\n\n".join(f"[This is the beginning of {n}'s memory]\n{m}\n[This is the end of {n}'s memory]" if self.many else m for n, m in memory)

        def trust(n: ns.Npc) -> str:
            known = bool(self.memory(n.name))
            word = {0: "an acquaintance" if known else "a stranger", 4: "a lover"}.get(n.rank, "a friend" if n.rank > 0 else "an enemy")
            return f"{word} to {n.name}"

        values = {
            "player_name": self.player, "player_description": e.text("player_character_description", ""),
            "player_equipment": equipment("", self.gear), "game": "Skyrim", "name": self.names[-1], "names": listing(self.names),
            "names_w_player": listing(self.names + [self.player]), "trust": listing([trust(n) for n in sc.npcs]),
            "bio": "\n\n".join(bios if not self.many else [f"{n}: {b}" for n, b in zip(self.names, bios)]),
            "equipment": " ".join(equipment(n.name, n.gear) for n in sc.npcs), "location": sc.place, "weather": WEATHER[sc.weather],
            "time": sc.hour - 12 if sc.hour > 12 else sc.hour, "current_day": max(1, int(sc.day)), "time_group": self.group, "language": "English",
            "conversation_summary": f"Below is a summary of past events:\n{told}" if told else "", "actions": acts,
        }
        values["bios"], values["conversation_summaries"] = values["bio"], values["conversation_summary"]
        return e.text(*(("skyrim_multi_npc_prompt", DEFAULT_MULTI) if self.many else ("skyrim_prompt", DEFAULT_PROMPT))).format(**values)

    def memory(self, name: str) -> str:
        return self.e.memories.get((self.world, name), "").strip()

    def start(self) -> dict:
        turn = self.say(ns.Say(f"Hello {listing(self.names)}.", "greeting"))
        turn["player"] = ""
        turn["prompt_tokens"] = len(self.system) // 4
        return turn

    def whom(self, said: str, last: tuple[str, str] | None, before: str) -> str:
        """Whom the words are for, as chatter.py finds out: "npc", "friend" or "noise". A prompt with the note settles it itself."""
        if EAR["WITH_NOTE"] in self.system:
            return "npc"
        if not re.search(r"\w", said):
            return "noise"
        if EAR["surely"](said, self.names):
            return "npc"
        follower = any(n.rank >= EAR["FOLLOWER"] for n in self.sc.npcs)
        return EAR["for_whom"](self.e.first_word(EAR["whom_question"](self.player, self.names, last, said, follower)), said, self.names, before, bool(before))

    def say(self, s: ns.Say) -> dict:
        turn = {"player": s.text, "kind": s.kind, "lines": [], "actions": [], "raw": "", "first": None, "stalls": 0, "error": ""}
        if s.hour is not None and time_group(s.hour) != self.group:
            self.group = time_group(s.hour)
            self.events.append(f"The conversation now takes place {self.group}.")
        if s.combat is not None and s.combat != self.combat:
            self.combat = s.combat
            for n in self.sc.npcs:
                self.events.append(f"{n.name} is now in combat!" if s.combat else f"{n.name} is no longer in combat.")
        keep = self.e.number("max_count_events", 5)
        events = (self.events + list(s.events))[-keep:] if keep else []
        self.events = []
        self.history.append({"role": "user", "content": "".join(f"({ev}) " for ev in events) + (f"{self.player}: " if self.many else "") + s.text,
                             "greeting": s.kind == "greeting", "said": s.text})
        before, self.ignored = self.ignored, ""
        self.before = before
        bye = s.kind != "greeting" and GOODBYE.search(s.text.lower())
        if bye and self.e.forget and not self.ends(s.text, before):
            more = "" if BYE["only_goodbye"](s.text, KEYWORDS) else BYE["question_after"](s.text, KEYWORDS, self.names)
            if not more:
                return self.ignore(turn, s, events, "")
            self.history[-1]["content"] = self.history[-1]["content"].replace(s.text, more)
            bye, s = None, dataclasses.replace(s, text=more)
        if bye:
            line = self.e.text("goodbye_npc_response", "Safe travels")
            turn.update(raw=line, first=0.0, actions=["EndConversation"], lines=[{"who": self.names[-1], "text": line, "seconds": 1.0}])
            self.end()
            return turn
        cutter = Cutter(self.names, self.player, {a["key"]: a["name"] for a in self.e.acts}, "" if self.e.s.get("speech_start_indicators") == "" else '"',
                        self.e.number("max_response_sentences_multi", 12) if self.many else self.e.number("max_response_sentences_single", 4),
                        self.e.number("number_words_tts", 3), count_silent=not self.e.forget)
        ear = 0.0
        if s.kind != "greeting" and self.e.forget:
            t0 = time.time()
            whom = self.whom(s.text, self.last(), before)
            ear = time.time() - t0
            if whom != "npc":
                return self.ignore(turn, s, events, f"({whom})", whom == "friend")
        messages = [{"role": "system", "content": self.system}] + [{"role": m["role"], "content": m["content"]} for m in self.history]
        raw, first, took = self.e.ask(messages)
        first, said = first + ear if first else None, raw
        if self.e.forget and unsure(said, s.text):
            said, first, _ = self.e.ask(messages)
            first, raw = took + first if first else None, raw + said
        if self.e.forget and NOTE.fullmatch(said):
            self.ignore(turn, s, events, raw)
        if self.e.forget:
            tidy = TIDY([*self.names, self.player], [a["key"] for a in self.e.acts], self.many)
            raw = tidy.feed(raw) + tidy.end()
        lines, actions, raw = cutter.cut(raw)
        if s.cut_after:
            lines = lines[:s.cut_after]
            self.events.append("Interrupting...")
        turn.update(raw=raw, first=round(first, 2) if first and lines else None, actions=actions,
                    lines=[{"who": x["who"], "text": x["text"].strip(), "seconds": round(SECONDS_PER_WORD * len(x["text"].split()), 1)} for x in lines])
        if lines:
            said, last = "", None
            for x in lines:
                if self.many and x["who"] != last:
                    said, last = said + f"\n{x['who']}:", x["who"]
                said += " " + x["text"].strip()
            self.history.append({"role": "assistant", "content": said.strip()})
        return turn

    def ends(self, bye: str, before: str) -> bool:
        """Does this goodbye end the talk? before: the words just before, if the NPC ignored them. Here they are always a few seconds old."""
        if BYE["with_name"](bye, KEYWORDS, self.names):
            return True
        if before and GOODBYE.search(before.lower()):
            return True
        return len(before.split()) <= 2 if BYE["only_goodbye"](bye, KEYWORDS) else self.for_npc(bye, lately=bool(before))

    def for_npc(self, bye: str, npc: str = "", lately: bool = False) -> bool:
        """What goodbye.py makes of a goodbye with more in it. lately: right after words for the friend."""
        if BYE["with_name"](bye, KEYWORDS, [npc] if npc else self.names) or BYE["only_goodbye"](bye, KEYWORDS) or BYE["says_goodbye"](bye) and not lately:
            return True
        question = BYE["QUESTION"].format(player=self.player, npc=npc or " and ".join(self.names), one=(npc or self.names[0]).split()[0])
        return "other" not in self.e.ask([{"role": "system", "content": question}, {"role": "user", "content": bye}])[0].lower()

    def last(self) -> tuple[str, str] | None:
        """What was said to the NPC before the newest words, and the answer."""
        talk = [m for m in self.history[:-1]]
        return (talk[-2]["said"], talk[-1]["content"].replace("\n", " ")) if len(talk) > 1 and talk[-1]["role"] == "assistant" else None

    def ignore(self, turn: dict, s: ns.Say, events: list[str], raw: str, friend: bool = True) -> dict:
        self.history.pop()
        self.events = [ev for ev in events if ev != "Interrupting..."]   # what happened meanwhile comes with the next words
        self.ignored, turn["raw"] = s.text if friend else self.before, raw
        return turn

    def end(self) -> None:
        if self.over:
            return
        self.over = True
        talk = [m for m in self.history if not m.get("greeting")]
        if left := [ev for ev in self.events if ev != "Interrupting..."]:
            talk.append({"role": "user", "content": " ".join(f"({ev})" for ev in left)})
        if len(self.history) < 5:
            return
        bios = "\n\n".join(f"{n.name}: {self.e.people.bio(n)}" for n in self.sc.npcs)
        old = "\n\n".join(m for n in self.names if (m := self.memory(n)))
        prompt = self.e.text("memory_prompt", DEFAULT_MEMORY).format(name=", ".join(self.names), language="English", game="Skyrim", bios=bios,
                                                                     conversation_summaries=old, player_name=self.player)
        text = "".join(str({"role": m["role"], "content": m["content"]}) for m in talk)
        summary, _, _ = self.e.ask([{"role": "system", "content": prompt}, {"role": "user", "content": text}], summary=True)
        for a, b in (("The assistant", "Someone"), ("the assistant", "Someone"), ("The user", "The player"), ("the user", "the player")):
            summary = summary.replace(a, b)
        if summary:
            hour = self.sc.hour - 12 if self.sc.hour > 12 else self.sc.hour
            stamp = f"[Day {int(self.sc.day)}, {hour} {time_group(self.sc.hour)}]\n"
            for n in self.names:
                self.e.memories[(self.world, n)] = self.e.memories.get((self.world, n), "") + stamp + summary + "\n\n"
