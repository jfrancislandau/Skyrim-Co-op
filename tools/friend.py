"""friend - rebuild the host's co-op Skyrim setup on the second player's PC.

Run from the kit folder (the one holding CLAUDE.md). Every command is safe to re-run.

  python -I tools/friend.py status [--json]   # what is done, what is next (start here)
  python -I tools/friend.py run               # do every automatic step, stop where a person is needed
  python -I tools/friend.py mo2               # download + verify Mod Organizer 2.5.2
  python -I tools/friend.py stock-game        # build MO2/Stock Game from Steam + the two depots
  python -I tools/friend.py downloads [--json] [--all]   # archives still missing, with links
  python -I tools/friend.py fetch-direct      # download the non-Nexus archives (GitHub)
  python -I tools/friend.py adopt [--from DIR] [--copy|--link]   # pick up finished browser downloads
  python -I tools/friend.py install [--previous DIR]   # MO2 config + profile + generated files + install every mod
  python -I tools/friend.py prune [--previous DIR]     # delete mods/archives the host dropped from the list
  python -I tools/friend.py verify [--full]   # checksums, Stock Game, mod check, fingerprint vs the host

Nothing here changes the Steam install. All output goes under this folder (MO2/, .work/).
Updates: tools/update.ps1 (Update.cmd) fetches the host's latest kit and runs these steps in order.
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
import uuid
from pathlib import Path

if sys.version_info < (3, 10):
    sys.exit("Python 3.10 or newer is needed: winget install -e --id Python.Python.3.12 --scope user")

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from skylib import build as bld  # noqa: E402
from skylib import core  # noqa: E402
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
DEPOTS = [  # Steam console: download_depot 489830 <depot> <manifest>
    {"depot": 489832, "manifest": "8042843504692938467", "what": "Skyrim - Shaders.bsa 1.6.1170",
     "files": {"Data/Skyrim - Shaders.bsa": (67308970, "4685203a8f115937e34fab3879c6b599734d8a913a698891866ed72385b5cfa5")}},
    {"depot": 489833, "manifest": "1914580699073641964", "what": "SkyrimSE.exe 1.6.1170",
     "files": {"SkyrimSE.exe": (37157144, "c434208894f07f604b852f29b8edc3a58c4de63de783373733e72b2b73f33be9")}},
]
DATA_1_7_104 = {"Data/Skyrim.esm": 249752131, "Data/Update.esm": 19121864, "Data/_ResourcePack.esl": 78483}
MIN_VCREDIST = (14, 40)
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


def downloads_folder() -> Path:
    """The user's real Downloads folder (it can be moved to another drive)."""
    try:
        guid = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID("374DE290-123F-4565-9164-39C4925E467B").bytes_le)
        out = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out)) == 0:
            return Path(out.value)
    except Exception:
        pass
    return Path.home() / "Downloads"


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


