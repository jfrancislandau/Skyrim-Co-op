"""skymod - keep the co-op Skyrim mod setup consistent.

Usage (run from the Skyrim project folder):
  python -I tools/skymod.py check-manifest [--tier recommended]
  python -I tools/skymod.py check [--tier recommended]          # validate the MO2 instance
  python -I tools/skymod.py build [--only id1,id2] [--force]    # install archives -> MO2 mods
  python -I tools/skymod.py fingerprint [--out file.json]       # co-op "must match" fingerprint
  python -I tools/skymod.py compare mine.json friend.json       # what differs between players
  python -I tools/skymod.py bodyslide                         # rebuild BodySlide Output (deterministic)
  python -I tools/skymod.py fomod <archive> [--recipe '{...}']  # preview FOMOD choices
  python -I tools/skymod.py dll <runtime> <file.dll>...         # SKSE DLL runtime support
  python -I tools/skymod.py plugin <file.esp>...                # plugin header / masters
  python -I tools/skymod.py close-helpers [--dry-run]           # close Skyrim Together's leftover TPProcess.exe
  python -I tools/skymod.py tidy-overwrite [--close-helpers] [--dry-run]   # after the game: move per-player files
                                                                # from overwrite into Local Settings (per player)
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from skylib import build as bld  # noqa: E402
from skylib import core, fomod, mo2, plugins as plg, procs, skse  # noqa: E402

PROJECT = HERE.parent
MO2_DIR = PROJECT / "MO2"
SCRATCH = PROJECT / ".work"


def manifest_path() -> Path:
    for p in (PROJECT / "modlist" / "manifest.json", PROJECT / "research" / "manifest.json"):
        if p.exists():
            return p
    sys.exit("no manifest.json found (modlist/ or research/)")


def install_map_path() -> Path:
    return PROJECT / "modlist" / "install.json"


def cmd_check_manifest(a):
    m = core.load_json(manifest_path())
    rep = core.check_manifest(m, a.tier)
    print(rep.render(f"manifest check (tiers <= {a.tier})"))
    return 0 if rep.ok else 1


def cmd_check(a):
    m = core.load_json(manifest_path())
    imap = core.load_json(install_map_path()) if install_map_path().exists() else None
    inst = mo2.load_instance(MO2_DIR, a.profile)
    rep = core.check_instance(inst, m, imap, a.tier)
    print(rep.render(f"instance check: {inst.root} profile={inst.profile}"))
    return 0 if rep.ok else 1


def cmd_fingerprint(a):
    m = core.load_json(manifest_path())
    inst = mo2.load_instance(MO2_DIR, a.profile)
    fp = core.fingerprint(inst, m)
    out = Path(a.out) if a.out else PROJECT / "coop-fingerprint.json"
    out.write_text(json.dumps(fp, indent=2), encoding="utf-8")
    print(f"co-op fingerprint: {fp['coop_fingerprint']}  (written to {out})")
    return 0


def cmd_compare(a):
    fa, fb = core.load_json(Path(a.a)), core.load_json(Path(a.b))
    for line in core.diff_fingerprints(fa, fb):
        print(line)
    return 0 if fa["coop_fingerprint"] == fb["coop_fingerprint"] else 1


def _only_patches_changed(old: str | None, want: str) -> list[dict] | None:
    """The old stamp's patch steps when only a recipe's patches changed (same archives); otherwise None."""
    if old is None:
        return None
    try:
        o, w = json.loads(old), json.loads(want)
    except ValueError:
        return None
    is_patch = lambda i: isinstance(i, list) and len(i) == 2 and i[0] == "patches"
    if [i for i in o if not is_patch(i)] != [i for i in w if not is_patch(i)]:
        return None
    return next((i[1] for i in o if is_patch(i)), [])


UNFINISHED = {"unfinished": True}


def _unfinished(want_items: list, old_patches: list[dict]) -> str:
    """The stamp while a mod is patched again. It never equals a wanted one, so a build that fails or is stopped halfway
    is repeated even if the recipe goes back to the old patches, and it names every file that may have been touched."""
    steps = next((i[1] for i in want_items if i[0] == "patches"), [])
    kept = [p for p in old_patches if p != UNFINISHED and p not in steps]
    return json.dumps([i for i in want_items if i[0] != "patches"] + [["patches", [*kept, *steps, UNFINISHED]]], sort_keys=True)


def _restore_patched_files(mod_dir: Path, archives: list[dict], patches: list[dict], dl: Path) -> None:
    """Put back the archive's own copy of every file a patch (old or new) touches; remove files it added."""
    touched = {p.get("to") or p.get("edit") for p in patches} - {None}
    with tempfile.TemporaryDirectory(dir=SCRATCH) as tmp:
        stage = Path(tmp) / "mod"
        stage.mkdir()
        for x in archives:
            if x.get("target") != "game_root":
                bld.install_only(dl / x["file"], stage, x, touched, SCRATCH)
        for rel in sorted(touched):
            src, dst = stage / rel, mod_dir / rel
            if src.is_file():
                bld.replace_file(dst, src.read_bytes())
            elif dst.is_file():
                dst.unlink()


