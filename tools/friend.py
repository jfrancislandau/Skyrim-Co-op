"""friend - rebuild the makers' co-op Skyrim setup on your PC.

Run from the kit folder (the one holding CLAUDE.md). Every command is safe to re-run.

  python -I tools/friend.py status [--json]   # what is done, what is next (start here)
  python -I tools/friend.py run               # do every automatic step, stop where a person is needed
  python -I tools/friend.py mo2               # download + verify Mod Organizer 2.5.2
  python -I tools/friend.py stock-game        # build MO2/Stock Game from Steam + the two depots
  python -I tools/friend.py downloads [--json] [--all]   # archives still missing, with links
  python -I tools/friend.py fetch-direct      # download what GitHub has (a few files are there and on Nexus)
  python -I tools/friend.py adopt [--from DIR] [--copy|--link] [--json] [--all]   # pick up finished browser downloads
  python -I tools/friend.py own-files --from DIR   # copy matching archives from a folder or stick of your own
  python -I tools/friend.py pages --files N,N      # does Nexus still have these files? (JSON; needs no account)
  python -I tools/friend.py install [--previous DIR]   # MO2 config + profile + generated files + install every mod
  python -I tools/friend.py prune [--previous DIR]     # delete mods/archives the makers dropped from the list
  python -I tools/friend.py verify [--full]   # checksums, Stock Game, mod check, fingerprint vs the release

Nothing here changes the Steam install. All output goes under this folder (MO2/, .work/).
Updates: tools/update.ps1 (Update.cmd) fetches the makers' latest kit and runs these steps in order.
"""
# "Host" in this code is the PC where the makers build the releases, as in host-fingerprint.json. In texts for people that is
# "the makers": "the host" is the player whose PC runs the game server.
from __future__ import annotations

import argparse
import ctypes
import errno
import hashlib
import json
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

if sys.version_info < (3, 10):
    sys.exit("Python 3.10 or newer is needed: winget install -e --id Python.Python.3.12 --scope user")

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from skylib import build as bld  # noqa: E402
from skylib import core  # noqa: E402
from skylib import nexus as nx  # noqa: E402
from skylib import pccheck  # noqa: E402
from skylib import procs  # noqa: E402

PROJECT = HERE.parent
KIT = PROJECT / "kit"
MO2 = PROJECT / "MO2"
STOCK = MO2 / "Stock Game"
DL = MO2 / "downloads"
LOCK = PROJECT / "modlist" / "downloads.lock.json"
WORK = PROJECT / ".work"
STATE = WORK / "friend-state.json"
HOST_FP = PROJECT / "host-fingerprint.json"
MY_FP = PROJECT / "my-fingerprint.json"
MD5_CACHE = WORK / "md5-cache.json"
PROFILE = "Coop"

APP = 489830
MO2_URL = "https://github.com/ModOrganizer2/modorganizer/releases/download/v2.5.2/Mod.Organizer-2.5.2.7z"
MO2_FILES = {  # sha256 of the host's MO2 2.5.2 files
    "ModOrganizer.exe": "442b354a8f34754da0048654c44d27f51628feba54ce46c3187cf58d6c43e622",
    "uibase.dll": "e2b468c7115dcb14a234a469551d8fdd68063d4901b132d7608c1c2a07867503",
    "usvfs_x64.dll": "e2b766f418575021b9d350f384195ce6f23173169b37222cdef3d7fe5495f8b5",
}
DEPOTS = [  # Steam console: download_depot 489830 <depot> <manifest>. "bytes": Steam gives only whole depots
    {"depot": 489832, "manifest": "8042843504692938467", "what": "Skyrim - Shaders.bsa 1.6.1170", "bytes": 8570000000,
     "files": {"Data/Skyrim - Shaders.bsa": (67308970, "4685203a8f115937e34fab3879c6b599734d8a913a698891866ed72385b5cfa5")}},
    {"depot": 489833, "manifest": "1914580699073641964", "what": "SkyrimSE.exe 1.6.1170", "bytes": 40000000,
     "files": {"SkyrimSE.exe": (37157144, "c434208894f07f604b852f29b8edc3a58c4de63de783373733e72b2b73f33be9")}},
]
DATA_1_7_104 = {"Data/Skyrim.esm": 249752131, "Data/Update.esm": 19121864, "Data/_ResourcePack.esl": 78483}
GAME_VERSION = "1.7.104"  # what Steam has to have
MIN_VCREDIST = (14, 40)
MO2_SIZE = 150e6
FREE_SPEED = 3e6, 1.5e6   # bytes a second that Nexus gives a free account in all, without and with an ad blocker
PARTIAL = (".crdownload", ".part", ".partial", ".opdownload", ".tmp")   # a download that a browser hasn't finished
ARCHIVES = (".7z", ".zip", ".rar")
# SkyrimSE.exe needs these, and Windows itself doesn't bring them. The d3dx9_42.dll next to the game is the mod loader's,
# which loads the real one.
DIRECTX = ("X3DAudio1_7.dll", "XINPUT1_3.dll", "d3dx9_42.dll")
DIRECTX_ITEM = "DirectX files of the game"
DIRECTX_PAGE = "https://www.microsoft.com/en-us/download/details.aspx?id=8109"  # DirectX End-User Runtimes (June 2010)
WINGET = {
    "python": "winget install -e --id Python.Python.3.12 --scope user",
    "7zip": "winget install -e --id 7zip.7zip",
    "vcredist": "winget install -e --id Microsoft.VCRedist.2015+.x64",
}


def stock_noise(rel: str) -> bool:
    """Files the game, MO2 or tools write at runtime: allowed to differ between PCs. The game writes
    ControlMap_Custom.txt when a player changes the keys, and screenshots, so those are that player's own."""
    low = rel.lower()
    name = low.rsplit("/", 1)[-1]
    if re.fullmatch(r"screenshot\d+\.(png|bmp|tga|jpg)", low):
        return True
    return name.endswith(".log") or name in ("imgui.ini", "steam_appid.txt", "stock-game-hashes.txt", "controlmap_custom.txt") or \
        low.startswith(tuple("data/" + d for d in core.STR_RUNTIME_DIRS))  # Skyrim Together's browser cache


# --------------------------------------------------------------------------- helpers
def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def md5(p: Path) -> str:
    h = hashlib.md5()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cached_md5(p: Path, cache: dict) -> str:
    """md5, remembered per archive name, size and mtime: re-verifying 20 GB on every update is too slow."""
    st = p.stat()
    key = [st.st_size, st.st_mtime_ns]
    hit = cache.get(p.name)
    if hit and hit[:2] == key:
        return hit[2]
    digest = md5(p)
    cache[p.name] = key + [digest]
    return digest


def load_json(p: Path, default=None):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def kit_info() -> dict:
    info = load_json(KIT / "kit-info.json")
    if not info:
        sys.exit(f"{KIT / 'kit-info.json'} is missing: run this from the extracted kit folder")
    return info


def state() -> dict:
    return load_json(STATE, {})


def save_state(**kw) -> None:
    WORK.mkdir(exist_ok=True)
    s = state()
    s.update(kw)
    STATE.write_text(json.dumps(s, indent=1), encoding="utf-8")


def lock_entries(include_optional=False) -> list[dict]:
    return [x for x in load_json(LOCK)["archives"] if include_optional or x["enabled"]]


def direct_link(x: dict) -> str | None:
    """Where a file comes from without anybody clicking: its author's GitHub page. Some of them are on Nexus too."""
    return x.get("direct_url") or x.get("github_url")


def gb(n: float) -> str:
    return f"{n / 1e9:.0f} GB" if n >= 9.95e9 else f"{n / 1e9:.1f} GB" if n >= 1e8 else f"{max(n, 1e6) / 1e6:.0f} MB"


def disk_full(e: OSError) -> bool:
    return e.errno == errno.ENOSPC or getattr(e, "winerror", None) in (39, 112)


def known_folder(guid: str) -> Path | None:
    try:
        raw = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(guid).bytes_le)
        out = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(raw), 0, None, ctypes.byref(out)) == 0:
            return Path(out.value)
    except Exception:
        pass
    return None


def downloads_folder() -> Path:
    """The user's real Downloads folder (it can be moved to another drive)."""
    return known_folder("374DE290-123F-4565-9164-39C4925E467B") or Path.home() / "Downloads"


