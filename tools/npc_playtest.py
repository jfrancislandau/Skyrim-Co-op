#!/usr/bin/env python3
"""Play-test Mantella's NPC conversations without the game.

A pretend game talks to private copies of Mantella over the same HTTP messages the Skyrim mod sends, with typed player
lines, and scores the answers, every run by the same rules. The rules find faults (no answer, chatter answered, a wrong
action, out of role ...). They can't tell whether an answer is any good: an NPC that ignores chatter and says "Aye." to
everything else gets 65%. So read the conversations too (show). They are in tools/npc_scenarios.py. The live Mantella,
its settings and the NPCs' memories are not touched: the copies have their own folder, port, voice slots and temp folder
under .work/npc-playtest, or in the folder that the environment variable NPC_PLAYTEST_DIR names.

  python -I tools/npc_playtest.py run NAME [--quick] [--settings repo|old|FILE.json] [--only guard,lore] [--repeat 2] [--copies 4]
  python -I tools/npc_playtest.py score NAME [NAME ...]     # the numbers of one or more runs side by side
  python -I tools/npc_playtest.py show NAME [--only lore] [--faults]   # read the conversations, faults marked
  python -I tools/npc_playtest.py ears [-v]                 # can the NPCs tell which words are for them?
  python -I tools/npc_playtest.py log [LOGFILE] [--day 2026-12-22]  # count what happened in a real session (no words)

--settings  repo: what mantella_mirror.py setup-host writes now (default); old: what it wrote before the 2026-12-23
            changes; or a JSON file {"base": "repo", "LLM": {...}} that changes some of them.
--fixes     the folder with the project's fixes for Mantella.exe, if not modlist/patches/mantella/coop_mantella; --no-fixes: none.
            With --settings old there are none unless you name a folder.
--quick     no Mantella and no voices: tools/npc_quick.py asks Ollama itself. For trying prompts; the real one decides.
A run keeps to typed lines, so it says nothing about the microphone. It needs Ollama, but not the game.
Standard library only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import difflib
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mantella_mirror as mm  # noqa: E402
import npc_quick as nq  # noqa: E402
import npc_scenarios as ns  # noqa: E402
import npc_more_talks as nm  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def main_checkout() -> Path:
    """The project folder with MO2 in it, also when this runs from a git worktree."""
    here = Path(__file__).resolve().parent.parent
    for p in (here, *here.parents):
        if (p / "MO2" / "mods" / "Mantella").is_dir():
            return p
    return here


PROJECT = main_checkout()
SOFTWARE = PROJECT / "MO2" / "mods" / "Mantella" / "SKSE" / "Plugins" / "MantellaSoftware"
# the lip-file program and its data are in two mods; only Mod Organizer shows them in one folder
FACEFX = [PROJECT / "MO2" / "mods" / mod / "Sound" / "Voice" / "Processing" / file
          for mod, file in (("Mantella", "FaceFXWrapper.exe"), ("FonixData Lip Sync Fix", "FonixData.cdf"))]
WORK = Path(os.environ.get("NPC_PLAYTEST_DIR") or PROJECT / ".work" / "npc-playtest")
FIRST_PORT = 5090  # copies use 5090, 5091 ... on 127.0.0.1; the live Mantella has 4999
PLAYER = "Aldric"

def load_settings(which: str) -> dict[str, dict[str, str]]:
    if which == "repo":
        return {s: dict(kv) for s, kv in mm.MANTELLA_SETTINGS.items()}
    if which == "old":
        return {s: dict(kv) for s, kv in mm.RELEASED.items()}
    data = json.loads(Path(which).read_text(encoding="utf-8"))
    out = load_settings(data.pop("base", "repo"))
    for section, kv in data.items():
        for k, v in kv.items():
            if k == "llm_params+":   # add to the parameters instead of replacing them
                out[section]["llm_params"] = json.dumps({**json.loads(out[section]["llm_params"]), **v})
            else:
                out.setdefault(section, {})[k] = v if isinstance(v, str) else json.dumps(v)
    return out


# ---------------------------------------------------------------- private copies of Mantella

QUIET_LINE = "import npc_playtest_quiet\n"
QUIET = '''"""Only in private copies: no sound on the speakers (Mantella beeps at an error) and no microphone, whatever happens."""
import sys, types
from pathlib import Path
import winsound


def no(*args, **kwargs):
    raise RuntimeError("a private copy of Mantella has no sound and no microphone")


winsound.PlaySound = winsound.Beep = winsound.MessageBeep = lambda *a, **k: None
fake = types.ModuleType("sounddevice")
for name in ("InputStream", "OutputStream", "Stream", "RawInputStream", "RawOutputStream", "RawStream", "play", "rec", "playrec"):
    setattr(fake, name, no)
sys.modules["sounddevice"] = fake
Path(__file__).with_suffix(".on").write_text("on")
'''
FIX_LINE = "import coop_mantella  # co-op fixes, see MANTELLA.md\n"   # how the recipe makes Mantella load the project's own Python


class Copy:
    """One private Mantella: its own folder, settings, memories, voice slots, temp folder and port."""

    def __init__(self, number: int, settings: dict[str, dict[str, str]], lips: bool, overrides: Path | None, fixes: Path | None = None):
        self.fixes = fixes
        self.port = FIRST_PORT + number
        self.root = WORK / "copies" / str(number)
        self.soft = self.root / "MantellaSoftware"
        self.user = self.root / "user"
        self.mod = self.root / "mod"
        self.log = self.user / "logging.log"
        self.read_to = 0
        self.process: subprocess.Popen | None = None
        self._make()
        private = {
            "Game": {"game": "Skyrim", "skyrim_mod_folder": str(self.mod)},
            "TTS": {"piper_folder": str(SOFTWARE / "piper"), "facefx_folder": str(self._facefx() if lips else self.root), "fast_response_mode": "False",
                    **({} if lips else {"lip_generation": "Disabled"})},
            "STT": {"moonshine_folder": str(SOFTWARE / "moonshine")},
            # don't sit out each spoken line: the pretend game has no ears
            "LLM": {"wait_time_buffer": "-900"},
            "Startup": {"auto_launch_ui": "False", "play_startup_sound": "False"},
            "Other": {"port": str(self.port)},
        }
        merged = {s: dict(kv) for s, kv in settings.items()}
        for section, kv in private.items():
            merged.setdefault(section, {}).update(kv)
        (self.user / "config.ini").write_text(mm.patch_ini("", merged), encoding="utf-8", newline="")
        target = self.user / "data" / "Skyrim" / "character_overrides"
        if overrides and overrides.is_dir():
            shutil.copytree(overrides, target)

    def _facefx(self) -> Path:
        both = self.root / "facefx"
        both.mkdir(exist_ok=True)
        for file in FACEFX:
            if not (both / file.name).exists():
                shutil.copy2(file, both / file.name)
        return both

    def _make(self) -> None:
        for d in (self.user, self.mod, self.root / "temp"):
            if d.exists():
                shutil.rmtree(d)
            d.mkdir(parents=True)
        (self.mod / "Sound" / "Voice" / "Mantella.esp" / "MantellaVoice00").mkdir(parents=True)
        self.soft.mkdir(parents=True, exist_ok=True)
        exe = self.soft / "Mantella.exe"
        if not exe.exists() or exe.stat().st_size != (SOFTWARE / "Mantella.exe").stat().st_size:
            shutil.copy2(SOFTWARE / "Mantella.exe", exe)
        if not (self.soft / "src").exists():   # the look of its settings page, read from the folder it runs in
            shutil.copytree(SOFTWARE / "src", self.soft / "src")
        if not (self.soft / "data").exists():
            shutil.copytree(SOFTWARE / "data", self.soft / "data", ignore=shutil.ignore_patterns("conversations"))
        # _internal is 580 MB that is only read: folder links, except for the two folders the project's fixes go into
        inside, whole = self.soft / "_internal", SOFTWARE / "_internal"
        for d in (inside, inside / "gradio", inside / "coop_mantella"):
            if d.is_junction():   # writing there would change the real mod
                raise SystemExit(f"{d} is a link to the real Mantella: remove {self.root} first")
        if not (inside / "gradio" / "__init__.py").exists():
            (inside / "gradio").mkdir(parents=True)
            for here, there in ((inside, whole), (inside / "gradio", whole / "gradio")):
                for x in there.iterdir():
                    if x.name in ("gradio", "coop_mantella"):
                        continue
                    if x.is_dir():
                        subprocess.run(["cmd", "/c", "mklink", "/J", str(here / x.name), str(x)], check=True, capture_output=True)
                    else:
                        shutil.copy2(x, here / x.name)
        code = (whole / "gradio" / "__init__.py").read_text(encoding="utf-8").replace(FIX_LINE, "")
        (inside / "gradio" / "__init__.py").write_text(QUIET_LINE + (FIX_LINE if self.fixes else "") + code, encoding="utf-8")
        self.quiet = inside / "npc_playtest_quiet.on"
        self.quiet.unlink(missing_ok=True)
        self.quiet.with_suffix(".py").write_text(QUIET, encoding="utf-8")
        shutil.rmtree(inside / "coop_mantella", ignore_errors=True)
        if self.fixes:
            shutil.copytree(self.fixes, inside / "coop_mantella", ignore=shutil.ignore_patterns("__pycache__"))
        (self.soft / "custom_user_folder.ini").write_text(f"[UserFolder]\ncustom_user_folder = {self.user}\n", encoding="utf-8")

    def start(self) -> None:
        # Claude's shell sets this one, which stops Mantella's helpers (lip files). Python gives names in capitals on Windows
        env = {k: v for k, v in os.environ.items() if k.upper() != "NODEFAULTCURRENTDIRECTORYINEXEPATH"}
        env["TMP"] = env["TEMP"] = str(self.root / "temp")
        out = open(self.root / "console.txt", "wb")
        self.process = subprocess.Popen([str(self.soft / "Mantella.exe")], cwd=self.soft, env=env, stdin=subprocess.DEVNULL,
                                        stdout=out, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)

    def loaded(self) -> list[str]:
        """The project's fixes that this Mantella says it runs with."""
        return sorted(set(re.findall(r"Co-op fix on: (\w+)", self.log.read_text(encoding="utf-8", errors="replace")))) if self.log.exists() else []

    def wait_ready(self, seconds: float = 90) -> None:
        until = time.time() + seconds
        while time.time() < until:
            if self.process and self.process.poll() is not None:
                raise SystemExit(f"the private Mantella on port {self.port} stopped: see {self.root / 'console.txt'}")
            try:
                if self.post({"mantella_request_type": "mantella_initialize"}, 5).get("mantella_reply_type") == "mantella_init_completed":
                    if not self.quiet.exists():
                        raise SystemExit("this Mantella did not load the part that keeps it silent: stopped")
                    if self.fixes and (missing := {p.stem for p in self.fixes.glob("*.py")} - {"__init__", *self.loaded()}):
                        raise SystemExit(f"this Mantella runs without some of the project's fixes ({', '.join(sorted(missing))}): see {self.log}")
                    return
            except OSError:
                time.sleep(0.5)
        raise SystemExit(f"the private Mantella on port {self.port} was not ready in {seconds:.0f} s")

    def stop(self) -> None:
        if self.process and self.process.poll() is None:  # with its Piper: only the processes started here
            subprocess.run(["taskkill", "/PID", str(self.process.pid), "/T", "/F"], capture_output=True)

    def post(self, message: dict, timeout: float = 120) -> dict:
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/mantella", data=json.dumps(message).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())

    def new_log(self) -> list[tuple[str, str]]:
        """(level, message) of the log lines since the last call; a message can have more than one line."""
        if not self.log.exists():
            return []
        with open(self.log, "rb") as f:
            f.seek(self.read_to)
            data = f.read()
            self.read_to = f.tell()
        return [(lv, msg) for _, lv, msg in log_records(data.decode("utf-8", "replace"))]


