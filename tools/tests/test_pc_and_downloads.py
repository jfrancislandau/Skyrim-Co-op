"""Offline test of the setup's first page (this PC, what is coming) and of its downloads, in friend.py, downloads_lock.py,
nexus_check.py and the scripts around them: python -I tools/tests/test_pc_and_downloads.py
(Windows; small stand-in files in temporary folders, Nexus and GitHub are stand-ins on this PC, nothing real is touched)"""
from __future__ import annotations

import argparse
import ast
import contextlib
import errno
import hashlib
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent
sys.path[:0] = [str(TOOLS), str(HERE)]
import downloads_lock  # noqa: E402
import friend  # noqa: E402
import nexus_check  # noqa: E402
from skylib import nexus, pccheck  # noqa: E402
from test_new_pc import fill, pc, quiet  # noqa: E402

GB = 10 ** 9


@contextlib.contextmanager
def swapped(target, **new):
    old = {k: getattr(target, k) for k in new}
    for k, v in new.items():
        setattr(target, k, v)
    try:
        yield
    finally:
        for k, v in old.items():
            setattr(target, k, v)


def entry(name: str, data: bytes, mod: int = 0, file: int = 0, **more) -> dict:
    x = {"mo2_name": re.split(r"[- ]\d", name)[0], "archive": name, "size": len(data), "md5": hashlib.md5(data).hexdigest(), "enabled": True, **more}
    if mod:
        x["nexus"] = {"mod": mod, "file": file, "url": f"https://www.nexusmods.com/skyrimspecialedition/mods/{mod}?tab=files&file_id={file}"}
    return x


SKYUI, SMIM = b"the right SkyUI" * 90, b"the right SMIM" * 200
OLD_STYLE, NEW_STYLE, PLAIN = "SkyUI-12604-6-11-1778020881.zip", "Base Object Swapper 60805 3.5.0 2026-08-25T12-33Z Ae46W7Fxr.7z", "SMIM SE 2-08-659-2-08.7z"
BOS = b"swapper" * 400


def stand_in_list() -> list[dict]:
    return [entry(OLD_STYLE, SKYUI, 12604, 1), entry(PLAIN, SMIM, 659, 2), entry(NEW_STYLE, BOS, 60805, 3)]


def write_lock(entries: list[dict]) -> None:
    friend.LOCK.write_text(json.dumps({"archives": entries}))


def adopt(src: Path, since: float = 0) -> dict:
    return json.loads(quiet(friend.cmd_adopt, argparse.Namespace(src=str(src), copy=False, link=False, json=True, since=since))[1])


def own_files(src: Path) -> tuple[int, dict, list[dict]]:
    code, out = quiet(friend.cmd_own_files, argparse.Namespace(src=str(src), json=True))
    steps = [json.loads(line) for line in out.splitlines()]
    return code, steps[-1], steps


def aged(p: Path, seconds: float = 60) -> None:
    """Files that were just made count as still being written. (Windows' creation time can't be set here: see `since`.)"""
    os.utime(p, (time.time() - seconds,) * 2)


@contextlib.contextmanager
def old_enough(seconds: float = 60):
    now = time.time
    with swapped(friend.time, time=lambda: now() + seconds):
        yield


@contextlib.contextmanager
def web(answer):
    """A web server on this PC. answer(path, body) -> bytes or a status number."""
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.command, self.path))
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            a = answer(self.path, body)
            self.send_response(a if isinstance(a, int) else 200)
            self.send_header("Content-Length", str(0 if isinstance(a, int) else len(a)))
            self.end_headers()
            if not isinstance(a, int) and self.command != "HEAD":
                self.wfile.write(a)
        do_POST = do_HEAD = do_GET

        def log_message(self, *a):
            pass
    seen = []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", seen
    finally:
        server.shutdown()
        server.server_close()


def nexus_stand_in(pages: dict, files: dict, hashes: dict | None = None):
    """pages: mod -> (status, adult); files: file -> (mod, category)"""
    def answer(path, body):
        q = json.loads(body)["query"]
        numbers = [int(n) & 0xFFFFFFFF for n in re.findall(r'"(\d{10,})"', q)]
        assert "user" not in q.lower() and all(int(n) >> 32 == 1704 for n in re.findall(r'"(\d{13,})"', q))
        if "modsByUid" in q:
            out = {"modsByUid": {"nodes": [{"modId": m, "name": f"mod {m}", "status": pages[m][0], "adultContent": pages[m][1]} for m in numbers if m in pages]}}
        elif "modFilesByUid" in q:
            out = {"modFilesByUid": {"nodes": [{"fileId": f, "modId": files[f][0], "category": files[f][1], "name": f"file {f}", "version": "1"} for f in numbers if f in files]}}
        else:
            out = {"fileHashes": [{"md5": h, "modFileId": f, "gameId": 1704} for h in re.findall(r'"([0-9a-f]{32})"', q) for f in (hashes or {}).get(h, [])]}
        return json.dumps({"data": out}).encode()
    return answer


@contextlib.contextmanager
def environment(**values):
    old = {k: os.environ.get(k) for k in values}
    os.environ.update({k: v for k, v in values.items() if v is not None})
    try:
        yield
    finally:
        for k, v in old.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v


# --------------------------------------------------------------------------- the list
def test_the_list():
    got = json.loads(downloads_lock.LOCK.read_text(encoding="utf-8"))["archives"]
    twins = [x for x in got if x.get("github_url")]
    assert len(twins) == 11 and all(x["github_url"].startswith("https://github.com/") and x["nexus"] and x["enabled"] and not x.get("direct_url") for x in twins)
    assert len([x for x in got if x.get("adult") and x["enabled"]]) == 5
    file = {x["archive"].split(" 157537")[0]: x["nexus"]["file"] for x in got if (x.get("nexus") or {}).get("mod") == 157537}
    assert file == {"Open World Loot 2.X Patches": 763900, "OWL - Pre-Bash Delevelers": 763688}
    text = (TOOLS.parent / "DOWNLOADS.md").read_text(encoding="utf-8")
    assert all(x["github_url"] in text for x in twins)


def test_second_links_stay():
    a, b, c = stand_in_list()
    before = [{**a, "github_url": "https://github.com/a"}, {**b, "github_url": "https://github.com/b"}, {**c, "adult": True}]
    new = [dict(a), {**b, "md5": "another file now"}, {**c, "archive": "a newer one of that page"}, entry("other-5-1.7z", b"", 5, 9)]
    downloads_lock.keep_extras(new, before)
    assert new[0]["github_url"] == "https://github.com/a" and "adult" not in new[0]
    assert "github_url" not in new[1]
    assert new[2]["adult"] is True and "adult" not in new[3]
    direct = [{**a, "direct_url": "https://github.com/d"}]
    downloads_lock.keep_extras(direct, before)
    assert "github_url" not in direct[0]


def test_names():
    list_ = stand_in_list()
    for name, want in {
        "SkyUI-12604-6-11-1778020881 (1).zip": (0, True), "SkyUI-12604-5-2SE-1612042187.7z": (0, False),
        "SkyUI 12604 6.12 2026-12-01T10-00Z aB3dE.7z": (0, False), "SMIM SE 2-07-659-2-07.7z": (1, False), "smim se 2-08-659-2-08 (2).7z": (1, True),
        "Base Object Swapper 60805 3.6.0 2026-12-01T10-00Z aB3dE.7z": (2, False), "Base Object Swapper-60805-3-4-1-1712345678.7z": (2, False),
        "holiday.zip": (None, False), "report-2026-12-01.zip": (None, False), "SkyUI.zip": (None, False), "Other-126040-1-1612042187.7z": (None, False)}.items():
        x, same = nexus.meant(name, list_)
        assert (x and list_.index(x), same) == want, name


