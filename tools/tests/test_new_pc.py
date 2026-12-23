"""Offline test of what a new PC needs from friend.py, stock_list_check.py, make-friend-kit.ps1 and the launcher:
python -I tools/tests/test_new_pc.py   (Windows; small stand-in folders, nothing real is touched)"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import winreg
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOLS))
import friend  # noqa: E402
import skymod  # noqa: E402
import stock_list_check  # noqa: E402

KEYS = "ControlMap_Custom.txt"  # the game writes it when somebody changes the keys


def fill(folder: Path, files: dict[str, int]) -> None:
    for rel, size in files.items():
        (folder / rel).parent.mkdir(parents=True, exist_ok=True)
        (folder / rel).write_bytes(b"x" * size)


@contextlib.contextmanager
def pc(**values):
    """A stand-in PC: friend.py's folders in a new temporary one, and whatever else is given."""
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        new = {"PROJECT": t, "KIT": t / "kit", "MO2": t / "MO2", "STOCK": t / "MO2" / "Stock Game", "DL": t / "MO2" / "downloads",
               "LOCK": t / "lock.json", "WORK": t / ".work", "STATE": t / ".work" / "friend-state.json", **values}
        old = {k: getattr(friend, k) for k in new}
        for k, v in new.items():
            setattr(friend, k, v)
        try:
            yield t
        finally:
            for k, v in old.items():
                setattr(friend, k, v)


def quiet(f, *a):
    with contextlib.redirect_stdout(io.StringIO()) as out:
        return f(*a), out.getvalue()


def test_own_keys_are_no_difference():
    with pc() as t:
        fill(friend.STOCK, {"SkyrimSE.exe": 5, "Data/Skyrim.esm": 7})
        for host in ({}, {KEYS: 329}):  # releases from 2026-12-10 to 22 have it in their list
            info = {"stock_game_files": {"SkyrimSE.exe": 5, "Data/Skyrim.esm": 7, **host}}
            assert friend.stock_differences(info) == []       # a new PC, which has none
            fill(friend.STOCK, {KEYS: 400})                   # and one where keys were changed
            assert friend.stock_differences(info) == []
            (friend.STOCK / KEYS).unlink()
        assert friend.stock_differences({"stock_game_files": {"SkyrimSE.exe": 6, "Data/New.esm": 1}}) == [
            ("missing", "Data/New.esm"), ("different size", "SkyrimSE.exe"), ("extra", "data/skyrim.esm")]


def game(folder: Path, keys: bool) -> None:
    fill(folder, {"SkyrimSE.exe": 9, "Data/Skyrim.esm": 7, "Data/Skyrim - Shaders.bsa": 3, "Data/old mod.esp": 2})
    if keys:
        fill(folder, {KEYS: 50})


