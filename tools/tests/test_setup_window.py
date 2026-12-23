"""The setup window with update.ps1 and friend.py behind it, on a pretend PC: the first page, the downloads and "I already
have the files". This test plays the person and the browser.

  python -I tools/tests/test_setup_window.py [--shots DIR] [test ...]     (Windows; about 8 minutes; --shots keeps the pictures)

The windows run on a desktop of their own that nobody sees. Everything else is in a temporary folder: the real Downloads and
Steam are not used, no page is opened, nothing is installed, and Nexus is a stand-in on this PC. In the registry the scripts
get a key of the test's own, which is deleted after each one. Most tests run the window with update.ps1 without its main
part. The ones with a "Published" release start where a person does, with the setup file: they sign a small release with a
key of their own, and only the big steps (Mod Organizer, the copy of the game, installing) are pretended."""
from __future__ import annotations

import argparse
import base64
import contextlib
import ctypes
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import winreg
import zipfile
from ctypes import wintypes as w
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent
sys.path[:0] = [str(TOOLS), str(HERE)]
from test_pc_and_downloads import entry, nexus_stand_in, web  # noqa: E402

REG_KEY = rf"Software\SkyrimCoopTest{os.getpid()}"
PS = os.path.join(os.environ["WINDIR"], "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
MAIN = r'''# ------------------------------------------------------------------ main (of the test)
try {
    $script:State = Get-State
    $script:Python = $env:SIM_PYTHON
    Set-Stage 'release' 'current' 'pretend release'
    Set-Stage 'prereqs' 'current' 'Checking Python, 7-Zip and Visual C++'
    Show-FirstPage
    Set-Stage 'downloads' 'current' 'Mod downloads'
    Ensure-Downloads
    Set-Stage 'downloads' 'done'
    Finish 0 'pretend end'
} catch {
    Say "FAILED: $($_.Exception.Message) at line $($_.InvocationInfo.ScriptLineNumber): $($_.InvocationInfo.Line)"
    Finish 1 "FAILED: $($_.Exception.Message)"
}
'''
SIM_FRIEND = '''
_SIM = json.loads(Path(os.environ["SIM"]).read_text(encoding="utf-8"))
_game = Path(_SIM["steam"]) / "steamapps" / "common" / "Skyrim Special Edition"
steam_dir = lambda: Path(_SIM["steam"]) if _SIM["steam_there"] else None
skyrim_dir = lambda s: _game if s else None
DATA_1_7_104 = {"Data/Skyrim.esm": 7}
free_space = lambda p: _SIM["free"]
folder_check = lambda game: ("ok", "C:\\\\Games\\\\SkyrimCoop", False)
disk_need = lambda game: (82e9, 0)
pccheck.script_policy = lambda: _SIM["policy"]
pccheck.smart_app_control = lambda: _SIM["sac"]
pccheck.steam_language = lambda m: _SIM["language"]
if _SIM["slow"]:
    _copy = copy_checked
    copy_checked = lambda *a: (time.sleep(_SIM["slow"]), _copy(*a))[1]
if _SIM["busy"]:       # a pickup that takes long; the test sees when one has started
    _adopt = cmd_adopt
    cmd_adopt = lambda a: (Path(os.environ["SIM"]).with_name("busy").touch(), time.sleep(_SIM["busy"]), _adopt(a))[2]
if _SIM["full"]:
    def bring(*a, **k):
        raise OSError(errno.ENOSPC, "No space left on device")
if _SIM["in_use"]:
    def md5(p):
        raise PermissionError(13, "used by another process")

'''
# The rest of the way, for a Published release: what the person has to do can be switched, the big steps only leave a file
SIM_STEPS = '''
def _leave(p):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x")
    return 0
def _installed(a):
    print("BodySlide body meshes already match", flush=True)
    time.sleep(_SIM.get("slow_install", 0))
    save_state(installed_kit=kit_info()["kit_id"], verified_kit=None, identical=None)
    return 0
def _verified(a):
    save_state(verified_kit=kit_info()["kit_id"], identical=True)
    return 0
if _SIM.get("no7z"):
    bld.find_7z = lambda: None
vcredist_version = lambda: None if _SIM.get("novc") else (14, 44)
directx_missing = lambda: []
_checks = check_prereqs
check_prereqs = lambda *a: [(n, ok or n in ("Kit folder location", "Disk space"), d) for n, ok, d in _checks(*a)]    # the test's folder has a long path
check_depots = lambda: [(d, True, "here") for d in DEPOTS]
check_stock_game = lambda: ((STOCK / "SkyrimSE.exe").exists(), "not built")
only_too_much = lambda: []
check_mo2 = lambda: ((MO2 / "ModOrganizer.exe").exists(), "not installed")
cmd_mo2, cmd_stock_game = lambda a: _leave(MO2 / "ModOrganizer.exe"), lambda a: _leave(STOCK / "SkyrimSE.exe")
cmd_prune, cmd_install, cmd_verify = lambda a: 0, _installed, _verified

'''
u, k = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
u.CreateDesktopW.restype = w.HANDLE
u.CreateDesktopW.argtypes = [w.LPCWSTR, w.LPCWSTR, ctypes.c_void_p, w.DWORD, w.DWORD, ctypes.c_void_p]
u.SetThreadDesktop.argtypes = [w.HANDLE]
EACH = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
u.EnumDesktopWindows.argtypes = [w.HANDLE, EACH, w.LPARAM]
u.EnumChildWindows.argtypes = [w.HWND, EACH, w.LPARAM]
u.SendMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, ctypes.c_void_p]
k.TerminateProcess.argtypes = [w.HANDLE, w.UINT]
k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
k.GetExitCodeProcess.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]


class Startup(ctypes.Structure):
    _fields_ = [("cb", w.DWORD), ("r", w.LPWSTR), ("desktop", w.LPWSTR), ("title", w.LPWSTR), *[(n, w.DWORD) for n in ("x", "y", "cx", "cy", "ccx", "ccy", "fill", "flags")],
                ("show", w.WORD), ("cb2", w.WORD), ("p2", ctypes.c_void_p), ("i", w.HANDLE), ("o", w.HANDLE), ("e", w.HANDLE)]


class Process(ctypes.Structure):
    _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE), ("pid", w.DWORD), ("tid", w.DWORD)]


def owner(h) -> int:
    pid = w.DWORD()
    u.GetWindowThreadProcessId(h, ctypes.byref(pid))
    return pid.value


