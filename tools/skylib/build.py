"""Deterministically build MO2 mod folders from downloaded archives + recipes."""
from __future__ import annotations

import configparser
import fnmatch
import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import fomod, mo2, plugins as plg

def find_7z() -> Path | None:
    """Full 7-Zip (7z.exe + 7z.dll; 7za/7zr cannot open .rar). SKYMOD_7Z overrides."""
    cands = [os.environ.get("SKYMOD_7Z", "")]
    cands += [str(Path(os.environ.get(v, "")) / "7-Zip" / "7z.exe") for v in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)")]
    cands.append(shutil.which("7z") or "")
    return next((Path(c) for c in cands if c and Path(c).is_file()), None)


SEVEN_ZIP = find_7z() or Path(r"C:\Program Files\7-Zip\7z.exe")


def _long(p: Path) -> Path:
    """Extended-length form, so temp extraction works past the 260-character path limit."""
    s = str(Path(p).resolve())
    return Path(s if s.startswith("\\\\?\\") or os.name != "nt" else "\\\\?\\" + s)


def file_md5(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def extract(archive: Path, dest: Path, only: list[str] | None = None) -> None:
    """Unpack everything, or only these files (named as list_archive names them)."""
    dest.mkdir(parents=True, exist_ok=True)
    pick = ["-spd", "--", *only] if only else []
    proc = subprocess.run([str(SEVEN_ZIP), "x", str(archive), f"-o{dest}", "-y", "-bso0", "-bsp0", *pick],
                          capture_output=True, text=True)
    if proc.returncode not in (0, 1):
        raise RuntimeError(f"7z failed on {archive.name}: {proc.stderr.strip()[:500]}")


def list_archive(archive: Path) -> list[tuple[str, bool]]:
    """(path in the archive, is it a folder?) of everything in it."""
    proc = subprocess.run([str(SEVEN_ZIP), "l", "-slt", "-ba", "-sccUTF-8", str(archive)], capture_output=True)
    if proc.returncode not in (0, 1):
        raise RuntimeError(f"7z can't list {archive.name}: {proc.stderr.decode('utf-8', 'replace').strip()[:500]}")
    out: list[tuple[str, bool]] = []
    for line in proc.stdout.decode("utf-8", "replace").splitlines():
        key, _, value = line.partition(" = ")
        if key == "Path":
            out.append((value, False))
        elif out and (key == "Folder" and value == "+" or key == "Attributes" and value.startswith("D")):
            out[-1] = (out[-1][0], True)
    return out


def _copy_tree(src: Path, dst: Path, include=None, exclude=None) -> int:
    n = 0
    for p in src.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(src).as_posix()
        low = rel.lower()
        if low.startswith("fomod/"):
            continue
        if include and not any(fnmatch.fnmatch(low, pat.lower()) for pat in include):
            continue
        if exclude and any(fnmatch.fnmatch(low, pat.lower()) for pat in exclude):
            continue
        out = dst / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, out)
        n += 1
    return n


def install_archive(archive: Path, mod_dir: Path, recipe: dict, active_plugins: set[str],
                    work_root: Path, log) -> list[str]:
    """Install one archive into mod_dir following recipe. Returns warnings."""
    warnings: list[str] = []
    with tempfile.TemporaryDirectory(dir=_long(work_root)) as tmp:
        tmp = Path(tmp)
        extract(archive, tmp)
        use_fomod = recipe.get("fomod", True) is not False
        cfg = fomod.find_module_config(tmp) if use_fomod and not recipe.get("subdir") else None
        if cfg:
            res = fomod.Resolver(tmp, recipe.get("fomod") if isinstance(recipe.get("fomod"), dict) else {},
                                 active_plugins=active_plugins)
            ops = res.resolve()
            for line in res.log:
                log(f"      fomod {line}")
            if res.unmatched:
                warnings += [f"{archive.name}: {u}" for u in res.unmatched]
            stage = tmp / "__stage__"
            stage.mkdir()
            warnings += fomod.apply_ops(ops, stage)
            # A FOMOD that installs into "Data\..." (MorphSync Together's "00 Core\Data\SKSE"): MO2's data checker
            # unwraps that folder, so the game sees the files. Without this they land in Data\Data and never load.
            for inner in [c for c in stage.iterdir() if c.is_dir() and c.name.lower() == "data"]:
                for child in list(inner.iterdir()):
                    if child.is_dir():
                        shutil.copytree(child, stage / child.name, dirs_exist_ok=True)
                    else:
                        shutil.copy2(child, stage / child.name)
                shutil.rmtree(inner)
                log(f"      unwrapped the FOMOD's top-level {inner.name}\\ folder")
            n = _copy_tree(stage, mod_dir, recipe.get("include"), recipe.get("exclude"))
        else:
            if recipe.get("subdir"):
                root = tmp / recipe["subdir"]
                if not root.is_dir():
                    raise RuntimeError(f"{archive.name}: subdir '{recipe['subdir']}' not in archive "
                                       f"(top level: {[c.name for c in tmp.iterdir()]})")
            else:
                root = mo2.find_data_root(tmp)
            for sub in recipe.get("bain", []) or []:
                n = _copy_tree(root / sub, mod_dir, recipe.get("include"), recipe.get("exclude"))
            if not recipe.get("bain"):
                n = _copy_tree(root, mod_dir, recipe.get("include"), recipe.get("exclude"))
        log(f"      {archive.name}: {n} files")
        if n == 0:
            warnings.append(f"{archive.name}: installed 0 files (check recipe)")
    return warnings