def _note_root_files(mod: str, placed: list[str], game: Path, done: bool) -> None:
    """Remember what a mod has put next to the game. When all of it is there, what an older version of the mod brought and
    this one doesn't goes: a new player's setup would wait for it forever."""
    path = PROJECT / "modlist" / "root_files.json"
    log = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    before = log.get(mod, [])
    if not before and not placed:
        return
    log[mod] = sorted(set(placed) if done else {*before, *placed})
    if done:
        others = {n.lower() for names in log.values() for n in names}
        for name in before:
            if name.lower() not in others and (game / name).is_file():
                (game / name).unlink()
                print(f"      removed {name} next to the game: {mod} no longer brings it")
        if not placed:
            del log[mod]
    path.write_text(json.dumps(log, indent=1), encoding="utf-8")


def cmd_build(a):
    imap = core.load_json(install_map_path())
    inst = mo2.load_instance(MO2_DIR, a.profile)
    dl = inst.downloads_dir
    only = set(a.only.split(",")) if a.only else None
    SCRATCH.mkdir(exist_ok=True)
    entries = imap["mods"]
    warnings, enabled, failed = [], set(), []
    skipped_optional = 0
    active_plugins = set(core.BASE_MASTERS)
    for e in entries:
        if "separator" in e:
            sep = inst.mods_dir / f"{e['separator']}_separator"
            sep.mkdir(parents=True, exist_ok=True)
            if not (sep / "meta.ini").exists():
                (sep / "meta.ini").write_text("[General]\nmodid=0\nversion=\nnewestVersion=\ncategory=\ninstallationFile=\n", encoding="utf-8")
            continue
        name = e["mo2_name"]
        mod_dir = inst.mods_dir / name
        want_enabled = e.get("enabled", True)
        if e.get("generated") or e.get("local"):
            # output of a tool run (Pandora, BodySlide, Bashed Patch...): never rebuilt from archives
            mod_dir.mkdir(parents=True, exist_ok=True)
            if want_enabled and any(p.name != "meta.ini" for p in mod_dir.iterdir()):
                enabled.add(name)
                for p in mod_dir.glob("*"):
                    if p.suffix.lower() in (".esp", ".esm", ".esl"):
                        active_plugins.add(p.name)
            continue
        archives = e.get("archives", [])
        missing = [x["file"] for x in archives if not (dl / x["file"]).exists()]
        if missing and not want_enabled and not mod_dir.exists():
            skipped_optional += 1  # optional/off mod that was never downloaded: nothing to do
            continue
        if missing:
            if mod_dir.exists() and want_enabled:  # keep an installed mod on, but never turn on one the recipe has off
                enabled.add(name)
            warnings.append(f"{e['id']}: missing download(s) {missing}")
            continue
        stamp = mod_dir / ".skymod-stamp"
        want_items = [[x["file"], (dl / x["file"]).stat().st_size, x] for x in archives]
        patches = e.get("patches") or []
        if patches:  # only recipes with patches get this item, so no other mod's stamp changes
            want_items.append(["patches", bld.patch_signature(patches, PROJECT)])
        want = json.dumps(want_items, sort_keys=True)
        old = stamp.read_text(encoding="utf-8") if stamp.exists() else None
        up_to_date = old == want
        if (only is None or e["id"] in only) and (a.force or not up_to_date):
            procs.close_leftover_helpers(mod_dir)  # Skyrim Together's leftover TPProcess.exe locks its folder
            old_patches = _only_patches_changed(old, want)
            installed = patched = True
            try:
                if old_patches is not None and not a.force:
                    # Same archives, new patches: refresh just the files the patches touch. Deleting the folder
                    # would fail halfway while anything runs from it (STR leaves TPProcess.exe helpers behind).
                    print(f"  re-patching {name} (archives unchanged)")
                    bld.replace_file(stamp, _unfinished(want_items, old_patches).encode("utf-8"))
                    _restore_patched_files(mod_dir, archives, old_patches + patches, dl)
                else:
                    print(f"  installing {name}")
                    stamp.unlink(missing_ok=True)   # half of it is gone from here on: nothing may take it for complete
                    if mod_dir.exists():
                        shutil.rmtree(mod_dir)
                    mod_dir.mkdir(parents=True)
                    placed = []
                    for x in archives:
                        if x.get("target") == "game_root":
                            placed += bld.install_to_root(dl / x["file"], inst.game_path, x, SCRATCH, print)
                            _note_root_files(e["id"], placed, inst.game_path, done=False)
                            continue
                        warnings += [f"{e['id']}: {w}" for w in bld.install_archive(
                            dl / x["file"], mod_dir, x, active_plugins, SCRATCH, print)]
                    _note_root_files(e["id"], placed, inst.game_path, done=True)
            except (OSError, RuntimeError) as exc:   # a full disk, most of all; the other mods go on
                failed.append(f"{e['id']}: {'not patched again' if old_patches is not None and not a.force else 'not installed'}, "
                              f"and retried next build: {exc}")
                installed = patched = False
            if patches and installed:
                try:
                    bld.apply_patches(mod_dir, patches, PROJECT, print)
                except (OSError, RuntimeError, UnicodeDecodeError) as exc:
                    failed.append(f"{e['id']}: patch failed, so it is installed unpatched and is retried next build: {exc}")
                    patched = False
            if installed:
                bld.write_meta(mod_dir, e, [x["file"] for x in archives])
            if patched:  # otherwise the next build patches it again, or reinstalls it where there is no stamp
                stamp.write_text(want, encoding="utf-8")
        if not mod_dir.exists() or not any(p.name not in ("meta.ini", ".skymod-stamp") for p in mod_dir.iterdir()):
            continue  # root-only entry (e.g. a preloader): nothing to enable in MO2
        if not want_enabled:
            continue  # installed but left unticked (optional / experimental / solo-only)
        enabled.add(name)
        for p in mod_dir.glob("*"):
            if p.suffix.lower() in (".esp", ".esm", ".esl"):
                active_plugins.add(p.name)
    bld.write_modlist(inst.profile_dir, entries, enabled)
    if a.write_plugins:
        mod_dirs = [inst.mods_dir / e["mo2_name"] for e in entries if "mo2_name" in e and e["mo2_name"] in enabled]
        implicit = core.BASE_MASTERS + imap.get("implicit_plugins", [])
        order = bld.initial_load_order(mod_dirs, core.BASE_MASTERS + imap.get("implicit_plugins", []))
        bld.write_plugins(inst.profile_dir, order, core.BASE_MASTERS)
        print(f"  wrote provisional load order ({len(order)} plugins); sort with LOOT afterwards")
    for w in warnings:
        print(f"  [WARN] {w}")
    if skipped_optional:
        print(f"skipped {skipped_optional} optional (disabled) mod(s) that are not downloaded - that is fine")
    print(f"enabled mods: {len(enabled)}")
    for f in failed:
        print(f"  [ERROR] {f}")
    return 1 if failed else 0