class Window:
    """One run of the setup window on the hidden desktop."""

    def __init__(self, kit: Path, env: dict, mode: str = "Install"):
        self.kit = kit
        self.start(f'"{PS}" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "{kit}\\tools\\friend-setup-window.ps1" -Mode {mode}', env, kit)

    def start(self, command: str, env: dict, folder: Path) -> None:
        si, self.p = Startup(), Process()
        si.cb, si.desktop = ctypes.sizeof(si), "winsta0\\" + DESKTOP
        block = ctypes.create_unicode_buffer("".join(f"{a}={b}\0" for a, b in sorted(env.items(), key=lambda x: x[0].upper())) + "\0")
        assert k.CreateProcessW(None, ctypes.create_unicode_buffer(command), None, None, False, 0x08000000 | 0x400, block, str(folder), ctypes.byref(si),
                                ctypes.byref(self.p)), ctypes.get_last_error()

    def mine(self, h) -> bool:
        return owner(h) == self.p.pid

    def texts(self) -> list[tuple[int, str]]:
        tops, out = [], []

        def top(h, _):
            if u.IsWindowVisible(h) and self.mine(h):
                tops.append(h)
            return True

        def child(h, _):
            if u.IsWindowVisible(h):
                b = ctypes.create_unicode_buffer(4000)
                u.SendMessageW(h, 0x0D, 4000, b)
                out.append((h, b.value))
            return True
        u.EnumDesktopWindows(desk, EACH(top), 0)
        for h in tops:
            u.EnumChildWindows(h, EACH(child), 0)
        self.tops = tops
        return out

    def button(self, name: str):
        return next((h for h, s in self.texts() if s == name), None)

    def enabled(self, name: str) -> bool:
        h = self.button(name)
        return bool(h and u.IsWindowEnabled(h))

    def click(self, name: str) -> None:
        until(lambda: self.enabled(name), f"button {name}", self)
        u.PostMessageW(self.button(name), 0xF5, 0, 0)

    def type(self, old: str, new: str) -> None:
        """Into the text box that has this text now."""
        u.SendMessageW(self.button(old), 0x0C, 0, ctypes.create_unicode_buffer(new))

    def see(self, part: str, wait: float = 60) -> str:
        return until(lambda: next((s for _, s in self.texts() if part in s), None), f"text {part!r}", self, wait)

    def close(self) -> None:
        self.texts()
        for h in self.tops:
            u.PostMessageW(h, 0x10, 0, 0)

    def exit_code(self, wait: float = 30) -> int:
        assert k.WaitForSingleObject(self.p.process, int(wait * 1000)) == 0, "the window is still open"
        code = w.DWORD()
        k.GetExitCodeProcess(self.p.process, ctypes.byref(code))
        return code.value

    def kill(self) -> None:
        if k.WaitForSingleObject(self.p.process, 0) != 0:
            subprocess.run(["taskkill", "/PID", str(self.p.pid), "/T", "/F"], capture_output=True)   # this window and what it started

    def events(self) -> list[dict]:
        files = sorted((self.kit / ".work" / "setup-window").glob("events-*.jsonl"))
        return [json.loads(line) for line in files[-1].read_text(encoding="utf-8").splitlines()] if files else []

    def states(self) -> dict:
        """archive -> what the window was told about it last."""
        out = {}
        for e in self.events():
            if e["t"] == "dl":
                out[e["archive"]] = e["state"]
        return out


class SetupFile(Window):
    """A double click on SkyrimCoop-Setup.cmd: every window that comes from then on belongs to it."""

    def __init__(self, here: "Published", **env):
        self.kit, self.seen = here.default, set()
        self.before = set(self.all())
        self.start(f'cmd.exe /c ""{here.file}""', {**here.env, **env}, here.file.parent)

    @staticmethod
    def all() -> list[int]:
        out = []
        u.EnumDesktopWindows(desk, EACH(lambda h, _: out.append(h) or True), 0)
        return out

    def mine(self, h) -> bool:
        if h in self.before:
            return False
        self.seen.add(owner(h))
        return True

    def kill(self) -> None:
        for pid in {self.p.pid, *self.seen} - {0, os.getpid()}:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)


def until(f, what: str, window: Window, wait: float = 60):
    end = time.time() + wait
    while time.time() < end:
        r = f()
        if r:
            return r
        time.sleep(0.2)
    raise AssertionError(f"never came: {what}\nshown: {[s for _, s in window.texts() if s][:60]}\nlast events: {window.events()[-6:]}")


def mods() -> tuple[list[dict], dict[str, bytes]]:
    names = ["SkyUI", "SMIM SE", "Base Object Swapper", "CBBE", "Unofficial Skyrim Patch", "Lux", "RaceMenu", "TrueHUD", "Precision", "Skyrim Landscape and Water Fixes",
             "Majestic Mountains", "Ordinator"]
    list_, data = [], {}
    for i, n in enumerate(names):
        body = (n.encode() * 9000)[:3000 + 900 * i]
        x = entry(f"{n}-{1000 + i}-1-{i}-17780208{i:02}.7z", body, 1000 + i, 5000 + i)
        x["mo2_name"] = n
        list_.append(x)
        data[n] = body
    list_[3]["adult"] = True
    return list_, data


def swap(text: str, *pairs) -> str:
    """The stand-ins of a test. What one of them is for has to be there: otherwise the real thing would be used."""
    for old, new, count in pairs:
        assert text.count(old) == count, (old, text.count(old))
        text = text.replace(old, new)
    return text


# setup.ps1 and update.ps1 note the install folder in the registry: never in the real key
REGISTRY = ("'HKCU:\\Software\\SkyrimCoop'", f"'HKCU:\\{REG_KEY}'", 1)