def test_stock_game():
    """The whole step, with a pretend Steam: keys of the Steam copy stay out, keys of the private one stay in."""
    exe = b"program"
    depots = [{"depot": 1, "manifest": "2", "what": "exe", "files": {"SkyrimSE.exe": (len(exe), friend.hashlib.sha256(exe).hexdigest())}}]
    for before in (None, 77):
        with pc(DEPOTS=depots, DATA_1_7_104={"Data/Skyrim.esm": 7}) as t:
            steam, stand_in = t / "steam", t / "steam" / "steamapps" / "common" / "Skyrim Special Edition"
            game(stand_in, keys=True)
            content = steam / "steamapps" / "content" / f"app_{friend.APP}" / "depot_1"
            content.mkdir(parents=True)
            (content / "SkyrimSE.exe").write_bytes(exe)
            fill(t, {"kit/x": 1})
            (friend.KIT / "kit-info.json").write_text(json.dumps({"kit_id": "k", "host_fingerprint": "f", "root_files": ["skse64_loader.exe"], "stock_game_files": {
                "SkyrimSE.exe": len(exe), "Data/Skyrim.esm": 7, "Data/Skyrim - Shaders.bsa": 3, "skse64_loader.exe": 4, KEYS: 329}}))
            if before:
                fill(friend.STOCK, {KEYS: before})
            old = friend.steam_dir, friend.skyrim_dir, os.environ.get("LOCALAPPDATA")
            friend.steam_dir, friend.skyrim_dir = lambda: steam, lambda s: stand_in
            os.environ["LOCALAPPDATA"] = str(t)
            try:
                code, out = quiet(friend.cmd_stock_game, None)
                assert code == 0, out
                mine = friend.STOCK / KEYS
                assert (mine.stat().st_size if mine.exists() else None) == before
                assert not (friend.STOCK / "Data" / "old mod.esp").exists() and (stand_in / KEYS).exists()
                # Steam moves on, and the depot files are deleted: this PC doesn't need them any more
                fill(stand_in, {"Data/Skyrim.esm": 8})
                (content / "SkyrimSE.exe").unlink()
                friend.LOCK.write_text(json.dumps({"archives": []}))
                status = json.loads(quiet(friend.cmd_status, argparse.Namespace(json=True))[1])
                stage = {s["stage"]: s["ok"] for s in status["stages"]}
                assert stage["steam_depots"] and stage["stock_game"]
                assert [p["ok"] for p in status["prereqs"] if "Skyrim" in p["name"]] == [True]
                # a screenshot is the player's own; a file that the release no longer has goes, also without Steam's files
                fill(friend.STOCK, {"ScreenShot12.png": 5, "old_loader.dll": 6, "Data/ScreenShot1.png": 5})
                status = json.loads(quiet(friend.cmd_status, argparse.Namespace(json=True))[1])
                stage = {s["stage"]: s["ok"] for s in status["stages"]}
                assert stage["steam_depots"] and not stage["stock_game"]
                assert [p["ok"] for p in status["prereqs"] if "Skyrim" in p["name"]] == [True]
                code, out = quiet(friend.cmd_stock_game, None)
                assert code == 0 and "old_loader.dll" in out and "Data/ScreenShot1.png".lower() in out, out
                assert (friend.STOCK / "ScreenShot12.png").exists() and not (friend.STOCK / "old_loader.dll").exists()
                assert friend.check_stock_game()[0] and friend.only_too_much() == []
                # a wrong file is never taken for "only too much"
                fill(friend.STOCK, {"old_loader.dll": 6})
                assert friend.only_too_much() == ["old_loader.dll"]
                (friend.STOCK / "SkyrimSE.exe").write_bytes(exe[::-1])
                assert friend.only_too_much() == []
                (friend.STOCK / "SkyrimSE.exe").write_bytes(exe)
                (friend.STOCK / "old_loader.dll").unlink()
                # but without a complete private copy it does
                (friend.STOCK / "Data" / "Skyrim.esm").unlink()
                status = json.loads(quiet(friend.cmd_status, argparse.Namespace(json=True))[1])
                stage = {s["stage"]: s["ok"] for s in status["stages"]}
                assert not stage["steam_depots"] and not stage["stock_game"]
                assert any(not p["ok"] and "1.7.104" in p["name"] for p in status["prereqs"])
            finally:
                friend.steam_dir, friend.skyrim_dir = old[:2]
                os.environ.pop("LOCALAPPDATA") if old[2] is None else os.environ.update(LOCALAPPDATA=old[2])