def cmd_close_helpers(a):
    """Close Skyrim Together's leftover browser helpers (TPProcess.exe) started from this folder. They outlive the
    game, lock the Skyrim Together mod folder and keep writing its browser cache. Nothing happens while it runs."""
    if not procs.close_leftover_helpers(PROJECT, dry_run=a.dry_run) and not procs.running((procs.STR_GAME,)):
        print("no leftover Skyrim Together browser helpers")
    return 0


# Files the game, Skyrim Together and SKSE plugins create while you play, which MO2 puts in overwrite. They belong
# to this PC only, so tidy-overwrite moves them into the per-player "Local Settings (per player)" mod: never shipped
# and, like overwrite, outside the fingerprint (both outrank every other mod, so the game sees the same files).
# Everything else stays in overwrite and is listed: a tool's output (Pandora, BodySlide meshes, xEdit or Synthesis
# plugins) belongs in its own mod, and Mantella's voice lines are watched there by mantella_mirror.py.
# Close Skyrim Together's leftover helpers first (--close-helpers): they keep writing its browser cache into
# overwrite, and a file one of them holds open is left where it is.
LOCAL_SETTINGS = "Local Settings (per player)"
PER_PLAYER_DIRS = ("shadercache/",                  # Community Shaders' compiled shaders
                   *core.STR_RUNTIME_DIRS,           # Skyrim Together's in-game browser cache and its logs
                   "skyrimtogetherreborn/config/",   # client settings Skyrim Together creates (CellRespawnOverrides.ini)
                   "mcm/settings/",                  # MCM Helper's per-user settings
                   "sound/voice/processing/")        # Mantella's lip-sync batch file