def remembered() -> str | None:
    """The install folder in the test's own registry key."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_KEY) as h:
            return winreg.QueryValueEx(h, "InstallDir")[0]
    except OSError:
        return None


def write_kit(kit: Path, list_: list[dict], updater: str, sim: str, kit_id: str = "k") -> None:
    (kit / "tools").mkdir(parents=True)
    shutil.copytree(TOOLS / "skylib", kit / "tools" / "skylib", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy2(TOOLS / "friend-setup-window.ps1", kit / "tools")
    (kit / "tools" / "update.ps1").write_bytes(updater.encode("ascii"))
    end = 'if __name__ == "__main__":'
    (kit / "tools" / "friend.py").write_text(swap((TOOLS / "friend.py").read_text(encoding="utf-8"), (end, sim + end, 1)), encoding="utf-8")
    (kit / "modlist").mkdir()
    (kit / "modlist" / "downloads.lock.json").write_text(json.dumps({"archives": list_}))
    (kit / "kit").mkdir()
    (kit / "kit" / "kit-info.json").write_text(json.dumps({"kit_id": kit_id, "host_fingerprint": "f", "root_files": [], "stock_game_files": {"SkyrimSE.exe": 5}}))


def build(t: Path, list_: list[dict], **sim) -> tuple[Path, dict]:
    kit = t / "kit folder"
    head, mark, _ = (TOOLS / "update.ps1").read_bytes().decode("ascii").partition("# ------------------------------------------------------------------ main\r\n")
    assert mark
    write_kit(kit, list_, swap(head, REGISTRY) + MAIN, SIM_FRIEND)
    return kit, stand_in_pc(t, **sim)


def stand_in_pc(t: Path, **sim) -> dict:
    """Steam, Downloads and what friend.py is told about this PC. Returns the environment for the window."""
    game = t / "steam" / "steamapps" / "common" / "Skyrim Special Edition"
    (game / "Data").mkdir(parents=True)
    (game / "Data" / "Skyrim.esm").write_bytes(b"x" * 7)
    (game / "Data" / "Skyrim - Voices_en0.bsa").write_bytes(b"x")
    for d in ("Downloads", "local"):
        (t / d).mkdir()
    env = {a: b for a, b in os.environ.items() if a.upper() not in ("PSMODULEPATH", "ONEDRIVE", "ONEDRIVECONSUMER", "ONEDRIVECOMMERCIAL")}
    env |= {"SIM": str(t / "sim.json"), "SIM_PYTHON": sys.executable, "SKYCOOP_NO_BROWSER": "1", "SKYCOOP_NO_INSTALLS": "1", "SKYCOOP_DOWNLOADS_DIR": str(t / "Downloads"),
            "SKYCOOP_QUIET_SECONDS": "12", "SKYCOOP_NEXUS_API": "http://127.0.0.1:9/", "LOCALAPPDATA": str(t / "local"), "TEMP": str(t / "local"), "TMP": str(t / "local"),
            "SKYCOOP_SHOT_DIR": str(t / "shots")}
    set_sim(env, steam=str(t / "steam"), **{"steam_there": True, "free": 300e9, "policy": None, "sac": "off", "language": "english", "slow": 0, "busy": 0, "full": False, "in_use": False, **sim})
    return env


def set_sim(env: dict, **values) -> None:
    p = Path(env["SIM"])
    p.write_text(json.dumps({**(json.loads(p.read_text()) if p.exists() else {}), **values}))


class Published:
    """A signed release on a web server of this PC, and the setup file for it, as make-friend-kit.ps1 makes it. The key, the
    default folder and the desktop are the test's own. winget and Python are only there if the test says so."""

    def __init__(self, t: Path, notes: str = "New: a first page.", python: bool = True, winget: bool = False, **sim):
        self.t, self.list, self.data = t, *mods()
        self.id = "20261224-1200-aaaaaaaaaaaa"
        self.default, self.file, self.desktop, self.bin = t / "Games" / "SkyrimCoop", t / "web" / "SkyrimCoop-Setup.cmd", t / "Desktop", t / "bin"
        for d in (self.file.parent, self.desktop, self.bin):
            d.mkdir()
        updater = swap((TOOLS / "update.ps1").read_bytes().decode("ascii"), REGISTRY, ("[Environment]::GetFolderPath('Desktop')", "$env:SIM_DESKTOP", 2),
                       ("\"$env:ProgramFiles\\Python3*\\python.exe\", 'C:\\Python3*\\python.exe'", "'Q:\\nothing'", 1))
        rel = t / "release"
        write_kit(rel, self.list, updater, SIM_FRIEND + SIM_STEPS, self.id)
        shutil.copy2(TOOLS / "Update.cmd", rel)
        (rel / "kit" / "update-pubkey.xml").write_text(self.sign(b"")[0])
        (rel / "kit" / "update-source.json").write_text(json.dumps({"github": "nobody/nothing", "branch": "main"}))
        files = {p.relative_to(rel).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in rel.rglob("*") if p.is_file()}
        said = json.dumps({"format": 1, "release": self.id, "built": "2026-12-24T12:00:00", "host_fingerprint": "f", "notes": notes, "files": files}).encode()
        (rel / "release.json").write_bytes(said)
        (rel / "release.sig").write_text(self.sign(said)[1])
        body = io.BytesIO()
        with zipfile.ZipFile(body, "w") as z:
            for p in rel.rglob("*"):
                if p.is_file():
                    z.write(p, "Skyrim-Co-op-main/" + p.relative_to(rel).as_posix())
        self.zip = body.getvalue()
        kit = (TOOLS / "make-friend-kit.ps1").read_text(encoding="utf-8")
        header = [line.strip().rstrip(",")[1:-1] for line in re.search(r"\$header = @\(\n(.*?)\n\s*\) -join", kit, re.S).group(1).split("\n")]
        assert header[0].startswith("<#") and header[-1] == "#>"
        self.setup = "\n".join(header) + "\n" + swap((TOOLS / "setup.ps1").read_text(encoding="ascii"), REGISTRY, ("'C:\\Games\\SkyrimCoop'", f"'{self.default}'", 1),
            ("__REPO__", "nobody/nothing", 1), ("__BRANCH__", "main", 1), ("__PUBKEY__", self.sign(b"")[0], 1))
        self.write_setup()
        self.env = stand_in_pc(t, **sim) | {"SIM_DESKTOP": str(self.desktop)}
        system = Path(os.environ["SystemRoot"]) / "System32"
        places = [self.bin, system, system / "WindowsPowerShell" / "v1.0"] + ([Path(sys.executable).parent] if python else [])
        self.env = {a: b for a, b in self.env.items() if a.upper() != "PATH"} | {"PATH": ";".join(map(str, places))}
        if winget:
            self.add_winget()

    def add_winget(self) -> None:
        """A winget that only notes what it was asked for, and brings what the test put into "after"."""
        (self.bin / "winget.cmd").write_text('@echo %*>>"%~dp0asked.txt"\n@if exist "%SIM%.after" copy /y "%SIM%.after" "%SIM%" >nul\n')
        del self.env["SKYCOOP_NO_INSTALLS"]

    def write_setup(self, *pairs) -> None:
        self.file.write_bytes(swap(self.setup, *pairs).replace("\n", "\r\n").encode("ascii"))

    def sign(self, data: bytes) -> tuple[str, str]:
        """(public key, signature). One key for all tests, made here."""
        r = subprocess.run([PS, "-NoProfile", "-Command", "$rsa = New-Object Security.Cryptography.RSACryptoServiceProvider 2048; $rsa.PersistKeyInCsp = $false; "
            "if ($env:TEST_KEY) { $rsa.FromXmlString($env:TEST_KEY) }; $rsa.ToXmlString($true); $rsa.ToXmlString($false); [Convert]::ToBase64String($rsa.SignData("
            "[Convert]::FromBase64String([Console]::In.ReadToEnd()), [Security.Cryptography.HashAlgorithmName]::SHA256, [Security.Cryptography.RSASignaturePadding]::Pkcs1))"],
            input=base64.b64encode(data).decode(), capture_output=True, text=True, env={a: b for a, b in os.environ.items() if a.upper() != "PSMODULEPATH"} | KEY)
        private, public, signature = r.stdout.split()
        KEY["TEST_KEY"] = private
        return public, signature

    @contextlib.contextmanager
    def online(self):
        with web(lambda path, body: self.zip) as (url, self.asked):
            self.env["SKYCOOP_SOURCE_URL"] = url + "/release.zip"
            yield self

    def download(self, *entries) -> None:
        for x in entries:
            (self.t / "Downloads" / x["archive"]).write_bytes(self.data[x["mo2_name"]])


