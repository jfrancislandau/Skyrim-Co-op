"""Does the real Mantella.exe obey the co-op fixes? A pretend game, a pretend microphone and a pretend language model
talk to two separate copies of it at once: one as it was, one with modlist/patches/mantella/coop_mantella. About a minute.

  python -I tools/tests/mantella_exe_test.py <folder with MO2> <empty work folder on the same drive>

It starts Mantella.exe, so only the holder of the game lock may run it (.work/coord). The copies are hard links with
their own port, settings, memories and voice folder: the installed Mantella, its config.ini and the NPCs' memories are
not touched, no sound is played and the real microphone stays closed. Not run by the release build.
"""
from __future__ import annotations

import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT / "tools"))
from skylib import build as bld  # noqa: E402

INTERNAL = "SKSE/Plugins/MantellaSoftware/_internal"
NO_WINDOW = 0x08000000
MIC = '''"""Test only: a microphone that hears say.wav when it appears, and leaves a file "open" while it is on."""
import os, threading, time, wave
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

def apply():
    sounddevice.InputStream = InputStream
    try:
        from coop_mantella import proximity
        proximity.QUIET_SECONDS = 6.0   # 30 in real use
    except ImportError:
        pass
'''


class Model(http.server.BaseHTTPRequestHandler):
    """An OpenAI-style server: one sentence as a stream, or a summary."""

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
            message = {"role": "assistant", "content": "They met on the road and spoke about bees."}
            return self.reply("application/json", json.dumps({**base, "object": "chat.completion", "choices": [
                {"index": 0, "message": message, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}).encode())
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
        if bld.check_patches(mod, patches, PROJECT):
            bld.apply_patches(mod, patches, PROJECT, lambda *_: None)
        ours = mod / INTERNAL / "coop_mantella"
        (ours / "a_test_microphone.py").write_text(MIC, encoding="utf-8")
        if not fixed:
            (ours / "proximity.py").unlink()
        (mod / soft / "custom_user_folder.ini").write_text(f"[UserFolder]\ncustom_user_folder = {root / 'user'}\n")
        (root / "user" / "config.ini").write_text(
            f"[Game]\ngame = Skyrim\nskyrim_mod_folder = {mod}\n[LLM]\nllm_api = http://127.0.0.1:{model_port}/v1\nmodel = stub\n"
            "custom_token_count = 8192\n[TTS]\ntts_service = Piper\nlip_generation = Lazy\nfast_response_mode = False\n"
            f"[Startup]\nauto_launch_ui = False\nplay_startup_sound = False\n[Other]\nport = {port}\nautomatic_greeting = False\n")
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

    def start(self):
        kind = self.ask("start_conversation", mantella_worldid="test", mantella_input_type="mantella_mic_input", **CONTEXT)["mantella_reply_type"]
        assert kind == "mantella_start_conversation_completed", kind
        self.until_your_turn()

    def run(self, words: Path):
        env = {k: v for k, v in os.environ.items() if k != "NoDefaultCurrentDirectoryInExePath"}
        env |= {"TMP": str(self.root / "tmp"), "TEMP": str(self.root / "tmp"), "MANTELLA_TEST_MIC": str(self.mic)}
        with open(self.root / "console.txt", "w") as console:
            exe = subprocess.Popen([str(self.soft / "Mantella.exe"), "--integrated"], cwd=self.soft, env=env, stdin=subprocess.DEVNULL,
                                   stdout=console, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
        r = self.results
        try:
            for _ in range(120):
                try:
                    self.ask("initialize")
                    break
                except OSError:
                    time.sleep(0.5)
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
            r["memories saved"] = len(list((self.root / "user" / "data").rglob("*summary*.txt")))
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
            r["errors in the log"] = self.log("ERROR") + self.log("Traceback") + self.log("NOT on")
        except Exception as e:
            r["FAILED"] = repr(e)
        finally:
            subprocess.run(["taskkill", "/PID", str(exe.pid), "/T", "/F"], capture_output=True)


def main() -> int:
    install, work = Path(sys.argv[1]), Path(sys.argv[2])
    if work.exists() and any(work.iterdir()):
        raise SystemExit(f"{work} is not empty")
    work.mkdir(parents=True, exist_ok=True)
    words = work / "words.wav"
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
    for t in runs:
        t.join()
    for name, c in copies.items():
        print(name, json.dumps(c.results, indent=1))
    r = copies["fixed"].results
    good = ("FAILED" not in r and r["end answered in silence"] and r["seconds"] < 5 and r["reply to the request that waited"] == "mantella_init_completed"
            and r["memories saved"] == 1 and not r["mic open afterwards"] and not r["speech noticed afterwards"] and r["sentences heard"] == 3
            and not r["next one: silence taken as words"] and r["mic open, then after 9 s without the game"].endswith("False") and not r["errors in the log"])
    print("fixed copy:", "PASSED" if good else "FAILED")
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