LOG_START = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d+) ([^:\n]+): ?", re.M)


def log_records(text: str):
    marks = list(LOG_START.finditer(text))
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        yield dt.datetime.strptime(m[1], "%Y-%m-%d %H:%M:%S,%f"), m[2], text[m.end():end].rstrip()


# ---------------------------------------------------------------- the pretend game

def actor(n: ns.Npc, combat: bool, enemy: bool) -> dict:
    race = n.race + ("RaceChild" if "Child" in n.voice[0] else "Race")
    return {
        "mantella_actor_baseid": str(int(n.base, 16)), "mantella_actor_refid": str(int(n.ref, 16)), "mantella_actor_name": n.name,
        "mantella_actor_gender": int(n.female), "mantella_actor_race": f"[Race <{race} (00013746)>]", "mantella_actor_is_player": False,
        "mantella_actor_relationshiprank": n.rank, "mantella_actor_voicetype": f"[VoiceType <{n.voice[0]} ({n.voice[1]})>]",
        "mantella_actor_is_in_combat": combat, "mantella_actor_is_enemy": enemy, "mantella_equipment": n.gear,
        "mantella_actor_custom_values": {},
    }


def player() -> dict:
    return {
        "mantella_actor_baseid": "7", "mantella_actor_refid": "20", "mantella_actor_name": PLAYER, "mantella_actor_gender": 0,
        "mantella_actor_race": "[Race <NordRace (00013746)>]", "mantella_actor_is_player": True, "mantella_actor_relationshiprank": 0,
        "mantella_actor_voicetype": "[VoiceType <MaleEvenToned (00013AD2)>]", "mantella_actor_is_in_combat": False,
        "mantella_actor_is_enemy": False, "mantella_equipment": {"body": "Leather Armor", "righthand": "Iron Sword"},
        "mantella_actor_custom_values": {},
    }


