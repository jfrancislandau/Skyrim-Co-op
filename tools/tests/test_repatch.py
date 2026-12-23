"""Offline test of `skymod.py build` for a mod with recipe patches: python -I tools/tests/test_repatch.py

A throwaway project with small archives: new patches fetch only the files they touch from the archive, whatever folder
the mod's files are in, a full disk is one failed mod instead of a traceback, and a build that failed or was stopped
halfway is never taken for complete. Needs 7-Zip, like the build itself.
"""
from __future__ import annotations

import contextlib
import errno
import io
import json
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import skymod  # noqa: E402
from skylib import build as bld  # noqa: E402

PAGE, PLUGIN = "UI/index.html", "Mod.esp"
EDIT = {"edit": PAGE, "find": "old", "replace": "new"}
COPY = {"copy": "ours.js", "to": "UI/ours.js"}
FOMOD = ('<config><moduleName>Mod</moduleName><requiredInstallFiles><folder source="Main" destination="" priority="0"/>'
         '</requiredInstallFiles></config>')
real_extract = bld.extract


class Project:
    def __init__(self, folder: Path, files: dict[str, str], **archive):
        self.root, self.mod, self.unpacked = folder, folder / "MO2" / "mods" / "Mod", []
        for d in ("modlist", "MO2/mods", "MO2/downloads", "MO2/profiles/Coop"):
            (folder / d).mkdir(parents=True)
        (folder / "MO2" / "ModOrganizer.ini").write_text("[General]\ngamePath=.\nselected_profile=Coop\n")
        (folder / "ours.js").write_text("ours")
        with zipfile.ZipFile(folder / "MO2" / "downloads" / "mod.zip", "w") as z:
            for name, text in files.items():
                z.writestr(name, text)
        self.archive = {"file": "mod.zip", **archive}
        skymod.PROJECT, skymod.MO2_DIR, skymod.SCRATCH = folder, folder / "MO2", folder / ".work"

    def build(self, *patches: dict) -> tuple[int, str]:
        mods = [{"id": "mod", "mo2_name": "Mod", "archives": [self.archive], **({"patches": list(patches)} if patches else {})}]
        (self.root / "modlist" / "install.json").write_text(json.dumps({"mods": mods}))
        self.unpacked = []

        def extract(archive, dest, only=None):
            real_extract(archive, dest, only)
            self.unpacked += [p.name for p in Path(dest).rglob("*") if p.is_file()]
        bld.extract = extract
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = skymod.main(["build"])
        return code, out.getvalue()

    def files(self) -> dict[str, str]:
        return {p.relative_to(self.mod).as_posix(): p.read_text() for p in self.mod.rglob("*")
                if p.is_file() and p.name not in ("meta.ini", ".skymod-stamp")}


def check(tmp: Path, name: str, files: dict[str, str], everything: bool = False, **archive) -> Project:
    p = Project(tmp / name, files, **archive)
    assert p.build()[0] == 0
    before = p.files()
    assert before[PAGE] == "old page" and before["UI/big.bin"] == "big", before
    (p.mod / "UI/big.bin").write_text("the build must not touch this one")
    code, out = p.build(EDIT, COPY)
    assert code == 0 and "re-patching" in out, out
    assert p.files() == {**before, PAGE: "new page", "UI/ours.js": "ours", "UI/big.bin": "the build must not touch this one"}, p.files()
    assert everything or p.unpacked == ["index.html"], p.unpacked
    assert p.build(EDIT, COPY) == (0, "enabled mods: 1\n") and not p.unpacked, "the second build has nothing to do"
    p.build({**EDIT, "replace": "newer"})
    assert p.files()[PAGE] == "newer page" and "UI/ours.js" not in p.files()
    return p