def steam_dir() -> Path | None:
    import winreg
    for hive, key, val in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                           (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath")):
        try:
            with winreg.OpenKey(hive, key) as h:
                p = Path(winreg.QueryValueEx(h, val)[0])
                if p.exists():
                    return p
        except OSError:
            pass
    return None


def skyrim_dir(steam: Path | None) -> Path | None:
    if not steam:
        return None
    libs = [steam]
    vdf = steam / "steamapps" / "libraryfolders.vdf"
    if vdf.exists():
        for m in re.finditer(r'"path"\s+"([^"]+)"', vdf.read_text(encoding="utf-8", errors="replace")):
            libs.append(Path(m.group(1).replace("\\\\", "\\")))
    for lib in libs:
        acf = lib / "steamapps" / f"appmanifest_{APP}.acf"
        if acf.exists():
            m = re.search(r'"installdir"\s+"([^"]+)"', acf.read_text(encoding="utf-8", errors="replace"))
            d = lib / "steamapps" / "common" / (m.group(1) if m else "Skyrim Special Edition")
            if (d / "SkyrimSE.exe").exists():
                return d
    return None


def game_in_the_way(folder: Path, game: Path | None) -> str | None:
    """"same", "inside" or "around": how this folder lies to Steam's Skyrim folder, when one is in the other. The game is copied
    into the install folder, and a copy into itself never ends."""
    if not game:
        return None
    a, b = (os.path.normcase(os.path.realpath(p)).rstrip("\\") + "\\" for p in (folder, game))
    return "same" if a == b else "inside" if a.startswith(b) else "around" if b.startswith(a) else None


def vcredist_version() -> tuple[int, int] | None:
    import winreg
    for key in (r"SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64",
                r"SOFTWARE\WOW6432Node\Microsoft\VisualStudio\14.0\VC\Runtimes\x64"):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as h:
                if winreg.QueryValueEx(h, "Installed")[0] == 1:
                    m = re.match(r"v?(\d+)\.(\d+)", winreg.QueryValueEx(h, "Version")[0])
                    if m:
                        return int(m.group(1)), int(m.group(2))
        except OSError:
            pass
    return None


def tree_size(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.exists() else 0


def run_skymod(*args: str, capture=False) -> subprocess.CompletedProcess:
    cmd = [sys.executable, "-I", str(HERE / "skymod.py"), *args]
    if capture:
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return subprocess.run(cmd)


def robocopy(src: Path, dst: Path, *extra: str) -> None:
    r = subprocess.run(["robocopy", str(src), str(dst), "/E", "/MT:16", "/R:2", "/W:2",
                        "/NFL", "/NDL", "/NJH", "/NJS", "/NP", *extra], capture_output=True, text=True)
    if r.returncode >= 8:
        raise RuntimeError(f"robocopy {src} -> {dst} failed ({r.returncode}): {r.stdout[-500:]}")


def download(url: str, dest: Path, want_md5: str | None = None) -> None:
    """`dest` appears only when it is complete, and is the right file if want_md5 is given."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "SkyrimCoopKit/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as fh:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while chunk := r.read(1 << 20):
                fh.write(chunk)
                done += len(chunk)
                if total and done % (16 << 20) < (1 << 20):
                    print(f"    {done / 1e6:.0f} / {total / 1e6:.0f} MB", flush=True)
        if want_md5 and md5(part) != want_md5:
            raise ValueError("checksum does not match the makers' file; deleted")
        part.replace(dest)
    except BaseException:
        drop(part)
        raise


def drop(p: Path) -> None:
    try:
        p.unlink(missing_ok=True)
    except OSError:
        pass


# --------------------------------------------------------------------------- checks
def directx_missing() -> list[str]:
    system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    return [n for n in DIRECTX if not (system / n).exists()]


def directx_setup(steam: Path | None) -> str:
    """What installs them: Microsoft's installer, which Steam puts on the disk with its games, or its web page."""
    game = skyrim_dir(steam)
    for common in ([game.parent] if game else []) + ([steam / "steamapps" / "common"] if steam else []):
        exe = common / "Steamworks Shared" / "_CommonRedist" / "DirectX" / "Jun2010" / "DXSETUP.exe"
        if exe.exists():
            return str(exe)
    return DIRECTX_PAGE


def disk_need(game: Path | None) -> tuple[float, float]:
    """(bytes this folder takes in all, with room to work; the bytes of it that are here already)."""
    return ((tree_size(game) if game else 16e9) + sum(x["size"] for x in lock_entries()) * 3 + 5e9,
            tree_size(STOCK) + tree_size(DL) + tree_size(MO2 / "mods"))


def check_prereqs(have_stock_game: bool = False) -> list[tuple[str, bool, str]]:
    """(name, ok, detail/fix) for everything the setup needs before it starts. have_stock_game: the private copy of
    the game is complete, so Steam's copy isn't needed any more and may have moved on to another version."""
    out = []
    out.append(("Python", True, sys.version.split()[0]))
    sz = bld.find_7z()
    out.append(("7-Zip", bool(sz), str(sz) if sz else f"install it: {WINGET['7zip']}"))
    vc = vcredist_version()
    vc_ok = bool(vc) and vc >= MIN_VCREDIST
    out.append(("Visual C++ 2015-2022 x64 runtime", vc_ok,
                f"{vc[0]}.{vc[1]}" if vc_ok else f"{'too old ' + str(vc) if vc else 'missing'}: {WINGET['vcredist']}"))
    steam = steam_dir()
    out.append(("Steam", bool(steam), str(steam) if steam else "install Steam and sign in (the person must do this)"))
    game = skyrim_dir(steam)
    lacks = directx_missing()
    if game or have_stock_game:  # not before: their installer comes with Skyrim
        out.append((DIRECTX_ITEM, not lacks,
                    "ok" if not lacks else f"{' and '.join(lacks)} missing in Windows. Install them with {directx_setup(steam)}"))
    if have_stock_game:
        out.append(("Skyrim Special Edition", True, "the private copy is complete"))
    elif not game:
        out.append(("Skyrim Special Edition (Steam)", False,
                    "not installed: the person must own it and install it in Steam (steam://install/489830)"))
    else:
        bad = [k for k, n in DATA_1_7_104.items() if not (game / k).exists() or (game / k).stat().st_size != n]
        out.append(("Skyrim Special Edition data 1.7.104", not bad,
                    str(game) if not bad else f"{game}: {bad} are not the 1.7.104 files. Let Steam finish updating; "
                    "if Steam has a newer version than 1.7.104, tell the makers"))
        en = (game / "Data" / "Skyrim - Voices_en0.bsa").exists()
        out.append(("Skyrim game language English", en,
                    "ok" if en else "Steam > Skyrim > Properties > Language: English, then let it download"))
    root = str(PROJECT).lower()
    bad_place = "onedrive" in root or "program files" in root
    too_long = len(str(PROJECT)) > 60  # mod files sit up to ~160 characters deeper; Windows' limit is 260
    out.append(("Kit folder location", not bad_place and not too_long,
                str(PROJECT) if not (bad_place or too_long) else
                f"{PROJECT}: move this folder {'out of OneDrive/Program Files' if bad_place else 'to a shorter path'} "
                "before building anything, e.g. C:\\Games\\SkyrimCoop"))
    need, here = disk_need(game)
    have = need_more = 0
    try:
        have = shutil.disk_usage(PROJECT).free + here
        need_more = need - have
    except OSError:
        pass
    out.append(("Disk space", need_more <= 0,
                f"needs about {need / 1e9:.0f} GB in total here, {have / 1e9:.0f} GB available"
                + ("" if need_more <= 0 else f": free {need_more / 1e9:.0f} GB more")))
    return out


def check_depots() -> list[tuple[dict, bool, str]]:
    steam = steam_dir()
    res = []
    for d in DEPOTS:
        base = (steam / "steamapps" / "content" / f"app_{APP}" / f"depot_{d['depot']}") if steam else None
        problems = []
        for rel, (size, digest) in d["files"].items():
            p = base / rel if base else None
            if not p or not p.exists():
                problems.append(f"{rel} missing")
            elif p.stat().st_size != size or sha256(p) != digest:
                problems.append(f"{rel} is not the expected file (download incomplete or wrong manifest)")
        res.append((d, not problems, "; ".join(problems) or str(base)))
    return res


def depot_instructions() -> str:
    lines = ["In Steam's console (Win+R, then: steam://open/console), paste each line and press Enter.",
             "Wait for 'Depot download complete' after each one (a few minutes):"]
    lines += [f"  download_depot {APP} {d['depot']} {d['manifest']}" for d in DEPOTS]
    return "\n".join(lines)


def check_mo2() -> tuple[bool, str]:
    bad = [f for f, h in MO2_FILES.items() if not (MO2 / f).exists() or sha256(MO2 / f) != h]
    return not bad, "ok" if not bad else f"not installed or wrong files: {bad}"


def root_file_names(info: dict) -> set[str]:
    """Files mods put next to SkyrimSE.exe (SKSE loader...): installed by `install`, not copied from Steam."""
    return {n.lower() for n in info.get("root_files", [])}


def stock_differences(info: dict, skip_root_files: bool = False) -> list[tuple[str, str]]:
    """(kind, path) for every file where the Stock Game differs from the host's (by size). kind is
    "missing", "different size" or "extra". skip_root_files ignores the mods' root files (before the first
    `install` puts them there)."""
    host = {k.lower(): (k, v) for k, v in info["stock_game_files"].items() if not stock_noise(k)}
    mine = {p.relative_to(STOCK).as_posix().lower(): p.stat().st_size for p in STOCK.rglob("*") if p.is_file()} \
        if STOCK.exists() else {}
    roots = root_file_names(info) if skip_root_files else set()
    out = [("missing", k) for lk, (k, v) in host.items() if lk not in mine and lk not in roots]
    out += [("different size", k) for lk, (k, v) in host.items() if lk in mine and mine[lk] != v and lk not in roots]
    out += [("extra", k) for k in mine if k not in host and not stock_noise(k)]
    return out


def only_root_files(diff: list[tuple[str, str]], info: dict) -> bool:
    roots = root_file_names(info)
    return bool(diff) and all(kind != "extra" and path.lower() in roots for kind, path in diff)


def check_stock_game() -> tuple[bool, str]:
    exe = STOCK / "SkyrimSE.exe"
    if not exe.exists():
        return False, "not built"
    probs = []
    for d in DEPOTS:
        for rel, (size, digest) in d["files"].items():
            p = STOCK / rel
            if not p.exists() or p.stat().st_size != size or sha256(p) != digest:
                probs.append(rel)
    probs += [k for k, n in DATA_1_7_104.items() if not (STOCK / k).exists() or (STOCK / k).stat().st_size != n]
    if probs:
        return False, f"wrong files: {probs}"
    info = kit_info()
    diff = stock_differences(info, skip_root_files=state().get("installed_kit") is None)
    if diff and not only_root_files(diff, info):  # root files alone are put back by `install`
        return False, f"{len(diff)} difference(s) from the makers' Stock Game: " + \
            ", ".join(f"{k} {p}" for k, p in diff[:8])
    return True, "ok"


def only_too_much() -> list[str]:
    """The files that are too many in a private copy of the game that is complete otherwise: a loader file that a mod no
    longer brings, or something put there by hand. They can go without Steam's copy, which may have moved on."""
    diff = stock_differences(kit_info(), skip_root_files=True)
    if not diff or any(kind != "extra" for kind, _ in diff):
        return []
    for d in DEPOTS:
        for rel, (_, digest) in d["files"].items():
            if sha256(STOCK / rel) != digest:
                return []
    return [path for _, path in diff]


def missing_downloads(include_optional=False) -> list[dict]:
    out = []
    for x in lock_entries(include_optional):
        p = DL / x["archive"]
        if not p.exists() or p.stat().st_size != x["size"]:
            out.append(x)
    return out


# --------------------------------------------------------------------------- the first page: this PC, and what is coming
def is_new_pc() -> bool:
    """Nothing was ever installed here. Only then the setup starts with a look at the PC."""
    mods = MO2 / "mods"
    return not state().get("installed_kit") and \
        not (mods.is_dir() and any((d / ".skymod-stamp").exists() for d in mods.iterdir()))


def drive_of(p: Path) -> tuple[int, str]:
    """(which drive it is, its name for people) of a folder that may not be there yet."""
    while not p.exists() and p != p.parent:
        p = p.parent
    return p.stat().st_dev, f"drive {p.drive[0].upper()}" if re.fullmatch("[A-Za-z]:", p.drive) else str(p)


def free_space(p: Path) -> int:
    while not p.exists() and p != p.parent:
        p = p.parent
    return shutil.disk_usage(p).free


def steam_parts_left(steam: Path | None) -> float:
    """Bytes that Steam still has to download for the two old parts of the game (DEPOTS)."""
    left = 0
    for d in DEPOTS:
        base = steam / "steamapps" / "content" / f"app_{APP}" / f"depot_{d['depot']}" if steam else None
        if not base or any(not (base / rel).exists() or (base / rel).stat().st_size != size for rel, (size, _) in d["files"].items()):
            left += max(0, d.get("bytes", 0) - (tree_size(base) if base else 0))
    return left


def other_folder_possible() -> bool:
    """Nothing was started here yet. Then SkyrimCoop-Setup.cmd (tools/setup.ps1, Test-Started) asks for the folder again."""
    s = load_json(WORK / "update-state.json", {})
    return not MO2.exists() and not s.get("started") and not s.get("verified_release")


def folder_check(game: Path | None) -> tuple[str, str, bool]:
    """(state, text, stop) for the folder that everything goes to."""
    root = str(PROJECT).lower()
    inside = lambda d: bool(d) and (root + "\\").startswith(str(d).lower().rstrip("\\") + "\\")
    where, skyrim = None, game_in_the_way(PROJECT, game)
    if skyrim in ("same", "inside"):
        where = "is in Steam's Skyrim folder, and the game can't be copied into itself"
    elif skyrim and other_folder_possible():   # only then: the copy itself works there
        where = "has Steam's Skyrim in it, and the setup needs a folder of its own"
    elif "onedrive" in root or any(inside(os.environ.get(v)) for v in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial")):
        where = "is in OneDrive, which would upload all of it"
    elif "program files" in root:
        where = "is in Program Files, where Windows doesn't let the setup write"
    elif len(root) > 60:  # as in check_prereqs
        where = "has a very long path, and Windows can't open the longest file names in it"
    if where:
        do = ("Click Stop for now, start SkyrimCoop-Setup.cmd again and choose a short one, for example C:\\Games\\SkyrimCoop."
              if other_folder_possible() else "Please tell the makers." if skyrim == "same" else
              "Click Stop for now and close this window. Then move the folder, for example to "
              "C:\\Games\\SkyrimCoop, and start the SkyrimCoop-Setup.cmd that is in it.")
        return "todo", f"{PROJECT} {where}. {do}", True
    for guid, name in (("B4BFCC3A-DB2C-424C-B029-7FE99A87C641", "on your Desktop"), ("FDD39AD0-238F-46AF-ADB4-6C85480369C7", "in Documents")):
        if inside(known_folder(guid)):
            return "info", f"{PROJECT} is {name}. That works, but OneDrive and other backups often copy that place, and this gets big.", False
    return "ok", str(PROJECT), False


def skyrim_check(steam: Path | None, game: Path | None) -> tuple[str, str, bool, dict | None]:
    if not steam:
        return "todo", "Install Steam and sign in to it.", True, {"label": "Get Steam", "url": "https://store.steampowered.com/about/"}
    if not game:
        return "todo", ("Install Skyrim Special Edition in Steam (16 GB) and let it finish. The normal game is enough: the paid "
                        "Anniversary upgrade isn't needed."), True, {"label": "Install Skyrim in Steam", "url": f"steam://install/{APP}"}
    if all((game / k).exists() and (game / k).stat().st_size == n for k, n in DATA_1_7_104.items()):
        return "ok", f"Special Edition {GAME_VERSION}, from Steam", False, None
    version = re.sub(r"\.0$", "", pccheck.program_version(game / "SkyrimSE.exe") or "")
    number = lambda v: [int(n) for n in re.findall(r"\d+", v)]
    if number(version) > number(GAME_VERSION):
        return "todo", f"Steam has version {version} now, and this setup is made for {GAME_VERSION}. You can't change that here: please tell the makers.", True, None
    older = bool(version) and version != GAME_VERSION
    # Some people keep an older game on purpose, for mods of their own
    theirs = " This updates your normal Skyrim too. If you use your own mods there, they may need an update afterwards." if older else ""
    steam_is = pccheck.steam_state(game.parent.parent / f"appmanifest_{APP}.acf")
    if steam_is == "playing":
        return "todo", "Skyrim is open. Please close it, then click Check again.", True, None
    if steam_is == "busy":
        return "todo", "Steam is still downloading or updating it. Open Downloads in Steam and let that finish, then click Check again.", True, None
    if steam_is == "waiting":
        return "todo", ("Steam has an update for Skyrim waiting. In Steam, open Downloads and start it, let it finish, then click Check again."
                        + theirs), True, None
    now = f"It is version {version}, and this setup needs {GAME_VERSION}." if older else "Some of its files are not Steam's own."
    return "todo", (f"{now} In Steam, right-click Skyrim > Properties > Installed Files > Verify integrity, let it finish, "
                    f"then click Check again.{theirs}"), True, None


def check_pc(have_stock_game: bool) -> list[dict]:
    """What a new player should know before anything big starts: {"id", "name", "state", "text", "stop", "link"}. state: ok,
    todo (please do this) or info (good to know); stop: the setup can't get to its end like this."""
    out = []

    def add(id_, name, state, text, stop=False, link=None):
        out.append({"id": id_, "name": name, "state": state, "text": text, "stop": stop, "link": link})

    w = pccheck.windows()
    if w["version"] not in (10, 11) or w["arch"] == "x86":
        add("windows", "Windows", "todo", "This setup needs a 64-bit Windows 10 or 11, and this PC has another one.", True)
    elif w["arch"] == "arm64":
        add("windows", "Windows", "info", "This PC has an ARM processor. The game and its mods are made for Intel and AMD, and nobody has tried them here.")
    else:
        add("windows", "Windows", "ok", f"{w['version']}, 64-bit")

    steam = steam_dir()
    game = skyrim_dir(steam)
    add("folder", "Folder", *folder_check(game))

    need, here = disk_need(game)
    parts = 0 if have_stock_game else steam_parts_left(steam)
    steam_needs = parts + (16e9 if not game and not have_stock_game else 0)
    mine, my_drive = drive_of(PROJECT)
    theirs, steam_drive = drive_of(steam) if steam else (None, "")
    shared = mine == theirs
    for id_, drive, place, left in [("space", my_drive, PROJECT, max(0, need - here) + (steam_needs if shared else 0))] + \
            ([("steam_space", steam_drive, steam, steam_needs)] if steam and not shared and steam_needs else []):
        free = free_space(place)
        what = "Steam" if id_ == "steam_space" else "The setup"
        extra = f" ({gb(steam_needs)} of that for Steam)" if id_ == "space" and shared and steam_needs else ""
        if free < left:
            add(id_, f"Space on {drive}", "todo", f"{what} still needs about {gb(left)} there{extra}, and {gb(free)} are free. "
                f"Please free about {gb(left - free)}." + (" Or click Stop for now, start SkyrimCoop-Setup.cmd again and choose a folder on "
                                                           "another drive." if id_ == "space" and other_folder_possible() else ""), True)
        else:
            add(id_, f"Space on {drive}", "ok", f"{gb(free)} free, {gb(left)} needed{' by Steam' if id_ == 'steam_space' else ''}")

    if have_stock_game:
        add("skyrim", "Skyrim", "ok", "the private copy of the game is complete")
    else:
        state_, text, stop, link = skyrim_check(steam, game)
        add("skyrim", "Skyrim" if steam else "Steam", state_, text, stop, link)
        if game:
            if (game / "Data" / "Skyrim - Voices_en0.bsa").exists():
                add("language", "Game language", "ok", "English")
            else:   # check_prereqs waits for it, and the list of game files has it: no other language gets through
                now = pccheck.steam_language(game.parent.parent / f"appmanifest_{APP}.acf")
                now = f"It is {now.capitalize()} now. " if now and now != "english" else ""
                add("language", "Game language", "todo", f"{now}This setup needs the English game. In Steam, right-click Skyrim > Properties > "
                    "Language: English, let it download, then click Check again.", True)

    rule = pccheck.script_policy()
    if rule in ("Restricted", "AllSigned"):
        add("scripts", "Windows scripts", "todo", "A rule of the company or school that looks after this PC stops PowerShell scripts, and "
            "this setup is made of them. Ask them, or use a PC of your own.")
    else:
        add("scripts", "Windows scripts", "ok", "allowed")

    sac = pccheck.smart_app_control()
    if sac == "on":
        add("sac", "Smart App Control", "info", "It is on: Windows then blocks programs it doesn't know, and most mods are such programs, so the "
            "setup or the game may not start. Keeping it on is your choice (Windows Security > App & browser control); once off, some PCs "
            "can't turn it on again.")
    elif sac == "trying":
        add("sac", "Smart App Control", "info", "Windows is still trying it out on this PC and may turn it on by itself, which could block some of "
            "the mods (Windows Security > App & browser control).")
    elif sac:
        add("sac", "Smart App Control", "ok", "off, so it blocks nothing here")

    card = pccheck.graphics_card()
    if card:
        size = f" with {card[1] / 2 ** 30:.0f} GB of memory" if card[1] >= 2 ** 30 else ""
        add("graphics", "Graphics card", "info", f"{card[0]}{size}. There is no fixed minimum; you can lower the graphics later.")
    return out


def hours(nexus_bytes: float) -> str:
    fast, slow = (nexus_bytes / speed / 3600 for speed in FREE_SPEED)
    if slow < 0.9:
        return f"up to {max(1, math.ceil(slow * 6)) * 10} minutes"
    low, high = max(1, round(fast)), math.ceil(slow)
    return f"about {low} to {high} hours" if high > low else f"about {high} hour{'s' if high > 1 else ''}"


def what_is_coming(have_stock_game: bool) -> dict:
    """What the setup will still get, in numbers and in sentences for people."""
    miss = missing_downloads()
    clicks = [x for x in miss if not direct_link(x)]
    size = sum(x["size"] for x in clicks)
    auto = sum(x["size"] for x in miss if direct_link(x)) + (0 if check_mo2()[0] else MO2_SIZE)
    parts = 0 if have_stock_game else steam_parts_left(steam_dir())
    lines = []
    if clicks:
        lines.append(f"From Nexus Mods: {len(clicks)} file{'s' if len(clicks) > 1 else ''}, about {gb(size)}. Each has a page where you click "
                     "once; the pages open by themselves, a few at a time.")
    if parts:
        lines.append(f"From Steam: two older parts of the game, about {gb(parts)}. You paste two lines for them.")
    if auto:
        lines.append(f"By itself: about {gb(auto)} more, then everything gets installed.")
    if clicks:
        lines.append(f"Time: {hours(size)} of downloading with a free Nexus account, mostly waiting. An ad blocker on nexusmods.com halves the "
                     "speed. Premium is faster, but you don't need it.")
    lines.append("You can stop at any time: it goes on where it stopped.")
    return {"nexus_files": len(clicks), "nexus_bytes": size, "steam_bytes": parts, "auto_bytes": auto, "lines": lines}


def first_page(have_stock_game: bool) -> dict:
    """status --json "pc": the setup window shows it before anything big starts, on a new PC only."""
    if not is_new_pc():
        return {"new": False}
    try:
        checks = check_pc(have_stock_game)
        return {"new": True, "checks": checks, "can_start": not any(c["stop"] for c in checks), "coming": what_is_coming(have_stock_game),
                "other_folder": other_folder_possible()}
    except Exception as e:   # it only informs: the checks that count are check_prereqs
        return {"new": True, "error": f"{type(e).__name__}: {e}"}


def print_first_page(pc: dict) -> None:
    marks = {"ok": "ok", "todo": "please do this", "info": "good to know"}
    print("This PC:")
    for c in pc["checks"]:
        print(f"  [{marks[c['state']]}] {c['name']}: {c['text']}")
    print("What is coming:")
    for line in pc["coming"]["lines"]:
        print(f"  - {line}")


# --------------------------------------------------------------------------- commands
def cmd_status(a) -> int:
    info = kit_info()
    st = state()
    stages = []

    stock_ok, stock_why = check_stock_game()
    have = stock_ok or bool(only_too_much())
    pre = check_prereqs(have)
    pre_bad = [f"{n}: {d}" for n, ok, d in pre if not ok]
    stages.append({"stage": "prerequisites", "ok": not pre_bad, "detail": pre_bad or [f"{n}: {d}" for n, _, d in pre],
                   "next": "fix the items listed (winget commands run without the person; Steam/Skyrim/disk need the person)"})

    # Only needed to build the private copy: Steam or the person may have removed them since
    dep = [] if have else check_depots()
    dep_bad = [f"depot {d['depot']} ({d['what']}): {why}" for d, ok, why in dep if not ok]
    stages.append({"stage": "steam_depots", "ok": not dep_bad,
                   "detail": dep_bad or ["in the private copy" if have else "both depots verified"],
                   "next": "PERSON: " + depot_instructions()})

    ok, why = check_mo2()
    stages.append({"stage": "mo2", "ok": ok, "detail": [why], "next": "python -I tools/friend.py mo2"})

    stages.append({"stage": "stock_game", "ok": stock_ok, "detail": [stock_why], "next": "python -I tools/friend.py stock-game"})

    miss = missing_downloads()
    direct = [x for x in miss if direct_link(x)]
    nexus = [x for x in miss if not direct_link(x)]
    need = lock_entries()
    detail = [f"{len(need) - len(miss)}/{len(need)} archives present"]
    if miss:
        detail.append(f"missing {len(miss)} ({sum(x['size'] for x in miss) / 1e9:.2f} GB): "
                      f"{len(nexus)} from Nexus (browser), {len(direct)} direct")
    nxt = ("python -I tools/friend.py adopt (what is here already), then python -I tools/friend.py fetch-direct" if direct else
           "download the Nexus files in the browser (python -I tools/friend.py downloads), "
           "then python -I tools/friend.py adopt")
    stages.append({"stage": "downloads", "ok": not miss, "detail": detail, "next": nxt})

    inst_ok = st.get("installed_kit") == info["kit_id"]
    stages.append({"stage": "install", "ok": inst_ok,
                   "detail": ["installed from this kit" if inst_ok else
                              f"not installed from this kit yet (installed: {st.get('installed_kit') or 'nothing'})"],
                   "next": "python -I tools/friend.py install"})

    ver_ok = st.get("verified_kit") == info["kit_id"] and st.get("identical") is True
    stages.append({"stage": "verify", "ok": ver_ok,
                   "detail": [f"IDENTICAL to the makers' release (fingerprint {st.get('fingerprint')})" if ver_ok else
                              ("last verify found differences: see python -I tools/friend.py verify"
                               if st.get("verified_kit") == info["kit_id"] else "not verified yet")],
                   "next": "python -I tools/friend.py verify"})

    nxt = next((s for s in stages if not s["ok"]), None)
    pc = first_page(have)
    if a.json:
        print(json.dumps({"kit": info["kit_id"], "host_fingerprint": info["host_fingerprint"], "stages": stages,
                          "prereqs": [{"name": n, "ok": ok, "detail": d} for n, ok, d in pre],
                          "directx_setup": directx_setup(steam_dir()) if any(n == DIRECTX_ITEM and not ok for n, ok, _ in pre) else None,
                          "depot_lines": [f"download_depot {APP} {d['depot']} {d['manifest']}" for d in DEPOTS],
                          "next_stage": nxt and nxt["stage"], "done": nxt is None, "pc": pc}, indent=1))
        return 0
    print(f"Kit {info['kit_id']}  (the release's fingerprint {info['host_fingerprint']})")
    if pc.get("checks"):
        print_first_page(pc)
    for s in stages:
        print(f"[{'OK' if s['ok'] else 'TODO'}] {s['stage']}")
        for d in s["detail"]:
            print(f"       {d}")
    if nxt:
        print(f"\nNEXT ({nxt['stage']}): {nxt['next']}")
    else:
        print("\nDONE: this PC matches the makers' release. Launch MO2\\ModOrganizer.exe > 'Skyrim Together Reborn' > Run.")
    return 0


def cmd_mo2(a) -> int:
    ok, _ = check_mo2()
    if not ok:
        sz = bld.find_7z()
        if not sz:
            sys.exit(f"7-Zip is needed first: {WINGET['7zip']}")
        arc = WORK / Path(MO2_URL).name
        if not arc.exists():
            print(f"downloading {MO2_URL}")
            download(MO2_URL, arc)
        MO2.mkdir(exist_ok=True)
        r = subprocess.run([str(sz), "x", str(arc), f"-o{MO2}", "-y", "-bso0", "-bsp0"], capture_output=True, text=True)
        if r.returncode not in (0, 1):
            sys.exit(f"extracting MO2 failed: {r.stderr[-500:]}")
        ok, why = check_mo2()
        if not ok:
            arc.unlink(missing_ok=True)
            sys.exit(f"MO2 files do not match the makers' 2.5.2 ({why}); deleted the download, run again")
    for d in ("mods", "downloads", "overwrite", "profiles"):
        (MO2 / d).mkdir(exist_ok=True)
    (MO2 / "portable.txt").touch()
    print("MO2 2.5.2 installed and verified")
    return 0


def cmd_stock_game(a) -> int:
    info = kit_info()
    game = skyrim_dir(steam_dir())
    if game_in_the_way(STOCK, game):   # before anything is copied or cleaned up
        if game_in_the_way(PROJECT, game) == "inside":
            sys.exit(f"{PROJECT} is in Steam's Skyrim folder, and the game can't be copied into itself. Close this window, move the folder, for "
                     "example to C:\\Games\\SkyrimCoop, and start the SkyrimCoop-Setup.cmd that is in it.")
        sys.exit(f"The game can't be copied from {game} to {STOCK}, because one is inside the other. Please tell the makers.")
    extra = only_too_much()
    if extra:
        for rel in extra:
            (STOCK / rel).unlink()
        print(f"removed {len(extra)} file(s) the makers' Stock Game does not have: {', '.join(extra[:30])}")
        ok, why = check_stock_game()
        print(f"Stock Game: {why}")
        return 0 if ok else 1
    dep_bad = [d for d, ok, _ in check_depots() if not ok]
    if dep_bad:
        print(depot_instructions())
        return 2
    if not game:
        sys.exit("Skyrim Special Edition is not installed in Steam")
    bad = [k for k, n in DATA_1_7_104.items() if (game / k).stat().st_size != n]
    if bad:
        sys.exit(f"the Steam install is not 1.7.104 ({bad}); the makers' setup uses 1.7.104 data")
    print(f"copying the game from {game} (about 16 GB; the Steam install is not changed) ...", flush=True)
    STOCK.mkdir(parents=True, exist_ok=True)
    # Never copy the mods' root files (SKSE loader...) from Steam: an old copy there would replace the kit's.
    roots = sorted(info.get("root_files", []))
    robocopy(game, STOCK, "/XF", "ControlMap_Custom.txt", *roots)  # the player's keys here stay as they are
    content = steam_dir() / "steamapps" / "content" / f"app_{APP}"
    for d in DEPOTS:
        for rel in d["files"]:
            shutil.copy2(content / f"depot_{d['depot']}" / rel, STOCK / rel)
    launcher = content / "depot_489832" / "SkyrimSELauncher.exe"
    if launcher.exists():
        shutil.copy2(launcher, STOCK / "SkyrimSELauncher.exe")
    # Leftovers from earlier modding of the Steam copy (ENB, old SKSE, loose files) must not reach the Stock Game.
    host_files = {k.lower() for k in info["stock_game_files"]}
    removed = []
    for p in sorted(STOCK.rglob("*"), reverse=True):
        rel = p.relative_to(STOCK).as_posix()
        if p.is_file() and rel.lower() not in host_files and not stock_noise(rel):
            p.unlink()
            removed.append(rel)
        elif p.is_dir() and not any(p.iterdir()):
            p.rmdir()
    if removed:
        print(f"removed {len(removed)} file(s) the makers' Stock Game does not have (from earlier mods in the Steam copy):")
        for r in removed[:30]:
            print("   ", r)
    cat = Path(os.environ.get("LOCALAPPDATA", "")) / "Skyrim Special Edition" / "ContentCatalog.txt"
    if cat.exists():  # a 1.7.x content catalog can crash the 1.6.1170 exe at startup
        cat.replace(cat.with_name("ContentCatalog.txt.1_7_backup"))
        print("renamed ContentCatalog.txt (1.7 leftover)")
    ok, why = check_stock_game()
    print(f"Stock Game: {why}")
    return 0 if ok else 1


def cmd_downloads(a) -> int:
    # The small ones first: they are here while the person clicks, and the few big ones then load without anybody
    miss = sorted(missing_downloads(a.all), key=lambda x: x["size"])
    if a.json:
        print(json.dumps([{"mod": x["mo2_name"], "archive": x["archive"], "size": x["size"], "md5": x["md5"],
                           "optional": not x["enabled"],
                           "url": (x.get("nexus") or {}).get("url") or x.get("direct_url"),
                           "source": "direct" if x.get("direct_url") else "nexus", "github": bool(direct_link(x)),
                           "adult": bool(x.get("adult")), "file": (x.get("nexus") or {}).get("file")} for x in miss], indent=1))
        return 0
    if not miss:
        print("all needed archives are present")
        return 0
    print(f"{len(miss)} archive(s) missing, {sum(x['size'] for x in miss) / 1e9:.2f} GB. Download each, then: "
          f"python -I tools/friend.py adopt   (watches {downloads_folder()})")
    for i, x in enumerate(miss, 1):
        url = (x.get("nexus") or {}).get("url") or x.get("direct_url")
        print(f"{i:3}. {x['mo2_name'][:40]:40} {x['size'] / 1e6:8.1f} MB  {url}"
              + ("  [direct: friend.py fetch-direct]" if direct_link(x) else "")
              + ("  [marked as adult on Nexus: your account has to allow that]" if x.get("adult") else ""))
    return 1


def cmd_fetch_direct(a) -> int:
    rc = silent = 0
    for x in missing_downloads(a.all):
        url = direct_link(x)
        if not url:
            continue
        instead = " (its Nexus page opens instead)" if x.get("nexus") else ""
        if silent >= 2:   # GitHub doesn't answer: don't wait a minute for each of the others
            print(f"skipped {x['archive']}{instead}")
            continue
        print(f"downloading {x['archive']} ({x['size'] / 1e6:.1f} MB)")
        try:
            download(url, DL / x["archive"], x["md5"])
        except Exception as e:
            print(f"  FAILED: {e}{instead}")
            rc = 1
            if isinstance(e, OSError) and disk_full(e):
                print(f"  the drive is full: make room on {drive_of(DL)[1]}")
                return rc
            silent += isinstance(e, OSError) and not isinstance(e, urllib.error.HTTPError)
            continue
        silent = 0
        print("  ok")
    return rc


def bring(src: Path, dest: Path, keep: bool) -> None:
    """Copy or move: `dest` appears only when it is complete, so an interrupted copy is never taken for the file."""
    if not keep:
        try:
            return os.replace(src, dest)  # the same drive: done in one step
        except OSError:
            pass
    part = dest.with_name(dest.name + ".part")
    try:
        shutil.copy2(src, part)
    except OSError:
        drop(part)
        raise
    part.replace(dest)
    if not keep:
        try:
            src.unlink()
        except OSError:
            pass  # somebody still has it open: the copy is what counts


def drop_broken_copies() -> None:
    """Leftovers of a copy that broke off (the PC was switched off): up to 5 GB each, and nothing goes on from them."""
    for x in lock_entries(include_optional=True):
        drop(DL / (x["archive"] + ".part"))


def whole_list(miss: list[dict]) -> list[dict]:
    """The list for nexus.meant: all of it, the missing files first. With only those, a second copy of a file that is here
    already would look like another version of the next file from the same page."""
    names = {x["archive"] for x in miss}
    return miss + [x for x in lock_entries(include_optional=True) if x["archive"] not in names]


def look_around(src: Path, miss: list[dict], since: float, read: dict) -> tuple[list[dict], list[dict], list[str]]:
    """(arriving, wrong, held) in the browser's folder: downloads that a browser is writing, files that are meant for a
    missing one but aren't it, and the missing ones that lie there complete but couldn't be taken this time (no room, or
    another program has them open). "why" is version (another one; only files that came after `since`, not what lies there
    from earlier modding), incomplete or damaged. read: the files whose MD5 was read, and which are none of the list."""
    arriving, wrong, named, held = [], [], [], []
    every, missing = whole_list(miss), {x["archive"] for x in miss}
    for p in sorted(src.iterdir()) if src.exists() else []:
        try:
            st = os.stat(p)   # not the folder's own list: that shows a growing file with an old size
        except OSError:
            continue
        end = p.suffix.lower()
        if not stat.S_ISREG(st.st_mode):
            continue
        if end in PARTIAL:
            x, _ = nx.meant(p.name[:-len(end)], every)
            arriving.append({"file": p.name, "bytes": st.st_size, "changed": st.st_mtime_ns // 10 ** 6, "archive": x and x["archive"]})
        elif end in ARCHIVES:
            x, same = nx.meant(p.name, every)
            newest = max(st.st_mtime, st.st_ctime)
            if not x:
                continue
            if st.st_size == 0:
                named.append(x["archive"])
            elif x["archive"] not in missing:   # a second copy of one that is here
                continue
            elif st.st_size == x["size"] and p.name not in read:   # nobody knows anything bad about it
                held.append(x["archive"])
            elif time.time() - newest > 10 and (same or newest >= since):   # younger: maybe somebody still writes it
                why = "version" if not same else "incomplete" if st.st_size < x["size"] else "damaged"
                wrong.append({"file": p.name, "bytes": st.st_size, "archive": x["archive"], "mod": x["mo2_name"], "why": why})
    # Firefox keeps the place with an empty file of the right name and writes into a .part with a name of its own
    for name in sorted(named, key=lambda n: n not in missing):
        if all(a["archive"] != name for a in arriving):
            for a in arriving:
                if not a["archive"] and a["file"].lower().endswith(".part"):
                    a["archive"] = name
                    break
    return arriving, wrong, held


def load_seen(p: Path) -> dict:
    """What was read already. It only saves time, so a file that is empty or broken (the PC was switched off) counts as none."""
    try:
        seen = load_json(p, {})
        return seen if all(isinstance(v, list) for v in seen.values()) else {}
    except (ValueError, AttributeError):
        return {}


def cmd_adopt(a) -> int:
    src = Path(a.src) if a.src else downloads_folder()
    want = {}
    for x in lock_entries(getattr(a, "all", False)):   # the files of switched off mods stay in the person's folder
        want.setdefault(x["size"], []).append(x)
    DL.mkdir(parents=True, exist_ok=True)
    drop_broken_copies()
    seen_file = WORK / "downloads-seen.json"   # a file that isn't the one it looks like is read once, not every time
    seen = load_seen(seen_file)
    placed, full, still, held = [], False, {}, set()
    for p in sorted(src.iterdir()) if src.exists() else []:
        x = None
        try:
            if not p.is_file() or p.stat().st_size not in want:
                continue
            have = lambda f: f.exists() and f.stat().st_size == p.stat().st_size  # a half copied one is replaced
            cands = [x for x in want[p.stat().st_size] if not have(DL / x["archive"])]
            if not cands:
                continue
            if not a.link and drive_of(p)[0] != drive_of(DL)[0] and free_space(DL) < p.stat().st_size:
                full = True   # known before gigabytes are read and copied, every time again. A smaller one may still fit
                continue
            h = cached_md5(p, seen)
            x = next((c for c in cands if c["md5"] == h), None)
            if not x:
                still[p.name] = seen[p.name]
                continue
            dest = DL / x["archive"]
            if a.link:
                dest.unlink(missing_ok=True)
                os.link(p, dest)
            else:
                bring(p, dest, keep=a.copy)
        except OSError as e:
            if a.link:
                raise
            if x:
                held.add(x["archive"])
            if disk_full(e):
                full = True
                break
            continue   # the browser or a virus scanner still has it open: next time
        placed.append(x["archive"])
        if not getattr(a, "json", False):
            print(f"adopted {x['archive']}")
    if still != load_seen(seen_file):
        WORK.mkdir(exist_ok=True)
        seen_file.write_text(json.dumps(still), encoding="utf-8")
    miss = missing_downloads()
    arriving, wrong, waiting = look_around(src, miss, getattr(a, "since", None) or 0, still)
    held = sorted(held.union(waiting) & {x["archive"] for x in miss})
    if getattr(a, "json", False):
        print(json.dumps({"placed": placed, "missing": [x["archive"] for x in miss], "arriving": arriving, "wrong": wrong, "held": held,
                          "full": full, "drive": drive_of(DL)[1], "folder": str(src)}))
        return 0
    print(f"{len(placed)} file(s) placed from {src}")
    print(f"still missing: {len(miss)} needed archive(s)" if miss else "all needed archives are present")
    if full:
        print(f"the drive is full: make room on {drive_of(DL)[1]}, then run this again")
    elif held:
        print(f"not taken yet, another program may have it open: {', '.join(held)}")
    if arriving:
        print(f"{len(arriving)} download(s) still in progress in {src}")
    for w in wrong:
        print(f"not taken: {w['file']} is {'another version of' if w['why'] == 'version' else 'not a complete'} {w['archive']}")
    return 0 if not miss else 1


def leads_elsewhere(folder: str) -> bool:
    """A link to another folder: following it could go round in circles."""
    try:
        return os.lstat(folder).st_reparse_tag in (stat.IO_REPARSE_TAG_SYMLINK, stat.IO_REPARSE_TAG_MOUNT_POINT)
    except OSError:
        return True


def copy_checked(src: Path, cands: list[dict], progress) -> dict | None:
    """Copy src into MO2/downloads if it is one of cands, and return which. It's read only once (a stick is slow), and the
    copy gets its name only when it is complete and right."""
    part = DL / (cands[0]["archive"] + ".part")
    h, done = hashlib.md5(), 0
    try:
        with open(src, "rb") as i, open(part, "wb") as o:
            while chunk := i.read(4 << 20):
                h.update(chunk)
                o.write(chunk)
                done += len(chunk)
                progress(done)
        x = next((c for c in cands if c["md5"] == h.hexdigest()), None)
        if x:
            part.replace(DL / x["archive"])
        return x
    finally:
        drop(part)


def cmd_own_files(a) -> int:
    """Copy the needed archives out of a folder or stick that the person already has, subfolders too. The source is only read.
    With --json every step is one line for the setup window."""
    src = Path(a.src)

    def tell(t: str, text: str, **more) -> None:
        print(json.dumps({"t": t, "text": text, **more}) if a.json else text, flush=True)

    if not os.path.isdir(src):   # typed wrong, or the stick has another letter now: that says nothing about the files
        text = "That folder isn't there. Check the letter of the stick and the spelling, then try again."
        tell("result", text, copied=[], already=0, unmatched=0, wrong=[], problem=text)
        return 1
    DL.mkdir(parents=True, exist_ok=True)
    drop_broken_copies()
    miss = missing_downloads()
    here = {x["size"] for x in lock_entries(include_optional=True) if (DL / x["archive"]).exists() and x not in miss}
    need = {}
    for x in miss:
        need.setdefault(x["size"], []).append(x)
    fits, others, already, last = [], [], 0, time.time()
    tell("look", f"Looking through {src} ...")
    for folder, dirs, names in os.walk(src):
        if Path(folder) == DL:
            dirs[:] = []
            continue
        dirs[:] = [d for d in dirs if not leads_elsewhere(os.path.join(folder, d))]
        for n in names:
            p = Path(folder, n)
            try:
                size = p.stat().st_size
            except OSError:
                continue
            if p.suffix.lower() in PARTIAL:
                continue
            if size in need:
                fits.append((p, size))
            elif p.suffix.lower() in ARCHIVES:
                if size in here:
                    already += 1
                else:
                    others.append((p, size))
        if time.time() - last > 2:
            last = time.time()
            tell("look", f"Looking through {folder} ...")
    copied, total, problem = [], 0, None
    for n, (p, size) in enumerate(fits, 1):
        cands = [x for x in need[size] if x["archive"] not in copied]
        if not cands:
            already += 1   # the same file twice in there
            continue
        what = f"Copying {n} of {len(fits)}: {cands[0]['mo2_name']}"
        tell("copy", f"{what} ({size / 1e6:.0f} MB)" if size >= 1e6 else what)
        step = [time.time()]

        def progress(done):
            if time.time() - step[0] > 2:
                step[0] = time.time()
                tell("copy", f"{what} ({done / 1e9:.1f} of {size / 1e9:.1f} GB)")
        try:
            x = copy_checked(p, cands, progress)
        except OSError as e:
            if disk_full(e):
                problem = f"Then the drive was full: make room on {drive_of(DL)[1]} and pick the folder again."
                break
            if not src.exists():
                problem = "Then the folder couldn't be read any more. Is the stick still plugged in? Pick it again to go on."
                break
            others.append((p, size))
            continue
        if x:
            copied.append(x["archive"])
            total += size
            tell("copied", f"copied {x['archive']}", archive=x["archive"])
        else:
            others.append((p, size))
    left = missing_downloads()
    every = whole_list(left)
    wrong = [{"file": p.name, "archive": x["archive"], "mod": x["mo2_name"]} for p, _ in others
             for x in [nx.meant(p.name, every)[0]] if x in left]
    files = lambda n: f"{n} file{'' if n == 1 else 's'}"
    text = f"{files(len(copied) + already)} matched"
    if copied:
        text += f": {len(copied)} copied ({gb(total)})" + (f", {already} here already" if already else "")
    elif already:
        text += ", here already"
    text = [text + "."]
    if others:
        mods = sorted({w["mod"] for w in wrong})
        names = ", ".join(mods[:3]) + (" and others" if len(mods) > 3 else "")
        text.append(f"{files(len(others))} did not match" + (f"; {len(wrong)} of them look{'s' if len(wrong) == 1 else ''} like another version or a broken copy ({names})" if wrong else "") + ".")
    if problem:
        text.append(problem)
    tell("result", " ".join(text), copied=copied, already=already, unmatched=len(others), wrong=wrong, problem=problem)
    if not a.json:
        for w in wrong:
            print(f"   not taken: {w['file']}")
        print(f"still missing: {files(len(left))}" if left else "all needed archives are present")
    return 1 if problem else 0


def cmd_pages(a) -> int:
    """What Nexus says about some files of the list, as JSON: {"file number": "gone", "archived", "old" or "current"}. Empty
    when Nexus doesn't answer."""
    numbers = {int(n) for n in a.files.split(",") if n.strip()}
    pairs = [(x["nexus"]["mod"], x["nexus"]["file"]) for x in lock_entries(include_optional=True) if x.get("nexus") and x["nexus"]["file"] in numbers]
    try:
        print(json.dumps({str(n): v["state"] for n, v in nx.look_up(pairs, timeout=10).items()}))
    except Exception:
        print("{}")
    return 0


def write_mo2_config() -> None:
    tpl = (KIT / "ModOrganizer.template.ini").read_bytes().decode("utf-8")
    fwd, bs = str(MO2).replace("\\", "/"), str(MO2).replace("\\", "\\\\")
    (MO2 / "ModOrganizer.ini").write_bytes(tpl.replace("__MO2_FWD__", fwd).replace("__MO2_BS__", bs).encode("utf-8"))
    (MO2 / "portable.txt").touch()


def set_resolution(prefs: Path) -> str:
    try:
        u = ctypes.windll.user32
        u.SetProcessDPIAware()
        w, h = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
    except Exception:
        return "could not read the screen size; left the makers'"
    raw = prefs.read_bytes()
    text = raw.decode("utf-8-sig")
    text = re.sub(r"(?m)^iSize W=.*?(\r?)$", lambda m: f"iSize W={w}{m.group(1)}", text)
    text = re.sub(r"(?m)^iSize H=.*?(\r?)$", lambda m: f"iSize H={h}{m.group(1)}", text)
    prefs.write_bytes((b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b"") + text.encode("utf-8"))
    return f"{w}x{h}"


def mods_with_root_files(inst_map: dict) -> list[str]:
    return [e["id"] for e in inst_map["mods"]
            if any(x.get("target") == "game_root" for x in e.get("archives", []))]


def remove_damaged_downloads() -> list[str]:
    """Archives that aren't what the host has: the size can be right although a copy or download was cut off."""
    cache = load_json(MD5_CACHE, {})
    bad = [x["archive"] for x in lock_entries() if (DL / x["archive"]).exists() and cached_md5(DL / x["archive"], cache) != x["md5"]]
    for name in bad:
        (DL / name).unlink()
        cache.pop(name, None)
    MD5_CACHE.parent.mkdir(parents=True, exist_ok=True)
    MD5_CACHE.write_text(json.dumps(cache), encoding="utf-8")
    return bad


def cmd_install(a) -> int:
    info = kit_info()
    if not check_mo2()[0]:
        sys.exit("MO2 is not installed yet: python -I tools/friend.py mo2")
    ok, why = check_stock_game()
    if not ok:
        sys.exit(f"the Stock Game is not ready ({why}): python -I tools/friend.py stock-game")
    miss = missing_downloads()
    if miss:
        sys.exit(f"{len(miss)} needed archive(s) are still missing: python -I tools/friend.py downloads")
    write_mo2_config()
    prof = MO2 / "profiles" / PROFILE
    prof.mkdir(parents=True, exist_ok=True)
    (prof / "saves").mkdir(exist_ok=True)
    first = not (prof / "SkyrimPrefs.ini").exists()
    for f in (KIT / "profile").iterdir():
        if f.is_file() and not (f.name.lower() == "skyrimprefs.ini" and not first):
            shutil.copy2(f, prof / f.name)  # SkyrimPrefs.ini is per-player: kept on updates
    if first:
        print(f"screen resolution: {set_resolution(prof / 'SkyrimPrefs.ini')}")
    gen = KIT / "generated"
    for d in sorted(gen.iterdir()) if gen.exists() else []:
        dest = MO2 / "mods" / d.name
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(d, dest)
        print(f"generated output: {d.name}")
    print("installing mods with the makers' exact recipes (this takes a while) ...", flush=True)
    r = run_skymod("build")
    if r.returncode != 0:
        bad = remove_damaged_downloads()
        if bad:
            sys.exit(f"{len(bad)} downloaded file(s) were damaged and are deleted: {', '.join(bad)}. Try again: they are downloaded once more")
        sys.exit("skymod build failed (see above)")
    inst_map = core.load_json(PROJECT / "modlist" / "install.json")
    by_name = {e["mo2_name"]: e for e in inst_map["mods"] if "mo2_name" in e}
    # The host's own edits inside mod folders (configs, behavior files patched in place), re-applied after every build.
    # Only into installed mods: a folder without a stamp would make skymod treat an optional mod as present.
    ov = KIT / "overrides"
    ov_files = sorted(f for f in ov.rglob("*") if f.is_file()) if ov.exists() else []
    current = {f.relative_to(ov).as_posix() for f in ov_files}
    # An edit the host dropped must not stay behind: reinstall that mod from its archive to get the original file back.
    prev_info = load_json(Path(a.previous) / "kit-info.json", {}) if getattr(a, "previous", None) else {}
    applied = set(state().get("applied_overrides", prev_info.get("overrides", info.get("overrides", []))))
    restore = sorted({x.split("/", 1)[0] for x in applied - current})
    ids = [by_name[m]["id"] for m in restore
           if m in by_name and not by_name[m].get("generated") and not by_name[m].get("local")]
    if ids:
        print(f"restoring original files in {restore} (the makers dropped their edits there)", flush=True)
        if run_skymod("build", "--only", ",".join(ids), "--force").returncode != 0:
            sys.exit("skymod build failed (see above)")
    n = 0
    for f in ov_files:
        mod, rel = f.relative_to(ov).parts[0], Path(*f.relative_to(ov).parts[1:])
        if (MO2 / "mods" / mod / ".skymod-stamp").exists():
            (MO2 / "mods" / mod / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, MO2 / "mods" / mod / rel)
            n += 1
    if n:
        print(f"applied {n} edit(s) of the makers on top of the installed mods")
    # Root files (SKSE loader...) that differ from the host's: reinstall the mods that put them there.
    diff = stock_differences(info)
    if diff and only_root_files(diff, info):
        ids = mods_with_root_files(inst_map)
        print(f"re-placing the mods' game-root files ({', '.join(p for _, p in diff)})", flush=True)
        if ids and run_skymod("build", "--only", ",".join(ids), "--force").returncode != 0:
            sys.exit("skymod build failed (see above)")
    # Generated outputs too big to ship are rebuilt here; the builds are deterministic, so verify compares hashes.
    if any(e.get("regenerate") == "bodyslide" for e in inst_map["mods"]):
        from skylib import bodyslide
        out = MO2 / "mods" / bodyslide.OUTPUT_MOD
        if info.get("bodyslide_sha1") and out.exists() and bodyslide.output_hash(out)[1] == info["bodyslide_sha1"]:
            print("BodySlide body meshes already match the makers': not rebuilt")   # update.ps1 waits for "BodySlide body meshes"
        else:
            print("rebuilding the BodySlide body meshes with the makers' groups and presets (1-2 minutes) ...", flush=True)
            if run_skymod("bodyslide").returncode != 0:
                sys.exit("BodySlide could not build the body meshes (the reason is above). If a message of Mod Organizer or BodySlide is open, "
                         "read it and close it, then try again. An antivirus program can be what stops them.")
            if run_skymod("build").returncode != 0:  # enables the now-filled BodySlide Output mod
                sys.exit("skymod build failed (see above)")
    save_state(installed_kit=info["kit_id"], verified_kit=None, identical=None, applied_overrides=sorted(current))
    print("install finished: next run  python -I tools/friend.py verify")
    return 0


def cmd_prune(a) -> int:
    """Delete what the host removed from the list: mod folders skymod installed (or generated ones the previous
    list had) that the current install.json no longer names, and archives the previous lock had but this one
    doesn't. Never touches anything the kit did not put there."""
    imap = core.load_json(PROJECT / "modlist" / "install.json")
    keep = {e["mo2_name"] for e in imap["mods"] if "mo2_name" in e}
    keep |= {f"{e['separator']}_separator" for e in imap["mods"] if "separator" in e}
    prev = Path(a.previous) if a.previous else None
    prev_inst = load_json(prev / "install.json", {"mods": []}) if prev else {"mods": []}
    # local generated mods (distant LOD) are built on this PC, not put there by the kit: never removed here
    prev_gen = {e["mo2_name"] for e in prev_inst["mods"] if e.get("generated") and not e.get("local") and "mo2_name" in e}
    removed = []
    mods = MO2 / "mods"
    for d in sorted(mods.iterdir()) if mods.exists() else []:
        if not d.is_dir() or d.name in keep:
            continue
        only_meta = all(p.name == "meta.ini" for p in d.iterdir())
        if (d / ".skymod-stamp").exists() or d.name in prev_gen or (d.name.endswith("_separator") and only_meta):
            procs.close_leftover_helpers(d)  # Skyrim Together's leftover TPProcess.exe would lock its folder
            shutil.rmtree(d)
            removed.append(d.name)
    for n in removed:
        print(f"removed mod folder {n}")
    freed = 0
    prev_lock = load_json(prev / "downloads.lock.json") if prev else None
    if prev_lock:
        now = {x["archive"] for x in load_json(LOCK)["archives"]}
        for name in sorted({x["archive"] for x in prev_lock["archives"]} - now):
            for p in (DL / name, DL / (name + ".meta")):
                if p.exists():
                    freed += p.stat().st_size
                    p.unlink()
                    if p.suffix != ".meta":
                        print(f"removed old download {name}")
    print(f"prune: {len(removed)} mod folder(s) removed, {freed / 1e6:.0f} MB of old downloads freed")
    return 0


def cmd_verify(a) -> int:
    info = kit_info()
    problems = []

    print("== downloads (md5)" + ("" if getattr(a, "full", False) else ", unchanged files from the cache (--full re-reads all)"))
    bad = []
    cache = {} if getattr(a, "full", False) else load_json(MD5_CACHE, {})
    for x in lock_entries():
        p = DL / x["archive"]
        if not p.exists():
            bad.append(f"missing {x['archive']}")
        elif p.stat().st_size != x["size"] or cached_md5(p, cache) != x["md5"]:
            cache.pop(p.name, None)
            bad.append(f"corrupt {x['archive']} (delete it and download again)")
    WORK.mkdir(exist_ok=True)
    MD5_CACHE.write_text(json.dumps(cache), encoding="utf-8")
    print(f"   {len(lock_entries()) - len(bad)} ok" + "".join(f"\n   {b}" for b in bad))
    problems += bad

    print("== Stock Game vs the makers'")
    sg = [f"{kind} {path}" for kind, path in stock_differences(info)]
    print(f"   {len(info['stock_game_files'])} files in the makers' list, {len(sg)} difference(s)" + "".join(f"\n   {s}" for s in sg[:40]))
    problems += sg

    if info.get("bodyslide_sha1"):
        from skylib import bodyslide
        print("== BodySlide body meshes vs the makers'")
        n, digest = bodyslide.output_hash(MO2 / "mods" / bodyslide.OUTPUT_MOD)
        ok = digest == info["bodyslide_sha1"]
        print(f"   {n} files, {'identical' if ok else 'DIFFERENT'} (sha1 {digest[:12]}, the makers' {info['bodyslide_sha1'][:12]})")
        if not ok:
            problems.append("BodySlide output differs from the makers': run  python -I tools/friend.py install  again")

    print("== mod setup check")
    r = run_skymod("check", capture=True)
    errs = [l.strip() for l in r.stdout.splitlines() if "[ERROR]" in l]
    m = re.search(r"(\d+) warning", r.stdout)
    print(f"   {len(errs)} error(s); {m.group(1) if m else '?'} warning(s) (warnings mirror the makers' own "
          "unfinished items: ignore them)" + "".join(f"\n   {e}" for e in errs))
    if r.returncode not in (0, 1):
        print(r.stdout[-1500:], r.stderr[-1500:])
        problems.append("skymod check crashed")
    problems += errs

    print("== co-op fingerprint vs the release")
    r = run_skymod("fingerprint", "--out", str(MY_FP), capture=True)
    if r.returncode != 0:
        print(r.stdout[-1500:], r.stderr[-1500:])
        sys.exit("fingerprint failed")
    mine_fp, host_fp = core.load_json(MY_FP), core.load_json(HOST_FP)
    identical = mine_fp["coop_fingerprint"] == host_fp["coop_fingerprint"]
    for line in core.diff_fingerprints(host_fp, mine_fp):
        print(f"   {line}")
    save_state(verified_kit=info["kit_id"], identical=identical, fingerprint=mine_fp["coop_fingerprint"])
    if identical and not problems:
        print(f"\nRESULT: IDENTICAL to the makers' release (fingerprint {mine_fp['coop_fingerprint']}). Ready to play.")
        return 0
    if identical:
        print(f"\nRESULT: fingerprint matches ({mine_fp['coop_fingerprint']}) but {len(problems)} problem(s) above need fixing.")
        return 1
    print(f"\nRESULT: DIFFERENT from the makers' release (mine {mine_fp['coop_fingerprint']}, theirs {host_fp['coop_fingerprint']}). "
          f"Send the makers {MY_FP.name} and the lines above.")
    return 1


def cmd_run(a) -> int:
    pc = first_page(check_stock_game()[0])
    if pc.get("checks"):
        print_first_page(pc)
    pre_bad = [(n, d) for n, ok, d in check_prereqs(check_stock_game()[0] or bool(only_too_much())) if not ok]
    if pre_bad:
        print("Prerequisites missing:")
        for n, d in pre_bad:
            print(f"  {n}: {d}")
        return 2
    if cmd_mo2(a):
        return 1
    if not check_stock_game()[0]:
        if not only_too_much() and any(not ok for _, ok, _ in check_depots()):
            print("\nPERSON NEEDED - Steam depots:\n" + depot_instructions())
            return 2
        if cmd_stock_game(a):
            return 1
    a.all = False
    cmd_adopt(a)   # what the person has already isn't downloaded again
    cmd_fetch_direct(a)
    miss = missing_downloads()
    if miss:
        print(f"\n{len(miss)} archive(s) still to download from Nexus: python -I tools/friend.py downloads")
        return 2
    if state().get("installed_kit") != kit_info()["kit_id"]:
        cmd_install(a)
    return cmd_verify(a)


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("status"); s.add_argument("--json", action="store_true"); s.set_defaults(fn=cmd_status)
    s = sub.add_parser("mo2"); s.set_defaults(fn=cmd_mo2)
    s = sub.add_parser("stock-game"); s.set_defaults(fn=cmd_stock_game)
    s = sub.add_parser("downloads"); s.add_argument("--json", action="store_true")
    s.add_argument("--all", action="store_true", help="include optional (disabled) mods"); s.set_defaults(fn=cmd_downloads)
    s = sub.add_parser("fetch-direct"); s.add_argument("--all", action="store_true"); s.set_defaults(fn=cmd_fetch_direct)
    for name, fn in (("adopt", cmd_adopt), ("run", cmd_run)):
        s = sub.add_parser(name)
        s.add_argument("--from", dest="src", help="folder to pick finished downloads from (default: your Downloads folder)")
        g = s.add_mutually_exclusive_group()
        g.add_argument("--copy", action="store_true", help="copy instead of move")
        g.add_argument("--link", action="store_true", help="hard-link instead of move (same drive only)")
        if name == "adopt":
            s.add_argument("--json", action="store_true", help="one JSON object: placed, missing, arriving, wrong")
            s.add_argument("--all", action="store_true", help="take the files of optional (disabled) mods too")
            s.add_argument("--since", type=float, help="report other versions only if they came after this time (seconds since 1970)")
        s.set_defaults(fn=fn)
    s = sub.add_parser("own-files"); s.set_defaults(fn=cmd_own_files)
    s.add_argument("--from", dest="src", required=True, help="a folder or stick with archives of your own; it is only read")
    s.add_argument("--json", action="store_true", help="one JSON object per step")
    s = sub.add_parser("pages"); s.set_defaults(fn=cmd_pages)
    s.add_argument("--files", required=True, help="Nexus file numbers, with commas")
    s = sub.add_parser("install"); s.set_defaults(fn=cmd_install)
    s.add_argument("--previous", help="folder with the previous kit's kit-info.json (set by the updater)")
    s = sub.add_parser("prune"); s.set_defaults(fn=cmd_prune)
    s.add_argument("--previous", help="folder with the previous kit's install.json and downloads.lock.json")
    s = sub.add_parser("verify"); s.set_defaults(fn=cmd_verify)
    s.add_argument("--full", action="store_true", help="re-read every download instead of using the checksum cache")
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