PER_PLAYER_FILES = (("skse/plugins/", (".ini", ".toml", ".json", ".yaml", ".yml", ".log", ".txt")),  # plugin settings, logs
                    ("calientetools/bodyslide/", (".xml", ".txt")))  # BodySlide's settings and log (not its subfolders)


def _per_player_prefix(rel: str) -> str | None:
    """The PER_PLAYER_* prefix that rel (lower case, overwrite-relative) falls under, if any."""
    for d in PER_PLAYER_DIRS:
        if rel.startswith(d):
            return d
    for d, exts in PER_PLAYER_FILES:
        if rel.startswith(d) and rel.endswith(exts) and (d != "calientetools/bodyslide/" or "/" not in rel[len(d):]):
            return d
    return None


def cmd_tidy_overwrite(a):
    inst = mo2.load_instance(MO2_DIR, a.profile)
    games = procs.running(procs.GAMES)
    if games:
        print(f"Skyrim is running ({', '.join(sorted({n for _, n in games}))}): overwrite is left as it is")
        return 0
    if a.close_helpers:
        procs.close_leftover_helpers(PROJECT, dry_run=a.dry_run)
    local = next((m for m in inst.mods if m.name == LOCAL_SETTINGS), None)
    if not local or not local.enabled:
        print(f"'{LOCAL_SETTINGS}' is not switched on in profile {inst.profile}: overwrite is left as it is")
        return 0
    ow = inst.overwrite_dir
    files = sorted(p for p in ow.rglob("*") if p.is_file()) if ow.is_dir() else []
    cand, keep = [], []
    for p in files:
        rel = p.relative_to(ow).as_posix()
        pre = _per_player_prefix(rel.lower())
        (cand if pre else keep).append((rel, pre, p))
    # A file some mod ships is a change to that mod, not a setting of this PC: it stays where you can see it
    shipped = set()
    mod_dirs = [d for d in inst.mods_dir.iterdir() if d.is_dir() and d.name != LOCAL_SETTINGS] if inst.mods_dir.is_dir() else []
    for pre in {pre for _, pre, _ in cand}:
        for d in mod_dirs:
            base = d / pre
            if base.is_dir():
                shipped.update(pre + q.relative_to(base).as_posix().lower() for q in base.rglob("*") if q.is_file())
    dest_root = inst.mods_dir / LOCAL_SETTINGS
    moved, busy, groups, settings = 0, [], {}, []
    for rel, pre, p in cand:
        if rel.lower() in shipped:
            keep.append((rel, pre, p))
            continue
        if not a.dry_run:
            dst = dest_root / rel
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                os.replace(p, dst)  # same drive: a rename; a newer overwrite copy replaces the Local Settings one
            except OSError as exc:
                busy.append(f"{rel} ({exc.strerror or exc})")
                continue
        moved += 1
        key = rel[:len(pre)].rstrip("/")
        groups[key] = groups.get(key, 0) + 1
        if pre == "skse/plugins/":
            settings.append(rel)
    if not a.dry_run and ow.is_dir():  # drop the folders the move emptied, deepest first
        for d in sorted((d for d in ow.rglob("*") if d.is_dir()), key=lambda d: len(d.parts), reverse=True):
            try:
                d.rmdir()
            except OSError:
                pass
    verb = "would move" if a.dry_run else "moved"
    if moved:
        print(f"{verb} {moved} file(s) from overwrite into '{LOCAL_SETTINGS}': "
              + ", ".join(f"{k} {n}" for k, n in sorted(groups.items())))
    for s in settings:  # a gameplay setting changed in game goes into its own mod (CHANGE_PROCESS.md)
        print(f"   plugin setting: {s}")
    for b in busy:
        print(f"   in use, left in overwrite: {b}")
    if keep:
        print(f"left in overwrite, not a per-player file ({len(keep)}): move it where it belongs by hand")
        for rel, _, _ in keep[:15]:
            print(f"   {rel}")
        if len(keep) > 15:
            print(f"   ... and {len(keep) - 15} more")
    if not files:
        print("overwrite is empty")
    elif not moved and not keep and not busy:
        print("nothing to move")
    return 0