# --------------------------------------------------------------------------- the first page
@contextlib.contextmanager
def stand_in_pc(windows=(11, "x64"), language="english", version=friend.GAME_VERSION, steam=True, game=True, flags=4, policy=None, sac="off", card=("Card", 8 << 30),
                free=500 * GB, steam_free=None, other_drive=False, project=None, voices=None):
    """A new PC with the wished properties: friend.py sees only these."""
    with pc() as t:
        root = t / "steam"
        folder = root / "steamapps" / "common" / "Skyrim Special Edition"
        if game:
            fill(folder, {"Data/Skyrim.esm": 7 if version == friend.GAME_VERSION else 8, "SkyrimSE.exe": 1})
            if (language == "english") if voices is None else voices:
                fill(folder, {"Data/Skyrim - Voices_en0.bsa": 1})
            (root / "steamapps" / f"appmanifest_{friend.APP}.acf").write_text(
                '"AppState"\n{\n\t"appid"\t\t"489830"\n\t"StateFlags"\t\t"%d"\n\t"UserConfig"\n\t{\n\t\t"language"\t\t"%s"\n\t}\n\t"MountedConfig"\n\t{\n\t\t"language"\t\t"%s"\n\t}\n}\n'
                % (flags, language, language))
        else:
            root.mkdir()
        write_lock(stand_in_list())
        place = project or t / "SkyrimCoop"
        in_steam = lambda p: str(p).startswith(str(root))
        with swapped(friend, PROJECT=Path(place), DATA_1_7_104={"Data/Skyrim.esm": 7}, steam_dir=lambda: root if steam else None,
                     skyrim_dir=lambda s: folder if s and game else None, known_folder=lambda guid: t / "nowhere",
                     free_space=lambda p: steam_free if in_steam(p) and steam_free is not None else free,
                     drive_of=lambda p: (2, "drive S") if in_steam(p) and other_drive else (1, "drive C")), \
             swapped(pccheck, windows=lambda: {"version": windows[0], "arch": windows[1]}, script_policy=lambda: policy, smart_app_control=lambda: sac,
                     graphics_card=lambda: card, program_version=lambda exe: version + ".0"), \
             environment(OneDrive=None, OneDriveConsumer=None, OneDriveCommercial=None):
            yield t


def page(**props) -> dict:
    with stand_in_pc(**props):
        p = friend.first_page(False)
        assert "error" not in p, p
        for c in p["checks"]:
            assert c["text"] and c["state"] in ("ok", "todo", "info") and (c["state"] == "todo" or not c["stop"]), c
        out = quiet(friend.print_first_page, p)[1]
        assert "What is coming:" in out and out.count("please do this") == sum(c["state"] == "todo" for c in p["checks"])
        return {"start": p["can_start"], "coming": p["coming"], "other": p["other_folder"], **{c["id"]: c for c in p["checks"]}}


def test_a_good_pc():
    p = page()
    assert p["start"] and {k: v["state"] for k, v in p.items() if k not in ("start", "coming", "other")} == {
        "windows": "ok", "folder": "ok", "space": "ok", "skyrim": "ok", "language": "ok", "scripts": "ok", "sac": "ok", "graphics": "info"}
    assert p["graphics"]["text"].startswith("Card with 8 GB of memory.")


def test_what_needs_a_hand():
    stops = {"windows": dict(windows=(8, "x64")), "skyrim": dict(game=False), "language": dict(language="german"), "space": dict(free=10 * GB)}
    for id_, props in stops.items():
        p = page(**props)
        assert not p["start"] and p[id_]["state"] == "todo" and p[id_]["stop"], id_
        assert [k for k, v in p.items() if isinstance(v, dict) and v.get("stop")] == [id_], id_
    assert page(windows=(10, "x86"))["windows"]["stop"] and page(windows=(11, "arm64"))["windows"]["state"] == "info"
    p = page(steam=False)
    assert p["skyrim"]["name"] == "Steam" and p["skyrim"]["link"]["label"] == "Get Steam" and "language" not in p
    assert page(game=False)["skyrim"]["link"]["url"] == "steam://install/489830"
    german = page(language="german")["language"]["text"]
    assert german.startswith("It is German now.") and "Properties > Language: English" in german
    assert not page(language="english", voices=False)["language"]["text"].startswith("It is")
    assert "tell the makers" in page(version="1.8.3")["skyrim"]["text"] and "Verify integrity" in page(version="1.6.1170")["skyrim"]["text"]
    for rule in ("Restricted", "AllSigned"):
        p = page(policy=rule)
        assert p["start"] and p["scripts"]["state"] == "todo" and "company or school" in p["scripts"]["text"]
    assert page(policy="RemoteSigned")["scripts"]["state"] == "ok"
    for state in ("on", "trying"):   # explained, and never "turn it off"
        p = page(sac=state)
        assert p["start"] and p["sac"]["state"] == "info" and not re.search(r"\b(turn|switch) it off|disable|please", p["sac"]["text"], re.I)
    assert "sac" not in page(sac=None) and "graphics" not in page(card=None) and page(card=("Old", 5))["graphics"]["text"].startswith("Old. ")


def test_what_steam_is_doing():
    """Waiting for Steam only helps while Steam is at work; an update that waits has to be started by somebody."""
    says = lambda flags, version="1.6.1170": page(flags=flags, version=version)["skyrim"]["text"]
    for flags in (1026, 1030, 1024 | 256 | 4 | 2, 1 << 20 | 1024 | 2, 1 << 17 | 4):
        assert "still downloading" in says(flags), flags
    for flags in (6, 2, 518, 1024 | 512 | 2):       # only when the game is launched; paused
        t = says(flags)
        assert "update for Skyrim waiting" in t and "open Downloads and start it" in t and "still" not in t, (flags, t)
    for flags in (68, 70):
        assert says(flags) == "Skyrim is open. Please close it, then click Check again."
    for flags in (4, 4 | 32, 4 | 128):
        assert "Verify integrity" in says(flags), flags
    for flags in (4, 6):       # an older game may be old on purpose: say what else changes
        assert "This updates your normal Skyrim too. If you use your own mods there" in says(flags), flags
        assert "tell the makers" in says(flags, "1.8.3") and "updates your normal" not in says(flags, "1.8.3")     # no update helps here
    assert page(flags=6, version=friend.GAME_VERSION)["skyrim"]["state"] == "ok"       # the files are right: nothing to wait for
    with stand_in_pc() as t:                                                            # the right version with a changed file
        (t / "steam/steamapps/common/Skyrim Special Edition/Data/Skyrim.esm").write_bytes(b"x")
        text = friend.skyrim_check(t / "steam", friend.skyrim_dir(t / "steam"))[1]
        assert "not Steam's own" in text and "updates your normal" not in text
    with pc() as t:
        assert pccheck.steam_state(t / "none.acf") is None


def test_places():
    for where in (r"C:\Users\x\OneDrive\Skyrim", r"C:\Program Files\Skyrim", r"C:\Program Files (x86)\S", "C:\\" + "x" * 60):
        p = page(project=where)
        assert not p["start"] and p["folder"]["stop"] and "C:\\Games\\SkyrimCoop" in p["folder"]["text"], where
    with stand_in_pc(), environment(OneDrive=r"D:\My cloud"):
        with swapped(friend, PROJECT=Path(r"D:\My cloud\Skyrim")):
            assert friend.folder_check(None)[2]
        with swapped(friend, PROJECT=Path(r"D:\My cloud 2\Skyrim")):
            assert friend.folder_check(None)[0] == "ok"
        with swapped(friend, PROJECT=Path(r"C:\Users\x\Desktop\Skyrim"), known_folder=lambda g: Path(r"C:\Users\x\Desktop") if g.startswith("B4") else None):
            state, text, stop = friend.folder_check(None)
            assert state == "info" and "on your Desktop" in text and not stop


