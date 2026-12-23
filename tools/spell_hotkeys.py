"""Build the "Spell Hotkeys" mod: put spells, powers and shouts on mouse buttons and number keys.

  python -I tools/spell_hotkeys.py           # test, then (re)write MO2/mods/Spell Hotkeys
  python -I tools/spell_hotkeys.py --check   # the same, building twice: stop unless both DLLs are identical
  python -I tools/spell_hotkeys.py --test    # only the tests (no game files needed)

  --install DIR  the folder that holds MO2, when this runs from a git worktree
  --out DIR      write the mod somewhere else

In game (COOP_GUIDE.md has the player's version): in the magic menu, press a key over a spell to put it on that
key for the right hand, again for the left, again to take it off; the list shows the keys. While playing, the key
puts the spell in that hand and casts it: tap = one cast, hold = like holding the attack button.

A window at the top right of the HUD shows which spell is on which button. Home in the magic menu arranges its
buttons in rows and columns, saved per player in SpellHotkeys.ini next to the plugin's log.

Why a DLL of our own: the side buttons of MMO mice type 1-9, 0, Num + and Num -. The game's own favorites hotkeys
stop at 8, need every spell favorited first, and fire on 1-8 whatever a script mod does with those keys. The
plugin sees a key press before the game does, so a key with a spell on it does only that.

Source: tools/spell-hotkeys (hotkeys.h: what a press does, window.h: the window and its arrangement, both tested
without the game; plugin.cpp: the game side).
It compiles against the SKSE source in MO2/downloads/skse64_2_02_06.7z, which is not copied into this project, with
the C++ tools of Visual Studio 2022. The addresses are for game 1.6.1170 only, and the DLL says so: SKSE refuses it
on any other version. Before building, every address is compared with the Address Library.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT / "tools"))
from skylib import build as skybuild, skse  # noqa: E402

SOURCE = PROJECT / "tools" / "spell-hotkeys"
TESTS = PROJECT / "tools" / "tests"  # test_spell_hotkeys.cpp (hotkeys.h alone), ..._dll.cpp (the finished DLL)
WORK = PROJECT / ".work" / "spell-hotkeys"
RUNTIME = "1.6.1170.0"
MOD_NAME, DLL_NAME = "Spell Hotkeys", "SpellHotkeys.dll"
SKSE_ARCHIVE = "skse64_2_02_06.7z"  # the last archive that ships SKSE's source; its addresses are for 1.6.1170
SKSE_SHA256 = "d7297f1a1d613e5265e1af4dbbfe8bd37a32719c1ccef363fc6187fa6eba0848"
SKSE_FILES = ["common/common/I*.cpp", "skse64/skse64_common/Relocation.cpp", "skse64/skse64/Game*.cpp",
              "skse64/skse64/Ni*.cpp", "skse64/skse64/HashUtil.cpp", "skse64/skse64/ScaleformAPI.cpp",
              "skse64/skse64/ScaleformValue.cpp"]
# /Brepro, relative paths and /pathmap (in compile_dll): the same source gives the same bytes in any folder
CL = ["cl", "/nologo", "/c", "/MP", "/O2", "/MT", "/EHsc", "/std:c++17", "/Brepro", "/W3", "/DNDEBUG",
      "/D_CRT_SECURE_NO_WARNINGS"]


def compiler_env() -> dict[str, str]:
    """The environment of a Visual Studio x64 command prompt."""
    vswhere = Path(os.environ["ProgramFiles(x86)"]) / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
    if not vswhere.is_file():
        raise SystemExit("Visual Studio with the C++ tools is needed to build this (vswhere.exe not found)")
    root = subprocess.run([str(vswhere), "-latest", "-products", "*", "-property", "installationPath", "-requires",
                           "Microsoft.VisualStudio.Component.VC.Tools.x86.x64"],
                          capture_output=True, text=True, check=True).stdout.strip()
    if not root:
        raise SystemExit("Visual Studio is installed without the C++ tools (Desktop development with C++)")
    bat = Path(root) / "VC" / "Auxiliary" / "Build" / "vcvars64.bat"
    out = subprocess.run(f'"{bat}" >nul && set', shell=True, capture_output=True, text=True, check=True).stdout
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


def run(args: list[str], cwd: Path, env: dict[str, str]) -> str:
    exe = shutil.which(args[0], path=env.get("PATH") or env.get("Path")) or args[0]
    p = subprocess.run([exe, *args[1:]], cwd=cwd, env=env, capture_output=True, text=True, errors="replace")
    if p.returncode:
        raise SystemExit(f"{Path(args[0]).name} failed ({p.returncode:#x}):\n{(p.stdout + p.stderr).strip()[-6000:]}")
    return p.stdout


def fresh(folder: Path) -> Path:
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    return folder


def test(env: dict[str, str], picture: Path | None) -> None:
    out = fresh(WORK / "test")
    rel = os.path.relpath(TESTS / "test_spell_hotkeys.cpp", out)
    run(["cl", "/nologo", "/EHsc", "/std:c++17", "/W4", "/WX", rel, "/Fe:test.exe"], out, env)
    print(run([str(out / "test.exe"), *([str(picture.resolve())] if picture else [])], out, env).rstrip())


def unpack_skse(install: Path) -> Path:
    archive = install / "MO2" / "downloads" / SKSE_ARCHIVE
    if not archive.is_file():
        raise SystemExit(f"{archive} is missing: SKSE's source is needed to build this")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    if digest != SKSE_SHA256:
        raise SystemExit(f"{SKSE_ARCHIVE} is not the archive this was written against (sha256 {digest})")
    dest = fresh(WORK / "skse")
    skybuild.extract(archive, dest)
    return next(dest.glob("skse64_*/src"))


def address_library(install: Path) -> dict[int, int]:
    """id -> address, from versionlib-*.bin (format 2)."""
    b = (install / "MO2/mods/Address Library for SKSE Plugins/SKSE/Plugins"
         / f"versionlib-{RUNTIME.replace('.', '-')}.bin").read_bytes()
    p = 24 + struct.unpack_from("<i", b, 20)[0]
    pointer, count = struct.unpack_from("<ii", b, p)
    p += 8

    def value(kind: int, last: int) -> int:
        nonlocal p
        if kind == 1:
            return last + 1
        fmt = {0: "<Q", 2: "<B", 3: "<B", 4: "<H", 5: "<H", 6: "<H", 7: "<I"}[kind]
        v = struct.unpack_from(fmt, b, p)[0]
        p += struct.calcsize(fmt)
        return {2: last + v, 4: last + v, 3: last - v, 5: last - v}.get(kind, v)

    found, last_id, last_at = {}, 0, 0
    for _ in range(count):
        kinds = b[p]
        p += 1
        last_id = value(kinds & 7, last_id)
        scaled = bool(kinds & 0x80)
        at = value(kinds >> 4 & 7, last_at // pointer if scaled else last_at)
        last_at = at * pointer if scaled else at
        found[last_id] = last_at
    return found


def check_addresses(install: Path) -> None:
    text = (SOURCE / "plugin.cpp").read_text(encoding="utf-8")
    ours = re.findall(r"RelocAddr<\w+> (\w+)\((0x[0-9A-Fa-f]+)\);\s*// id (\d+)", text)
    if len(ours) != text.count("\nRelocAddr<"):
        raise SystemExit("plugin.cpp: an address has no \"// id\" comment to check it by")
    library = address_library(install)
    wrong = [f"{name}: {at} here, {library.get(int(i), 0):#010x} in the Address Library (id {i})"
             for name, at, i in ours if library.get(int(i)) != int(at, 16)]
    if wrong:
        raise SystemExit("plugin.cpp has wrong addresses:\n  " + "\n  ".join(wrong))
    print(f"  {len(ours)} game addresses match the Address Library for {RUNTIME}")


def compile_dll(src: Path, env: dict[str, str], name: str) -> bytes:
    """Compile in a folder next to SKSE's source, by relative path, and return the DLL."""
    out = fresh(src / name)
    shutil.copytree(SOURCE, out / "plugin")
    # SKSE's own files need its forced include; the linker takes only what the plugin uses from the library
    includes = ["/I..", "/I../skse64", "/I../common", "/FIcommon/IPrefix.h", "/wd4996", "/wd4005",
                "/experimental:deterministic", f"/pathmap:{out}=."]
    files = sorted(f for pattern in SKSE_FILES for f in src.glob(pattern))
    run([*CL, *includes, "/w", *("../" + f.relative_to(src).as_posix() for f in files)], out, env)
    run(["lib", "/nologo", "/Brepro", "/OUT:skse.lib", *(f.stem + ".obj" for f in files)], out, env)
    run([*CL, *includes, "plugin/plugin.cpp"], out, env)
    run(["link", "/nologo", "/DLL", "/Brepro", "/OPT:REF", "/OPT:ICF", "/INCREMENTAL:NO", f"/OUT:{DLL_NAME}",
         "plugin.obj", "skse.lib", "user32.lib", "shell32.lib", "ole32.lib", "advapi32.lib", "comdlg32.lib"], out, env)
    return (out / DLL_NAME).read_bytes()