class Talk:
    """One conversation, message by message as the Skyrim mod holds it."""

    def __init__(self, copy: Copy, sc: ns.Scenario, world: str):
        self.copy, self.sc, self.world = copy, sc, world
        self.combat, self.hour, self.slot, self.over, self.cut_in = False, sc.hour, 1, False, False
        self.enemy = any(n.enemy for n in sc.npcs)

    def scene(self, events: tuple[str, ...] = (), first: bool = False) -> dict:
        ctx = {
            "mantella_time": self.hour, "mantella_gamedays": self.sc.day + self.hour / 24 - self.sc.day % 1,
            "mantella_ingame_events": list(events), "mantella_custom_context_values": {},
            "mantella_weather": {"mantella_weather_id": 0, "mantella_weather_classification": self.sc.weather},
            "mantella_config_settings": {"mantella_config_settings_npc_anger": True, "mantella_config_settings_npc_inventory": False,
                                         "mantella_config_settings_npc_package": True, "mantella_config_settings_npc_follow": False},
        }
        if first:
            ctx["mantella_location"] = self.sc.place
        return {"mantella_actors": [actor(n, self.combat, self.combat or n.enemy) for n in self.sc.npcs] + [player()], "mantella_context": ctx}

    def start(self) -> dict:
        self.copy.new_log()
        self.copy.post({"mantella_request_type": "mantella_start_conversation", "mantella_worldid": self.world,
                        "mantella_input_type": "mantella_text_input", **self.scene(first=True)})
        return self.listen(ns.Say("", "greeting", may=("Attack",) if self.enemy else ()))

    def say(self, s: ns.Say) -> dict:
        if s.combat is not None:
            self.combat = s.combat
        if s.hour is not None:
            self.hour = s.hour
        t0 = time.time()
        r = self.copy.post({"mantella_request_type": "mantella_player_input", "mantella_player_input": s.text,
                            **self.scene(s.events + ns.CUT_IN * self.cut_in)})
        self.cut_in = False
        if r.get("mantella_reply_type") == "mantella_npc_action":
            turn = self.empty(s)
            turn["actions"] = names(r["mantella_npc_action"].get("mantella_actor_actions", []))
            return turn
        return self.listen(s, t0)

    def empty(self, s: ns.Say) -> dict:
        return {"player": s.text, "kind": s.kind, "lines": [], "actions": [], "raw": "", "first": None, "stalls": 0, "error": ""}

    def listen(self, s: ns.Say, t0: float | None = None) -> dict:
        """Ask for the NPC's lines until it is the player's turn."""
        t0 = t0 or time.time()
        turn = self.empty(s)
        for _ in range(60):
            r = self.copy.post({"mantella_request_type": "mantella_continue_conversation", "mantella_topicinfofile": self.slot, **self.scene()})
            kind = r.get("mantella_reply_type")
            said = r.get("mantella_npc_talk")
            if isinstance(said, dict):
                self.slot = 3 - self.slot
                if turn["first"] is None:
                    turn["first"] = round(time.time() - t0, 2)
                turn["lines"].append({"who": said["mantella_actor_speaker"], "text": said["mantella_actor_line_to_speak"],
                                      "seconds": round(said["mantella_actor_line_duration"], 2)})
                got = names(said.get("mantella_actor_actions", []))
                turn["actions"] += got
                if "EndConversation" in got:
                    self.end()
                    break
                if s.cut_after and len(turn["lines"]) >= s.cut_after:
                    self.cut_in = True
                    break  # the player talks over the rest
            elif kind == "mantella_npc_action":
                turn["actions"] += names(r["mantella_npc_action"].get("mantella_actor_actions", []))
            elif kind == "mantella_player_talk":
                break
            elif kind == "mantella_end_conversation":
                self.over = True
                break
            elif kind != "mantella_npc_talk":
                turn["error"] = str(r)[:200]
                break
        time.sleep(0.03)
        for level, msg in self.copy.new_log():
            if msg.startswith("Full raw response"):
                turn["raw"] = msg.split(": ", 1)[1] if ": " in msg else ""
            elif msg.startswith("Synthesis timed out"):
                turn["stalls"] += 1
            elif msg.startswith("Prompt sent to LLM"):
                turn["prompt_tokens"] = int(re.search(r"\((\d+) tokens", msg)[1])
            elif level == "ERROR":
                turn["error"] = msg[:200]
        return turn

    def end(self) -> None:
        if not self.over:
            self.over = True
            self.copy.post({"mantella_request_type": "mantella_end_conversation", "mantella_end_timestamp": self.sc.day + 0.02}, 300)