def test_not_in_the_game_folder():
    """The game is copied into the install folder. From a folder into itself that would go on until the drive is full."""
    with stand_in_pc() as t:
        game = friend.skyrim_dir(friend.steam_dir())
        subprocess.run(["cmd", "/c", "mklink", "/J", str(t / "link"), str(game)], capture_output=True, check=True)
        places = {game: "is in Steam's Skyrim folder", game / "SkyrimCoop": "is in Steam's Skyrim folder", Path(str(game / "Mods" / "x").upper()): "is in Steam's Skyrim folder",
                  t / "link" / "SkyrimCoop": "is in Steam's Skyrim folder", t: "has Steam's Skyrim in it", t / "steam": "has Steam's Skyrim in it"}
        for place, words in places.items():
            with swapped(friend, PROJECT=place):
                p = friend.first_page(False)
                folder = next(c for c in p["checks"] if c["id"] == "folder")
                assert not p["can_start"] and folder["stop"] and words in folder["text"] and "start SkyrimCoop-Setup.cmd again and choose" in folder["text"], (place, folder)
        for place in (game.parent / "SkyrimCoop", game.parent / "Skyrim Special Edition 2", t / "SkyrimCoop"):      # next to it is fine
            assert friend.game_in_the_way(place, game) is None and friend.game_in_the_way(place, None) is None, place
        friend.MO2.mkdir()                                       # begun by an older version, and the setup file doesn't ask for the folder any more
        for place, words in {game: "Please tell the makers.", game / "SkyrimCoop": "Then move the folder"}.items():
            with swapped(friend, PROJECT=place):
                assert words in friend.folder_check(game)[1]
        with swapped(friend, PROJECT=t):
            assert "Steam's Skyrim" not in friend.folder_check(game)[1]      # the copy works there: nobody is stopped who has begun
        os.rmdir(t / "link")


def test_no_copy_into_itself():
    """The same once more right before the copy: the folder can have been moved, or Skyrim."""
    with stand_in_pc() as t, environment(LOCALAPPDATA=str(t)):
        game = friend.skyrim_dir(friend.steam_dir())
        fill(t, {"kit/kit-info.json": 1})
        (friend.KIT / "kit-info.json").write_text(json.dumps({"kit_id": "k", "host_fingerprint": "f", "root_files": [], "stock_game_files": {"SkyrimSE.exe": 5}}))
        fill(friend.MO2, {"mine.txt": 1})

        def copy(project: Path, stock: Path) -> tuple[str, int]:
            copied = []
            with swapped(friend, PROJECT=project, STOCK=stock, DEPOTS=[], robocopy=lambda *a: copied.append(a), check_stock_game=lambda: (True, "ok")):
                try:
                    return quiet(friend.cmd_stock_game, None)[1], len(copied)
                except SystemExit as e:
                    return str(e), len(copied)
        inside = game / "SkyrimCoop"
        text, copies = copy(inside, inside / "MO2" / "Stock Game")
        assert copies == 0 and f"{inside} is in Steam's Skyrim folder" in text and "move the folder" in text and not inside.exists(), text
        for project, stock in ((game, game / "MO2" / "Stock Game"), (t, t / "steam")):
            text, copies = copy(project, stock)
            assert copies == 0 and "one is inside the other. Please tell the makers." in text and (game / "SkyrimSE.exe").exists(), text
        assert copy(t, friend.STOCK)[1] == copy(t / "SkyrimCoop", friend.STOCK)[1] == 1      # Skyrim elsewhere in the install folder is no trouble


def test_the_reason_reaches_the_page():
    """When friend.py stops, the window shows its last line and not only that it stopped."""
    r = updater_functions("""[IO.File]::WriteAllText($FriendPy, "import sys`nprint('a line before')`nsys.exit('Move the folder.')`n")
$script:Python = '%s'
try { Require-Friend @('stock-game', '--x') } catch { "caught: $($_.Exception.Message)" }
""" % sys.executable)
    assert r.stdout.split("\n")[-2] == "caught: Move the folder. (tools\\friend.py stock-game, exit 1; more in the lines above)", r


def test_space():
    """The number follows from what is missing; Steam's two old parts count on Steam's drive."""
    need = 16 * GB + sum(x["size"] for x in stand_in_list()) * 3 + 5 * GB    # pretend game: a few bytes
    parts = sum(d["bytes"] for d in friend.DEPOTS)
    assert 8.5 * GB < parts < 8.7 * GB
    p = page(free=5 * GB + parts + 10 ** 6)       # same drive: both on it
    assert p["space"]["state"] == "ok" and "steam_space" not in p, p["space"]
    p = page(free=5 * GB + parts - 10 ** 6)
    assert p["space"]["stop"] and "8.6 GB of that for Steam" in p["space"]["text"]
    p = page(free=5 * GB + 10 ** 6, steam_free=parts + 1, other_drive=True)
    assert p["space"]["state"] == p["steam_space"]["state"] == "ok"
    p = page(steam_free=GB, other_drive=True)
    assert p["steam_space"]["stop"] and p["steam_space"]["name"] == "Space on drive S"
    p = page(game=False, steam_free=20 * GB, other_drive=True)     # Skyrim itself has to fit too
    assert p["steam_space"]["stop"] and "about 25 GB" in p["steam_space"]["text"] and need > 21 * GB
    small = [{**d, "files": {rel: (5, sha) for rel, (_, sha) in d["files"].items()}} for d in friend.DEPOTS]
    with stand_in_pc() as t, swapped(friend, DEPOTS=small):
        base = t / "steam" / "steamapps" / "content" / f"app_{friend.APP}"
        assert friend.steam_parts_left(None) == friend.steam_parts_left(t / "steam") == parts
        fill(base / f"depot_{small[0]['depot']}", {rel: 5 for rel in small[0]["files"]})
        assert friend.steam_parts_left(t / "steam") == small[1]["bytes"]
        fill(base / f"depot_{small[1]['depot']}", {rel: 4 for rel in small[1]["files"]})      # still loading
        assert 0 < friend.steam_parts_left(t / "steam") < small[1]["bytes"]


def powershell(script: str) -> list[str]:
    env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    r = subprocess.run(["powershell.exe", "-NoProfile", "-Command", "$ErrorActionPreference = 'Stop'\n" + script], capture_output=True, encoding="utf-8", env=env, creationflags=0x08000000)
    assert r.returncode == 0 and not r.stderr, r
    return r.stdout.splitlines()