KEY: dict[str, str] = {}


def test_first_page(t: Path):
    list_, data = mods()
    kit, env = build(t, list_, free=30e9, sac="on", policy="AllSigned", steam_there=False)
    win = Window(kit, env)
    try:
        win.see("Before we start: this PC")
        win.see("Please do the orange points first")
        assert not win.enabled("Start") and win.enabled("Check again") and win.enabled("Get Steam")
        ask = next(e for e in win.events() if e["t"] == "ask")
        assert ask["kind"] == "pc" and [c["id"] for c in ask["checks"] if c["stop"]] == ["space", "skyrim"], ask
        set_sim(env, steam_there=True)
        voices = t / "steam/steamapps/common/Skyrim Special Edition/Data/Skyrim - Voices_en0.bsa"
        voices.unlink()
        set_sim(env, language="german")
        win.click("Check again")
        win.see("It is German now.")
        assert not win.enabled("Start")
        voices.write_bytes(b"x")
        set_sim(env, free=300e9, policy=None, language="english")
        win.click("Check again")
        until(lambda: win.enabled("Start"), "Start", win)
        win.see("From Nexus Mods: 12 files")
        assert not win.button("Get Steam")
        assert remembered() is None
        win.click("Start")
        win.see("Your turn: mod files from Nexus")
        assert remembered() == str(kit), "the updater noted its folder somewhere else"
        win.click("Stop for now")
        win.see("Paused: waiting for you")
        # started once: the page doesn't come again
        win.click("Continue now")
        win.see("Your turn: mod files from Nexus")
        assert not [e for e in win.events() if e.get("kind") == "pc"]
        win.close()
        assert win.exit_code() == 2
    finally:
        win.kill()


def test_stop_on_the_first_page(t: Path):
    kit, env = build(t, mods()[0])
    win = Window(kit, env)
    try:
        win.click("Stop for now")
        win.see("Nothing big has started yet")
        win.click("Close")
        assert win.exit_code() == 2 and not (kit / "MO2").exists()
    finally:
        win.kill()


def test_downloads(t: Path):
    list_, data = mods()
    name = {x["mo2_name"]: x["archive"] for x in list_}
    pages = {x["nexus"]["mod"]: ("published", False) for x in list_} | {1002: ("hidden", False)}      # Base Object Swapper is gone
    files = {x["nexus"]["file"]: (x["nexus"]["mod"], "MAIN") for x in list_}
    down = t / "Downloads"
    with web(nexus_stand_in(pages, files)) as (url, _):
        kit, env = build(t, list_)
        env["SKYCOOP_NEXUS_API"] = url
        stick = t / "my stick"
        (stick / "old mods" / "more").mkdir(parents=True)
        for n in ("Precision", "RaceMenu", "TrueHUD"):
            (stick / "old mods" / "more" / name[n]).write_bytes(data[n])
        (stick / "Lux-1005-0-9-1700000000.7z").write_bytes(b"an older Lux")
        (stick / "holiday.zip").write_bytes(b"pictures")
        env["SKYCOOP_PICK_FOLDER"] = str(stick)
        (down / name["SkyUI"]).write_bytes(data["SkyUI"])                # already there before: not asked for
        win = Window(kit, env)
        try:
            win.click("Start")
            ask = until(lambda: next((e for e in win.events() if e.get("kind") == "downloads"), None), "downloads", win)
            assert [i["mod"] for i in ask["items"]] == [x["mo2_name"] for x in list_ if x["mo2_name"] != "SkyUI"]      # the small ones first
            until(lambda: len(win.states()) == 4, "four pages", win)
            assert all(v == "opened" for v in win.states().values())
            win.see("Marked as adult on Nexus: CBBE")
            # A download starts: the next page opens before it is finished
            (down / (name["SMIM SE"] + ".crdownload")).write_bytes(b"x" * 10)
            until(lambda: len(win.states()) >= 5, "a fifth page", win)       # or two at once: on a busy PC Nexus has been asked by now
            assert not (kit / "MO2/downloads" / name["SMIM SE"]).exists()
            win.see("1 downloading")
            # Another version arrives, and one that stopped too early
            (down / "CBBE-1003-0-9-1700000000.7z").write_bytes(b"older")
            (down / name["Unofficial Skyrim Patch"]).write_bytes(b"half")
            win.see("is another version", 40)
            win.see("the download stopped too early", 40)
            win.see("No longer on Nexus: Base Object Swapper", 60)       # its page brought nothing: Nexus was asked
            info = [e for e in win.events() if e["t"] == "dlinfo"][-1]
            assert {i["archive"]: i["state"] for i in info["items"]} | {name["SMIM SE"]: "loading"} == {
                name["SMIM SE"]: "loading", name["CBBE"]: "version", name["Unofficial Skyrim Patch"]: "incomplete", name["Base Object Swapper"]: "gone"}, info
            # the browser finished it
            (down / (name["SMIM SE"] + ".crdownload")).unlink()
            (down / name["SMIM SE"]).write_bytes(data["SMIM SE"])
            until(lambda: win.states().get(name["SMIM SE"]) == "done", "SMIM", win)
            # My own files
            win.click("I already have the files")
            win.see("3 files matched: 3 copied", 60)
            shown = win.see("Your own files:", 30)
            assert "2 files did not match; 1 of them looks like another version or a broken copy (Lux)" in shown, shown
            assert sorted(p.name for p in stick.rglob("*") if p.is_file()) == sorted([name["Precision"], name["RaceMenu"], name["TrueHUD"], "Lux-1005-0-9-1700000000.7z", "holiday.zip"])
            assert win.enabled("Open all") and win.enabled("I already have the files")
            # Nothing moves any more
            shown = win.see("Nothing has arrived in", 60)
            assert f"Nothing has arrived in {down} for a minute." in shown and "If your browser saves somewhere else" in shown, shown
            assert f"They are picked up from {down}" in win.see("Your turn: Nexus downloads.")
            win.click("Reopen pages")
            for x in list_:
                p = down / x["archive"]
                p.write_bytes(data[x["mo2_name"]])
            win.see("All done", 60)
            assert all((kit / "MO2/downloads" / x["archive"]).read_bytes() == data[x["mo2_name"]] for x in list_)
            assert (down / "CBBE-1003-0-9-1700000000.7z").exists()       # what isn't ours stays
            win.close()
            assert win.exit_code() == 0
            assert not (kit / ".work/setup-window/window-errors.log").exists()
        finally:
            win.kill()