def test_directx():
    with tempfile.TemporaryDirectory() as tmp:
        t, root = Path(tmp), os.environ["SystemRoot"]
        try:
            os.environ["SystemRoot"] = tmp
            assert {n.lower() for n in friend.DIRECTX} == {"x3daudio1_7.dll", "xinput1_3.dll", "d3dx9_42.dll"}  # SkyrimSE.exe's imports
            assert friend.directx_missing() == list(friend.DIRECTX)
            fill(t / "System32", {n.lower(): 1 for n in friend.DIRECTX})
            assert friend.directx_missing() == []
        finally:
            os.environ["SystemRoot"] = root
        assert friend.directx_setup(None) == friend.directx_setup(t) == friend.DIRECTX_PAGE
        exe = "steamapps/common/Steamworks Shared/_CommonRedist/DirectX/Jun2010/DXSETUP.exe"
        fill(t, {exe: 1})
        assert Path(friend.directx_setup(t)) == t / exe
    # asked for only when Skyrim is there, which brings the installer: the setup window has two buttons
    old = friend.steam_dir, friend.skyrim_dir, friend.directx_missing
    try:
        friend.directx_missing = lambda: ["d3dx9_42.dll"]
        for game_there, complete, asked in ((False, False, False), (True, False, True), (False, True, True)):
            with pc() as t:
                friend.LOCK.write_text(json.dumps({"archives": []}))
                (t / "game").mkdir()
                friend.steam_dir, friend.skyrim_dir = lambda: t, lambda s: t / "game" if game_there else None
                found = [ok for n, ok, _ in friend.check_prereqs(complete) if n == friend.DIRECTX_ITEM]
                assert found == ([False] if asked else [])
    finally:
        friend.steam_dir, friend.skyrim_dir, friend.directx_missing = old


def adopt(src: Path, **kw):
    return quiet(friend.cmd_adopt, argparse.Namespace(**{"src": str(src), "link": False, "copy": False, **kw}))


def test_adopt():
    data = b"a mod's archive"
    one = {"mo2_name": "X", "archive": "x.7z", "size": len(data), "md5": friend.hashlib.md5(data).hexdigest(), "enabled": True}
    real = os.replace
    for how in ("move", "another drive", "copy", "link"):
        for there in (None, b"half", data):
            with pc() as t:
                friend.LOCK.write_text(json.dumps({"archives": [one]}))
                src = t / "Downloads"
                src.mkdir()
                (src / "x (1).7z").write_bytes(data)
                if there:
                    friend.DL.mkdir(parents=True)
                    (friend.DL / "x.7z").write_bytes(there)

                def other_drive(a, b):
                    if Path(a).parent != Path(b).parent:
                        raise OSError(17, "another drive")
                    assert Path(a).read_bytes() == data and Path(a).suffix == ".part"  # only complete files get the name
                    real(a, b)
                try:
                    if how == "another drive":
                        os.replace = other_drive
                    code, out = adopt(src, copy=how == "copy", link=how == "link")
                finally:
                    os.replace = real
                assert code == 0 and (friend.DL / "x.7z").read_bytes() == data, (how, there, out)
                stays = there == data or how in ("copy", "link")
                assert (src / "x (1).7z").exists() == stays, (how, there)
                assert [p.name for p in friend.DL.iterdir()] == ["x.7z"]


def test_a_copy_that_breaks_off():
    """A cable pulled in the middle: the archive must not be there under its own name, and the next try works."""
    copy2 = friend.shutil.copy2

    def half(a, b):
        Path(b).write_bytes(Path(a).read_bytes()[:3])
        raise OSError("the drive is gone")
    with tempfile.TemporaryDirectory() as tmp:
        src, dest = Path(tmp) / "in.7z", Path(tmp) / "x.7z"
        src.write_bytes(b"complete")
        try:
            friend.shutil.copy2 = half
            friend.bring(src, dest, keep=True)
            raise AssertionError("no error")
        except OSError:
            assert not dest.exists() and src.exists()
        finally:
            friend.shutil.copy2 = copy2
        friend.bring(src, dest, keep=True)
        assert dest.read_bytes() == b"complete" and sorted(p.name for p in Path(tmp).iterdir()) == ["in.7z", "x.7z"]