def test_a_folder_of_its_own():
    """The kit never shares a folder: what else is in it could be deleted by an update, or by the person who removes the kit."""
    setup = (TOOLS / "setup.ps1").read_text(encoding="ascii")
    functions = setup[setup.index("function Test-Kit"):setup.index("function Get-FolderKey")]
    copied = re.search(r"\$copy = @\('([^']+)'", setup)[1]
    assert copied == "kit/update-pubkey.xml", "a folder where the setup was cut off must count as a kit, or the next try goes into a folder in it"
    here = {c for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if os.path.exists(f"{c}:\\")}
    gone = min(set("DEFGHIJKLMNOPQRSTUVWXYZ") - here)
    with pc() as t:
        fill(t, {"mine/tools/notes.txt": 1, "mo2/ModOrganizer.ini": 1, "kit/kit/kit-info.json": 1, "kit/holiday.jpg": 1, "cut off/kit/update-pubkey.xml": 1, "cut off/tools/update.ps1": 1,
                 "no download/.work/update/release.zip": 1, "games/Other Game/game.exe": 1, "games/SkyrimCoop/kit/kit-info.json": 1,
                 "twice/x": 1, "twice/SkyrimCoop/a program of that name.exe": 1, "J\u00f6rg/x": 1,
                 "stopped/kit/update-pubkey.xml": 1, "stopped/MO2/ModOrganizer.ini": 1,       # update.ps1 stopped an older setup file there
                 "skyrim/SkyrimSE.exe": 1, "skyrim/kit in it/kit/kit-info.json": 1, "skyrim/started/kit/kit-info.json": 1, "skyrim/started/MO2/x": 1,
                 "library/steamapps/common/Skyrim Special Edition/SkyrimSE.exe": 1, "mixed/kit/kit-info.json": 1,
                 "mixed/SteamLibrary/steamapps/common/Skyrim Special Edition/SkyrimSE.exe": 1, "steam/kit/kit-info.json": 1,
                 "steam/steamapps/common/Skyrim Special Edition/SkyrimSE.exe": 1})
        (t / "empty").mkdir()
        cases = {f"{t}\\{a}": f"{t}\\{b}" for a, b in {
            "mine": "mine\\SkyrimCoop", "mo2": "mo2\\SkyrimCoop", "games": "games\\SkyrimCoop", "twice": "twice\\SkyrimCoop\\SkyrimCoop", "J\u00f6rg": "J\u00f6rg\\SkyrimCoop",
            "empty": "empty", "not there yet": "not there yet", "kit": "kit", "cut off": "cut off", "no download": "no download", "stopped": "stopped\\SkyrimCoop",
            "skyrim\\started": "skyrim\\started", "library": "library\\SkyrimCoop", "library\\steamapps\\common": "library\\steamapps\\common\\SkyrimCoop"}.items()}
        cases |= {f' "{t}\\mine\\" ': f"{t}\\mine\\SkyrimCoop", str(t / "empty").replace("\\", "/"): f"{t}\\empty", f"{t}\\empty\\": f"{t}\\empty"}
        no = {"": "for example C:\\Games", "x": "for example C:\\Games", "Games\\Sky": "for example C:\\Games", "D:Games": "for example C:\\Games", "\\\\server\\share\\x": "for example C:\\Games",
              f"{gone}:\\Games": f"There is no drive {gone} on this PC.", f"{t}\\my [mods]": "[ ]", f"{t}\\what?": "[ ]", f"{t}\\a:b": "[ ]",
              **{f"{t}\\{a}": "This folder belongs to Skyrim." for a in ("skyrim", "skyrim\\SkyrimCoop", "skyrim\\a\\b", "skyrim\\kit in it", "library\\steamapps\\common\\Skyrim Special Edition")},
              **{f"{t}\\{a}": "Steam's Skyrim is in this folder" for a in ("mixed", "steam")}}
        drive = t.drive
        asked = [*cases, *no, drive, drive + "\\", drive.lower() + "/"]
        (t / "asked.json").write_text(json.dumps(asked), encoding="utf-8")
        got = powershell(functions + f"\n$DefaultDir = 'C:\\Games\\SkyrimCoop'\n[Console]::OutputEncoding = New-Object Text.UTF8Encoding $false\n"
                         f"foreach ($p in ([IO.File]::ReadAllText('{t / 'asked.json'}') | ConvertFrom-Json)) {{ $at = Get-Place $p; ConvertTo-Json @($at.dir, $at.say) -Compress }}")
        got = {a: json.loads(g) for a, g in zip(asked, got, strict=True)}
    for a, b in cases.items():
        assert got[a][0] == b and got[a][1] == (f"It gets a folder of its own there: {b}" if b.endswith("SkyrimCoop") else ""), (a, got[a])
    for a, why in no.items():
        assert got[a][0] == "" and why in got[a][1], (a, got[a])
    for a in asked[-3:]:                # a drive itself, of this PC: only looked at
        assert re.fullmatch(rf"(?i){drive}(\\SkyrimCoop)+", got[a][0]) and "a folder of its own" in got[a][1], (a, got[a])


def test_another_folder():
    """The first page sends people back to the folder question only while setup.ps1 really asks it again."""
    setup = (TOOLS / "setup.ps1").read_text(encoding="ascii")
    functions = setup[setup.index("function Test-Kit"):setup.index("function Get-FolderKey")]
    old_state = {"schema": 1, "release": "r0", "files": [], "migrations": {}}
    cases = [(None, False), ("{}", False), (json.dumps(old_state), False), (json.dumps({**old_state, "started": None, "verified_release": None}), False), ("half a fi", False),
             (json.dumps({**old_state, "started": "2026-12-24T10:00:00"}), True), (json.dumps({**old_state, "verified_release": "r0"}), True), ("MO2", True)]
    with pc() as t:
        write_lock([])
        ask = []
        for n, (state, started) in enumerate(cases):
            kit = t / f"kit [{n}]"
            fill(kit, {"kit/kit-info.json": 1, **({"MO2/x": 1} if state == "MO2" else {})})
            if state and state != "MO2":
                (kit / ".work").mkdir()
                (kit / ".work" / "update-state.json").write_text(state)
            if state != "half a fi":
                with swapped(friend, MO2=kit / "MO2", WORK=kit / ".work"):
                    assert friend.other_folder_possible() != started, state
            ask.append(f"Test-Started '{kit}'")
        fill(t / "empty", {"MO2/x": 1})     # somebody's own Mod Organizer: no kit
        full = shutil.disk_usage(t).free / 1e9
        got = powershell("\n".join([functions, "$NeedGB = 1", *ask, f"Test-Started '{t / 'empty'}'", "Test-Started ''", f"(Get-SpaceText '{t}') -join '|'",
                                    "$NeedGB = 99999999", f"(Get-SpaceText '{t}') -join '|'", f"(Get-SpaceText '{t / 'kit [5]'}') -join '|'"]))
    n = len(cases)
    assert got[:n] == [str(started) for _, started in cases] and got[n:n + 2] == ["False"] * 2, got
    enough, little, going_on = got[n + 2:n + 5]
    assert re.fullmatch(rf"Drive {t.drive[0].upper()} has \d+ GB free\.\|True", enough) and abs(int(re.search(r"\d+", enough).group()) - full) < 9, (enough, full)
    assert "That is too little: choose another drive" in little and little.endswith("|False") and going_on.endswith("GB free.|True"), got    # what is there already counts
    # The sizes in the question are those of the first page
    everything = friend.disk_need(None)[0]
    numbers = round(everything / 1e9), round((everything + sum(d["bytes"] for d in friend.DEPOTS)) / 1e9)
    assert f"$NeedGB = {numbers[0]} " in setup and f"It needs about {numbers[0]} GB free ({numbers[1]} GB if Steam is on the same drive)" in setup, numbers

    again, bad = "start SkyrimCoop-Setup.cmd again and choose a folder on another drive", r"C:\Program Files\Skyrim"
    little = page(free=GB)
    assert again in little["space"]["text"] and little["other"] and again not in page(steam_free=GB, other_drive=True)["steam_space"]["text"]
    assert "start SkyrimCoop-Setup.cmd again and choose a short one" in page(project=bad)["folder"]["text"]
    with stand_in_pc(free=GB, project=bad):
        friend.MO2.mkdir()                                       # begun by an older version, which didn't look at the PC first
        p = friend.first_page(False)
        text = {c["id"]: c["text"] for c in p["checks"]}
        assert p["new"] and not p["other_folder"] and "SkyrimCoop-Setup.cmd" not in text["space"] and "move the folder" in text["folder"], text


def test_only_new():
    with stand_in_pc() as t:
        assert friend.first_page(False)["new"]
        fill(friend.MO2 / "mods", {"SkyUI/.skymod-stamp": 1})        # state file lost, but mods are here
        assert friend.first_page(False) == {"new": False}
        shutil.rmtree(friend.MO2)
        for old_state in ({"installed_kit": "k1"}, {"installed_kit": "k1", "verified_kit": "k1", "identical": True, "fingerprint": "f"}):
            friend.STATE.parent.mkdir(exist_ok=True)
            friend.STATE.write_text(json.dumps(old_state))
            with swapped(friend, check_pc=lambda *a: 1 / 0):         # nothing of it runs on a PC that is set up
                assert friend.first_page(False) == {"new": False}
        friend.STATE.write_text("{}")
        with swapped(friend, check_pc=lambda *a: 1 / 0):             # it only informs: an error in it stops nothing
            assert friend.first_page(False)["error"].startswith("ZeroDivisionError")


def test_status_json():
    """What updaters and launchers before this read is still there."""
    with stand_in_pc():
        friend.KIT.mkdir()
        (friend.KIT / "kit-info.json").write_text(json.dumps({"kit_id": "k", "host_fingerprint": "f", "root_files": [], "stock_game_files": {"SkyrimSE.exe": 5}}))
        st = json.loads(quiet(friend.cmd_status, argparse.Namespace(json=True))[1])
        assert {"kit", "host_fingerprint", "stages", "prereqs", "directx_setup", "depot_lines", "next_stage", "done"} < set(st)
        assert st["pc"]["new"] and st["pc"]["coming"]["nexus_files"] == 3
        assert "This PC:" in quiet(friend.cmd_status, argparse.Namespace(json=False))[1]