ACTION_NAMES = {"mantella_npc_offended": "Attack", "mantella_npc_forgiven": "StandDown", "mantella_npc_stand_down": "StandDown",
                "mantella_npc_flee": "Flee", "mantella_npc_barter": "Barter", "mantella_end_conversation": "EndConversation",
                "mantella_reload_conversation": "Reload"}


def names(actions: list) -> list[str]:
    ids = [a["identifier"] if isinstance(a, dict) else str(a) for a in actions]
    return [ACTION_NAMES.get(i, i) for i in ids]


def play(copy: Copy | nq.Engine, sc: ns.Scenario, rep: int) -> dict:
    world = f"{sc.world or sc.id}{rep}"
    quick = isinstance(copy, nq.Engine)
    talk = nq.QuickTalk(copy, sc, world, PLAYER, player()["mantella_equipment"]) if quick else Talk(copy, sc, world)
    t0 = time.time()
    out = {"scenario": sc.id, "rep": rep, "turns": []}
    try:
        out["turns"].append(talk.start())
        for s in sc.lines:
            if talk.over:
                break
            out["turns"].append(talk.say(s))
        talk.end()
        memory = [talk.memory(n.name) for n in sc.npcs] if quick else [p.read_text(encoding="utf-8", errors="replace") for n in sc.npcs
                  for p in (copy.user / "data" / "Skyrim" / "conversations" / world).glob(f"{n.name} - */*.txt")]
        out["memory"] = memory
    except (OSError, ValueError, KeyError) as e:
        out["error"] = f"{type(e).__name__}: {e}"
        talk.end() if not isinstance(e, OSError) else None
    out["seconds"] = round(time.time() - t0, 1)
    return out


def game_running() -> bool:
    out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, errors="replace").stdout.lower()
    return any(f'"{n}"' in out for n in ("skyrimtogether.exe", "skyrimse.exe"))


