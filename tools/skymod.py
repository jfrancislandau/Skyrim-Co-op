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
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from skylib import build as bld  # noqa: E402
from skylib import core, fomod, mo2, plugins as plg, skse  # noqa: E402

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


def _restore_patched_files(mod_dir: Path, archives: list[dict], patches: list[dict], dl: Path) -> None:
    """Put back the archive's own copy of every file a patch (old or new) touches; remove files it added."""
    touched = {p.get("to") or p.get("edit") for p in patches} - {None}
    with tempfile.TemporaryDirectory(dir=SCRATCH) as tmp:
        stage = Path(tmp) / "mod"
        stage.mkdir()
        for x in archives:
            if x.get("target") != "game_root":
                bld.install_archive(dl / x["file"], stage, x, set(), SCRATCH, lambda *_a, **_k: None)
        for rel in sorted(touched):
            src, dst = stage / rel, mod_dir / rel
            if src.is_file():
                bld.replace_file(dst, src.read_bytes())
            elif dst.is_file():
                dst.unlink()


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
            old_patches = _only_patches_changed(old, want)
            if old_patches is not None and not a.force:
                # Same archives, new patches: refresh just the files the patches touch. Deleting the folder
                # would fail halfway while anything runs from it (STR leaves TPProcess.exe helpers behind).
                print(f"  re-patching {name} (archives unchanged)")
                _restore_patched_files(mod_dir, archives, old_patches + patches, dl)
            else:
                print(f"  installing {name}")
                if mod_dir.exists():
                    shutil.rmtree(mod_dir)
                mod_dir.mkdir(parents=True)
                for x in archives:
                    if x.get("target") == "game_root":
                        placed = bld.install_to_root(dl / x["file"], inst.game_path, x, SCRATCH, print)
                        root_log = PROJECT / "modlist" / "root_files.json"
                        rl = json.loads(root_log.read_text(encoding="utf-8")) if root_log.exists() else {}
                        rl[e["id"]] = sorted(set(rl.get(e["id"], []) + placed))
                        root_log.write_text(json.dumps(rl, indent=1), encoding="utf-8")
                        continue
                    warnings += [f"{e['id']}: {w}" for w in bld.install_archive(
                        dl / x["file"], mod_dir, x, active_plugins, SCRATCH, print)]
            patched = True
            if patches:
                try:
                    bld.apply_patches(mod_dir, patches, PROJECT, print)
                except (OSError, RuntimeError, UnicodeDecodeError) as exc:
                    failed.append(f"{e['id']}: patch failed, so it is installed unpatched and is retried next build: {exc}")
                    patched = False
            bld.write_meta(mod_dir, e, [x["file"] for x in archives])
            if patched:  # no stamp: the next build reinstalls and patches again
                stamp.write_text(want, encoding="utf-8")
        if not any(p.name not in ("meta.ini", ".skymod-stamp") for p in mod_dir.iterdir()):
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
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