def test_who_is_who():
    """"The host" is the player whose PC runs the game server. The setup comes from the makers, and friend.py says so."""
    code = (TOOLS / "friend.py").read_text(encoding="utf-8")
    tree = ast.parse(code)
    inside = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and isinstance(n.body[0], ast.Expr)}     # what a function does, for programmers
    texts = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in inside]
    assert sorted({s for s in texts if re.search(r"\bhost", s, re.I)}) == ["host-fingerprint.json", "host_fingerprint"]
    assert sum("the makers" in s for s in texts) > 20
    # What the published updaters look for in its output
    assert 'print(f"adopted {' in code and len([s for s in texts if "BodySlide body meshes" in s and "==" not in s]) == 2


def test_coming():
    with stand_in_pc():
        a, b, c = stand_in_list()
        write_lock([a, {**b, "github_url": "https://github.com/b"}, {**c, "enabled": False}, entry("big-7-1.7z", b"", 7, 7) | {"size": 20 * GB}])
        n = friend.what_is_coming(False)
        assert (n["nexus_files"], n["nexus_bytes"]) == (2, 20 * GB + len(SKYUI))
        text = " ".join(n["lines"])
        assert "2 files, about 20 GB" in text and "about 2 to 4 hours" in text and "about 8.6 GB" in text and "Premium is faster, but you don't need it" in text
        done = friend.what_is_coming(True)
        assert done["steam_bytes"] == 0 and "Steam" not in " ".join(done["lines"])
        write_lock([])
        assert friend.what_is_coming(True)["nexus_files"] == 0
    assert [friend.hours(x) for x in (10 ** 6, GB, 20 * GB)] == ["up to 10 minutes", "up to 20 minutes", "about 2 to 4 hours"]


# --------------------------------------------------------------------------- Downloads
def test_adopt_says_what_it_sees():
    with pc() as t, old_enough():
        write_lock(stand_in_list())
        src = t / "Downloads"
        fill(src, {"deep/" + OLD_STYLE: 1, "holiday.zip": 5, "notes.txt": len(SKYUI), "SkyUI-12604-5-2SE-1612042187.7z": 50, "other-1.crdownload": 9, "x.tmp": 0})
        (src / PLAIN).write_bytes(SMIM[:100])                                      # stopped too early
        (src / NEW_STYLE).write_bytes(b"X" + BOS[1:])                              # right name and size, wrong bytes
        r = adopt(src)
        assert r["placed"] == [] and len(r["missing"]) == 3 and not r["full"]
        assert {w["archive"]: w["why"] for w in r["wrong"]} == {OLD_STYLE: "version", PLAIN: "incomplete", NEW_STYLE: "damaged"}
        assert {a["file"]: a["archive"] for a in r["arriving"]} == {"other-1.crdownload": None, "x.tmp": None}
        assert len(adopt(src, since=time.time() + 99)["wrong"]) == 2               # an old other version is nobody's mistake
        (src / OLD_STYLE).write_bytes(SKYUI)
        assert adopt(src)["placed"] == [OLD_STYLE] and (friend.DL / OLD_STYLE).read_bytes() == SKYUI
        assert (src / "SkyUI-12604-5-2SE-1612042187.7z").exists() and (src / "notes.txt").exists()
        assert [w["archive"] for w in adopt(src)["wrong"]] == sorted([PLAIN, NEW_STYLE], key=lambda n: (src / n))   # SkyUI is here now


def test_only_what_is_needed():
    """The files of switched off mods stay where they are: the person has them for something else."""
    off = b"another mod" * 70
    with pc() as t, old_enough():
        write_lock([*stand_in_list(), entry("Weapons-16788-2.7z", off, 16788, 9, enabled=False)])
        src = t / "Downloads"
        src.mkdir()
        (src / OLD_STYLE).write_bytes(SKYUI)
        (src / "Weapons-16788-2.7z").write_bytes(off)
        r = adopt(src)
        assert r["placed"] == [OLD_STYLE] and r["wrong"] == r["held"] == [] and [p.name for p in friend.DL.iterdir()] == [OLD_STYLE], r
        assert (src / "Weapons-16788-2.7z").read_bytes() == off
        assert "adopted Weapons" in quiet(friend.cmd_adopt, argparse.Namespace(src=str(src), copy=False, link=False, all=True))[1]      # as downloads --all lists it


def test_a_broken_list_of_seen_files():
    """It only saves time: when the PC was switched off while it was written, the next look starts a new one."""
    for broken in (b"", b"\0" * 50, b'{"a.zip": [5, 1', b"[]", b"null", b'{"%s": 5}' % OLD_STYLE.encode(), b"\xff\xfe"):
        with pc() as t, old_enough():
            write_lock(stand_in_list())
            src, seen = t / "Downloads", t / ".work" / "downloads-seen.json"
            fill(src, {"other.zip": len(SMIM)})
            (src / OLD_STYLE).write_bytes(SKYUI)
            seen.parent.mkdir()
            seen.write_bytes(broken)
            assert adopt(src)["placed"] == [OLD_STYLE], broken
            assert list(json.loads(seen.read_text())) == ["other.zip"], broken
            (src / "other.zip").unlink()
            adopt(src)
            assert json.loads(seen.read_text()) == {}


def test_young_files_wait():
    with pc() as t:
        write_lock(stand_in_list())
        fill(t / "Downloads", {PLAIN: 100})
        assert adopt(t / "Downloads")["wrong"] == []       # maybe somebody is still copying it there


def arriving(a: dict) -> tuple:
    return a["file"], a["bytes"], a["archive"]


def test_running_downloads():
    with pc() as t, old_enough():
        write_lock(stand_in_list())
        src = t / "Downloads"
        for ending in (".crdownload", ".part", ".opdownload", ".partial"):
            fill(src, {OLD_STYLE + ending: 40})
            assert [arriving(a) for a in adopt(src)["arriving"]] == [(OLD_STYLE + ending, 40, OLD_STYLE)], ending
            (src / (OLD_STYLE + ending)).unlink()
        fill(src, {OLD_STYLE: 0, "aB3dE9xY.zip.part": 77})       # Firefox: the place of the file, and the bytes elsewhere
        r = adopt(src)
        assert [arriving(a) for a in r["arriving"]] == [("aB3dE9xY.zip.part", 77, OLD_STYLE)] and not r["wrong"] and not r["placed"]
        os.utime(src / "aB3dE9xY.zip.part", (1, 1))
        assert adopt(src)["arriving"][0]["changed"] == 1000
        fill(src, {"Unconfirmed 1234.crdownload": 5})            # Chrome before it knows the name
        assert {a["file"][0]: a["archive"] for a in adopt(src)["arriving"]} == {"a": OLD_STYLE, "U": None}


def test_a_file_in_use():
    """The browser or a virus scanner has the file: the others are still taken, and this one next time."""
    with pc() as t, old_enough():
        write_lock(stand_in_list())
        src = t / "Downloads"
        src.mkdir()
        (src / OLD_STYLE).write_bytes(SKYUI)
        (src / PLAIN).write_bytes(SMIM)
        real = friend.md5

        def locked(p):
            if p.name == PLAIN:
                raise PermissionError(13, "used by another process")
            return real(p)
        with swapped(friend, md5=locked):
            r = adopt(src)
            assert r["placed"] == [OLD_STYLE] and r["wrong"] == [] and r["held"] == [PLAIN], r     # nothing is wrong with it
            assert "another program may have it open: " + PLAIN in quiet(friend.cmd_adopt, argparse.Namespace(src=str(src), copy=False, link=False))[1]
        r = adopt(src)
        assert r["placed"] == [PLAIN] and r["held"] == []