def download(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "SkyrimCoopKit/1.0"})
    with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as fh:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while chunk := r.read(1 << 20):
            fh.write(chunk)
            done += len(chunk)
            if total and done % (16 << 20) < (1 << 20):
                print(f"    {done / 1e6:.0f} / {total / 1e6:.0f} MB", flush=True)
    part.replace(dest)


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
                    "if Steam has a newer version than 1.7.104, tell the host"))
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
    need = (tree_size(game) if game else 16e9) + sum(x["size"] for x in lock_entries()) * 3 + 5e9
    have = need_more = 0
    try:
        free = shutil.disk_usage(PROJECT).free
        have = free + tree_size(STOCK) + tree_size(DL) + tree_size(MO2 / "mods")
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
        return False, f"{len(diff)} difference(s) from the host's Stock Game: " + \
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
    direct = [x for x in miss if x.get("direct_url")]
    nexus = [x for x in miss if not x.get("direct_url")]
    need = lock_entries()
    detail = [f"{len(need) - len(miss)}/{len(need)} archives present"]
    if miss:
        detail.append(f"missing {len(miss)} ({sum(x['size'] for x in miss) / 1e9:.2f} GB): "
                      f"{len(nexus)} from Nexus (browser), {len(direct)} direct")
    nxt = ("python -I tools/friend.py fetch-direct" if direct else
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
                   "detail": [f"IDENTICAL to the host (fingerprint {st.get('fingerprint')})" if ver_ok else
                              ("last verify found differences: see python -I tools/friend.py verify"
                               if st.get("verified_kit") == info["kit_id"] else "not verified yet")],
                   "next": "python -I tools/friend.py verify"})

    nxt = next((s for s in stages if not s["ok"]), None)
    if a.json:
        print(json.dumps({"kit": info["kit_id"], "host_fingerprint": info["host_fingerprint"], "stages": stages,
                          "prereqs": [{"name": n, "ok": ok, "detail": d} for n, ok, d in pre],
                          "directx_setup": directx_setup(steam_dir()) if any(n == DIRECTX_ITEM and not ok for n, ok, _ in pre) else None,
                          "depot_lines": [f"download_depot {APP} {d['depot']} {d['manifest']}" for d in DEPOTS],
                          "next_stage": nxt and nxt["stage"], "done": nxt is None}, indent=1))
        return 0
    print(f"Kit {info['kit_id']}  (host fingerprint {info['host_fingerprint']})")
    for s in stages:
        print(f"[{'OK' if s['ok'] else 'TODO'}] {s['stage']}")
        for d in s["detail"]:
            print(f"       {d}")
    if nxt:
        print(f"\nNEXT ({nxt['stage']}): {nxt['next']}")
    else:
        print("\nDONE: this PC matches the host. Launch MO2\\ModOrganizer.exe > 'Skyrim Together Reborn' > Run.")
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
            sys.exit(f"MO2 files do not match the host's 2.5.2 ({why}); deleted the download, run again")
    for d in ("mods", "downloads", "overwrite", "profiles"):
        (MO2 / d).mkdir(exist_ok=True)
    (MO2 / "portable.txt").touch()
    print("MO2 2.5.2 installed and verified")
    return 0


def cmd_stock_game(a) -> int:
    info = kit_info()
    extra = only_too_much()
    if extra:
        for rel in extra:
            (STOCK / rel).unlink()
        print(f"removed {len(extra)} file(s) the host's Stock Game does not have: {', '.join(extra[:30])}")
        ok, why = check_stock_game()
        print(f"Stock Game: {why}")
        return 0 if ok else 1
    dep_bad = [d for d, ok, _ in check_depots() if not ok]
    if dep_bad:
        print(depot_instructions())
        return 2
    game = skyrim_dir(steam_dir())
    if not game:
        sys.exit("Skyrim Special Edition is not installed in Steam")
    bad = [k for k, n in DATA_1_7_104.items() if (game / k).stat().st_size != n]
    if bad:
        sys.exit(f"the Steam install is not 1.7.104 ({bad}); the host's setup uses 1.7.104 data")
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
        print(f"removed {len(removed)} file(s) the host's Stock Game does not have (from earlier mods in the Steam copy):")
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
    miss = missing_downloads(a.all)
    if a.json:
        print(json.dumps([{"mod": x["mo2_name"], "archive": x["archive"], "size": x["size"], "md5": x["md5"],
                           "optional": not x["enabled"],
                           "url": (x.get("nexus") or {}).get("url") or x.get("direct_url"),
                           "source": "direct" if x.get("direct_url") else "nexus"} for x in miss], indent=1))
        return 0
    if not miss:
        print("all needed archives are present")
        return 0
    print(f"{len(miss)} archive(s) missing, {sum(x['size'] for x in miss) / 1e9:.2f} GB. Download each, then: "
          f"python -I tools/friend.py adopt   (watches {downloads_folder()})")
    for i, x in enumerate(miss, 1):
        url = (x.get("nexus") or {}).get("url") or x.get("direct_url")
        print(f"{i:3}. {x['mo2_name'][:40]:40} {x['size'] / 1e6:8.1f} MB  {url}"
              + ("  [direct: friend.py fetch-direct]" if x.get("direct_url") else ""))
    return 1


def cmd_fetch_direct(a) -> int:
    rc = 0
    for x in missing_downloads(a.all):
        if not x.get("direct_url"):
            continue
        dest = DL / x["archive"]
        print(f"downloading {x['archive']} ({x['size'] / 1e6:.1f} MB)")
        try:
            download(x["direct_url"], dest)
        except Exception as e:
            print(f"  FAILED: {e}")
            rc = 1
            continue
        if dest.stat().st_size != x["size"] or md5(dest) != x["md5"]:
            dest.unlink()
            print("  FAILED: checksum does not match the host's file; deleted")
            rc = 1
        else:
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
    shutil.copy2(src, part)
    part.replace(dest)
    if not keep:
        try:
            src.unlink()
        except OSError:
            pass  # somebody still has it open: the copy is what counts


