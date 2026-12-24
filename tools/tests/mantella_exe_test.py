"""Does the real Mantella.exe obey the co-op fixes? A pretend game, a pretend microphone and a pretend language model
talk to two separate copies of it at once: one as it was, one with modlist/patches/mantella/coop_mantella. One to two
minutes.

  python -I tools/tests/mantella_exe_test.py <folder with MO2> <empty work folder on the same drive> [--typed]

With --typed the player types and Mantella never listens: a shorter run without ending in silence and closing the mic.
It needs no game lock (.work/coord) if <folder with MO2> is a real copy of the installed Mantella (the test's own copies
are hard links to it).
The copies have their own port, settings, memories and voice folder: the installed Mantella, its config.ini and the NPCs'
memories are not touched and no sound is played. The real microphone can't open: inside the copies every real sound
stream raises an error, and no conversation starts in a copy that hasn't confirmed that; both copies then stop. The test
doesn't start while Skyrim runs, and stops if it starts. Not run by the release build.
"""
from __future__ import annotations

import http.server
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT / "tools"))
from skylib import build as bld  # noqa: E402

INTERNAL = "SKSE/Plugins/MantellaSoftware/_internal"
NO_WINDOW = 0x08000000
STAND_INS = '''"""Test only, loaded before the rest of Mantella: no sounds, and a microphone that hears say.wav when it appears
and leaves a file "open" while it is on. The real sound streams are blocked twice, and only then it says "safe"."""
import os, threading, time, winsound, wave
from pathlib import Path
import numpy as np
import sounddevice
FOLDER = Path(os.environ["MANTELLA_TEST_MIC"])

class InputStream:
    def __init__(self, samplerate, blocksize, callback, **_):
        self.rate, self.size, self.callback, self.on = samplerate, blocksize, callback, False
    def start(self):
        self.on = True
        (FOLDER / "open").touch()
        (FOLDER / "was opened").touch()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
    def run(self):
        words, at = np.zeros(0, np.float32), time.monotonic()
        while self.on:
            say = FOLDER / "say.wav"
            if not len(words) and say.exists():
                with wave.open(str(say)) as w:
                    words = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
                say.unlink()
            block, words = words[:self.size], words[self.size:]
            self.callback(np.pad(block, (0, self.size - len(block))).reshape(-1, 1), self.size, None, None)
            at += self.size / self.rate
            time.sleep(max(0, at - time.monotonic()))
    def stop(self):
        self.on = False
        self.thread.join()
        (FOLDER / "open").unlink()
    def close(self):
        pass

class Blocked(RuntimeError):
    pass

def refuse(*a, **k):
    raise Blocked("no real sound in this test")

class Library:
    """PortAudio without the calls that open a stream."""
    def __init__(self, real):
        self.__dict__["real"] = real
    def __getattr__(self, name):
        return refuse if name in ("Pa_OpenStream", "Pa_OpenDefaultStream", "Pa_StartStream") else getattr(self.real, name)

real = [c for c in vars(sounddevice).values() if isinstance(c, type) and issubclass(c, sounddevice._StreamBase)]
sounddevice._StreamBase.__init__ = refuse
sounddevice._lib = Library(sounddevice._lib)
for c in real:   # raw, input, output and both
    setattr(sounddevice, c.__name__, type(c.__name__, (), {"__init__": refuse}))
sounddevice.play = sounddevice.rec = sounddevice.playrec = refuse
sounddevice.InputStream = InputStream
winsound.PlaySound = winsound.Beep = winsound.MessageBeep = lambda *a: None

assert len(real) >= 7 and sounddevice._lib.Pa_OpenStream is refuse
for c in real:   # also for somebody who got hold of the real class before
    try:
        c()
    except Blocked:
        continue
    raise SystemExit(f"{c.__name__} is not blocked")
(FOLDER / "safe").touch()   # last
'''
UNSAFE = threading.Event()   # a copy without the stand-in: stop everything