def main() -> int:
    plain = {PLUGIN: "x", PAGE: "old page", "UI/big.bin": "big"}
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        p = check(tmp, "plain", plain)
        check(tmp, "excluded", plain, exclude=["*.txt"])
        check(tmp, "wrapped", {f"Mod 1.0/Data/{k}": v for k, v in plain.items()})
        check(tmp, "subdir", {f"Main/{k}": v for k, v in plain.items()} | {f"Other/{k}": "no" for k in plain}, everything=True, subdir="Main")
        check(tmp, "fomod", {"fomod/ModuleConfig.xml": FOMOD} | {f"Main/{k}": v for k, v in plain.items()}, everything=True)
        print("ok - new patches fetch only the files they touch, from where the mod's files are in the archive")

        # a full disk, while the archive is unpacked: 7-Zip's own message, or Windows'
        skymod.PROJECT, skymod.MO2_DIR, skymod.SCRATCH = p.root, p.root / "MO2", p.root / ".work"
        before, listed = p.files(), (p.root / "MO2/profiles/Coop/modlist.txt").read_text()
        for full in (RuntimeError("7z failed on mod.zip: ERROR: There is not enough space on the disk."), OSError(errno.ENOSPC, "No space left on device")):
            def extract(*_a):
                raise full
            good, bld.list_archive = bld.list_archive, extract
            code, out = p.build(EDIT)
            bld.list_archive = good
            assert code == 1 and "[ERROR] mod: not patched again, and retried next build" in out and "pace" in out, out
            assert p.files() == before and (p.root / "MO2/profiles/Coop/modlist.txt").read_text() == listed, "the mod stays as it was, and on"
        assert p.build(EDIT)[0] == 0 and p.files()[PAGE] == "new page", "retried"
        with zipfile.ZipFile(p.root / "MO2/downloads/mod.zip", "a") as z:   # an update of the mod: installed from scratch
            z.writestr("UI/more.html", "more")
        good, bld.install_archive = bld.install_archive, extract
        code, out = p.build(EDIT)
        bld.install_archive = good
        assert code == 1 and "[ERROR] mod: not installed, and retried next build" in out, out
        assert p.build(EDIT)[0] == 0 and p.files()[PAGE] == "new page" and p.files()["UI/more.html"] == "more"
        print("ok - a full disk is one failed mod, retried by the next build")

        # the new patches fail, or the build is closed halfway, and the recipe goes back to the old ones
        p = Project(tmp / "back", plain)
        assert p.build(EDIT, COPY)[0] == 0
        good, stamp = p.files(), p.mod / ".skymod-stamp"
        listed = stamp.read_text()
        broken = {"edit": PAGE, "find": "not there", "replace": "x"}
        other = {"copy": "ours.js", "to": "UI/other.js"}
        for _ in range(2):   # also when it fails twice in a row
            code, out = p.build(other, broken)
            assert code == 1 and "patch failed" in out and p.files() != good, out
        code, out = p.build(EDIT, COPY)
        assert code == 0 and p.files() == good and stamp.read_text() == listed, (out, p.files())
        assert p.build(EDIT, COPY)[1] == "enabled mods: 1\n", "and then there is nothing to do"

        class Killed(BaseException):
            pass

        def killed(*_a):
            raise Killed
        for step in ("apply_patches", "replace_file"):   # after the files were put back; while they are
            real, calls = getattr(bld, step), []

            def stop_at_the_second(*a):
                calls.append(a)
                return real(*a) if step == "replace_file" and len(calls) < 3 else killed()
            setattr(bld, step, stop_at_the_second)
            try:
                p.build(other)
                raise AssertionError("not stopped")
            except Killed:
                pass
            finally:
                setattr(bld, step, real)
            assert p.files() != good, "it was in the middle of it"
            code, out = p.build(EDIT, COPY)
            assert code == 0 and p.files() == good and stamp.read_text() == listed, (step, out, p.files())
        real, bld.install_archive = bld.install_archive, killed   # the same while a new version is installed
        archive, p.archive = p.archive, {**p.archive, "exclude": ["*.txt"]}
        try:
            p.build(EDIT, COPY)
        except Killed:
            pass
        bld.install_archive, p.archive = real, archive
        assert p.files() != good and p.build(EDIT, COPY)[0] == 0 and p.files() == good
        print("ok - a build that failed or was stopped halfway is repeated, also when the recipe goes back")
    print("all passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