def test_a_file_in_use_that_can_be_read():
    """With Nexus' new kind of name for it: what is in it counts."""
    with pc() as t, old_enough():
        write_lock(stand_in_list())
        src = t / "Downloads"
        src.mkdir()
        (src / "SkyUI 12604 6.11 2026-12-01T10-00Z aB3dE.zip").write_bytes(SKYUI)
        (src / "download.zip").write_bytes(SMIM)

        def in_use(*a, **k):
            raise PermissionError(13, "used by another process")
        with swapped(friend, bring=in_use):
            r = adopt(src)
        assert r["wrong"] == [] and r["held"] == sorted([OLD_STYLE, PLAIN]) and not r["full"], r


def full_disk(*a, **k):
    raise OSError(errno.ENOSPC, "No space left on device")


def test_full_disk():
    with pc() as t, old_enough():
        write_lock(stand_in_list())
        src = t / "Downloads"
        src.mkdir()
        (src / OLD_STYLE).write_bytes(SKYUI)
        (src / PLAIN).write_bytes(SMIM)
        real = os.replace

        def other_drive(a, b):
            if Path(a).parent != Path(b).parent:
                raise OSError(errno.EXDEV, "another drive")
            real(a, b)
        with swapped(friend.os, replace=other_drive), swapped(friend.shutil, copy2=full_disk):
            r = adopt(src)
        assert r["full"] and r["placed"] == [] and (src / OLD_STYLE).exists() and list(friend.DL.iterdir()) == []
        assert r["wrong"] == [] and r["held"] == sorted([OLD_STYLE, PLAIN]), r         # good files: nobody has to download them again
        r = adopt(src)
        assert not r["full"] and len(r["placed"]) == 2 and r["held"] == []


def test_no_room_is_known_before_reading():
    """Downloads on another drive and no room here: no gigabytes are read or copied every few seconds to find out again."""
    with pc() as t, old_enough():
        write_lock(stand_in_list())
        src = t / "Downloads"
        src.mkdir()
        (src / PLAIN).write_bytes(SMIM)
        (src / OLD_STYLE).write_bytes(SKYUI)
        read = []
        drives = lambda p: (1, "drive C") if str(p).startswith(str(src)) else (2, "drive D")
        with swapped(friend, drive_of=drives, free_space=lambda p: len(SKYUI) + 1, md5=lambda p, real=friend.md5: read.append(p.name) or real(p)):
            r = adopt(src)
        assert r["full"] and r["drive"] == "drive D" and r["placed"] == [OLD_STYLE] and r["held"] == [PLAIN] and read == [OLD_STYLE], (r, read)
        assert r["folder"] == str(src)


def test_second_copies():
    """A file that is here already comes once more: that is no other version of its neighbour on the same page."""
    body, tunic = b"the body" * 50, b"the tunic" * 60
    cbbe, fix = "Caliente's Body CBBE - v2.0.3-198-2-0-3-1712683181.7z", "RoughSpun Tunic Fix-198-2-0-3-1736604371.7z"
    with pc() as t, old_enough():
        write_lock([entry(cbbe, body, 198, 1), entry(fix, tunic, 198, 2)])
        src = t / "Downloads"
        src.mkdir()
        (src / cbbe).write_bytes(body)
        assert adopt(src)["placed"] == [cbbe]
        (src / cbbe.replace(".7z", " (1).7z")).write_bytes(body)
        (src / "Caliente's Body CBBE - v2.0.3 198 2.0.3 2026-12-01T10-00Z aB3dE.7z").write_bytes(body)
        (src / "Caliente's Body CBBE - v2.0.2-198-2-0-2-1612683181.7z").write_bytes(b"older")
        r = adopt(src)
        assert r["wrong"] == [] and r["held"] == [] and r["missing"] == [fix], r
        fill(src, {cbbe.replace(".7z", " (2).7z.crdownload"): 5})
        assert [arriving(a)[2] for a in adopt(src)["arriving"]] == [cbbe]          # not the tunic
        fill(src, {"RoughSpun Tunic Fix-198-2-0-1-1636604371.7z": 9})
        assert [(w["archive"], w["why"]) for w in adopt(src)["wrong"]] == [(fix, "version")]
        _, r, _ = own_files(src)
        assert [w["file"] for w in r["wrong"]] == ["RoughSpun Tunic Fix-198-2-0-1-1636604371.7z"] and r["already"] == 2, r
    # The real list: every file is known by its name, whichever of the others are here
    real = json.loads(downloads_lock.LOCK.read_text(encoding="utf-8"))["archives"]
    from_nexus = [x for x in real if x.get("nexus") and x["enabled"]]
    with pc():
        write_lock(real)
        for x in from_nexus:
            name, mod = x["archive"], x["nexus"]["mod"]
            others = friend.whole_list([y for y in from_nexus if y is not x])
            for n in (re.sub(r"(\.\w+)$", r" (1)\1", name), f"{nexus._title(name, mod)} {mod} 9.9 2026-12-01T10-00Z aB3dE.7z"):
                assert nexus.meant(n, others)[0]["archive"] == name, n


def test_leftovers_of_broken_copies():
    with pc() as t, old_enough():
        write_lock(stand_in_list())
        fill(friend.DL, {OLD_STYLE + ".part": 10, "her own.part": 5})
        assert len(adopt(t / "Downloads")["missing"]) == 3
        assert [p.name for p in friend.DL.iterdir()] == ["her own.part"]


# --------------------------------------------------------------------------- "I already have the files"
def snapshot(folder: Path) -> dict:
    return {str(p.relative_to(folder)): (p.read_bytes(), p.stat().st_mtime_ns) for p in folder.rglob("*") if p.is_file()}


def test_own_files():
    with pc() as t:
        write_lock(stand_in_list() + [entry("off-9-1.7z", b"not needed" * 9, 9, 9, enabled=False)])
        stick = t / "stick"
        fill(stick, {"mods/a/SkyUI-12604-5-2SE-1612042187.7z": 60, "mods/holiday.zip": 9, "pictures/x.jpg": 9, "mods/b/half.7z.part": len(SMIM)})
        (stick / "mods/deep/er").mkdir(parents=True)
        (stick / "mods/deep/er/renamed by me.zip").write_bytes(SKYUI)              # found by what is in it, not by its name
        (stick / "mods" / NEW_STYLE).write_bytes(BOS[:-1] + b"?")                  # the right size, damaged
        (stick / "mods/off.7z").write_bytes(b"not needed" * 9)
        subprocess.run(["cmd", "/c", "mklink", "/J", str(stick / "mods" / "round"), str(stick)], capture_output=True, check=True)
        before = snapshot(stick / "mods/deep"), sorted(os.listdir(stick / "mods"))
        code, r, steps = own_files(stick)
        assert code == 0 and r["copied"] == [OLD_STYLE] and (friend.DL / OLD_STYLE).read_bytes() == SKYUI
        assert (snapshot(stick / "mods/deep"), sorted(os.listdir(stick / "mods"))) == before
        assert [p.name for p in friend.DL.iterdir()] == [OLD_STYLE]                # nothing half, nothing wrong
        assert r["unmatched"] == 4 and [w["archive"] for w in r["wrong"]] == [NEW_STYLE]
        assert r["text"].startswith("1 file matched: 1 copied") and "4 files did not match; 1 of them looks like" in r["text"], r["text"]
        assert sorted(s["t"] for s in steps if s["t"] != "look") == ["copied", "copy", "copy", "result"]
        code, r, _ = own_files(stick)
        assert r["copied"] == [] and r["already"] == 1 and "here already" in r["text"]
        os.rmdir(stick / "mods" / "round")