def test_good_files_that_cannot_be_taken(t: Path):
    """No room on the drive, or another program has the file open: nobody is told to download good files again."""
    list_, data = mods()
    kit, env = build(t, list_)
    down = t / "Downloads"
    first = [x["archive"] for x in list_[:4]]
    shown = lambda: next((e for e in reversed(win.events()) if e["t"] == "dlinfo"), {"items": [], "notes": []})
    held = lambda: sorted(i["archive"] for i in shown()["items"] if i["state"] == "held")
    win = Window(kit, env)
    try:
        win.click("Start")
        until(lambda: len(win.states()) == 4, "four pages", win)
        set_sim(env, full=True)
        for x in list_[:2]:
            (down / x["archive"]).write_bytes(data[x["mo2_name"]])
        win.see("There is no room left on")
        until(lambda: held() == sorted(first[:2]), "both are held", win)
        time.sleep(25)                                    # past the 10 seconds a young file gets, and the 12 of a quiet page
        assert held() == sorted(first[:2]) and len(shown()["items"]) == 2 and len(win.states()) == 4      # and no more pages now
        assert not [n for n in shown()["notes"] if "Slow download" in n or "once more" in n], shown()
        set_sim(env, full=False, in_use=True)
        win.see("another program still has it open: SkyUI, SMIM SE", 40)
        until(lambda: len(win.states()) > 4, "more pages: these two need no click", win)
        set_sim(env, in_use=False)
        until(lambda: [win.states().get(n) for n in first[:2]] == ["done", "done"], "both are taken", win)
        assert not [e for e in win.events() if e["t"] == "dlinfo" for i in e["items"] if i["state"] in ("damaged", "version", "incomplete")]
        win.click("Stop for now")
        win.see("Paused: waiting for you")
        win.close()
        assert win.exit_code() == 2 and not (kit / ".work/setup-window/window-errors.log").exists()
    finally:
        win.kill()


def test_two_clicks_while_busy(t: Path):
    """The updater moves a big file, and the person clicks twice: both count."""
    list_, data = mods()
    kit, env = build(t, list_)
    stick = t / "stick"
    stick.mkdir()
    (stick / list_[7]["archive"]).write_bytes(data["TrueHUD"])
    env["SKYCOOP_PICK_FOLDER"] = str(stick)
    busy = t / "busy"

    def while_busy(*names):
        busy.unlink(missing_ok=True)
        set_sim(env, busy=6)
        until(busy.exists, "a long pickup", win)
        set_sim(env, busy=0)
        for n in names:
            win.click(n)
    win = Window(kit, env)
    try:
        win.click("Start")
        until(lambda: len(win.states()) == 4, "four pages", win)
        while_busy("Reopen pages", "I already have the files")
        win.see("1 file matched: 1 copied", 30)
        until(lambda: win.enabled("Open all") and win.enabled("I already have the files"), "the buttons", win, 10)
        assert win.states()[list_[7]["archive"]] == "done"
        while_busy("Open next pages", "Stop for now")
        win.see("Paused: waiting for you", 30)
        win.close()
        assert win.exit_code() == 2
    finally:
        win.kill()


def test_closed_while_copying(t: Path):
    list_, data = mods()
    kit, env = build(t, list_, slow=4)
    stick = t / "stick"
    stick.mkdir()
    for x in list_:
        (stick / x["archive"]).write_bytes(data[x["mo2_name"]])
    env["SKYCOOP_PICK_FOLDER"] = str(stick)
    win = Window(kit, env)
    try:
        win.click("Start")
        win.click("I already have the files")
        win.see("Copying 2 of 12")
        assert not win.enabled("Open all") and win.enabled("Stop for now")
        copier = [int(p) for p in subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                  f"Get-CimInstance Win32_Process -Filter \"Name like 'python%'\" | Where-Object CommandLine -like '*{kit}*own-files*' | ForEach-Object ProcessId"],
                  capture_output=True, text=True).stdout.split()]
        assert len(copier) == 1
        win.click("Stop for now")
        win.see("The files that are copied completely are kept")
        until(lambda: not alive(copier[0]), "the end of the copy", win, 10)
        left = [p for p in (kit / "MO2/downloads").iterdir() if p.suffix != ".part"]
        assert left and all(p.read_bytes() == (stick / p.name).read_bytes() for p in left) and len(list(stick.iterdir())) == 12
        win.close()
        assert win.exit_code() == 2
    finally:
        win.kill()


def alive(pid: int) -> bool:
    return str(pid) in subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout


