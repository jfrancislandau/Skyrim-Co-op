"""Offline test of the Helgen health bar patch: python -I tools/tests/test_helgen_hud_fix.py [folder with MO2]

Takes APMQ101.pex from Alternate Perspective's download, patches it the way skymod build does, and reads it back: one new
call at the end of knockoutPlayer, everything else as it was. It also checks that the build refuses a script the step was
not made for, and that the generator notices a mod update that fixed or rewrote the function.
It can't show TrueHUD's bars: that takes the game.
"""
from __future__ import annotations

import copy
import json
import sys
import tempfile
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOLS))
import helgen_hud_fix as fix  # noqa: E402
import papyrus  # noqa: E402
from skylib import build  # noqa: E402

INSTALL = Path(sys.argv[1]) if len(sys.argv) > 1 else fix.PROJECT
QUIET = lambda *_: None  # noqa: E731


def fails(kind, wanted: str, call, *args) -> None:
    try:
        call(*args)
    except kind as e:
        assert wanted in str(e), f"wrong error: {e}"
    else:
        raise AssertionError(f"no error, expected: {wanted}")


def without_offsets(pex: bytes) -> dict:
    script = papyrus.read_pex(pex)
    del script["at"]
    return script


def debug_lines(pex: bytes) -> dict:
    u16 = lambda at: int.from_bytes(pex[at:at + 2], "big")  # noqa: E731
    return {k: [u16(at + 2 + 2 * i) for i in range(u16(at))] for k, at in papyrus.read_pex(pex)["at"]["debug"].items()}


def cart_mode_after(pex: bytes) -> list[bool]:
    """Every value knockoutPlayer gives to the game's cart mode, in order (it has no branches)."""
    return [c[4] for c in papyrus.read_pex(pex)["states"][""]["knockoutplayer"]["code"] if c[2:3] == ["SetHudCartMode"]]


def main() -> None:
    old = fix.original(INSTALL)
    step = fix.make_step(old)
    assert step == fix.make_step(old), "two runs differ"
    assert fix.recipe()["patches"] == [step], "install.json does not hold the step helgen_hud_fix.py makes"

    with tempfile.TemporaryDirectory() as tmp:
        mod = Path(tmp)
        target = mod / fix.SCRIPT
        target.parent.mkdir()
        target.write_bytes(old)
        assert build.check_patches(mod, [step], fix.PROJECT), "check accepts the unpatched script"
        build.apply_patches(mod, [step], fix.PROJECT, QUIET)
        new = target.read_bytes()
        assert not build.check_patches(mod, [step], fix.PROJECT), "check refuses the patched script"

        # a second run, an updated mod, a step that doesn't add up: each stops the build and leaves the file alone
        fails(RuntimeError, "was the mod updated?", build.apply_patches, mod, [step], fix.PROJECT, QUIET)
        updated = old.replace(b"knockoutPlayer", b"knockoutPlayeR")
        target.write_bytes(updated)
        fails(RuntimeError, "was the mod updated?", build.apply_patches, mod, [step], fix.PROJECT, QUIET)
        assert target.read_bytes() == updated
        wrong = copy.deepcopy(step)
        wrong["bytes"][-1][2] = wrong["bytes"][-1][2][:-2] + "01"
        target.write_bytes(old)
        fails(RuntimeError, "does not give the file", build.apply_patches, mod, [wrong], fix.PROJECT, QUIET)
        assert target.read_bytes() == old

        # the text form of a step still works
        (mod / "a.txt").write_bytes(b"one two")
        text = {"edit": "a.txt", "find": "two", "replace": "three"}
        assert build.check_patches(mod, [text], fix.PROJECT)
        build.apply_patches(mod, [text], fix.PROJECT, QUIET)
        assert (mod / "a.txt").read_bytes() == b"one three" and not build.check_patches(mod, [text], fix.PROJECT)

    # only the end of knockoutPlayer changed
    a, b = without_offsets(old), without_offsets(new)
    code = b["states"][""]["knockoutplayer"]["code"]
    assert code[-1] == ["callstatic", "game", "SetHudCartMode", "::NoneVar", False] and type(code[-1][4]) is bool, code[-1]
    assert code[-2][:2] == ["callmethod", "PlayIdle"], "the call belongs after the get-up animation starts"
    del code[-1]
    assert json.dumps(a) == json.dumps(b), "something else changed"
    # its debug lines still match its instructions; the other functions' are as they were
    was, now = debug_lines(old), debug_lines(new)
    key = next(k for k in was if k[2] == "knockoutplayer")
    assert len(was[key]) == len(code) and now[key] == was[key] + was[key][-1:], "debug lines of knockoutPlayer"
    assert {**was, key: None} == {**now, key: None}, "debug lines of another function changed"

    assert cart_mode_after(old) == [True] and cart_mode_after(new) == [True, False]

    # a fixed or rewritten mod is noticed
    fails(SystemExit, "already turns cart mode off", fix.make_step, new)
    fails(SystemExit, "read the new script", fix.make_step, old.replace(b"SetHudCartMode", b"SetHudCartModX"))
    fails(papyrus.PapyrusError, "not a name in this script", papyrus.append_edits, old, "knockoutPlayer",
          ["callstatic", papyrus.Id("game"), papyrus.Id("QuitToMainMenu"), papyrus.Id("::NoneVar")])
    print("ok: one call added at the end of knockoutPlayer, nothing else changed; other versions are refused")


if __name__ == "__main__":
    main()
