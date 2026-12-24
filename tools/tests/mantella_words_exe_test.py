"""Does the real Mantella.exe start with a % in its settings, and does only a goodbye to the NPC end a talk? A pretend
game types to two separate copies of it at once: one without settings.py, goodbye.py and spoken.py, one with all of
modlist/patches/mantella/coop_mantella. About a minute.

  python -I tools/tests/mantella_words_exe_test.py <folder with MO2> <empty work folder on the same drive>

Copies, ports and safety are those of mantella_exe_test.py: own settings and memories, no sound, no microphone, it
doesn't run beside Skyrim. The language model is a pretend one that takes every sentence about Sam, Tom, Duffing or a
server for the friend's. How well the real one tells them apart: tools/npc_playtest.py ears --kind goodbye, bye or heard.
"""
from __future__ import annotations

import http.server
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mantella_exe_test as base  # noqa: E402

LATER = ("settings.py", "goodbye.py", "spoken.py")   # what the copy "as it was" does without
PROMPT = "You are {name}. Prices are 50% higher than last year."   # a text setting: Mantella's page writes the % as it is
SAVED = "You are {name}.\nPrices are 100% higher, %% or %(name)s, # 5 %."
EXPECTED = {"starts with a % in its settings": True, "saved on the page, then started again": SAVED, "the NPC is told": True, "what Sam was told comes back later": False,
            "asked whom the words are for": True}