def test_damaged_downloads():
    """Windows gives a file its full size at the start of a copy, so one that broke off can't be told by its size."""
    good = b"0123456789"
    archives = [{"mo2_name": n, "archive": n, "size": len(good), "md5": friend.hashlib.md5(good).hexdigest(), "enabled": True}
                for n in ("a.7z", "b.7z", "c.7z")]
    with pc(MD5_CACHE=Path("unset")) as t:
        friend.MD5_CACHE = t / ".work" / "md5-cache.json"
        friend.LOCK.write_text(json.dumps({"archives": archives}))
        friend.DL.mkdir(parents=True)
        (friend.DL / "a.7z").write_bytes(good)
        (friend.DL / "b.7z").write_bytes(b"01234" + b"\0" * 5)
        (friend.DL / "her own.7z").write_bytes(b"x")
        assert [x["archive"] for x in friend.missing_downloads()] == ["c.7z"]
        assert friend.remove_damaged_downloads() == ["b.7z"]
        assert [x["archive"] for x in friend.missing_downloads()] == ["b.7z", "c.7z"]
        assert sorted(p.name for p in friend.DL.iterdir()) == ["a.7z", "her own.7z"]
    code = (TOOLS / "friend.py").read_text(encoding="utf-8")
    assert re.search(r'run_skymod\("build"\)\n    if r.returncode != 0:\n        bad = remove_damaged_downloads\(\)', code)


def test_files_next_to_the_game():
    """skymod.py's list of them follows the mods: what a mod no longer brings goes, but nothing that isn't its own."""
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        log = t / "modlist" / "root_files.json"
        fill(t, {"modlist/x": 1, "game/old.dll": 1, "game/both.dll": 1, "game/new.dll": 1, "game/SkyrimSE.exe": 1})
        log.write_text(json.dumps({"skse": ["old.dll", "both.dll"], "other": ["both.dll"]}))
        project, skymod.PROJECT = skymod.PROJECT, t
        try:
            here = lambda: sorted(p.name for p in (t / "game").iterdir())
            quiet(skymod._note_root_files, "skse", ["new.dll"], t / "game", False)   # a build that stops here keeps all
            assert json.loads(log.read_text())["skse"] == ["both.dll", "new.dll", "old.dll"] and len(here()) == 4
            quiet(skymod._note_root_files, "skse", ["new.dll"], t / "game", True)
            assert json.loads(log.read_text()) == {"skse": ["new.dll"], "other": ["both.dll"]}
            assert here() == ["SkyrimSE.exe", "both.dll", "new.dll"]
            before = log.read_text()
            quiet(skymod._note_root_files, "a mod without any", [], t / "game", True)
            assert log.read_text() == before
        finally:
            skymod.PROJECT = project


def test_list_check():
    good = {**stock_list_check.STEAM, "skse64_loader.exe": 4, "imgui.ini": 1, KEYS: 329, "ScreenShot3.png": 9}
    assert len(stock_list_check.STEAM) == 46
    for depot in friend.DEPOTS:
        for name, (size, _) in depot["files"].items():
            assert stock_list_check.STEAM[name] == size
    assert all(stock_list_check.STEAM[n] == size for n, size in friend.DATA_1_7_104.items())
    cases = {None: good, "Host only.esp": {**good, "Data/Host only.esp": 1}, "Skyrim.esm": {**good, "Data/Skyrim.esm": 8},
             "SkyrimSELauncher.exe": {**good, "SkyrimSELauncher.exe": 4724064}, "tbb.dll": {**good, "tbb.dll": 5},
             "High.ini": {n: s for n, s in good.items() if n != "High.ini"}}
    with tempfile.TemporaryDirectory() as tmp:
        for wrong, files in cases.items():
            info = Path(tmp) / "kit-info.json"
            info.write_text(json.dumps({"root_files": ["skse64_loader.exe"], "stock_game_files": files}), encoding="utf-8-sig")
            code, out = quiet(stock_list_check.main, [str(info)])
            assert code == (1 if wrong else 0) and (not wrong or wrong in out and "1 difference(s)" in out), (wrong, out)
    kit = (TOOLS / "make-friend-kit.ps1").read_text(encoding="utf-8-sig")
    assert re.search(r'stock_list_check\.py"\) "\$kd\\kit-info\.json"\r?\nif \(\$LASTEXITCODE -ne 0\) \{ throw', kit), "called, and it stops the build"