def test_own_files_interrupted():
    """A stick that is pulled out, a full drive, and a kill in the middle: only complete files have a name."""
    with pc() as t:
        write_lock(stand_in_list())
        stick = t / "stick"
        stick.mkdir()
        (stick / "1.zip").write_bytes(SKYUI)
        (stick / "2.7z").write_bytes(SMIM)
        real = friend.copy_checked
        calls = []

        def pulled(src, cands, progress):
            calls.append(src)
            if len(calls) == 2:
                (friend.DL / (cands[0]["archive"] + ".part")).write_bytes(b"half")
                try:
                    shutil.move(stick, t / "gone")
                    raise OSError(errno.EINVAL, "the device is not there")
                finally:
                    friend.drop(friend.DL / (cands[0]["archive"] + ".part"))
            return real(src, cands, progress)
        with swapped(friend, copy_checked=pulled):
            code, r, _ = own_files(stick)
        assert code == 1 and len(r["copied"]) == 1 and "still plugged in" in r["problem"] and len(list(friend.DL.iterdir())) == 1
        (friend.DL / (PLAIN + ".part")).write_bytes(b"switched off here")
        code, r, _ = own_files(t / "gone")
        assert code == 0 and r["already"] == 1 and len(r["copied"]) == 1 and len(list(friend.DL.iterdir())) == 2

    with pc() as t:
        write_lock(stand_in_list())
        (t / "stick").mkdir()
        (t / "stick" / "1.zip").write_bytes(SKYUI)

        class Full:
            def __init__(self, f): self.f = f
            def __enter__(self): return self
            def __exit__(self, *a): self.f.close()
            def write(self, b): full_disk()
        opened = open
        friend.open = lambda p, mode="r", *a, **k: Full(opened(p, mode)) if mode == "wb" else opened(p, mode, *a, **k)
        try:
            code, r, _ = own_files(t / "stick")
        finally:
            del friend.open
        assert code == 1 and "drive was full" in r["text"] and list(friend.DL.iterdir()) == []
        assert (t / "stick" / "1.zip").read_bytes() == SKYUI
    with pc() as t:
        write_lock(stand_in_list())
        (t / "empty").mkdir()
        code, r, _ = own_files(t / "empty")
        assert code == 0 and r["copied"] == [] and r["text"].startswith("0 files matched")
        for wrong in (t / "not there", Path("Q:/Skyrimm")):         # typed wrong: that says nothing about the files
            code, r, steps = own_files(wrong)
            assert code == 1 and r["text"] == r["problem"] and r["text"].startswith("That folder isn't there.") and "matched" not in r["text"] and len(steps) == 1


# --------------------------------------------------------------------------- GitHub and Nexus
def test_second_link_and_its_fallback():
    a, b, c = stand_in_list()
    d = entry("Direct.7z", b"only on GitHub")
    good = {"/a": SKYUI, "/b": b"something else", "/d": b"only on GitHub"}
    with web(lambda path, body: good.get(path, 404)) as (url, seen), pc():
        write_lock([a | {"github_url": url + "/a"}, b | {"github_url": url + "/b"}, c | {"github_url": url + "/c"}, d | {"direct_url": url + "/d"}])
        code, out = quiet(friend.cmd_fetch_direct, argparse.Namespace(all=False))
        assert code == 1 and sorted(p.name for p in friend.DL.iterdir()) == sorted([OLD_STYLE, "Direct.7z"])     # the wrong one is gone
        assert out.count("(its Nexus page opens instead)") == 2 and "checksum" in out and [p for _, p in seen] == ["/a", "/b", "/c", "/d"]
        left = json.loads(quiet(friend.cmd_downloads, argparse.Namespace(all=False, json=True))[1])
        assert [(x["source"], x["github"], "nexusmods.com" in x["url"]) for x in left] == [("nexus", True, True)] * 2


def test_github_not_reachable():
    list_ = [entry(f"m{i}-{i}-1.7z", b"%d" % i * (9 - i), i, i, github_url="http://127.0.0.1:9/x") for i in range(1, 6)]
    with pc():
        write_lock(list_)
        code, out = quiet(friend.cmd_fetch_direct, argparse.Namespace(all=False))
        assert code == 1 and out.count("FAILED") == 2 and out.count("skipped") == 3 and list(friend.DL.iterdir()) == []
        by_size = json.loads(quiet(friend.cmd_downloads, argparse.Namespace(all=False, json=True))[1])
        assert [x["size"] for x in by_size] == [4, 5, 6, 7, 8]


def test_pages():
    answer = nexus_stand_in({12604: ("published", False), 659: ("hidden", False), 60805: ("published", True)},
                            {1: (12604, "OLD_VERSION"), 2: (659, "MAIN")})
    with web(answer) as (url, _), environment(SKYCOOP_NEXUS_API=url), pc():
        write_lock(stand_in_list())
        ask = lambda n: json.loads(quiet(friend.cmd_pages, argparse.Namespace(files=n))[1])
        assert ask("1,2,3,77") == {"1": "old", "2": "gone", "3": "gone"}
        assert ask("") == {}
    with environment(SKYCOOP_NEXUS_API="http://127.0.0.1:9/"), pc():
        write_lock(stand_in_list())
        assert json.loads(quiet(friend.cmd_pages, argparse.Namespace(files="1"))[1]) == {}


def test_nexus_check():
    a, b, c = stand_in_list()
    mods = {12604: ("published", False), 659: ("published", False), 60805: ("published", False)}
    files = {1: (12604, "MAIN"), 2: (659, "ARCHIVED"), 3: (60805, "OLD_VERSION")}

    def run(mods, files, hashes=None, extra=(), args=()):
        with web(nexus_stand_in(mods, files, hashes)) as (url, _):
            lock = HERE / f"lock-{os.getpid()}.tmp"
            try:
                lock.write_text(json.dumps({"archives": [a, b, c, entry("off-5-1.7z", b"", 5, 5, enabled=False), *extra]}))
                r = subprocess.run([sys.executable, "-I", str(TOOLS / "nexus_check.py"), "--lock", str(lock), *args], capture_output=True, text=True,
                                   env={**os.environ, "SKYCOOP_NEXUS_API": url})
                return r.returncode, r.stdout
            finally:
                lock.unlink(missing_ok=True)
    code, out = run(mods, files)
    assert code == 0 and "archived  SMIM" in out and "old       Base Object Swapper" in out and "3 files: 1 current, 1 archived, 1 old" in out, out
    assert run(mods, files, args=["--brief"])[1].count("\n") == 1
    assert run(mods, files, args=["--all"])[0] == 1                                          # the switched off one has no page
    assert "the page is hidden" in run({**mods, 659: ("hidden", False)}, files)[1]
    code, out = run(mods, {k: v for k, v in files.items() if k != 1})
    assert code == 1 and "gone      SkyUI" in out and "isn't on the page" in out
    code, out = run(mods, files, {a["md5"]: [8]})
    assert code == 1 and "this file is number 8 on Nexus" in out
    assert "adult     SkyUI" in run({**mods, 12604: ("published", True)}, files)[1]
    with web(lambda p, body: {"/ok": b"12345", "/size": b"123"}.get(p, 404)) as (url, seen):
        x = lambda n: entry(n, b"12345", direct_url=f"{url}/{n}")
        code, out = run(mods, files, extra=[x("ok"), x("size"), x("none")])
        assert code == 1 and "size      size" in out and "gone      none" in out and "/ok:" not in out and {m for m, _ in seen} == {"HEAD"}
    with environment(SKYCOOP_NEXUS_API="http://127.0.0.1:9/"):
        r = subprocess.run([sys.executable, "-I", str(TOOLS / "nexus_check.py"), "--brief"], capture_output=True, text=True)
        assert r.returncode == 2 and "can't be asked right now" in r.stdout and not r.stderr


def test_publisher_is_only_warned():
    """publish-update.ps1 -CheckOnly: its Nexus part alone, with Nexus out of reach."""
    code = (TOOLS / "publish-update.ps1").read_text(encoding="utf-8")
    function = re.search(r"^function Show-NexusCheck \{.*?^\}", code, re.S | re.M).group(0).replace("$PSScriptRoot", f"'{TOOLS}'")
    assert re.search(r"if \(\$CheckOnly\) \{ Show-NexusCheck \}\r?\nif \(\$CheckOnly\) \{ \"ready to publish", code)
    r = subprocess.run(["pwsh", "-NoProfile", "-Command", f"$ErrorActionPreference = 'Stop'\n{function}\nShow-NexusCheck\n'still ready'"],
                       capture_output=True, text=True, env={**os.environ, "SKYCOOP_NEXUS_API": "http://127.0.0.1:9/", "NO_COLOR": "1"})
    assert r.returncode == 0 and r.stdout.rstrip().endswith("still ready") and "doesn't stop a publish" in r.stdout, r