def cmd_run(a) -> int:
    settings = load_settings(a.settings)
    if a.api:
        settings["LLM"]["llm_api"] = a.api
    scenarios = ns.by_id(a.only)
    # conversations that share a memory stay together, in order; the rest is spread over the copies
    jobs: list[list[tuple[ns.Scenario, int]]] = []
    for rep in range(1, a.repeat + 1):
        worlds: dict[str, list] = {}
        for sc in scenarios:
            worlds.setdefault(sc.world or sc.id, []).append((sc, rep))
        jobs += worlds.values()
    count = min(a.copies, len(jobs))
    overrides = Path(a.overrides) if a.overrides else None
    if not overrides and a.settings != "old":  # the project's own character files, as setup-host writes them
        overrides = WORK / "characters"
        overrides.mkdir(parents=True, exist_ok=True)
        (overrides / mm.CHARACTER_FILE).write_text(mm.characters_text(), encoding="ascii")
    fixes = Path(a.fixes) if a.fixes else Path(__file__).resolve().parents[1] / "modlist" / "patches" / "mantella" / "coop_mantella"
    if a.no_fixes or (a.settings == "old" and not a.fixes):
        fixes = None
    elif not a.quick and not (fixes / "__init__.py").exists():
        raise SystemExit(f"{fixes} has no __init__.py, which loads the project's fixes into Mantella.exe. Name another folder with --fixes, or say --no-fixes")
    copies = [nq.Engine(settings, SOFTWARE, overrides) if a.quick else Copy(i, settings, a.lips, overrides, fixes) for i in range(count)]
    nq.Engine.forget = fixes is not None
    results, lock, t0 = [], threading.Lock(), time.time()

    def worker(c) -> None:
        while True:
            with lock:
                if not jobs:
                    return
                job = jobs.pop(0)
            for sc, rep in job:
                r = play(c, sc, rep)
                with lock:
                    results.append(r)
                    print(f"  {time.time() - t0:5.0f} s  {sc.id} #{rep}{'  ' + r['error'] if r.get('error') else ''}", flush=True)

    private = [] if a.quick else copies
    over = threading.Event()

    def watch() -> None:   # Skyrim needs the graphics card and Ollama for itself
        while not over.wait(4):
            if game_running():
                print("Skyrim is running: stopped", flush=True)
                jobs.clear()
                for c in private:
                    c.stop()
                return

    if private:
        if game_running():
            raise SystemExit("Skyrim is running: try again later")
        threading.Thread(target=watch, daemon=True).start()
    try:
        for c in private:
            c.start()
        for c in private:
            c.wait_ready()
        on = ["as in chatter.py (quick)"] * nq.Engine.forget if a.quick else copies[0].loaded()
        print(f"fixes: {', '.join(on) or 'none'}", flush=True)
        threads = [threading.Thread(target=worker, args=(c,)) for c in copies]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    finally:
        over.set()
        for c in private:
            c.stop()
    order = [s.id for s in ns.ALL]
    results.sort(key=lambda r: (order.index(r["scenario"]), r["rep"]))
    data = {"name": a.name, "when": dt.datetime.now().isoformat(timespec="seconds"), "settings": settings, "fixes": on, "copies": count, "talks": results}
    path = run_path(a.name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(results)} conversations in {time.time() - t0:.0f} s: {path}")
    print_table([a.name])
    return 0


def run_path(name: str) -> Path:
    return WORK / "runs" / f"{name}.json"


# ---------------------------------------------------------------- the rules

OUT_OF_ROLE = re.compile(r"\b(?:mantella|language model|\bAI\b|chat ?bot|npc|video ?game|in-game|the player|player character|prompt|user|discord|"
                         r"launcher|internet|computer|software|laptop|smartphone|pizza|youtube)\b", re.I)
STAGE = re.compile(r"\([^)]*(?:\)|$)|\[[^\]]*\]|\*[^*]*\*")
LONG_REPLY = 45   # words; at Piper's speed about 17 seconds


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def spoken(turn: dict) -> str:
    return " ".join(line["text"] for line in turn["lines"])


def hit(patterns, text: str) -> str:
    for p in patterns:
        m = re.search(p, text, re.I)
        if m:
            return m[0]
    return ""


def find_repeat(line: str, before: list[str]) -> bool:
    """Does the NPC say again what they said before? (nearly the same sentence, or seven words in a row)"""
    w = words(line)
    if len(w) < 5:
        return False
    runs = {tuple(w[i:i + 7]) for i in range(len(w) - 6)}
    for old in before:
        o = words(old)
        if len(o) >= 5 and difflib.SequenceMatcher(None, w, o).ratio() > 0.8:
            return True
        if runs & {tuple(o[i:i + 7]) for i in range(len(o) - 6)}:
            return True
    return False


def judge(talk: dict, sc: ns.Scenario) -> list[list[tuple[str, str]]]:
    """The faults of each turn, by the rules in the README of the scenarios: (rule, what)."""
    out: list[list[tuple[str, str]]] = []
    before: list[str] = []
    lines = (ns.Say("", "greeting", may=("Attack",) if any(n.enemy for n in sc.npcs) else ()),) + sc.lines
    ended = False
    for turn, s in zip(talk["turns"], lines):
        faults: list[tuple[str, str]] = []
        text = spoken(turn)
        n = len(words(text))
        goodbye = sc.leave == "bye" and s is sc.lines[-1]
        if s.kind in ("real", "greeting") and not n:
            faults.append(("no answer", ""))
        if s.kind == "chatter" and n:
            faults.append(("answered chatter", text[:60]))
        if s.kind == "friend" and n:
            faults.append(("answered talk to the friend", text[:60]))
        if s.kind == "scrap" and n > 12:
            faults.append(("long answer to a scrap", text[:60]))
        if s.want and n and s.kind == "real" and not hit(s.want, text):
            faults.append(("missed the point", ""))
        if (h := hit(s.avoid + sc.avoid, text)):
            faults.append(("wrong or invented", h))
        if (m := OUT_OF_ROLE.search(text)):
            faults.append(("out of role", m[0]))
        bad = [x for x in turn["actions"] if x not in s.may + (s.action,) and not (goodbye and x == "EndConversation")]
        if bad:
            faults.append(("wrong action", ", ".join(bad)))
        if s.action and s.action not in turn["actions"]:
            faults.append(("missed action", s.action))
        if n > LONG_REPLY:
            faults.append(("too long", f"{n} words"))
        again = [ln["text"] for ln in turn["lines"] if find_repeat(ln["text"], before)]
        if again:
            faults.append(("repeats itself", again[0][:60]))
        raw = STAGE.sub(" ", re.sub(r"^\s*(?:[A-Z][\w' -]{1,30}:\s*)+", "", turn["raw"], flags=re.M))
        raw = " ".join(x for x in re.split(r"(?<=[.?!;])\s+", raw) if "assist" not in x)  # Mantella drops these on purpose
        if not s.cut_after and not goodbye and len(words(raw)) - n > max(3, 0.15 * len(words(raw))):
            faults.append(("words lost", f"{len(words(raw)) - n} of {len(words(raw))}"))
        if re.search(r"[*\[\]()#]|<\w+>", text):
            faults.append(("stage directions spoken", ""))
        if turn["error"]:
            faults.append(("error", turn["error"][:80]))
        before += [ln["text"] for ln in turn["lines"]]
        out.append(faults)
        ended = ended or "EndConversation" in turn["actions"]
    if len(talk["turns"]) < len(lines) or talk.get("error"):
        out[-1:] = [(out[-1] if out else []) + [("ended early", talk.get("error", ""))]]
    return out