def cmd_bodyslide(a):
    from skylib import bodyslide
    inst = mo2.load_instance(MO2_DIR, a.profile)
    n, digest = bodyslide.run(inst, SCRATCH)
    (PROJECT / "modlist" / "bodyslide-output.sha1").write_text(f"{n} {digest}\n", encoding="utf-8")
    return 0 if n else 1


def cmd_fomod(a):
    recipe = json.loads(a.recipe) if a.recipe else {}
    SCRATCH.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=SCRATCH) as tmp:
        bld.extract(Path(a.archive), Path(tmp))
        cfg = fomod.find_module_config(Path(tmp))
        if not cfg:
            root = mo2.find_data_root(Path(tmp))
            print(f"no FOMOD; data root would be: {root.relative_to(tmp) if root != Path(tmp) else '.'}")
            for c in sorted(root.iterdir()):
                print("   ", c.name + ("/" if c.is_dir() else ""))
            return 0
        res = fomod.Resolver(Path(tmp), recipe)
        xml = res.xml
        steps = xml.find("installSteps")
        for step in (steps.findall("installStep") if steps is not None else []):
            print(f"STEP {step.get('name')!r}")
            for g in step.findall("optionalFileGroups/group"):
                print(f"   GROUP {g.get('name')!r} ({g.get('type')})")
                for p in g.findall("plugins/plugin"):
                    print(f"      - {p.get('name')!r} [{res._plugin_type(p)}]")
        ops = res.resolve()
        print("\nselection log:")
        for line in res.log:
            print("  ", line)
        for u in res.unmatched:
            print("  [WARN]", u)
        print(f"\n{len(ops)} copy operations:")
        for op in ops:
            print(f"   {op.source.relative_to(res.base) if op.source != res.base else '.'} -> {op.dest or '<Data>'}{'/' if op.is_folder else ''} (prio {op.priority})")
    return 0


def cmd_dll(a):
    for f in a.files:
        i = skse.read_skse_plugin(Path(f))
        ok, why = skse.compatibility(i, a.runtime)
        print(f"{'OK ' if ok else 'BAD'} {Path(f).name}: {i.name or '-'} | {i.describe()} | {why}")
    return 0


def cmd_plugin(a):
    for f in a.files:
        i = plg.read_plugin(Path(f), walk_forms=True)
        print(f"{i.name}: master={i.is_master} light={i.is_light} formver={i.form_version} hedr={i.hedr_version:.2f} "
              f"newforms={len(i.new_form_ids or [])} masters={i.masters} {plg.light_plugin_problems(i)}")
    return 0


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--profile", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("check-manifest"); s.add_argument("--tier", default="recommended"); s.set_defaults(fn=cmd_check_manifest)
    s = sub.add_parser("check"); s.add_argument("--tier", default="recommended"); s.set_defaults(fn=cmd_check)
    s = sub.add_parser("fingerprint"); s.add_argument("--out"); s.set_defaults(fn=cmd_fingerprint)
    s = sub.add_parser("compare"); s.add_argument("a"); s.add_argument("b"); s.set_defaults(fn=cmd_compare)
    s = sub.add_parser("build"); s.add_argument("--only"); s.add_argument("--force", action="store_true")
    s.add_argument("--write-plugins", action="store_true"); s.set_defaults(fn=cmd_build)
    s = sub.add_parser("bodyslide"); s.set_defaults(fn=cmd_bodyslide)
    s = sub.add_parser("fomod"); s.add_argument("archive"); s.add_argument("--recipe"); s.set_defaults(fn=cmd_fomod)
    s = sub.add_parser("dll"); s.add_argument("runtime"); s.add_argument("files", nargs="+"); s.set_defaults(fn=cmd_dll)
    s = sub.add_parser("plugin"); s.add_argument("files", nargs="+"); s.set_defaults(fn=cmd_plugin)
    s = sub.add_parser("close-helpers"); s.add_argument("--dry-run", action="store_true"); s.set_defaults(fn=cmd_close_helpers)
    s = sub.add_parser("tidy-overwrite"); s.add_argument("--dry-run", action="store_true")
    s.add_argument("--close-helpers", action="store_true"); s.set_defaults(fn=cmd_tidy_overwrite)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
