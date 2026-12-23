"""The patch that brings the health bars back after the Helgen intro (a recipe step for Alternate Perspective).

  python -I tools/helgen_hud_fix.py           # print the step for modlist/install.json
  python -I tools/helgen_hud_fix.py --check   # stop unless install.json holds exactly this step

From a git worktree, add --install <the folder with MO2>: the script is read from Alternate Perspective's download.

Why: the game has a "cart mode" that hides the HUD, and TrueHUD hides all its bars with it. When Alduin knocks you out,
APMQ101.knockoutPlayer turns it on, and only stage 160 of the quest MQ101 turns it off. The vanilla quest script sets that
stage when the player gets up from the chopping block, but it listens for that only if you were on the block: at stage
140, Alternate Perspective runs either the vanilla half (its cart start, MQQuickstart 6) or its own knockoutPlayer (its
normal start, MQQuickstart 7). So in the normal start nothing ever turns cart mode off, and the bars stay away until the
game is closed. No other script of the mod list sets that stage.

The fix adds one call at the end of knockoutPlayer, where the screen fades back in: Game.SetHudCartMode(false).
There is no Papyrus compiler here, so the step edits the compiled script. The call goes after the last instruction, so a
save made during the knock-out still fits. The step holds the script's sha256 before and after: if a mod update changes
the script, the build stops on it. Then rerun this; it also stops if the mod turns cart mode off itself.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import papyrus  # noqa: E402
from skylib import build  # noqa: E402

PROJECT = HERE.parent
MOD_ID = "alternate-perspective"
SCRIPT = "Scripts/APMQ101.pex"
FUNCTION = "knockoutPlayer"
CALL = ["callstatic", papyrus.Id("game"), papyrus.Id("SetHudCartMode"), papyrus.Id("::NoneVar"), False]


def recipe(project: Path = PROJECT) -> dict:
    mods = json.loads((project / "modlist" / "install.json").read_text(encoding="utf-8"))["mods"]
    return next(m for m in mods if m.get("id") == MOD_ID)


def original(install: Path) -> bytes:
    archive = install / "MO2" / "downloads" / recipe()["archives"][0]["file"]
    with zipfile.ZipFile(archive) as z:
        return z.read(SCRIPT)


def make_step(pex: bytes) -> dict:
    """The recipe step for this APMQ101.pex; SystemExit when the script no longer has the fault or looks different."""
    code = papyrus.read_pex(pex)["states"][""].get(FUNCTION.lower(), {}).get("code", [])
    modes = [c[4] for c in code if c[0] == "callstatic" and c[2].lower() == "sethudcartmode"]
    if False in modes:
        raise SystemExit(f"{FUNCTION} already turns cart mode off: take the patch out of the recipe")
    if modes != [True]:
        raise SystemExit(f"{FUNCTION} no longer turns cart mode on once: read the new script before patching")
    if any(c[0] in ("return", "jmp", "jmpt", "jmpf") for c in code):
        raise SystemExit(f"{FUNCTION} can now end early, so a call at its end may not run: read the new script")
    edits = papyrus.append_edits(pex, FUNCTION, CALL)
    done = build.edit_bytes(pex, edits)
    return {"edit": SCRIPT, "bytes": edits, "sha256": [hashlib.sha256(b).hexdigest() for b in (pex, done)]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--install", type=Path, default=PROJECT)
    a = ap.parse_args()
    step = make_step(original(a.install))
    if not a.check:
        print(json.dumps(step, indent=1))
        return 0
    if recipe().get("patches") != [step]:
        raise SystemExit("modlist/install.json does not hold this step: run without --check and put it there")
    print("install.json holds the right step")
    return 0


if __name__ == "__main__":
    sys.exit(main())
