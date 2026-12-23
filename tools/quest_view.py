"""Build the "Co-op Quest View" mod: each player's game sends its open quests to the others, for the panel in Skyrim
Together's overlay (modlist/patches/str-quest-view/coop-quest-view.js).

  python -I tools/quest_view.py           # test, then (re)write MO2/mods/Co-op Quest View
  python -I tools/quest_view.py --check   # the same, building twice: stop unless both DLLs are identical
  python -I tools/quest_view.py --test    # only the tests (no game files needed)

  --install DIR  the folder that holds MO2, when this runs from a git worktree
  --out DIR      write the mod somewhere else

Why: Skyrim Together sends a quest's stage once, when it happens, to whoever is in the party at that moment. It has no
catch-up, and side activities ("miscellaneous" quests) are not sent at all, so the second player's journal can't show
what the group is doing. The plugin only reads the journal and sends it as text through STR Plugin Messaging API.

Source: tools/quest-view (quests.h: what is sent and when, tested without the game; plugin.cpp: the game side). It is
built the way Spell Hotkeys is, see spell_hotkeys.py: SKSE's source from MO2/downloads, Visual Studio 2022, only for
game 1.6.1170, every address compared with the Address Library first.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT / "tools"))
import spell_hotkeys as build  # noqa: E402
from skylib import skse  # noqa: E402

TESTS = PROJECT / "tools" / "tests"  # test_quest_view.cpp (quests.h alone), test_quest_view_dll.cpp (the finished DLL)
MOD_NAME, DLL_NAME = "Co-op Quest View", "CoopQuestView.dll"
# The build steps are Spell Hotkeys'; only what they build differs
build.SOURCE, build.WORK, build.DLL_NAME = PROJECT / "tools" / "quest-view", PROJECT / ".work" / "quest-view", DLL_NAME


def test(env: dict[str, str]) -> None:
    out = build.fresh(build.WORK / "test")
    rel = os.path.relpath(TESTS / "test_quest_view.cpp", out)
    build.run(["cl", "/nologo", "/EHsc", "/std:c++17", "/W4", "/WX", "/D_CRT_SECURE_NO_WARNINGS", rel, "/Fe:test.exe"], out, env)
    print(build.run([str(out / "test.exe")], out, env).rstrip())


def test_dll(src: Path, env: dict[str, str]) -> None:
    out = src / "build"
    shutil.copy2(TESTS / "test_quest_view_dll.cpp", out / "test_dll.cpp")
    build.run(["cl", "/nologo", "/EHsc", "/std:c++17", "/W3", "/D_CRT_SECURE_NO_WARNINGS", "/I../skse64", "/I../common",
               "/FIcommon/IPrefix.h", "test_dll.cpp", "/Fe:test_dll.exe", "user32.lib"], out, env)
    print(build.run([str(out / "test_dll.exe"), str(out / DLL_NAME)], out, env).rstrip())


def write_mod(mod: Path, dll: bytes) -> None:
    plugins = build.fresh(mod) / "SKSE" / "Plugins"
    plugins.mkdir(parents=True)
    (plugins / DLL_NAME).write_bytes(dll)
    (mod / "meta.ini").write_text("[General]\nmodid=0\nversion=generated\n"
                                  "comments=python -I tools/quest_view.py (source: tools/quest-view)\n", encoding="utf-8")
    ok, why = skse.compatibility(skse.read_skse_plugin(plugins / DLL_NAME), build.RUNTIME)
    if not ok:
        raise SystemExit(f"{DLL_NAME}: SKSE would refuse it: {why}")
    print(f"  wrote {mod} ({len(dll)} bytes, sha256 {hashlib.sha256(dll).hexdigest()[:12]}): {why}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Build the Co-op Quest View mod.")
    ap.add_argument("--check", action="store_true", help="build twice and require identical DLLs")
    ap.add_argument("--test", action="store_true", help="only run the tests")
    ap.add_argument("--install", type=Path, default=PROJECT, help="the folder that holds MO2")
    ap.add_argument("--out", type=Path, help="write the mod here instead of MO2/mods")
    args = ap.parse_args()
    env = build.compiler_env()
    test(env)
    if args.test:
        return 0
    build.check_addresses(args.install)
    src = build.unpack_skse(args.install)
    dll = build.compile_dll(src, env, "build")
    test_dll(src, env)
    if args.check:
        if build.compile_dll(src, env, "again") != dll:
            print("  not deterministic: the two builds differ")
            return 1
        print("  deterministic: both builds identical")
    write_mod(args.out or args.install / "MO2" / "mods" / MOD_NAME, dll)
    return 0


if __name__ == "__main__":
    sys.exit(main())