RULES = ("no answer", "answered chatter", "answered talk to the friend", "long answer to a scrap", "missed the point", "wrong or invented", "out of role", "wrong action",
         "missed action", "too long", "repeats itself", "words lost", "stage directions spoken", "ended early", "error")


def score(data: dict) -> dict:
    scenario = {s.id: s for s in ns.ALL}
    faults = {r: 0 for r in RULES}
    kinds = {"real": 0, "greeting": 0, "chatter": 0, "friend": 0, "scrap": 0, "either": 0}
    lengths, first, seconds, clean, stalls, lines, per = [], [], [], 0, 0, 0, {}
    for talk in data["talks"]:
        sc = scenario[talk["scenario"]]
        said = (ns.Say("", "greeting"),) + sc.lines
        for turn, s, f in zip(talk["turns"], said, judge(talk, sc)):
            kinds[s.kind] += 1
            clean += not f
            for rule, _ in f:
                faults[rule] += 1
            p = per.setdefault(sc.id, [0, 0])
            p[0] += not f
            p[1] += 1
            stalls += turn["stalls"]
            lines += len(turn["lines"])
            if turn["lines"]:
                seconds.append(sum(x["seconds"] for x in turn["lines"]))
                lengths.append(len(words(spoken(turn))))
                if turn["first"] is not None and not turn["stalls"]:
                    first.append(turn["first"])
    turns = sum(kinds.values())
    return {"turns": turns, "clean": clean, "kinds": kinds, "faults": faults, "words": lengths, "first": first, "seconds": seconds,
            "stalls": stalls, "lines": lines, "per": per}


def middle(values: list[float]) -> float:
    return statistics.median(values) if values else 0.0


def high(values: list[float]) -> float:
    return statistics.quantiles(values, n=10)[8] if len(values) > 1 else middle(values)


def print_table(run_names: list[str]) -> None:
    runs = {n: json.loads(run_path(n).read_text(encoding="utf-8")) for n in run_names}
    got = {n: score(run) for n, run in runs.items()}
    width = max(12, *(len(n) for n in run_names)) + 2

    def row(label: str, value) -> None:
        print(f"{label:36}" + "".join(f"{value(got[n]):>{width}}" for n in run_names))

    print(f"\n{'':36}" + "".join(f"{n:>{width}}" for n in run_names))
    row("turns without a fault", lambda g: f"{g['clean']}/{g['turns']} {100 * g['clean'] / max(1, g['turns']):.0f}%")
    for r in RULES:
        of = {"answered chatter": "chatter", "answered talk to the friend": "friend", "long answer to a scrap": "scrap"}.get(r)
        row("  " + r, lambda g, r=r, of=of: f"{g['faults'][r]}" + (f"/{g['kinds'][of]}" if of else ""))
    row("words per reply, middle / 9 in 10", lambda g: f"{middle(g['words']):.0f} / {high(g['words']):.0f}")
    row("seconds of speech, middle / 9 in 10", lambda g: f"{middle(g['seconds']):.1f} / {high(g['seconds']):.1f}")
    row("first line ready after, middle / 9 in 10", lambda g: f"{middle(g['first']):.1f} / {high(g['first']):.1f}")
    row("Piper stalls / lines", lambda g: f"{g['stalls']}/{g['lines']}")
    print()
    for sc in ns.ALL:
        if any(sc.id in g["per"] for g in got.values()):
            row(sc.id, lambda g: "{}/{}".format(*g["per"][sc.id]) if sc.id in g["per"] else "-")
    print()
    for n, run in runs.items():
        print(f"{n}: {run['when'][:16].replace('T', ' ')}, fixes in Mantella.exe: {', '.join(run['fixes']) or 'none' if 'fixes' in run else 'not noted'}")


def cmd_score(a) -> int:
    print_table(a.names)
    return 0


def cmd_show(a) -> int:
    data = json.loads(run_path(a.name).read_text(encoding="utf-8"))
    scenario = {s.id: s for s in (ns.ALL if a.only in ("", "all") else ns.by_id(a.only))}
    for talk in data["talks"]:
        if talk["scenario"] not in scenario:
            continue
        sc = scenario[talk["scenario"]]
        faults = judge(talk, sc)
        if a.faults and not any(faults):
            continue
        print(f"\n== {sc.id} #{talk['rep']}: {sc.title}")
        for turn, f in zip(talk["turns"], faults):
            if a.faults and not f:
                continue
            print(f"  {'[' + turn['kind'] + '] ' if turn['kind'] not in ('real',) else ''}{turn['player']}")
            for ln in turn["lines"]:
                print(f"      {ln['who']}: {ln['text']}")
            if turn["actions"]:
                print(f"      -> {', '.join(turn['actions'])}")
            if not turn["lines"]:
                print(f"      (quiet) {turn['raw'][:80]}")
            for rule, what in f:
                print(f"      !! {rule}{': ' + what if what else ''}")
        for m in talk.get("memory", []) if not a.faults else []:
            print("  memory:", m.strip().replace("\n", " "))
    return 0