def test_both_noise_lists_agree():
    """make-friend-kit.ps1 leaves the same names out of the list as friend.py ignores."""
    text = (TOOLS / "make-friend-kit.ps1").read_text(encoding="utf-8-sig")
    names = re.findall(r'"([^"]+)"', re.search(r'\$n -in ((?:"[^"]+"(?:, )?)+)', text).group(1))
    shots = re.search(r"\$shot = \$rel -match '\^(.+)\$'", text).group(1)
    assert f'fullmatch(r"{shots}"' in (TOOLS / "friend.py").read_text(encoding="utf-8") and "-or $shot" in text
    assert KEYS.lower() in names and all(friend.stock_noise(n) for n in names)
    code = (TOOLS / "friend.py").read_text(encoding="utf-8")
    assert set(names) == set(re.findall(r'"([^"]+)"', re.search(r"name in \(([^)]+)\)", code).group(1)))


def powershell(script: str) -> str:
    env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    r = subprocess.run(["powershell.exe", "-NoProfile", "-Command", "-"], input=f"$ErrorActionPreference = 'Stop'\n{script}\n\n",
                       capture_output=True, text=True, env=env)
    assert not r.stderr, r.stderr
    return r.stdout


def test_game_folders():
    """Mod Organizer can't show the game its plugin list in a folder that isn't there: the launcher makes both."""
    code = (TOOLS / "launcher.ps1").read_text(encoding="utf-8-sig")
    assert code.index("try { Initialize-GameFolders ([Environment]::GetFolderPath('LocalApplicationData')) "
                      "([Environment]::GetFolderPath('MyDocuments')) }") < code.index("Start-Process -FilePath $Mo2")
    function = re.search(r"^function Initialize-GameFolders.*?^}", code, re.S | re.M).group(0)
    with tempfile.TemporaryDirectory(prefix="Skyrim [co-op] ") as tmp:
        t = Path(tmp)
        for _ in range(2):   # the second time they are there, with a file that must stay
            powershell(f"{function}\nInitialize-GameFolders '{t / 'Local'}' '{t / 'OneDrive' / 'Documents'}'")
            made = [t / "Local" / "Skyrim Special Edition", t / "OneDrive" / "Documents" / "My Games" / "Skyrim Special Edition"]
            assert all(d.is_dir() for d in made)
            fill(made[0], {"Plugins.txt": 3})
        assert (made[0] / "Plugins.txt").stat().st_size == 3


def test_game_path():
    """The launcher's own function, in Windows PowerShell, on a registry key of this test."""
    code = (TOOLS / "launcher.ps1").read_text(encoding="utf-8-sig")
    assert "Set-GamePath $GamePathKey $SkyrimExe" in code
    function = re.search(r"^function Set-GamePath.*?^}", code, re.S | re.M).group(0)
    top = rf"Software\SkyrimCoopTest{os.getpid()}"
    key = top + r"\TiltedEvolution\Skyrim Special Edition"

    def run(exe: Path):
        powershell(f"{function}\nSet-GamePath 'HKCU:\\{key}' '{exe}'")

    def values():
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return {n: v for n, v, _ in (winreg.EnumValue(k, i) for i in range(winreg.QueryInfoKey(k)[1]))}
    try:
        with tempfile.TemporaryDirectory(prefix="Skyrim [co-op] ") as tmp:
            exe = Path(tmp) / "Stock Game" / "SkyrimSE.exe"
            try:
                run(exe)  # not installed yet: nothing may be written
                raise AssertionError(values())
            except FileNotFoundError:
                pass
            fill(exe.parent, {exe.name: 1})
            right = {"TitlePath": str(exe.parent), "TitleExe": str(exe)}
            run(exe)
            assert values() == right
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_WRITE) as k:
                winreg.SetValueEx(k, "TitlePath", 0, winreg.REG_SZ, r"D:\Old")
                winreg.SetValueEx(k, "TitleExe", 0, winreg.REG_SZ, str(exe).upper())  # the same file
                winreg.SetValueEx(k, "Other", 0, winreg.REG_SZ, "stays")
                winreg.CreateKey(k, "Sub")
            run(exe)
            assert values() == {"TitlePath": str(exe.parent), "TitleExe": str(exe).upper(), "Other": "stays"}
            winreg.OpenKey(winreg.HKEY_CURRENT_USER, key + r"\Sub").Close()
    finally:
        for sub in (key + r"\Sub", key, top + r"\TiltedEvolution", top):
            with contextlib.suppress(OSError):
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)