def install_only(archive: Path, mod_dir: Path, recipe: dict, wanted: set[str], work_root: Path) -> None:
    """Install just these files of an archive (paths in the mod) into mod_dir, from the same place as install_archive.

    Unpacks only them, unless the recipe has choices to resolve: Mantella needs 10 GB of free disk space otherwise."""
    names = list_archive(archive)
    fomod_here = recipe.get("fomod", True) is not False and any(
        n.replace("\\", "/").lower().endswith("fomod/moduleconfig.xml") for n, _ in names)
    if fomod_here or recipe.get("subdir") or recipe.get("bain"):
        install_archive(archive, mod_dir, recipe, set(), work_root, lambda *_a, **_k: None)
        return
    with tempfile.TemporaryDirectory(dir=_long(work_root)) as tmp:
        outline, files = Path(tmp) / "outline", Path(tmp) / "files"
        outline.mkdir()
        for name, folder in names:   # the first levels, empty: enough to see where the mod's files begin
            parts = Path(name).parts
            place = outline.joinpath(*parts[:5])
            if folder or len(parts) > 5:
                place.mkdir(parents=True, exist_ok=True)
            else:
                place.parent.mkdir(parents=True, exist_ok=True)
                place.touch()
        root = mo2.find_data_root(outline).relative_to(outline)
        low = {(root / w).as_posix().lower() for w in wanted}
        pick = [n for n, folder in names if not folder and Path(n).as_posix().lower() in low]
        if pick:
            extract(archive, files, pick)
            _copy_tree(files / root, mod_dir, recipe.get("include"), recipe.get("exclude"))


def install_to_root(archive: Path, game_root: Path, recipe: dict, work_root: Path, log) -> list[str]:
    """Copy loader files (SKSE loader, preloaders) next to SkyrimSE.exe. Returns installed names."""
    names = []
    with tempfile.TemporaryDirectory(dir=_long(work_root)) as tmp:
        tmp = Path(tmp)
        extract(archive, tmp)
        root = tmp / recipe["subdir"] if recipe.get("subdir") else tmp
        for p in root.iterdir():
            if not p.is_file():
                continue
            low = p.name.lower()
            if recipe.get("include") and not any(fnmatch.fnmatch(low, pat.lower()) for pat in recipe["include"]):
                continue
            if recipe.get("exclude") and any(fnmatch.fnmatch(low, pat.lower()) for pat in recipe["exclude"]):
                continue
            if low.endswith((".txt", ".md", ".json")) and not recipe.get("include"):
                continue
            shutil.copy2(p, game_root / p.name)
            names.append(p.name)
    log(f"      {archive.name}: {len(names)} file(s) -> game root {names}")
    return names


# Recipe "patches": small edits applied right after a mod's archives are installed, on both PCs.
#   {"copy": "<project-relative file>", "to": "<mod-relative path>"}  adds or replaces a file
#   {"edit": "<mod-relative file>", "find": "<text>", "replace": "<text>"}  the text must occur exactly once
#   {"edit": "<mod-relative file>", "bytes": [[<offset>, "<old hex>", "<new hex>"], ...], "sha256": ["<before>", "<after>"]}
#       for a binary file (a compiled script): only for exactly the file it was made from; a tool writes the step
# The install stamp records every step and the content of every copied file, so changing a patch
# reinstalls the mod (and re-patches it) on the next build. A step that no longer fits (a mod update
# moved the text) stops the build: fix the recipe, never skip it.

