"""Build the "Same Bodies" mod: dead bodies lie in the same place for every player.

  python -I tools/body_sync.py           # test, then (re)write MO2/mods/Same Bodies
  python -I tools/body_sync.py --check   # the same, building twice: stop unless both DLLs are identical
  python -I tools/body_sync.py --test    # only the tests of the rules (no game files needed)

  --install DIR  the folder that holds MO2, when this runs from a git worktree
  --out DIR      write the mod somewhere else
  --measure      with --out: add the switch that makes it log what it sees and move nothing (tools/body-sync/measure.h)

Source: tools/body-sync (bodies.h: the rules, tested without the game; plugin.cpp: the game side). It is built like
Spell Hotkeys (tools/spell_hotkeys.py), whose build steps this borrows.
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
import spell_hotkeys as base  # noqa: E402
from skylib import skse  # noqa: E402

MOD_NAME = "Same Bodies"
TESTS = PROJECT / "tools" / "tests"
base.SOURCE = PROJECT / "tools" / "body-sync"
base.WORK = PROJECT / ".work" / "body-sync"
base.DLL_NAME = "SameBodies.dll"
# The two pieces of code plugin.cpp looks for before it trusts where Skyrim Together keeps an actor's owner
STR_EXE = "MO2/mods/Skyrim Together Reborn/SkyrimTogetherReborn/SkyrimTogether.exe"
STR_PROOF = [bytes.fromhex("48C7842488000000B0030000"), bytes.fromhex("0FB681F40000002401C3")]


def test(env: dict[str, str]) -> None:
    out = base.fresh(base.WORK / "test")
    rel = os.path.relpath(TESTS / "test_body_sync.cpp", out)
    base.run(["cl", "/nologo", "/EHsc", "/std:c++17", "/W4", "/WX", rel, "/Fe:test.exe"], out, env)
    print(base.run([str(out / "test.exe")], out, env).rstrip())


def check_str(install: Path) -> None:
    code = (install / STR_EXE).read_bytes()
    if any(code.count(proof) != 1 for proof in STR_PROOF):
        raise SystemExit("this Skyrim Together keeps an actor's owner somewhere else than 1.8.4 did: find the new place "
                         "(ActorExtension::onlineFlags) and change kOnlineFlags and the proof in plugin.cpp and here")
    print("  Skyrim Together keeps an actor's owner where plugin.cpp looks for it")


def test_dll(src: Path, env: dict[str, str]) -> None:
    out = src / "build"
    shutil.copy2(TESTS / "test_body_sync_dll.cpp", out / "test_dll.cpp")
    cl = ["cl", "/nologo", "/EHsc", "/std:c++17", "/W3", "/I../skse64", "/I../common", "/FIcommon/IPrefix.h", "test_dll.cpp"]
    base.run([*cl, "/DMESSAGING", "/LD", "/Fo:api.obj", "/Fe:STRPluginMessagingAPI.dll"], out, env)
    shutil.copy2(out / "STRPluginMessagingAPI.dll", out / "STRPluginMessagingBridge.dll")
    base.run([*cl, "/Fe:plain.exe", "ole32.lib"], out, env)
    # the plugin reads the program it runs in: this one gets the pieces of Skyrim Together it looks for
    (out / "together.exe").write_bytes((out / "plain.exe").read_bytes() + b"".join(STR_PROOF))
    measure = base.fresh(out / "measure")
    shutil.copy2(out / base.DLL_NAME, measure)
    (measure / base.DLL_NAME).with_suffix(".test").write_bytes(b"")  # the switch for the measuring mode
    for name, exe, dll in (("plain", "plain", out), ("together", "together", out), ("measure", "together", measure)):
        print(base.run([str(out / f"{exe}.exe"), str(dll / base.DLL_NAME), name], out, env).rstrip())


def write_mod(mod: Path, dll: bytes) -> None:
    base.fresh(mod)
    plugins = mod / "SKSE" / "Plugins"
    plugins.mkdir(parents=True)
    (plugins / base.DLL_NAME).write_bytes(dll)
    (mod / "meta.ini").write_text("[General]\nmodid=0\nversion=generated\n"
                                  "comments=python -I tools/body_sync.py (source: tools/body-sync)\n", encoding="utf-8")
    ok, why = skse.compatibility(skse.read_skse_plugin(plugins / base.DLL_NAME), base.RUNTIME)
    if not ok:
        raise SystemExit(f"{base.DLL_NAME}: SKSE would refuse it: {why}")
    print(f"  wrote {mod} ({len(dll)} bytes, sha256 {hashlib.sha256(dll).hexdigest()[:12]}): {why}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="build twice and require identical DLLs")
    ap.add_argument("--test", action="store_true", help="only run the tests of the rules")
    ap.add_argument("--install", type=Path, default=PROJECT, help="the folder that holds MO2")
    ap.add_argument("--out", type=Path, help="write the mod here instead of MO2/mods")
    ap.add_argument("--measure", action="store_true", help="only with --out: a copy that logs and moves nothing")
    args = ap.parse_args()
    if args.measure and not args.out:
        raise SystemExit("--measure needs --out: the mod in MO2/mods goes into releases")
    env = base.compiler_env()
    test(env)
    if args.test:
        return 0
    base.check_addresses(args.install)
    check_str(args.install)
    src = base.unpack_skse(args.install)
    dll = base.compile_dll(src, env, "build")
    test_dll(src, env)
    if args.check:
        if base.compile_dll(src, env, "again") != dll:
            print("  not deterministic: the two builds differ")
            return 1
        print("  deterministic: both builds identical")
    mod = args.out or args.install / "MO2" / "mods" / MOD_NAME
    write_mod(mod, dll)
    if args.measure:
        (mod / "SKSE" / "Plugins" / base.DLL_NAME).with_suffix(".test").write_bytes(b"")
        print("  with SameBodies.test: it only measures")
    return 0


if __name__ == "__main__":
    sys.exit(main())