def cmd_adopt(a) -> int:
    src = Path(a.src) if a.src else downloads_folder()
    want = {}
    for x in lock_entries(include_optional=True):
        want.setdefault(x["size"], []).append(x)
    DL.mkdir(parents=True, exist_ok=True)
    placed = 0
    for p in sorted(src.iterdir()) if src.exists() else []:
        if not p.is_file() or p.stat().st_size not in want:
            continue
        have = lambda f: f.exists() and f.stat().st_size == p.stat().st_size  # a half copied one is replaced
        cands = [x for x in want[p.stat().st_size] if not have(DL / x["archive"])]
        if not cands:
            continue
        h = md5(p)
        x = next((c for c in cands if c["md5"] == h), None)
        if not x:
            continue
        dest = DL / x["archive"]
        if a.link:
            dest.unlink(missing_ok=True)
            os.link(p, dest)
        else:
            bring(p, dest, keep=a.copy)
        placed += 1
        print(f"adopted {x['archive']}")
    print(f"{placed} file(s) placed from {src}")
    miss = missing_downloads()
    print(f"still missing: {len(miss)} needed archive(s)" if miss else "all needed archives are present")
    partial = [p.name for p in src.glob("*") if p.suffix.lower() in (".crdownload", ".part", ".tmp")] if src.exists() else []
    if partial:
        print(f"{len(partial)} download(s) still in progress in {src}")
    return 0 if not miss else 1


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
        return "could not read the screen size; left the host's"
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
    print("installing mods with the host's exact recipes (this takes a while) ...", flush=True)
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
        print(f"restoring original files in {restore} (the host dropped its edits there)", flush=True)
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
        print(f"applied {n} host edit(s) on top of the installed mods")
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
            print("BodySlide body meshes already match the host's: not rebuilt")
        else:
            print("rebuilding the BodySlide body meshes with the host's groups and presets (1-2 minutes) ...", flush=True)
            if run_skymod("bodyslide").returncode != 0:
                sys.exit("BodySlide rebuild failed (see above)")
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

    print("== Stock Game vs the host's")
    sg = [f"{kind} {path}" for kind, path in stock_differences(info)]
    print(f"   {len(info['stock_game_files'])} host files, {len(sg)} difference(s)" + "".join(f"\n   {s}" for s in sg[:40]))
    problems += sg

    if info.get("bodyslide_sha1"):
        from skylib import bodyslide
        print("== BodySlide body meshes vs the host's")
        n, digest = bodyslide.output_hash(MO2 / "mods" / bodyslide.OUTPUT_MOD)
        ok = digest == info["bodyslide_sha1"]
        print(f"   {n} files, {'identical' if ok else 'DIFFERENT'} (sha1 {digest[:12]}, host {info['bodyslide_sha1'][:12]})")
        if not ok:
            problems.append("BodySlide output differs from the host's: run  python -I tools/friend.py install  again")

    print("== mod setup check")
    r = run_skymod("check", capture=True)
    errs = [l.strip() for l in r.stdout.splitlines() if "[ERROR]" in l]
    m = re.search(r"(\d+) warning", r.stdout)
    print(f"   {len(errs)} error(s); {m.group(1) if m else '?'} warning(s) (warnings mirror the host's own "
          "unfinished items: ignore them)" + "".join(f"\n   {e}" for e in errs))
    if r.returncode not in (0, 1):
        print(r.stdout[-1500:], r.stderr[-1500:])
        problems.append("skymod check crashed")
    problems += errs

    print("== co-op fingerprint vs the host")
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
        print(f"\nRESULT: IDENTICAL to the host (fingerprint {mine_fp['coop_fingerprint']}). Ready to play.")
        return 0
    if identical:
        print(f"\nRESULT: fingerprint matches ({mine_fp['coop_fingerprint']}) but {len(problems)} problem(s) above need fixing.")
        return 1
    print(f"\nRESULT: DIFFERENT from the host (mine {mine_fp['coop_fingerprint']}, host {host_fp['coop_fingerprint']}). "
          f"Send the host {MY_FP.name} and the lines above.")
    return 1


def cmd_run(a) -> int:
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
    cmd_fetch_direct(a)
    cmd_adopt(a)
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
        s.set_defaults(fn=fn)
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