SHORT_QUIET = '''"""Test only."""
def apply():
    try:
        from coop_mantella import proximity
        proximity.QUIET_SECONDS = 6.0   # 30 in real use
    except ImportError:
        pass
'''


def skyrim_runs() -> bool:
    seen = subprocess.run(["tasklist", "/NH", "/FO", "CSV"], capture_output=True, text=True, creationflags=NO_WINDOW).stdout.lower()
    return "skyrimtogether.exe" in seen or "skyrimse.exe" in seen


class Model(http.server.BaseHTTPRequestHandler):
    """An OpenAI-style server: one sentence as a stream, or a summary."""
    asked = []   # what it was asked last, each time
    told = []    # and everything it was told with it

    def log_message(self, *a):
        pass

    def reply(self, kind: str, body: bytes):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.reply("application/json", b'{"object":"list","data":[{"id":"stub","object":"model"}]}')

    def do_POST(self):
        asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        base = {"id": "x", "created": 0, "model": "stub"}
        if not asked.get("stream"):
            time.sleep(3)   # a summary takes a while
            message = {"role": "assistant", "content": "They met on the road and spoke about bees."}
            return self.reply("application/json", json.dumps({**base, "object": "chat.completion", "choices": [
                {"index": 0, "message": message, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}).encode())
        Model.asked.append(asked["messages"][-1]["content"])
        Model.told.append(json.dumps(asked["messages"]))
        if "slowly" in asked["messages"][-1]["content"]:
            time.sleep(4)
        parts = [{"role": "assistant", "content": w} for w in re.findall(r"\S+\s*", "My brother keeps bees behind the old mill.")] + [{}]
        return self.reply("text/event-stream", b"".join(b"data: " + json.dumps({**base, "object": "chat.completion.chunk", "choices": [
            {"index": 0, "delta": d, "finish_reason": None if d else "stop"}]}).encode() + b"\n\n" for d in parts) + b"data: [DONE]\n\n")


def actor(name: str, base: int, player: bool) -> dict:
    p = "mantella_actor_"
    return {p + "baseid": base, p + "refid": base + 1, p + "name": name, p + "gender": 0, p + "race": "<Race <NordRace (00013746)>>",
            p + "is_player": player, p + "relationshiprank": 0, p + "voicetype": "<VoiceType <MaleNord (00013AE6)>>",
            p + "is_in_combat": False, p + "is_enemy": False, p + "custom_values": {}, "mantella_equipment": {}}


CONTEXT = {"mantella_context": {"mantella_location": "Skyrim", "mantella_time": 12, "mantella_ingame_events": []},
           "mantella_actors": [actor("Prisoner", 20, True), actor("Farmer", 70000, False)]}


def market(*names: str, happened: str = "") -> dict:
    """CONTEXT with these people near."""
    near = [{"name": n, "distance": 100.0 * i} for i, n in enumerate(names, 1)]
    return {**CONTEXT, "mantella_context": {**CONTEXT["mantella_context"], "mantella_nearby_actors": near, "mantella_ingame_events": [happened] if happened else []}}


class Copy:
    """One separate Mantella.exe."""

    def __init__(self, install: Path, root: Path, port: int, model_port: int, fixed: bool):
        self.root, self.port, self.mic, self.results = root, port, root / "mic", {}
        mod, theirs = root / "Mantella", install / "MO2" / "mods" / "Mantella"
        soft = "SKSE/Plugins/MantellaSoftware"
        for src in (theirs / soft).rglob("*"):
            dst = mod / soft / src.relative_to(theirs / soft)
            if src.is_dir():
                dst.mkdir(parents=True, exist_ok=True)
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                if src.stat().st_size > 1 << 20:
                    os.link(src, dst)
                else:
                    shutil.copyfile(src, dst)
        for d in ("mic", "user", "tmp", "Mantella/Sound/Voice/Mantella.esp/MantellaVoice00"):
            (root / d).mkdir(parents=True)
        mods = json.loads((PROJECT / "modlist" / "install.json").read_text(encoding="utf-8"))["mods"]
        patches = next(m for m in mods if m.get("id") == "mantella")["patches"]
        for p in patches:   # an installed Mantella has some of them already, and an edit made twice would be in there twice
            if bld.check_patches(mod, [p], PROJECT):
                bld.apply_patches(mod, [p], PROJECT, lambda *_: None)
        ours = mod / INTERNAL / "coop_mantella"
        (ours / "a_test_short_quiet.py").write_text(SHORT_QUIET, encoding="utf-8")
        (mod / INTERNAL / "coop_test_stand_ins.py").write_text(STAND_INS, encoding="utf-8")
        gradio = mod / INTERNAL / "gradio" / "__init__.py"
        text = gradio.read_text(encoding="utf-8")
        assert text.count("import coop_mantella") == 1 and gradio.stat().st_nlink == 1
        gradio.write_text(text.replace("import coop_mantella", "import coop_test_stand_ins\nimport coop_mantella"), encoding="utf-8")
        if not fixed:
            (ours / "proximity.py").unlink()
        (mod / soft / "custom_user_folder.ini").write_text(f"[UserFolder]\ncustom_user_folder = {root / 'user'}\n")
        (root / "user" / "config.ini").write_text(
            f"[Game]\ngame = Skyrim\nskyrim_mod_folder = {mod}\n[LLM]\nllm_api = http://127.0.0.1:{model_port}/v1\nmodel = stub\n"
            "custom_token_count = 8192\n[TTS]\ntts_service = Piper\nlip_generation = Lazy\nfast_response_mode = False\n"
            f"[Startup]\nauto_launch_ui = False\nplay_startup_sound = False\n[Other]\nport = {port}\nautomatic_greeting = False\nmax_count_events = 3\n")
        self.soft = mod / soft

    def ask(self, kind: str, timeout: float = 60, **more) -> dict:
        data = json.dumps({"mantella_request_type": "mantella_" + kind, **more}).encode()
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}/mantella", data, {"Content-Type": "application/json"})
        return json.load(urllib.request.urlopen(r, timeout=timeout))

    def later(self, *a, **k):
        """Send a request from another thread, as the game does; returns a function that gives the reply, or None if it takes too long."""
        out = []
        t = threading.Thread(target=lambda: out.append(self.ask(*a, **k)), daemon=True)
        t.start()
        return lambda seconds: t.join(seconds) or (out[0]["mantella_reply_type"] if out else None)

    def hang_up(self, seconds: float, kind: str, **more):
        """Send a request and close the connection after a while, as a game that crashes does."""
        data = json.dumps({"mantella_request_type": "mantella_" + kind, **more}).encode()
        with socket.create_connection(("127.0.0.1", self.port)) as s:
            s.sendall(b"POST /mantella HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n" % len(data) + data)
            s.settimeout(seconds)
            try:
                raise AssertionError(f"answered before the game closed: {s.recv(200)!r}")
            except TimeoutError:
                pass

    def saving(self) -> str:
        """What Co-op Mantella Range asks before it starts the next conversation. It gives Mantella two seconds."""
        try:
            return self.ask("initialize", timeout=2, coop_question="saving?").get("coop_saving", "doesn't say")
        except TimeoutError:
            return "no answer in time"

    def ended(self) -> int:
        """How many conversations have ended, memories included."""
        return self.log("Waiting for player to select an NPC")

    def remembered(self) -> int:
        """How many of them the NPC remembers. Mantella leaves out those with only a few words."""
        return sum(p.read_text("utf-8", "replace").count("They met on the road") for p in (self.root / "user" / "data").rglob("*summary*.txt"))

    def log(self, text: str) -> int:
        return (self.root / "user" / "logging.log").read_text("utf-8", "replace").count(text)

    def say(self, words: Path):
        shutil.copyfile(words, self.mic / "new.wav")
        os.replace(self.mic / "new.wav", self.mic / "say.wav")

    def until_your_turn(self):
        """Fetch the NPC's lines until Mantella wants the player's words."""
        lines = 0
        for _ in range(20):
            kind = self.ask("continue_conversation", mantella_topicinfofile=1 + lines % 2)["mantella_reply_type"]
            if kind == "mantella_player_talk":
                return lines
            assert kind == "mantella_npc_talk", kind
            lines += 1
        raise AssertionError("the NPC never stops")

    def start(self, how: str = "mantella_mic_input"):
        kind = self.ask("start_conversation", mantella_worldid="test", mantella_input_type=how, **CONTEXT)["mantella_reply_type"]
        assert kind == "mantella_start_conversation_completed", kind
        self.until_your_turn()

    def memories(self) -> int:
        return len(list((self.root / "user" / "data").rglob("*summary*.txt")))

    def spoken(self, r: dict, words: Path):
        self.start()
        for _ in range(3):
            heard = self.later("player_input", mantella_player_input="", **CONTEXT)
            time.sleep(0.5)
            self.say(words)
            assert heard(20), "the NPC heard nothing"
            r["lines"] = r.get("lines", 0) + self.until_your_turn()
        r["sentences heard"] = self.log("Player said")
        # The NPC listens, nobody speaks, and the game says the conversation is over
        waiting = self.later("player_input", mantella_player_input="", **CONTEXT)
        time.sleep(1)
        began = time.monotonic()
        over = self.later("end_conversation", mantella_endconversation_timestamp=1.5)
        r["end answered in silence"] = over(10) == "mantella_end_conversation"
        if r["end answered in silence"]:
            r["seconds"] = round(time.monotonic() - began, 1)
        else:
            self.say(words)   # the only way to end it
            assert over(30) == "mantella_end_conversation"
        r["reply to the request that waited"] = waiting(5)
        time.sleep(0.5)
        r["memories saved"] = self.memories()
        r["mic open afterwards"] = (self.mic / "open").exists()
        before = self.log("Speech detected")
        self.say(words)
        time.sleep(6)
        r["speech noticed afterwards"] = self.log("Speech detected") - before
        (self.mic / "say.wav").unlink(missing_ok=True)
        # and it can start again, and hears only what is said now
        said = self.log("Player said")
        self.start()
        heard = self.later("player_input", mantella_player_input="", **CONTEXT)
        time.sleep(3)
        r["next one: silence taken as words"] = self.log("Player said") - said
        self.say(words)
        assert heard(20)
        self.until_your_turn()   # allowed to interrupt, so the mic is open again; now the game goes quiet
        open_now = (self.mic / "open").exists()
        time.sleep(9)
        r["mic open, then after 9 s without the game"] = f"{open_now} -> {(self.mic / 'open').exists()}"
        self.gone(r, words)

    def begin_again(self, words: Path) -> bool:
        """Start a conversation, as the next game does. False: it had to wait for words that were meant for the old one."""
        t = threading.Thread(target=self.start, daemon=True)
        t.start()
        t.join(10)
        if not t.is_alive():
            return True
        self.say(words)
        t.join(30)
        assert not t.is_alive(), "it never starts"
        return False

    def gone(self, r: dict, words: Path):
        """The game closes while the NPC waits for your words, and another save is loaded while it does."""
        self.start()
        before = self.ended()
        self.hang_up(1, "player_input", mantella_player_input="", **CONTEXT)
        time.sleep(5)
        r["game closed: mic open"] = (self.mic / "open").exists()
        r["game closed: ended"] = self.ended() - before
        r["next game starts at once"] = self.begin_again(words)
        waiting = self.later("player_input", mantella_player_input="", **CONTEXT)
        time.sleep(1)
        r["other save: starts at once"] = self.begin_again(words)
        r["other save: reply to the old request"] = waiting(1)
        heard = self.later("player_input", mantella_player_input="", **CONTEXT)
        time.sleep(1)
        self.say(words)
        r["other save: hears you"] = heard(20)
        self.until_your_turn()
        # nobody says anything: the game is asked to ask again, so that one which isn't there any more is noticed
        r["silence"] = self.later("player_input", mantella_player_input="", **market("Nazeem", happened="Prisoner picked up Amulet of Arkay."))(9)
        r["silence: lines after it"] = self.until_your_turn() if r["silence"] else None
        for who in ("Olfina", "Ysolda"):
            self.later("player_input", mantella_player_input="", **market(who))(9)
            self.until_your_turn()
        heard = self.later("player_input", mantella_player_input="", **market("Carlotta"))
        time.sleep(1)
        self.say(words)
        heard(20)
        self.until_your_turn()
        told = Model.asked[-1]   # with room for 3 events
        r["silence: the NPC is told"] = [w for w in ("Amulet of Arkay", "Nazeem", "Olfina", "Ysolda", "Carlotta") if w in told]

    def typed(self, r: dict, _):
        def turn(n: int):
            assert self.ask("player_input", mantella_player_input=f"Tell me more about the old mill, part {n}.", **CONTEXT)
        self.start("mantella_text_input")
        for n in range(3):
            turn(n)
            r["lines"] = r.get("lines", 0) + self.until_your_turn()
        # You say goodbye and walk away: the game ends it twice, the second time while the summary is being written
        r["saving?"] = self.saving()
        first = self.later("end_conversation", mantella_endconversation_timestamp=1.5)
        time.sleep(1)
        r["saving? after the end"] = self.saving()
        r["second end"] = self.later("end_conversation", mantella_endconversation_timestamp=1.5)(20)
        r["first end"] = first(20)
        r["memories saved"] = self.memories()
        # The next conversation ends while the NPC is still talking
        self.start("mantella_text_input")
        turn(3)
        r["end while the NPC talks"] = self.later("end_conversation", mantella_endconversation_timestamp=1.6)(20)
        self.start("mantella_text_input")
        turn(4)
        r["lines after that"] = self.until_your_turn()
        r["saving? in the next one"] = self.saving()
        # Somebody is being added, and the game sends its list before it is finished
        half = {**CONTEXT, "mantella_actors": CONTEXT["mantella_actors"] + [None]}
        full = {**CONTEXT, "mantella_actors": CONTEXT["mantella_actors"] + [actor("Miller", 70010, False)]}
        r["half a list"] = []
        for kind, more in (("continue_conversation", {"mantella_topicinfofile": 1}), ("player_input", {"mantella_player_input": "And the mill?"})):
            try:
                r["half a list"].append(self.ask(kind, **half, **more)["mantella_reply_type"])
            except urllib.error.HTTPError as e:   # the game then ends the conversation
                r["half a list"].append(e.code)
        self.until_your_turn()
        r["the whole list"] = self.ask("player_input", mantella_player_input=f"And who is this, {self.port}?", **full)["mantella_reply_type"]
        self.until_your_turn()
        r["the NPC knows who is there"] = any(str(self.port) in t and "Miller" in t and "Farmer" in t for t in Model.told)
        turn(5)
        self.until_your_turn()   # the miller leaves
        # The game crashes while the NPC thinks: the end comes by itself, with the memories
        for n in range(2):
            turn(n)
            self.until_your_turn()
        assert self.ask("player_input", mantella_player_input="Tell me slowly about the bees.", **CONTEXT)
        before = self.remembered()
        self.hang_up(1, "continue_conversation", mantella_topicinfofile=1)
        time.sleep(8)
        r["game closed: memories"] = self.remembered() - before
        r["mic was opened"] = (self.mic / "was opened").exists()

    def run(self, words: Path | None):
        env = {k: v for k, v in os.environ.items() if k != "NODEFAULTCURRENTDIRECTORYINEXEPATH"}
        env |= {"TMP": str(self.root / "tmp"), "TEMP": str(self.root / "tmp"), "MANTELLA_TEST_MIC": str(self.mic)}
        with open(self.root / "console.txt", "w") as console:
            self.exe = subprocess.Popen([str(self.soft / "Mantella.exe"), "--integrated"], cwd=self.soft, env=env, stdin=subprocess.DEVNULL,
                                   stdout=console, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
        r = self.results
        try:
            for _ in range(120):
                try:
                    self.ask("initialize")
                    break
                except OSError:
                    time.sleep(0.5)
            if not (self.mic / "safe").exists():
                UNSAFE.set()
                raise RuntimeError("the pretend microphone is not in place: no conversation started")
            (self.spoken if words else self.typed)(r, words)
            r["proximity on"] = self.log("Co-op fix on: proximity")
            text = (self.root / "user" / "logging.log").read_text("utf-8", "replace")
            r["errors in the log"] = [x[:160] for x in text.splitlines() if re.search("ERROR|Traceback|NOT on", x)][:5]
        except Exception as e:
            r["FAILED"] = repr(e)
        finally:
            self.stop()

    def stop(self):
        subprocess.run(["taskkill", "/PID", str(self.exe.pid), "/T", "/F"], capture_output=True, creationflags=NO_WINDOW)


def main() -> int:
    typed = "--typed" in sys.argv
    install, work = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()   # Mantella.exe runs in another folder
    if skyrim_runs():
        raise SystemExit("Skyrim is running: try again later")
    if work.exists() and any(work.iterdir()):
        raise SystemExit(f"{work} is not empty")
    work.mkdir(parents=True, exist_ok=True)
    words = None if typed else work / "words.wav"
    if words:
        subprocess.run(["powershell", "-NoProfile", "-Command", "Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                        "$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, 'Sixteen', 'Mono'); "
                        f"$s.SetOutputToWaveFile('{words}', $f); $s.Speak('What can you tell me about the old mill?'); $s.Dispose()"], check=True, creationflags=NO_WINDOW)
    model = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Model)
    threading.Thread(target=model.serve_forever, daemon=True).start()
    with ThreadPoolExecutor() as pool:
        made = [pool.submit(Copy, install, work / name, port, model.server_port, name == "fixed") for name, port in (("as it was", 5991), ("fixed", 5992))]
    copies = {c.root.name: c for c in (m.result() for m in made)}
    runs = [threading.Thread(target=c.run, args=(words,)) for c in copies.values()]
    for t in runs:
        t.start()
    while any(t.is_alive() for t in runs) or UNSAFE.is_set():
        time.sleep(1)
        if UNSAFE.is_set() or skyrim_runs():
            for c in copies.values():
                c.stop()
            raise SystemExit("the pretend microphone is not in place: stopped" if UNSAFE.is_set() else "Skyrim has started: stopped")
    for name, c in copies.items():
        print(name, json.dumps(c.results, indent=1))
    r = copies["fixed"].results
    good = "FAILED" not in r and r["proximity on"] == 1 and not r["errors in the log"] and r["memories saved"] == 1
    if typed:
        good = (good and r["lines"] >= 3 and r["first end"] == "mantella_end_conversation" and r["second end"] == "mantella_init_completed"
                and r["end while the NPC talks"] == "mantella_end_conversation" and r["lines after that"] >= 1 and not r["mic was opened"]
                and r["half a list"] == ["mantella_player_talk", "mantella_npc_talk"] and r["the NPC knows who is there"]
                and [r["saving?"], r["saving? after the end"], r["saving? in the next one"]] == ["no", "yes", "no"] and r["game closed: memories"] == 1)
    else:
        good = (good and r["end answered in silence"] and r["seconds"] < 8 and r["reply to the request that waited"] == "mantella_init_completed"
                and not r["mic open afterwards"] and not r["speech noticed afterwards"] and r["sentences heard"] == 3
                and not r["next one: silence taken as words"] and r["mic open, then after 9 s without the game"].endswith("False")
                and not r["game closed: mic open"] and r["game closed: ended"] == 1 and r["next game starts at once"]
                and r["other save: starts at once"] and r["other save: reply to the old request"] == "mantella_init_completed"
                and r["other save: hears you"] == "mantella_npc_talk" and r["silence"] == "mantella_npc_talk" and r["silence: lines after it"] == 0
                and r["silence: the NPC is told"] == ["Amulet of Arkay", "Ysolda", "Carlotta"])
    print("fixed copy:", "PASSED" if good else "FAILED")
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