def _sha1_file(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def patch_signature(patches: list[dict], project: Path) -> list[dict]:
    sig = []
    for p in patches:
        q = dict(p)
        if "copy" in p:
            src = project / p["copy"]
            if not src.is_file():
                raise RuntimeError(f"patch file {p['copy']} is missing")
            q["sha1"] = _sha1_file(src)
        sig.append(q)
    return sig


def replace_file(dst: Path, data: bytes) -> None:
    # write a new file instead of rewriting in place: mod files can be hard-linked elsewhere (server copies)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".skymod-tmp")
    tmp.write_bytes(data)
    os.replace(tmp, dst)


def edit_bytes(data: bytes, edits: list) -> bytes:
    """data with each [offset, old hex, new hex] replaced; the offsets are those of the unedited data."""
    for at, old, new in sorted(edits, reverse=True):
        old = bytes.fromhex(old)
        if data[at:at + len(old)] != old:
            raise RuntimeError(f"the bytes at {at} are not the ones to replace")
        data = data[:at] + bytes.fromhex(new) + data[at + len(old):]
    return data


def apply_patches(mod_dir: Path, patches: list[dict], project: Path, log) -> None:
    for p in patches:
        if "copy" in p:
            dst = mod_dir / p["to"]
            dst.parent.mkdir(parents=True, exist_ok=True)
            replace_file(dst, (project / p["copy"]).read_bytes())
            log(f"      patch: added {p['to']}")
        elif "edit" in p:
            f = mod_dir / p["edit"]
            if not f.is_file():
                raise RuntimeError(f"patch target {p['edit']} is missing")
            if "bytes" in p:
                data = f.read_bytes()
                if hashlib.sha256(data).hexdigest() != p["sha256"][0]:
                    raise RuntimeError(f"{p['edit']} is not the version this patch was made for (was the mod updated?): "
                                       "make the patch step again with its tool")
                data = edit_bytes(data, p["bytes"])
                if hashlib.sha256(data).hexdigest() != p["sha256"][1]:
                    raise RuntimeError(f"{p['edit']}: the patch step does not give the file it promises")
                replace_file(f, data)
                log(f"      patch: edited {p['edit']}")
                continue
            text = f.read_bytes().decode("utf-8")
            n = text.count(p["find"])
            if n != 1:
                raise RuntimeError(f"{p['edit']}: the text to patch occurs {n} times, not once: {p['find']!r}")
            replace_file(f, text.replace(p["find"], p["replace"]).encode("utf-8"))
            log(f"      patch: edited {p['edit']}")
        else:
            raise RuntimeError(f"unknown patch step {p}")


def check_patches(mod_dir: Path, patches: list[dict], project: Path) -> list[str]:
    """Problems with an installed mod's patches (empty when every step is in place)."""
    problems = []
    for p in patches:
        if "copy" in p:
            dst, src = mod_dir / p["to"], project / p["copy"]
            if not dst.is_file() or not src.is_file() or _sha1_file(dst) != _sha1_file(src):
                problems.append(f"{p['to']} is missing or differs from {p['copy']}")
        elif "edit" in p:
            f = mod_dir / p["edit"]
            if "bytes" in p:
                if not f.is_file() or hashlib.sha256(f.read_bytes()).hexdigest() != p["sha256"][1]:
                    problems.append(f"{p['edit']} is not the patched file")
            elif not f.is_file() or p["replace"] not in f.read_bytes().decode("utf-8", "replace"):
                problems.append(f"{p['edit']} lacks its patched text")
    return problems


def write_meta(mod_dir: Path, entry: dict, archive_names: list[str]) -> None:
    cfg = configparser.RawConfigParser()
    cfg.optionxform = str
    cfg["General"] = {
        "gameName": "SkyrimSE",
        "modid": str((entry.get("nexus") or {}).get("mod", 0)),
        "version": str(entry.get("version", "")),
        "installationFile": archive_names[0] if archive_names else "",
        "comments": f"skymod id={entry['id']}",
        "url": entry.get("url", ""),
        "hasCustomURL": "true" if entry.get("url") else "false",
    }
    with open(mod_dir / "meta.ini", "w", encoding="utf-8") as fh:
        cfg.write(fh)


def write_modlist(profile_dir: Path, entries: list[dict], enabled: set[str]) -> None:
    """entries are in MO2 left-pane order (lowest priority first)."""
    lines = []
    for e in entries:
        if "separator" in e:
            lines.append(f"-{e['separator']}_separator")
        else:
            lines.append(("+" if e["mo2_name"] in enabled else "-") + e["mo2_name"])
    profile_dir.mkdir(parents=True, exist_ok=True)
    (profile_dir / "modlist.txt").write_text(
        "# This file was automatically generated by skymod (MO2 format, highest priority first).\n"
        + "\n".join(reversed(lines)) + "\n", encoding="utf-8")


def initial_load_order(mod_dirs: list[Path], base: list[str]) -> list[str]:
    """Masters first, then everything else in install order, then fix master dependencies."""
    found: list[tuple[str, plg.PluginInfo]] = []
    for d in mod_dirs:
        for p in sorted(d.glob("*")):
            if p.suffix.lower() in (".esp", ".esm", ".esl"):
                try:
                    found.append((p.name, plg.read_plugin(p)))
                except plg.PluginError:
                    pass
    masters = [n for n, i in found if i.is_master]
    others = [n for n, i in found if not i.is_master]
    order = list(base) + [n for n in masters + others if n not in base]
    infos = {n.lower(): i for n, i in found}
    # stable topological fix-up: move a plugin after its masters
    changed = True
    while changed:
        changed = False
        for idx, name in enumerate(list(order)):
            info = infos.get(name.lower())
            if not info:
                continue
            last_master = max((order.index(m) for m in order if m.lower() in {x.lower() for x in info.masters}), default=-1)
            if last_master > idx:
                order.insert(last_master, order.pop(idx))
                changed = True
                break
    return order


def write_plugins(profile_dir: Path, order: list[str], implicit: list[str]) -> None:
    lines = ["# This file was automatically generated by skymod."]
    for p in order:
        if p in implicit:
            continue
        lines.append("*" + p)
    (profile_dir / "plugins.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (profile_dir / "loadorder.txt").write_text(
        "# This file was automatically generated by skymod.\n" + "\n".join(order) + "\n", encoding="utf-8")