def body_meshes(does: str, old_log: str = "") -> tuple[str, str, float]:
    """bodyslide.run() with a Mod Organizer that does this (Python code; LOG is the build's log) -> its answer or complaint, what is there when
    it returns, how long it took."""
    from skylib import bodyslide
    both = "start\\n" + "".join(f"{b['group']} exit 0\\n" for b in bodyslide.BUILDS)
    started, real = [], subprocess.Popen
    with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as after:
        t = Path(tmp)
        log, out = t / "work" / "bodyslide_run.log", t / "mods" / bodyslide.OUTPUT_MOD
        log.parent.mkdir()
        if old_log:
            log.write_text(old_log.replace("BOTH", both.replace("\\n", "\n")))
        code = f"import pathlib, subprocess, sys, time; LOG, OUT, BOTH = pathlib.Path({str(log)!r}), pathlib.Path({str(out)!r}), '{both}'\n{does}"
        swaps = {"write_config": lambda i: t, "write_groups": lambda i, d: {}, "START_WAIT": 3, "GONE_WAIT": 1.5, "BUILD_WAIT": 6}
        for name, value in swaps.items():
            after.callback(setattr, bodyslide, name, getattr(bodyslide, name))
            setattr(bodyslide, name, value)
        after.callback(setattr, subprocess, "Popen", real)
        subprocess.Popen = lambda command, **k: started.append(real([sys.executable, "-I", "-c", code])) or started[-1]
        begin = time.time()
        try:
            said = str(bodyslide.run(argparse.Namespace(mods_dir=t / "mods", game_path=t, root=t, profile="Coop"), log.parent, log=lambda s: None)[0])
        except RuntimeError as e:
            said = str(e)
        took, there = time.time() - begin, ",".join(sorted(p.name for p in out.iterdir()))
        for x in started:
            x.kill()
            x.wait()
    return said, there, took


def test_body_meshes_never_wait_for_ever():
    # Mod Organizer shows "Cannot start cmd.exe" and stays: seen in a real installation, which then waited for hours
    said, _, took = body_meshes("time.sleep(60)")
    assert said == "Mod Organizer did not start BodySlide" and 3 <= took < 6, (said, took)
    # It ends without a build, and the log of the last good build is still there
    said, _, took = body_meshes("pass", old_log="BOTH")
    assert said == "Mod Organizer did not start BodySlide" and took < 5, (said, took)
    # BodySlide itself shows a message and stays
    said, _, took = body_meshes("LOG.write_text('start\\n'); time.sleep(60)")
    assert said.startswith("BodySlide did not finish within") and 6 <= took < 9, (said, took)
    # A good build: only when Mod Organizer has ended too, because it writes the mod list then
    said, there, _ = body_meshes("LOG.write_text(BOTH); time.sleep(1); (OUT / 'body.nif').write_text('x'); (OUT / 'body.tri').write_text('x')")
    assert (said, there) == ("2", "body.nif,body.tri,meta.ini"), (said, there)
    # A Mod Organizer that was open already does the build, so this one ends at once
    later = "import time, pathlib; time.sleep(1); pathlib.Path(sys.argv[1]).write_text(sys.argv[2])".replace("import time", "import sys, time")
    said, there, _ = body_meshes(f"subprocess.Popen([sys.executable, '-I', '-c', {later!r}, str(LOG), BOTH])")
    assert said == "0" and there == "meta.ini", (said, there)
    # The page "Something went wrong" shows friend.py's last line: it says what to do
    assert "read it and close it, then try again" in (TOOLS / "friend.py").read_text(encoding="utf-8")


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok   {name}")