# --------------------------------------------------------------------------- the scripts
def test_scripts_for_windows_powershell():
    """What ships runs in Windows PowerShell 5.1: it can read them, and they are plain ASCII."""
    ship = [TOOLS / "setup.ps1", TOOLS / "update.ps1", *TOOLS.glob("friend-*.ps1")]
    for p in ship:
        p.read_bytes().decode("ascii")
    script = "; ".join(f"$e = $null; [void][Management.Automation.Language.Parser]::ParseFile('{p}', [ref]$null, [ref]$e); $e | ForEach-Object {{ \"{p.name}: $_\" }}" for p in ship)
    env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    r = subprocess.run(["powershell.exe", "-NoProfile", "-Command", script + "; \"$($PSVersionTable.PSVersion.Major) done\""], capture_output=True, text=True, env=env)
    assert r.stdout.strip() == "5 done", r


def updater_functions(then: str, *args: str) -> subprocess.CompletedProcess:
    """update.ps1 without its main part, in Windows PowerShell, and then these lines."""
    head, mark, _ = (TOOLS / "update.ps1").read_bytes().decode("ascii").partition("# ------------------------------------------------------------------ main\r\n")
    assert mark
    with pc() as t:
        (t / "tools").mkdir(exist_ok=True)
        script = t / "tools" / "update.ps1"
        script.write_bytes((head + "[Threading.Thread]::CurrentThread.CurrentCulture = 'en-US'\r\n" + then.replace("\n", "\r\n")).encode("ascii"))
        env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH" and not k.startswith("SKYCOOP_")}
        return subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), *args], capture_output=True, text=True, env=env,
                              stdin=subprocess.DEVNULL, creationflags=0x08000000)


def test_one_size_everywhere():
    """The first page (friend.py) and the download page (update.ps1 and the window) call the same bytes the same."""
    size = sum(x["size"] for x in friend.load_json(downloads_lock.LOCK)["archives"] if x["enabled"] and x.get("nexus") and not friend.direct_link(x))
    sizes = [size, 5_500_000_000, GB, 999_000_000, 1_000_000, 3000, 5]
    window = re.search(r"^function Format-Size.*?^}", (TOOLS / "friend-setup-window.ps1").read_text(encoding="ascii"), re.S | re.M).group(0)
    lines = lambda: "\n".join(f"Format-Size {n}" for n in sizes)
    r = updater_functions(f"{lines()}\n{window}\n{lines()}\n")
    got = r.stdout.split("\n")[:-1]
    assert got[:len(sizes)] == got[len(sizes):] == [f"{size / 1e9:.2f} GB", "5.50 GB", "1.00 GB", "999.0 MB", "1.0 MB", "3 KB", "1 KB"], r
    assert friend.gb(size) == f"{float(got[0].split()[0]):.0f} GB"


def test_notes_once():
    """The windows write "What's new:" before the notes of a release."""
    notes = {"New: a window": "A window", "What's new: a window": "A window", "  new:  A window. New: two": "A window. New: two", "New look: the launcher": "New look: the launcher",
             "Fixed: x": "Fixed: x", "": "", "New:": ""}
    r = updater_functions("\n".join("'<' + (Format-Notes '%s') + '>'" % n.replace("'", "''") for n in notes) + "\n")
    assert r.stdout.split("\n")[:-1] == [f"<{want}>" for want in notes.values()], r
    code = (TOOLS / "update.ps1").read_text(encoding="ascii")
    assert re.findall(r".*\$rel\.notes.*", code) == ["    $news = Format-Notes ([string]$rel.notes)"]       # for the log, the window and the launcher


def test_the_shortcut():
    """Made once. Moved with the folder: it leads to the new place after the next run. Deleted: it stays deleted."""
    code = (TOOLS / "update.ps1").read_text(encoding="ascii")
    functions = "\n".join(re.search(rf"^function {n} \{{.*?^\}}", code, re.S | re.M).group(0) for n in ("Get-LauncherIcon", "Ensure-Shortcut"))
    assert functions.count("[Environment]::GetFolderPath('Desktop')") == 1
    with pc() as t:
        for d in ("Desktop", "a new place"):
            (t / d).mkdir()
        fill(t, {"old [1]/tools/launcher.ps1": 1, "copy/tools/launcher.ps1": 1})
        functions = functions.replace("[Environment]::GetFolderPath('Desktop')", f"'{t / 'Desktop'}'")
        lnk = t / "Desktop" / "Skyrim Co-op.lnk"
        got = powershell(functions + f"""
function Say($Text, $Color) {{ $Text.Trim() }}
function Save-State {{ }}
$lnk = '{lnk}'
$ws = New-Object -ComObject WScript.Shell
function Look($Name) {{ $s = 'none'; if (Test-Path -LiteralPath $lnk) {{ $l = $ws.CreateShortcut($lnk); $s = $l.Arguments + '|' + $l.WorkingDirectory + '|' + $l.Description }}; "${{Name}}: $s" }}
$script:State = @{{}}
$Root = '{t / 'old [1]'}'; Ensure-Shortcut; Look 'made'
$l = $ws.CreateShortcut($lnk); $l.Description = 'my own words'; $l.Save()
Ensure-Shortcut; Look 'works'
$Root = '{t / 'copy'}'; Ensure-Shortcut; Look 'two folders'
Rename-Item -LiteralPath '{t / 'old [1]'}' 'gone'
$Root = '{t / 'a new place'}'; Ensure-Shortcut; Look 'moved'
$l = $ws.CreateShortcut($lnk); $l.Arguments = '/c something else'; $l.Save()
Ensure-Shortcut; Look 'not ours'
Remove-Item -LiteralPath $lnk
Ensure-Shortcut; Look 'deleted'
""")
    args = lambda d: f'-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{t}\\{d}\\tools\\launcher.ps1"|{t}\\{d}'
    words = "|Play, update and check the Skyrim co-op setup"
    assert got == ["made the 'Skyrim Co-op' shortcut on your desktop", f"made: {args('old [1]')}{words}", f"works: {args('old [1]')}|my own words",
                   f"two folders: {args('old [1]')}|my own words", "this folder was moved: corrected the 'Skyrim Co-op' shortcut on your desktop", f"moved: {args('a new place')}{words}",
                   f"not ours: /c something else|{t}\\a new place{words}", "deleted: none"], "\n".join(got)


def test_no_click_is_lost():
    """Clicks that come while the updater is busy wait their turn; stop goes first, and the same click twice counts once."""
    with pc() as t:
        clicks = t / "answers.jsonl"
        clicks.write_text("".join(json.dumps(c) + "\n" for c in [
            {"id": "old-1", "answer": "more"}, {"id": "q", "answer": "reopen"}, {"id": "q", "answer": "reopen"}, {"id": "q", "answer": "open", "archive": "a"},
            {"id": "q", "answer": "open", "archive": "b"}, {"id": "q", "answer": "folder", "path": "E:\\"}]) + '{"id": "q", "ans', encoding="utf-8")
        r = updater_functions('''$show = { param($a) if ($a) { "$($a.answer) $($a.archive)$($a.path)".Trim() } else { 'none' } }
& $show (Wait-Answer 'q' 1)
& $show (Get-NextAnswer 'q' 'stop')
[IO.File]::AppendAllText($AnswerFile, "wer`": `"more`"}`n{`"id`": `"q`", `"answer`": `"reopen`"}`n")
1..5 | ForEach-Object { & $show (Wait-Answer 'q' 1) }
& $show (Wait-Answer 'q' 0.6)
[IO.File]::AppendAllText($AnswerFile, "{`"id`": `"q`", `"answer`": `"all`"}`n{`"id`": `"q`", `"answer`": `"stop`"}`n")
& $show (Get-NextAnswer 'q' 'stop')
& $show (Wait-Answer 'q' 1)
''', "-AnswerFile", str(clicks))
        assert r.stdout.split("\n")[:-1] == ["reopen", "none", "open a", "open b", "folder E:\\", "more", "reopen", "none", "stop", "all"], r


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok   {name}")