def test_window_from_before(t: Path):
    """During the update itself the old window shows a run of the new updater: no question that it doesn't know."""
    old = subprocess.run(["git", "-C", str(TOOLS.parent), "show", "e5deaf6:tools/friend-setup-window.ps1"], capture_output=True)
    if old.returncode:
        print("     (skipped: the old window isn't in this copy's history)")
        return
    list_, data = mods()
    kit, env = build(t, list_)
    (kit / "tools" / "friend-setup-window.ps1").write_bytes(old.stdout.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    win = Window(kit, env)
    try:
        win.see("Your turn: mod files from Nexus")
        assert not win.button("I already have the files")
        kinds = {e.get("kind") for e in win.events() if e["t"] == "ask"}
        assert kinds == {"downloads"}, kinds
        assert any("Graphics card" in e.get("text", "") for e in win.events())      # printed instead
        (t / "Downloads" / (list_[0]["archive"] + ".crdownload")).write_bytes(b"x")
        time.sleep(10)
        (t / "Downloads" / (list_[0]["archive"] + ".crdownload")).unlink()
        for x in list_:
            (t / "Downloads" / x["archive"]).write_bytes(data[x["mo2_name"]])
        win.see("All done")
        win.close()
        assert win.exit_code() == 0 and not (kit / ".work/setup-window/window-errors.log").exists()
    finally:
        win.kill()


def test_console(t: Path):
    """For scripts: the same words, and it never waits."""
    list_, data = mods()
    kit, env = build(t, list_, sac="on")
    (t / "Downloads" / list_[1]["archive"]).write_bytes(data["SMIM SE"])
    old = kit / ".work"
    old.mkdir()
    (old / "update-state.json").write_text(json.dumps({"schema": 1, "release": "r0", "files": [], "migrations": {}}))      # a state file from before
    r = subprocess.run([PS, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(kit / "tools" / "update.ps1"), "-NoPause", "-Unattended"], env=env,
                       capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL, creationflags=0x08000000)
    out = r.stdout
    assert r.returncode == 2 and "== This PC" in out and "[good to know] Smart App Control: It is on" in out and "== What is coming" in out, out + r.stderr
    assert f"got {list_[1]['archive']}" in out and "11 mod file(s)" in out and "Waiting for the person" in out
    (old / "friend-state.json").write_text(json.dumps({"installed_kit": "k0"}))       # set up already: straight to the point
    out = subprocess.run([PS, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(kit / "tools" / "update.ps1"), "-NoPause", "-Unattended"], env=env,
                         capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL, creationflags=0x08000000).stdout
    assert "This PC" not in out and "11 mod file(s)" in out


# --------------------------------------------------------------------------- from the setup file on
ASK = "Where should Skyrim Co-op go?"


def closed(win: Window) -> None:
    """Close the window and wait until it is gone: only then its folder is free."""
    win.close()
    until(lambda: not win.texts(), "the end of the window", win, 30)


def nothing_asked(win: Window, *allowed) -> bool:
    return {e["kind"] for e in win.events() if e["t"] == "ask"} <= set(allowed)


def test_another_drive(t: Path):
    """Too little space in the first folder. The setup file asks again, suggests the last one, and stays with the folder where
    Start was clicked, also when it is started again in the middle and at the end."""
    other = t / "Drive D" / "Skyrim"
    with Published(t, free=40e9).online() as here:
        first = SetupFile(here)
        wins = [first]
        try:
            first.see(ASK)
            assert " GB free." in first.see("Drive ") and first.button(str(here.default))
            first.click("Install here")
            assert "start SkyrimCoop-Setup.cmd again and choose a folder on another drive." in first.see("Please free about")
            assert not first.enabled("Start")
            first.click("Stop for now")
            first.see("If you want another folder or drive, start SkyrimCoop-Setup.cmd again")
            # as the page says, without closing it first
            wins.append(second := SetupFile(here))
            second.see(ASK)
            second.type(str(here.default), str(other))
            second.click("Install here")
            second.see(f"Folder: {other}")
            second.see("Before we start: this PC")
            second.click("Stop for now")
            closed(second)
            # Nothing was started there: it asks once more, and the last choice is filled in
            wins.append(third := SetupFile(here))
            third.kit = other
            third.see(ASK)
            assert third.button(str(other))
            third.click("Install here")
            set_sim(here.env, free=300e9)
            third.click("Check again")
            third.click("Start")
            third.see("Your turn: mod files from Nexus")
            here.download(here.list[1])
            third.see("1 of 12 files here")
            third.click("Stop for now")
            text = third.see("Nothing is lost.")
            assert text == "Nothing is lost. Click Continue now, or start SkyrimCoop-Setup.cmd again later: it continues where it stopped.", text
            closed(third)
            assert remembered() == str(other) and not (here.default / "MO2").exists()
            # The first window is still open. A look at its page doesn't make the setup forget where it was started
            first.click("Continue now")
            first.see("Before we start: this PC")
            first.click("Stop for now")
            first.see("If you want another folder or drive")
            assert remembered() == str(other)
            # Started: from now on it goes on there by itself
            wins.append(fourth := SetupFile(here))
            fourth.kit = other
            fourth.see("0 of 11 files here")
            assert nothing_asked(fourth, "downloads")
            here.download(*here.list)
            fourth.see("All done")
            assert (here.desktop / "Skyrim Co-op.lnk").exists() and not (here.default / "MO2").exists()
            closed(fourth)
            wins.append(fifth := SetupFile(here))
            fifth.kit = other
            fifth.see("All done")
            assert nothing_asked(fifth)
            closed(fifth)
            # Start in the first window after all: now that one is the last that was started
            assert remembered() == str(other)
            first.click("Continue now")
            first.click("Start")
            first.see("Your turn: mod files from Nexus")
            assert remembered() == str(here.default)
        finally:
            for win in wins:
                win.kill()


def test_folder_with_other_things(t: Path):
    """The person picks a folder of their own. Nothing in it is touched: the setup makes a folder for itself there."""
    games = t / "Drive D" / "Games"
    mine = ["tools/notes.txt", "tools/xEdit/SSEEdit.exe", "research/thesis.docx", "kit/drums.jpg", "modlist/old list.txt", "MO2/ModOrganizer.ini", "Other Game/game.exe", "Update.cmd"]

    def fill() -> None:
        for f in mine:
            (games / f).parent.mkdir(parents=True, exist_ok=True)
            (games / f).write_text(f"my own {f}")

    def lost(*but) -> list[str]:
        return [f for f in mine if f not in but and not ((games / f).exists() and (games / f).read_text() == f"my own {f}")]

    def clear() -> bool:
        shutil.rmtree(games, ignore_errors=True)
        return not games.exists()
    fill()
    with Published(t).online() as here:
        wins = [win := SetupFile(here)]
        try:
            win.see(ASK)
            win.type(str(here.default), str(t / "my [mods]"))
            win.see("Please choose another folder. The setup can't use one with [ ]")
            assert not win.enabled("Install here")
            game = t / "steam" / "steamapps" / "common" / "Skyrim Special Edition"
            (game / "SkyrimSE.exe").write_bytes(b"x")
            win.type(str(t / "my [mods]"), str(game))
            win.see("This folder belongs to Skyrim. The setup makes a copy of the game, so please choose a folder outside it")
            assert not win.enabled("Install here")
            win.type(str(game), str(games))
            assert win.see("It gets a folder of its own there: ").startswith(f"It gets a folder of its own there: {games}\\SkyrimCoop\r\nDrive ")
            win.click("Install here")
            win.kit = games / "SkyrimCoop"
            win.see(f"Folder: {games}\\SkyrimCoop")
            win.see("Before we start: this PC")
            assert not lost() and {p.name for p in games.iterdir()} == {f.split("/")[0] for f in mine} | {"SkyrimCoop"}
            win.click("Stop for now")
            closed(win)
            # the same choice again leads to the same folder
            wins.append(win := SetupFile(here))
            win.see(ASK)
            win.type(f"{games}\\SkyrimCoop", str(games))
            win.see("It gets a folder of its own there: ")
            win.click("Install here")
            win.kit = games / "SkyrimCoop"
            win.see(f"Folder: {games}\\SkyrimCoop")
            win.see("Before we start: this PC")
            closed(win)
            assert not lost() and not (games / "SkyrimCoop" / "SkyrimCoop").exists()
            # An older setup file still mixes. With a Mod Organizer of the person there, the updater stops before it takes that over
            until(clear, "the closed windows let go of the folder", win)
            fill()
            here.write_setup(("-or (Test-OtherThings $dir)", "", 1))
            wins.append(win := SetupFile(here))
            win.see(ASK)
            win.type(str(here.default), str(games))
            win.click("Install here")
            win.kit = games
            said = win.see("There is a Mod Organizer of your own in")
            assert "Please download the new one from the makers' page and start it" in said and win.button("Something went wrong"), said
            assert not lost("Update.cmd") and not (games / "tools" / "friend.py").exists() and remembered() != str(games)
            closed(win)
            # the new setup file makes a folder of its own there, whatever the older one left
            here.write_setup()
            wins.append(win := SetupFile(here))
            win.see(ASK)
            win.type(str(here.default), str(games))
            win.see(f"It gets a folder of its own there: {games}\\SkyrimCoop")
            closed(win)
            # Without one it goes on there, and must not take the other files for an old kit
            until(clear, "the closed windows let go of the folder", win)
            fill()
            shutil.rmtree(games / "MO2")
            here.write_setup(("-or (Test-OtherThings $dir)", "", 1))
            wins.append(win := SetupFile(here))
            win.see(ASK)
            win.type(str(here.default), str(games))
            win.click("Install here")
            win.kit = games
            win.see("Before we start: this PC")
            assert not lost("Update.cmd", "MO2/ModOrganizer.ini") and (games / "tools" / "friend.py").exists()
            closed(win)
            until(clear, "the closed windows let go of the folder", win)
            # A kit from before the updater, with its Mod Organizer: that one it does clean up, and it stays where it is
            old = t / "old kit"
            for f, text in {"kit/kit-info.json": '{"kit_id": "20261209-0000-x"}', "tools/gone.ps1": "old", "modlist/gone.json": "old", "MO2/ModOrganizer.ini": "the kit's", "my notes.txt": "mine"}.items():
                (old / f).parent.mkdir(parents=True, exist_ok=True)
                (old / f).write_text(text)
            here.write_setup()
            wins.append(win := SetupFile(here))
            win.see(ASK)
            win.type(str(here.default), str(old))
            win.click("Install here")
            win.kit = old
            win.see("Before we start: this PC")
            assert not (old / "tools/gone.ps1").exists() and not (old / "modlist/gone.json").exists() and (old / "my notes.txt").exists()
            assert not (old / "SkyrimCoop").exists() and (old / "tools" / "friend.py").exists()
        finally:
            for win in wins:
                win.kill()


def test_nothing_unusual(t: Path):
    """The first install of somebody who always clicks the button in front, and an update afterwards."""
    with Published(t, notes="New: a first page. New: more buttons.", slow_install=3).online() as here:
        win = SetupFile(here)
        try:
            win.click("Install here")
            win.click("Start")
            win.see("Your turn: mod files from Nexus")
            here.download(*here.list)
            assert win.see("What's new:") == "What's new:\r\nA first page. New: more buttons."
            win.see("All done")
            win.see("Open Skyrim Co-op")
            assert nothing_asked(win, "pc", "downloads") and remembered() == str(here.default)
            log = [e["text"] for e in win.events() if e["t"] == "log"]
            assert "   what's new: A first page. New: more buttons." in log, log
            closed(win)
            assert not (here.default / ".work/setup-window/window-errors.log").exists()
        finally:
            win.kill()
        # An update of this PC, with something missing: the words are other ones, and there is no question that isn't needed
        state = here.default / ".work" / "update-state.json"
        state.write_text(json.dumps({**json.loads(state.read_text()), "release": "20261223-0000-x", "verified_release": "20261223-0000-x", "started": None}))
        win = Window(here.default, here.env, "Update")
        try:
            win.see("All done")
            assert nothing_asked(win)
            closed(win)
        finally:
            win.kill()
        set_sim(here.env, no7z=True)
        win = Window(here.default, here.env, "Update")
        try:
            win.see("Get 7-Zip")
            win.click("Stop for now")
            assert "or click Update in Skyrim Co-op later" in win.see("Nothing is lost.")
            win.see("This is still missing: 7-Zip.")
        finally:
            win.kill()
        checked = subprocess.run([PS, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(here.default / "tools" / "update.ps1"), "-Check"], env=here.env,
                                 capture_output=True, text=True, stdin=subprocess.DEVNULL, creationflags=0x08000000)
        assert checked.returncode == 0 and json.loads((here.default / ".work" / "update-check.json").read_text())["notes"].startswith("A first page."), checked
        # GitHub serves the last release for a while after a new one: this PC has the new one already, so there is no update
        for has, code in (("20261224-1159-bbbbbbbbbbbb", 3), ("20261224-1201-bbbbbbbbbbbb", 0), ("20270101-0000-bbbbbbbbbbbb", 0)):
            state.write_text(json.dumps({**json.loads(state.read_text()), "release": has}))
            checked = subprocess.run([PS, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(here.default / "tools" / "update.ps1"), "-Check"], env=here.env,
                                     capture_output=True, text=True, stdin=subprocess.DEVNULL, creationflags=0x08000000)
            told = json.loads((here.default / ".work" / "update-check.json").read_text(encoding="utf-8-sig"))
            assert (checked.returncode, told["available"], told["error"]) == (code, code == 3, None), (has, checked, told)


def test_moved(t: Path):
    """The person moves the finished folder and starts the setup file in it: the shortcut on the desktop follows."""
    new, lnk = t / "Drive E" / "Skyrim", t / "Desktop" / "Skyrim Co-op.lnk"

    def leads_to() -> str:
        return subprocess.run([PS, "-NoProfile", "-Command", f"(New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}').Arguments"], capture_output=True, text=True).stdout

    def move() -> bool:
        with contextlib.suppress(OSError):
            here.default.rename(new)
        return new.exists()
    with Published(t).online() as here:
        wins = [win := SetupFile(here)]
        try:
            here.download(*here.list)
            win.click("Install here")
            win.click("Start")
            win.see("All done")
            closed(win)
            assert f'"{here.default}\\tools\\launcher.ps1"' in leads_to()
            new.parent.mkdir()
            until(move, "the closed windows let go of the folder", win)
            here.file = Path(shutil.copy2(here.file, new))
            for deleted in (False, True):
                if deleted:
                    lnk.unlink()
                wins.append(win := SetupFile(here))
                win.kit = new
                win.see("All done")
                closed(win)
                assert nothing_asked(win) and remembered() == str(new) and lnk.exists() != deleted
                assert deleted or f'"{new}\\tools\\launcher.ps1"' in leads_to(), leads_to()
        finally:
            for win in wins:
                win.kill()


def test_no_winget(t: Path):
    """What is missing has a name and a button, and "Check again" goes on when it is there."""
    with Published(t, no7z=True, novc=True).online() as here:
        win = SetupFile(here)
        try:
            win.click("Install here")
            win.click("Start")
            win.see("Please install this: the setup can't do it on this PC.")
            shown = win.see("7-Zip: ")
            assert "Visual C++ 2015-2022 x64 runtime: " in shown and 'Click "Get 7-Zip"' in shown and win.enabled("Get 7-Zip") and win.enabled("Get Visual C++")
            links = next(e["links"] for e in win.events() if e.get("kind") == "person")
            assert [x["url"] for x in links] == ["https://www.7-zip.org/", "https://aka.ms/vc14/vc_redist.x64.exe"]
            win.click("Check again")
            win.see("It is not there yet.")
            set_sim(here.env, no7z=False)
            win.click("Check again")
            until(lambda: not win.button("Get 7-Zip"), "7-Zip is no longer asked for", win)
            assert "7-Zip" not in win.see("Visual C++ 2015-2022 x64 runtime: ") and win.enabled("Get Visual C++")
            win.click("Stop for now")
            win.see("This is still missing: Visual C++ 2015-2022 x64 runtime.")
            set_sim(here.env, novc=False)
            win.click("Continue now")
            win.see("Your turn: mod files from Nexus")
        finally:
            win.kill()
        # Without a window, for scripts and Claude: named too, and it doesn't wait
        set_sim(here.env, no7z=True)
        for tries in (0, 2):         # and the same when there is a winget that brings nothing
            r = subprocess.run([PS, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(here.default / "tools" / "update.ps1"), "-NoPause", "-Unattended"], env=here.env,
                               capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL, creationflags=0x08000000)
            assert r.returncode == 2 and "Waiting for the person: install 7-Zip from https://www.7-zip.org/, then run Update again." in r.stdout.replace("\n", ""), r
            asked = here.bin / "asked.txt"
            assert (asked.read_text().count("--id 7zip.7zip") if asked.exists() else 0) == tries
            if not tries:
                here.add_winget()


def test_no_python(t: Path):
    """The setup can't look at the PC without it: the question says so. And winget that fails is no dead end. The user folder
    has letters that Python alone prints in another code page than the updater reads."""
    local = t / "J\u00f6rg \u0141" / "AppData" / "Local"
    local.mkdir(parents=True)
    with Published(t, python=False, winget=True, no7z=True).online() as here:
        here.env["LOCALAPPDATA"] = str(local)
        win = SetupFile(here)
        try:
            win.click("Install here")
            win.see("Install Python 3.12 now (with winget)?")
            assert "The setup needs Python to look at your PC, so this comes first." in win.see("approve the install")
            win.click("Not now")
            win.see("Python 3.12 is needed to go on.")
            shown = [s for _, s in win.texts()]
            assert any("start SkyrimCoop-Setup.cmd again later" in s for s in shown) and not any("Update" in s for s in shown), shown
            win.click("Continue now")
            win.click("Yes, install it")
            assert "to look at your PC" in win.see("Python 3.12: ") and win.enabled("Get Python")
            assert "Python.Python.3.12" in (here.bin / "asked.txt").read_text()
            # the person installs it: where the installer of python.org puts it
            subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(t / "venv")], check=True)
            place = local / "Programs" / "Python" / "Python312"
            place.mkdir(parents=True)
            shutil.copy2(t / "venv" / "Scripts" / "python.exe", place)
            shutil.copy2(t / "venv" / "pyvenv.cfg", place)
            win.click("Check again")
            win.see("Before we start: this PC")
            assert json.loads((here.default / ".work" / "update-state.json").read_text(encoding="utf-8"))["python"] == str(place / "python.exe")
            # 7-Zip, with a winget that works
            (t / "sim.json.after").write_text(json.dumps({**json.loads((t / "sim.json").read_text()), "no7z": False}))
            win.click("Start")
            win.see("Install 7-Zip now (with winget)?")
            win.click("Yes, install it")
            win.see("Your turn: mod files from Nexus")
        finally:
            win.kill()