def test_dll(src: Path, env: dict[str, str]) -> None:
    out = src / "build"
    shutil.copy2(TESTS / "test_spell_hotkeys_dll.cpp", out / "test_dll.cpp")
    run(["cl", "/nologo", "/EHsc", "/std:c++17", "/W3", "/I../skse64", "/I../common", "/FIcommon/IPrefix.h",
         "test_dll.cpp", "/Fe:test_dll.exe"], out, env)
    print(run([str(out / "test_dll.exe"), str(out / DLL_NAME)], out, env).rstrip())


def write_mod(mod: Path, dll: bytes) -> None:
    fresh(mod)
    plugins = mod / "SKSE" / "Plugins"
    plugins.mkdir(parents=True)
    (plugins / DLL_NAME).write_bytes(dll)
    (mod / "meta.ini").write_text("[General]\nmodid=0\nversion=generated\n"
                                  "comments=python -I tools/spell_hotkeys.py (source: tools/spell-hotkeys)\n",
                                  encoding="utf-8")
    info = skse.read_skse_plugin(plugins / DLL_NAME)
    ok, why = skse.compatibility(info, RUNTIME)
    if not ok:
        raise SystemExit(f"{DLL_NAME}: SKSE would refuse it: {why}")
    print(f"  wrote {mod} ({len(dll)} bytes, sha256 {hashlib.sha256(dll).hexdigest()[:12]}): {why}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="build twice and require identical DLLs")
    ap.add_argument("--test", action="store_true", help="only run the tests")
    ap.add_argument("--picture", type=Path, help="also draw the window, as the tests see it, into this SVG file")
    ap.add_argument("--install", type=Path, default=PROJECT, help="the folder that holds MO2")
    ap.add_argument("--out", type=Path, help="write the mod here instead of MO2/mods")
    args = ap.parse_args()
    env = compiler_env()
    test(env, args.picture)
    if args.test:
        return 0
    check_addresses(args.install)
    src = unpack_skse(args.install)
    dll = compile_dll(src, env, "build")
    test_dll(src, env)
    if args.check:
        if compile_dll(src, env, "again") != dll:
            print("  not deterministic: the two builds differ")
            return 1
        print("  deterministic: both builds identical")
    write_mod(args.out or args.install / "MO2" / "mods" / MOD_NAME, dll)
    return 0


if __name__ == "__main__":
    sys.exit(main())