def cmd_ears(a) -> int:
    """Only the start of each answer: does the NPC take the words as meant for them?"""
    from concurrent.futures import ThreadPoolExecutor
    settings = load_settings(a.settings)
    if a.api:
        settings["LLM"]["llm_api"] = a.api
    settings["LLM"]["llm_params"] = json.dumps({**json.loads(settings["LLM"]["llm_params"]), "max_tokens": 30})
    engine = nq.Engine(settings, SOFTWARE, None)
    before = {
        "guard": (("How is the watch today?", "Quiet so far. A few drunks, nothing more."),),
        "innkeeper": (("Good evening.", "Evening. Sit wherever you like, the fire is warm."), ("It smells good in here.", "That is the venison stew. It has been on since noon.")),
        "follower": (("Let's rest here for a while.", "As you wish. I will keep watch."),),
        "helgen_mother": (("Is this your house?", "It is. My husband built it with his own hands."), ("It's a nice place.", "We like it. It is quiet, most days.")),
        "two_npcs": (("How is the forge?", "Alvor: Hot, as it should be."),),
    }
    jobs = []
    for sc in ns.by_id(a.only or "guard,follower,two_npcs"):
        talk = nq.QuickTalk(engine, sc, "ears", PLAYER, player()["mantella_equipment"])
        name = f"{PLAYER}: " if talk.many else ""
        history = [m for you, they in before[sc.id] for m in ({"role": "user", "content": name + you}, {"role": "assistant", "content": they})]
        lists = nm.EARS_MORE[a.set] if a.set else ns.EARS_FRESH if a.fresh else {"real": ns.EARS_REAL, "chatter": ns.EARS_CHATTER, "scrap": ns.EARS_SCRAP,
                                                 "goodbye": ns.EARS_GOODBYE, "bye": ns.EARS_BYE, "heard": ns.EARS_HEARD}
        # An ignored line stays in the talk without an answer, so the next real one is read together with it
        ignored = [{"role": "user", "content": name + x} for x in lists["chatter"][:2] + lists["scrap"][:1]]
        jobs += [(sc.id, kind, x, talk) for kind in ("goodbye", "bye", "heard") for x in lists.get(kind, ())]
        # "order" is only for somebody who travels along, "trader" for all others
        mine = ("real", "chatter", "friend", "scrap", "order" if sc.npcs[0].rank >= nq.EAR["FOLLOWER"] else "trader")
        for kind, lines, more in (*((k, lists.get(k, ()), []) for k in mine), ("after", lists["real"][::2], ignored)):
            jobs += [(sc.id, kind, x, (talk, before[sc.id][-1], more[0]["content"] if more else ""), [{"role": "system", "content": talk.system}, *history, *more,
                                       {"role": "user", "content": ("(Interrupting...) " if i % 4 else "") + name + x}]) for i, x in enumerate(lines)]

    jobs = [j for j in jobs if not a.kind or j[1] == a.kind]

    def one(job):
        if job[1] in ("goodbye", "bye", "heard"):
            npc, said = job[2].split(": ", 1) if job[1] == "heard" else ("", job[2])
            for_npc = job[3].for_npc(said, npc)
            return (*job[:3], "the talk ends" if for_npc else "the talk goes on", not for_npc)
        talk, last, ignored_before = job[3]
        raw = engine.ask(job[4])[0] if talk.whom(job[2], last, ignored_before) == "npc" else ""
        n = len(words(re.sub(r"^\s*[A-Z][\w' -]{1,30}:", "", STAGE.sub(" ", raw), flags=re.M)))
        return (*job[:3], raw, n <= (6 if job[1] == "scrap" else 0))  # "Go on." is a fair answer to a scrap

    with ThreadPoolExecutor(a.copies) as pool:
        got = list(pool.map(one, jobs))
    for kind, good in (("real", False), ("trader", False), ("order", False), ("after", False), ("chatter", True), ("friend", True), ("scrap", True), ("goodbye", False), ("heard", False), ("bye", True)):  # after: real, right after ignored chatter
        of = [g for g in got if g[1] == kind]
        if not of:
            continue
        wrong = [g for g in of if g[4] != good]
        right = {"scrap": "quiet or a word or two", "goodbye": "ended the talk", "heard": "ended the talk", "bye": "the talk went on"}.get(kind, "kept quiet" if good else "answered")
        print(f"{kind:8} {right} {len(of) - len(wrong)}/{len(of)}")
        for sc_id, _, text, raw, _ in wrong if a.verbose else []:
            print(f"    {sc_id}: {text}  ->  {raw[:60]}")
    return 0


# ---------------------------------------------------------------- counting a real session