def test_script_rule(t: Path):
    """A company's rule stops script files, also with -ExecutionPolicy Bypass. The setup file is a command: it can still say so.
    The rule itself would be in the registry, so this starts PowerShell with the policy that the rule would give it."""
    with Published(t).online() as here:
        for rule in ("AllSigned", "Restricted"):
            here.write_setup(("-ExecutionPolicy Bypass -Command", f"-ExecutionPolicy {rule} -Command", 1))
            win = SetupFile(here)
            try:
                said = win.see("A rule of the company or school")
                assert said in (TOOLS / "friend.py").read_text(encoding="utf-8").replace('"\n            "', ""), "the same words as on the first page"
                win.close()
                assert win.exit_code() == 1 and not here.default.exists() and not here.asked
            finally:
                win.kill()
        here.write_setup(("-ExecutionPolicy Bypass -Command", "-ExecutionPolicy RemoteSigned -Command", 1))
        win = SetupFile(here)
        try:
            win.see(ASK)
        finally:
            win.kill()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots", type=Path, help="keep the pictures of the window here")
    ap.add_argument("tests", nargs="*")
    a = ap.parse_args()
    DESKTOP = f"SkyCoopWindowTest{os.getpid()}"
    desk = u.CreateDesktopW(DESKTOP, None, None, 0, 0x10000000, None)
    assert desk and u.SetThreadDesktop(desk), ctypes.get_last_error()
    for name, test in list(globals().items()):
        if name.startswith("test_") and (not a.tests or name in a.tests):
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
                try:
                    test(Path(tmp))
                finally:
                    with contextlib.suppress(OSError):
                        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, REG_KEY)
                    if a.shots and (Path(tmp) / "shots").exists():
                        shutil.copytree(Path(tmp) / "shots", a.shots / name, dirs_exist_ok=True)
            print(f"ok   {name}", flush=True)