class Model(base.Model):
    def do_POST(self):
        asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        heard = asked["messages"][-1]["content"]
        self.server.told.append(asked["messages"])
        head = {"id": "x", "created": 0, "model": "stub"}
        said = re.sub(r"^\s*(?:\([^)]*\)\s*)+|\s*\([^)]*\)\s*$", "", heard.rsplit("\nPrisoner: ", 1)[-1]).strip()
        friend = re.search("Sam|Tom|Duffing|server", said)
        if not asked.get("stream"):
            whom = "Whom is the new sentence for?" in asked["messages"][0]["content"]   # chatter.py's question
            self.server.whom = getattr(self.server, "whom", 0) + whom
            message = {"role": "assistant", "content": ("other" if friend and "eat" not in said else "npc") if whom else "They met on the road."}
            return self.reply("application/json", json.dumps({**head, "object": "chat.completion", "choices": [
                {"index": 0, "message": message, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}).encode())
        answer = "other" if friend else "npc"
        if "Whom does" in asked["messages"][0]["content"]:   # goodbye.py's question
            time.sleep(12 if "slowly" in said else 0)
        else:
            answer = "Bee Keeping: my brother keeps bees behind the old mill. Nobody ever knows why..."
            # Mantella alone would lose what comes before the colon, or after, and a last sentence without a full stop
        parts = [{"role": "assistant", "content": w} for w in re.findall(r"\S+\s*", answer)] + [{}]
        try:
            self.reply("text/event-stream", b"".join(b"data: " + json.dumps({**head, "object": "chat.completion.chunk", "choices": [
                {"index": 0, "delta": d, "finish_reason": None if d else "stop"}]}).encode() + b"\n\n" for d in parts) + b"data: [DONE]\n\n")
        except ConnectionError:   # Mantella didn't wait for it
            pass


class Copy(base.Copy):
    def __init__(self, install: Path, root: Path, port: int, model: http.server.HTTPServer, fixed: bool):
        super().__init__(install, root, port, model.server_port, True)
        self.model, self.told = model, []   # told: every list of messages that its model got
        model.told = self.told
        self.ini = root / "user" / "config.ini"
        self.rest = self.ini.read_text()
        if not fixed:
            for name in LATER:
                (self.soft / "_internal" / "coop_mantella" / name).unlink(missing_ok=True)

    def launch(self, again: bool = True) -> bool:
        """Start it; False if it stops by itself before it answers."""
        env = {k: v for k, v in os.environ.items() if k != "NODEFAULTCURRENTDIRECTORYINEXEPATH"}
        env |= {"TMP": str(self.root / "tmp"), "TEMP": str(self.root / "tmp"), "MANTELLA_TEST_MIC": str(self.mic)}
        (self.mic / "safe").unlink(missing_ok=True)
        with open(self.root / "console.txt", "a") as console:
            self.exe = subprocess.Popen([str(self.soft / "Mantella.exe"), "--integrated"], cwd=self.soft, env=env, stdin=subprocess.DEVNULL,
                                        stdout=console, stderr=subprocess.STDOUT, creationflags=base.NO_WINDOW)
        until = time.monotonic() + 90
        while time.monotonic() < until and self.exe.poll() is None:
            try:
                self.ask("initialize")
                if not (self.mic / "safe").exists():
                    base.UNSAFE.set()
                    raise RuntimeError("the pretend microphone is not in place: no conversation started")
                return True
            except OSError:
                time.sleep(0.3)
        crashed = self.exe.poll() == 0xC0000005   # Windows ended it: seen with NahimicOSD.dll, which a sound driver puts into programs
        self.stop()
        return crashed and again and self.launch(False)

    def page(self, path: str, data=None):
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}/ui{path}", data and json.dumps(data).encode(), {"Content-Type": "application/json"})
        return urllib.request.urlopen(r, timeout=20)

    def shown(self, words: str) -> dict:
        """The text box on the settings page with these words in it."""
        self.look = json.load(self.page("/config"))
        return next(c for c in self.look["components"] if c["type"] == "textbox" and words in str(c["props"].get("value")))

    def save(self, words: str, new: str):
        """Change that text box and leave it, as in a browser."""
        box = self.shown(words)["id"]
        n = next(i for i, d in enumerate(self.look["dependencies"]) if [box, "blur"] in [list(t) for t in d["targets"]])
        json.load(self.page("/queue/join", {"data": [new], "fn_index": n, "session_hash": "test", "event_data": None, "trigger_id": box}))
        for line in self.page("/queue/data?session_hash=test"):
            if b"process_completed" in line:
                assert b'"success": true' in line or b'"success":true' in line, line[:300]
                return

    def settings(self, r: dict):
        self.ini.write_text(f"{self.rest}[Prompts]\nskyrim_prompt = {PROMPT}\n", encoding="utf-8")
        r["starts with a % in its settings"] = self.launch()
        if not r["starts with a % in its settings"]:   # what a person had to do
            self.ini.write_text(self.ini.read_text(encoding="utf-8").replace("%", "%%"), encoding="utf-8")
            assert self.launch(), "it doesn't start with %% either"
        self.save("Prices are 50% higher", SAVED)
        time.sleep(0.5)
        self.stop()
        again = self.launch()
        r["saved on the page, then started again"] = self.shown("Prices are 100").get("props")["value"] if again else "doesn't start"
        if not again:
            self.ini.write_text(self.rest, encoding="utf-8")
            assert self.launch()

    def say(self, words: str) -> list:
        """[seconds until the first line or your turn, what is said, "END" if the talk ends with it]"""
        began, lines, seconds = time.monotonic(), [], None
        assert self.ask("player_input", mantella_player_input=words, **base.CONTEXT)["mantella_reply_type"] == "mantella_npc_talk"
        for n in range(20):
            got = self.ask("continue_conversation", mantella_topicinfofile=1 + n % 2, **base.CONTEXT)
            line = got.get("mantella_npc_talk")
            if line or got["mantella_reply_type"] == "mantella_player_talk":
                seconds = seconds or round(time.monotonic() - began, 2)
            if got["mantella_reply_type"] == "mantella_player_talk":
                break
            if line:
                lines.append(line["mantella_actor_line_to_speak"].strip())
                if any(a["identifier"] == "mantella_end_conversation" for a in line["mantella_actor_actions"]):
                    lines.append("END")
                    self.ask("end_conversation", mantella_endconversation_timestamp=1.5)
                    break
        return [seconds, *lines]

    def goodbyes(self, r: dict):
        def talk(name: str, *words: str):
            self.start("mantella_text_input")
            for w in words:
                if isinstance(w, (int, float)):
                    time.sleep(w)
                    continue
                r[f"{name}: {w}"] = got = self.say(w)
                if got[-1] == "END":
                    return
            self.ask("end_conversation", mantella_endconversation_timestamp=1.5)
        talk("1", "How is the mill?", "Okay, bye Sam, see you tomorrow.", "Tell me more about the mill.", "I must be on my way. Goodbye.")
        talk("2", "How is the mill?", "Goodbye.")
        talk("3", "My server crashed again.", "Bye bye!", 5.5, "Goodbye.")
        talk("4", "How is the mill?", "Goodbye, Farmer.")
        talk("5", "And your brother?", "Bye Sam!", "And the bees?")
        talk("6", "Bye, Duffing.", 5.5, "I said bye, Duffing.")
        talk("7", "My server crashed again.", "Thank you for your help. I must be on my way now. Goodbye.")
        talk("8", "Okay, bye Tom. What is there to eat?")
        talk("9", "How is the mill?", "I should slowly be on my way, bye.")
        talk("10", "How is the mill?", "Good-bye, Duffing.")
        talk("11", "My server crashed again.", "Goodbye Sam, see you tomorrow.", "And the bees?")
        r["what Sam was told comes back later"] = any("Sam" in m["content"] for messages in self.told for m in messages[:-1])

    def run(self, _):
        r = self.results
        try:
            self.settings(r)
            self.goodbyes(r)
            text = (self.root / "user" / "logging.log").read_text("utf-8", "replace")
            r["the NPC is told"] = any("Prices are 100% higher, %% or %(name)s, # 5 %." in m["content"] for messages in self.told for m in messages)
            r["asked whom the words are for"] = getattr(self.model, "whom", 0) > 9
            r["fixes"] = sorted(set(re.findall(r"Co-op fix on: (\w+)", text)))
            r["errors in the log"] = [x[:160] for x in text.splitlines() if re.search("ERROR|Traceback|NOT on", x) and not re.search("FaceFXWrapper|out.lip", x)][:5]
        except Exception as e:
            r["FAILED"] = repr(e)
        finally:
            self.stop()


END, ANSWER, SILENT = ("Safe travels", "END"), ("Bee Keeping, my brother keeps bees behind the old mill.", "Nobody ever knows why."), ()
WANT = {"1: How is the mill?": ANSWER, "1: Okay, bye Sam, see you tomorrow.": SILENT, "1: Tell me more about the mill.": ANSWER, "1: I must be on my way. Goodbye.": END,
        "2: How is the mill?": ANSWER, "2: Goodbye.": END, "3: My server crashed again.": SILENT, "3: Bye bye!": SILENT, "3: Goodbye.": END,
        "5: And your brother?": ANSWER, "5: Bye Sam!": SILENT, "5: And the bees?": ANSWER,
        "6: Bye, Duffing.": SILENT, "6: I said bye, Duffing.": END,   # as speech recognition writes "Delphine"
        "7: My server crashed again.": SILENT, "7: Thank you for your help. I must be on my way now. Goodbye.": END,
        "8: Okay, bye Tom. What is there to eat?": ANSWER, "9: I should slowly be on my way, bye.": END,
        "10: Good-bye, Duffing.": END, "11: Goodbye Sam, see you tomorrow.": SILENT, "11: And the bees?": ANSWER}


def main() -> int:
    install, work = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    if base.skyrim_runs():
        raise SystemExit("Skyrim is running: try again later")
    if work.exists() and any(work.iterdir()):
        raise SystemExit(f"{work} is not empty")
    work.mkdir(parents=True, exist_ok=True)
    servers = [http.server.ThreadingHTTPServer(("127.0.0.1", 0), Model) for _ in range(2)]
    for s in servers:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    copies = {name: Copy(install, work / name, port, s, name == "fixed") for (name, port), s in zip((("as it was", 5993), ("fixed", 5994)), servers)}
    runs = [threading.Thread(target=c.run, args=(None,)) for c in copies.values()]
    for t in runs:
        t.start()
    while any(t.is_alive() for t in runs):
        time.sleep(1)
        if base.UNSAFE.is_set() or base.skyrim_runs():
            for c in copies.values():
                c.stop()
            raise SystemExit("the pretend microphone is not in place: stopped" if base.UNSAFE.is_set() else "Skyrim has started: stopped")
    for name, c in copies.items():
        print(name, json.dumps(c.results, indent=1))
    r = copies["fixed"].results
    wrong = [k for k, v in EXPECTED.items() if r.get(k) != v] + [k for k, v in WANT.items() if tuple(r.get(k, [0, "missing"])[1:]) != v]
    if r.get("9: I should slowly be on my way, bye.", [99])[0] > 5:
        wrong.append("it waits for a slow model")
    if "FAILED" in r or r.get("errors in the log") or not set(p[:-3] for p in LATER) <= set(r.get("fixes", ())):
        wrong.append("errors, or a fix that is not on")
    print("fixed copy:", f"FAILED: {wrong}" if wrong else "PASSED")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