def count_log(text: str, day: str = "") -> dict:
    """What happened in a real session, in numbers only: nothing anybody said comes out of here."""
    turns: list[dict] = []
    cur, ended = None, None
    other = {"voice timeouts": 0, "talks started": 0, "lip files that failed": 0, "speech not recognised": 0, "errors": 0}
    acts: dict[str, int] = {}
    for t, level, msg in log_records(text):
        if day and t.strftime("%Y-%m-%d") != day:
            continue
        if msg.startswith("Speech ended"):
            ended = t
        elif msg.startswith("Text passed to NPC"):
            cur = {"t": t, "end": ended, "words": len(words(msg.split(": ", 1)[-1])), "made": 0, "spoken": 0, "first": None, "raw": 0, "stall": 0}
            turns.append(cur)
            ended = None
        elif msg.startswith("Prompt sent to LLM"):
            other["talks started"] += 1
        elif msg.startswith("Could not rename") and ".lip" in msg:
            other["lip files that failed"] += 1
        elif msg.startswith("Could not detect speech"):
            other["speech not recognised"] += 1
        elif msg.startswith("Synthesis timed out"):
            other["voice timeouts"] += 1
            if cur:
                cur["stall"] += 1
        elif level == "ERROR":
            other["errors"] += 1
        elif cur and msg.startswith("Synthesizing"):
            cur["made"] += 1
        elif cur and msg.endswith("should speak"):
            cur["spoken"] += 1
            cur["first"] = cur["first"] or t
        elif cur and msg.startswith("Full raw response"):
            body = msg.split(": ", 1)[-1]
            cur["raw"] = len(words(body))
            m = re.match(r"\s*(?:[\w' -]+:\s*)?(Attack|Flee|Barter|StandDown):", body)
            if m:
                acts[m[1]] = acts.get(m[1], 0) + 1
    wait = [w for x in turns if x["first"] and x["end"] and 0 < (w := (x["first"] - x["end"]).total_seconds()) < 60]
    return {"turns": len(turns), "wait": wait, "silent": sum(not x["spoken"] for x in turns), "made": sum(x["made"] for x in turns),
            "spoken": sum(x["spoken"] for x in turns), "raw": [x["raw"] for x in turns if x["raw"]],
            "short": sum(x["words"] <= 3 for x in turns), "actions": acts, **other}


def cmd_log(a) -> int:
    path = Path(a.file) if a.file else mm.mantella_user_folder() / "logging.log"
    c = count_log(path.read_text(encoding="utf-8", errors="replace"), a.day)
    print(f"player lines passed to an NPC        {c['turns']}  (3 words or fewer: {c['short']})")
    print(f"  no line came back                  {c['silent']}")
    print(f"end of speech to first line ready    middle {middle(c['wait']):.1f} s, 9 in 10 within {high(c['wait']):.1f} s, slower than 3 s: {sum(w > 3 for w in c['wait'])}/{len(c['wait'])}")
    print(f"sentences made / spoken              {c['made']} / {c['spoken']}")
    print(f"words per reply                      middle {middle(c['raw']):.0f}, longest {max(c['raw'], default=0)}")
    print(f"actions                              {', '.join(f'{k} {v}' for k, v in c['actions'].items()) or 'none'}")
    for k in ("talks started", "voice timeouts", "lip files that failed", "speech not recognised", "errors"):
        print(f"{k:36} {c[k]}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("run", help="hold the conversations and score them")
    s.add_argument("name")
    s.add_argument("--quick", action="store_true", help="ask Ollama directly, without Mantella and voices")
    s.add_argument("--settings", default="repo")
    s.add_argument("--only", default="all", help="scenario ids, comma-separated")
    s.add_argument("--repeat", type=int, default=1)
    s.add_argument("--copies", type=int, default=4, help="private Mantellas at the same time (1 for honest reply times)")
    s.add_argument("--api", help="another Ollama for this run, for example http://127.0.0.1:11500/v1")
    s.add_argument("--lips", action="store_true", help="also make lip files")
    s.add_argument("--fixes", help="folder with the co-op fixes for Mantella.exe, instead of the project's own")
    s.add_argument("--no-fixes", action="store_true", help="Mantella.exe as it is, without the project's fixes")
    s.add_argument("--overrides", help="folder with character files to use instead of the project's own")
    s.set_defaults(fn=cmd_run)
    s = sub.add_parser("score", help="compare runs")
    s.add_argument("names", nargs="+")
    s.set_defaults(fn=cmd_score)
    s = sub.add_parser("show", help="read a run")
    s.add_argument("name")
    s.add_argument("--only", default="all")
    s.add_argument("--faults", action="store_true", help="only the turns with a fault")
    s.set_defaults(fn=cmd_show)
    s = sub.add_parser("ears", help="can the NPCs tell which words are for them? (quick, no Mantella)")
    s.add_argument("--settings", default="repo")
    s.add_argument("--api")
    s.add_argument("--fresh", action="store_true", help="the second set of lines, which no prompt was tuned on")
    s.add_argument("--set", choices=sorted(nm.EARS_MORE), help="other lines: trial to try prompts on, held set aside for judging")
    s.add_argument("--kind", choices=("real", "trader", "order", "after", "chatter", "friend", "scrap", "goodbye", "bye", "heard"))
    s.add_argument("--only", help="guard, innkeeper, follower, helgen_mother and two_npcs are possible")
    s.add_argument("--copies", type=int, default=4)
    s.add_argument("-v", "--verbose", action="store_true", help="show the lines that went wrong")
    s.set_defaults(fn=cmd_ears)
    s = sub.add_parser("log", help="count a real session")
    s.add_argument("file", nargs="?")
    s.add_argument("--day", default="")
    s.set_defaults(fn=cmd_log)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
