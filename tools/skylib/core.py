"""Manifest + instance checks for the co-op Skyrim setup."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import mo2, plugins as plg, skse

BASE_MASTERS = ["Skyrim.esm", "Update.esm", "Dawnguard.esm", "HearthFires.esm", "Dragonborn.esm"]
TIER_RANK = {"core": 0, "recommended": 1, "optional": 2, "experimental": 3}


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    info: list[str] = field(default_factory=list)

    def err(self, msg): self.errors.append(msg)
    def warn(self, msg): self.warnings.append(msg)
    def note(self, msg): self.info.append(msg)

    def render(self, title: str) -> str:
        out = [f"== {title} ==",
               f"{len(self.errors)} error(s), {len(self.warnings)} warning(s)"]
        for e in self.errors:
            out.append(f"  [ERROR] {e}")
        for w in self.warnings:
            out.append(f"  [WARN]  {w}")
        for i in self.info:
            out.append(f"  [info]  {i}")
        return "\n".join(out)

    @property
    def ok(self) -> bool:
        return not self.errors


def load_json(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- manifest
def selected_mods(manifest: dict, max_tier: str) -> list[dict]:
    limit = TIER_RANK[max_tier]
    return [m for m in manifest["mods"] if TIER_RANK.get(m.get("tier", "optional"), 2) <= limit]


def check_manifest(manifest: dict, max_tier: str = "recommended", enabled_ids: set[str] | None = None) -> Report:
    r = Report()
    mods = manifest.get("mods", [])
    tools = manifest.get("tools", [])
    ids = [m["id"] for m in mods]
    tool_ids = {t["id"] for t in tools}
    dup = {i for i in ids if ids.count(i) > 1}
    for d in sorted(dup):
        r.err(f"duplicate mod id '{d}'")
    by_id = {m["id"]: m for m in mods}
    known = set(by_id) | tool_ids
    active = enabled_ids if enabled_ids is not None else {m["id"] for m in selected_mods(manifest, max_tier)}
    active = set(active) | {m["id"] for m in mods if m.get("provided_by") == "game"}

    for m in mods:
        mid = m["id"]
        for key in ("requires", "optional_requires", "conflicts", "patch_for"):
            for ref in m.get(key, []) or []:
                if ref not in known:
                    r.err(f"{mid}: {key} references unknown id '{ref}'")
        if m.get("kind") in ("plugin", "mixed") and not m.get("plugins"):
            r.warn(f"{mid}: kind={m.get('kind')} but no plugin files listed")
        if m.get("kind") == "skse_plugin" and not m.get("skse_dlls"):
            r.warn(f"{mid}: SKSE plugin with no DLL names listed (validator cannot match it)")
        if m.get("plugins") and not m.get("must_match_between_players", True):
            r.warn(f"{mid}: ships plugins but must_match_between_players is false")

    # requirements of the active set
    for mid in sorted(active):
        m = by_id.get(mid)
        if not m:
            continue
        for req in m.get("requires", []) or []:
            if req in by_id and req not in active:
                r.err(f"{mid} requires '{req}' which is not in the active set (tier {by_id[req].get('tier')})")
        for c in m.get("conflicts", []) or []:
            if c in active:
                r.err(f"conflict: '{mid}' and '{c}' are both active")
        pf = m.get("patch_for") or []
        if pf and not all(p in active or p in tool_ids for p in pf):
            missing = [p for p in pf if p not in active]
            r.err(f"patch '{mid}' is active but its targets are not: {missing}")
    # patches that should be active because both sides are
    for m in mods:
        pf = m.get("patch_for") or []
        if pf and all(p in active for p in pf) and m["id"] not in active:
            if m.get("superseded_by") in active:
                continue  # retired patch whose changes another active patch carries
            r.warn(f"all targets of patch '{m['id']}' are active but the patch is not (tier {m.get('tier')})")

    # requires cycles
    graph = {m["id"]: [x for x in (m.get("requires") or []) if x in by_id] for m in mods}
    state: dict[str, int] = {}

    def visit(n, stack):
        state[n] = 1
        for nxt in graph.get(n, []):
            if state.get(nxt) == 1:
                r.err("requires cycle: " + " -> ".join(stack + [n, nxt]))
            elif not state.get(nxt):
                visit(nxt, stack + [n])
        state[n] = 2

    for n in graph:
        if not state.get(n):
            visit(n, [])

    # plugin name collisions
    seen: dict[str, str] = {}
    for mid in active:
        for p in by_id.get(mid, {}).get("plugins", []) or []:
            if p.lower() in seen and seen[p.lower()] != mid:
                r.err(f"plugin {p} is shipped by both '{seen[p.lower()]}' and '{mid}'")
            seen[p.lower()] = mid

    # co-op verdicts
    for mid in sorted(active):
        v = (by_id.get(mid, {}).get("coop") or {}).get("verdict")
        if v == "incompatible":
            r.err(f"{mid}: co-op verdict is 'incompatible' but it is active")
        elif v in ("risky", "unknown"):
            r.warn(f"{mid}: co-op verdict '{v}' - test carefully")
    full = sum(1 for mid in active for p in by_id.get(mid, {}).get("plugins", []) or [] if p.lower().endswith((".esp", ".esm")))
    r.note(f"active mods: {len(active)}; plugins declared: {len(seen)} (~{full} .esp/.esm before ESL flags)")
    size = sum(float(by_id[m].get("size_gb") or 0) for m in active if m in by_id)
    budget = manifest.get("meta", {}).get("disk_budget_gb")
    r.note(f"declared size of active set: {size:.1f} GB" + (f" (budget {budget} GB)" if budget else ""))
    if budget and size > float(budget):
        r.warn(f"active set ({size:.1f} GB) exceeds disk budget ({budget} GB)")
    return r


# --------------------------------------------------------------------------- instance
def _exe_version(path: Path) -> str | None:
    """Read FileVersion from a PE's VS_FIXEDFILEINFO without win32 APIs."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    sig = b"\xbd\x04\xef\xfe"
    i = data.find(sig)
    if i < 0:
        return None
    import struct
    ms, ls = struct.unpack_from("<II", data, i + 8)
    return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"


def implicit_plugins(inst: mo2.Instance, view: dict) -> list[str]:
    """Plugins the game always loads: base masters, then Skyrim.ccc entries present in Data."""
    out = list(BASE_MASTERS)
    ccc = inst.game_path / "Skyrim.ccc"
    if ccc.exists():
        for line in ccc.read_text(encoding="utf-8", errors="replace").splitlines():
            name = line.strip()
            if name and name.lower() in view and name not in out:
                out.append(name)
    return out


def load_order(inst: mo2.Instance, view: dict) -> list[str]:
    base = implicit_plugins(inst, view)
    low = {p.lower() for p in base}
    return base + [p for p in inst.plugins_enabled if p.lower() not in low]


def check_instance(inst: mo2.Instance, manifest: dict, install_map: dict | None = None,
                   max_tier: str = "recommended") -> Report:
    r = Report()
    meta = manifest.get("meta", {})
    target = meta.get("target_game_version", "")

    # --- game + SKSE + address library
    exe = inst.game_path / "SkyrimSE.exe"
    ver = _exe_version(exe)
    if not ver:
        r.err(f"cannot read {exe}")
    elif target and ver != target:
        r.err(f"game exe is {ver} but the setup targets {target} (both players must match)")
    else:
        r.note(f"game exe {ver}")
    if target:
        t = target.split(".")
        skse_dll = inst.game_path / f"skse64_{t[0]}_{t[1]}_{t[2]}.dll"
        if not (inst.game_path / "skse64_loader.exe").exists():
            r.err("skse64_loader.exe missing from the game folder")
        elif not skse_dll.exists():
            r.err(f"{skse_dll.name} missing: installed SKSE does not match runtime {target}")
        else:
            r.note(f"SKSE runtime DLL present: {skse_dll.name}")

    view = inst.vfs()
    if target:
        t = target.split(".")
        al_name = (f"skse/plugins/versionlib-{t[0]}-{t[1]}-{t[2]}-{t[3] if len(t) > 3 else 0}.bin"
                   if int(t[1]) >= 6 else f"skse/plugins/version-{t[0]}-{t[1]}-{t[2]}-{t[3] if len(t) > 3 else 0}.bin")
        if al_name not in view:
            r.err(f"Address Library file {al_name} not found in the virtual Data folder")

    # --- SKSE plugin DLLs
    dlls = sorted(k for k in view if k.startswith("skse/plugins/") and k.endswith(".dll"))
    for k in dlls:
        origin, real = view[k]
        info = skse.read_skse_plugin(real)
        ok, why = skse.compatibility(info, target) if target else (True, "")
        if info.error:
            r.warn(f"{Path(k).name} ({origin}): could not parse ({info.error})")
        elif not ok:
            r.err(f"{Path(k).name} ({origin}) will not load on {target}: {why}")
    r.note(f"SKSE DLLs in Data: {len(dlls)}")

    # --- plugins: presence, masters, order, limits
    order = load_order(inst, view)
    index = {p.lower(): i for i, p in enumerate(order)}
    full = light = 0
    for p in order:
        key = p.lower()
        if key not in view:
            r.err(f"enabled plugin {p} not found in any enabled mod or Data")
            continue
        origin, real = view[key]
        try:
            info = plg.read_plugin(real, walk_forms=p.lower().endswith(".esp") or p.lower().endswith(".esl"))
        except plg.PluginError as exc:
            r.err(str(exc))
            continue
        if info.is_light:
            light += 1
            for prob in plg.light_plugin_problems(info):
                r.err(f"{p} ({origin}) is ESL-flagged but {prob}")
        else:
            full += 1
        if info.form_version and info.form_version < 44 and p not in BASE_MASTERS:
            r.warn(f"{p} ({origin}) has form version {info.form_version} (<44): an old-Skyrim plugin that was never resaved in the SSE Creation Kit")
        for mstr in info.masters:
            mi = index.get(mstr.lower())
            if mi is None:
                r.err(f"{p} requires master {mstr} which is not enabled")
            elif mi > index[key]:
                r.err(f"{p} loads before its master {mstr}")
    if full > 254:
        r.err(f"{full} full (non-light) plugins exceed the 254 limit")
    r.note(f"plugins: {full} full + {light} light")

    # --- archives without plugins
    plugin_stems = {Path(p).stem.lower() for p in order}
    for k in view:
        if "/" not in k and k.endswith(".bsa"):
            stem = Path(k).stem.lower()
            base = re.sub(r"\s*-\s*textures\d*$", "", stem)
            if stem not in plugin_stems and base not in plugin_stems and not stem.startswith("skyrim") and stem != "marketplacetextures":
                r.warn(f"{k} has no enabled plugin with a matching name, so the game will not load it")

    # --- script and behavior overwrites
    conflicts = inst.file_conflicts()
    patches = set()
    if install_map:
        by_name = {e.get("mo2_name"): e.get("id") for e in install_map.get("mods", [])}
        mods_by_id = {m["id"]: m for m in manifest.get("mods", [])}
        patches = {n for n, i in by_name.items() if (mods_by_id.get(i) or {}).get("patch_for")}
        id_by_name = by_name
        name_by_id = {i: n for n, i in by_name.items()}

        def declared_override(providers):
            winner = (mods_by_id.get(id_by_name.get(providers[-1])) or {})
            allowed = {name_by_id.get(i) for i in winner.get("overrides", [])}
            return all(p in allowed or p == providers[-1] for p in providers)
    else:
        declared_override = lambda providers: False
    script_conf = {k: v for k, v in conflicts.items()
                   if k.endswith(".pex") and v[-1] not in patches and not declared_override(v)}
    if script_conf:
        r.warn(f"{len(script_conf)} script (.pex) files are overwritten by a non-patch mod (check these are intended):")
        for k, v in list(script_conf.items())[:25]:
            r.warn(f"    {k}: {' < '.join(v)}")
    behaviors = [k for k in view if k.startswith("meshes/actors/") and "/behaviors/" in k and k.endswith(".hkx")]
    engine_patch = [k for k in view if k.startswith(("pandora_engine/", "nemesis_engine/mod/"))]
    if engine_patch:
        r.note(f"behavior-engine patches present: {len(engine_patch)} files; behaviors in Data: {len(behaviors)}")
        out_mod = [m for m in inst.enabled_mods() if m.name.lower() in ("pandora output", "nemesis output")]
        if not out_mod:
            r.err("behavior patches are installed but no 'Pandora Output'/'Nemesis Output' mod is enabled: run the behavior engine")

    # --- manifest correspondence
    if install_map:
        name_to_id = {e["mo2_name"]: e["id"] for e in install_map.get("mods", []) if e.get("mo2_name")}
        enabled_names = {m.name for m in inst.enabled_mods()}
        enabled_ids = {name_to_id[n] for n in enabled_names if n in name_to_id}
        unknown = sorted(n for n in enabled_names if n not in name_to_id and n.lower() not in ("pandora output", "nemesis output", "bashed patch", "synthesis output", "dyndolod output", "texgen output", "bodyslide output"))
        for n in unknown:
            r.warn(f"enabled mod '{n}' is not tracked in install.json/manifest (unmanaged change)")
        mr = check_manifest(manifest, max_tier, enabled_ids=enabled_ids)
        r.errors += [f"manifest: {e}" for e in mr.errors]
        r.warnings += [f"manifest: {w}" for w in mr.warnings]
        want = {m["id"] for m in selected_mods(manifest, max_tier) if m.get("provided_by") != "game"}
        per_player = {e["id"] for e in install_map.get("mods", []) if e.get("local") and e.get("id")}  # e.g. distant LOD: optional on each PC
        for mid in sorted(want - enabled_ids - per_player):
            r.warn(f"manifest mod '{mid}' (tier <= {max_tier}) is not installed/enabled")
        # recipe patches (e.g. the co-op auto-join script in Skyrim Together's menu) must be in place
        from .build import check_patches
        for e in install_map.get("mods", []):
            if e.get("patches") and e.get("mo2_name") in enabled_names:
                for prob in check_patches(inst.mods_dir / e["mo2_name"], e["patches"], inst.root.parent):
                    r.err(f"{e['id']}: patch not applied ({prob}): run skymod build")
    return r


# --------------------------------------------------------------------------- fingerprint
def _sha1(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# Folders (Data-relative, lowercase) that Skyrim Together writes at runtime: its in-game browser's cache
# and its logs. They differ on every PC and every launch, wherever they land.
STR_RUNTIME_DIRS = ("skyrimtogetherreborn/cache/", "skyrimtogetherreborn/logs/")


def fingerprint(inst: mo2.Instance, manifest: dict) -> dict:
    """Everything that must be identical between co-op players, hashed.

    Includes: game exe, multiplayer client files, enabled plugins in load order,
    SKSE DLLs, Papyrus scripts and behavior/animation-graph files. Excludes
    textures/meshes/sounds, which are allowed to differ per player.
    """
    view = inst.vfs()
    order = load_order(inst, view)
    parts = {"game_exe": _sha1(inst.game_path / "SkyrimSE.exe")}
    parts["plugins"] = [[p, _sha1(view[p.lower()][1])] for p in order if p.lower() in view]
    groups = {
        "skse_dlls": lambda k: k.startswith("skse/plugins/") and k.endswith(".dll"),
        "scripts": lambda k: k.startswith("scripts/") and k.endswith(".pex"),
        "behaviors": lambda k: k.endswith(".hkx") and "/behaviors/" in k,
        "skse_configs": lambda k: k.startswith("skse/plugins/") and k.endswith((".ini", ".toml", ".json")),
        "spid_kid_bos": lambda k: "/" not in k and k.endswith(("_distr.ini", "_kid.ini", "_swap.ini")),
    }
    per_player = lambda k: view[k][0].lower().startswith("local settings") or view[k][0] == "<overwrite>"  # allowed to differ
    for name, pred in groups.items():
        h = hashlib.sha1()
        keys = sorted(k for k in view if pred(k) and not per_player(k))
        for k in keys:
            h.update(k.encode())
            h.update(_sha1(view[k][1]).encode())
        parts[name] = {"count": len(keys), "sha1": h.hexdigest()}
    for client_dir in ("skyrimtogetherreborn",):
        h = hashlib.sha1()
        # skip the cache/logs the client writes while it runs: they change every launch, and some of the
        # in-game browser's cache escapes overwrite into the Stock Game's real Data folder
        keys = sorted(k for k in view if k.startswith(client_dir + "/") and not per_player(k)
                      and not k.startswith(STR_RUNTIME_DIRS))
        for k in keys:
            h.update(k.encode())
            h.update(_sha1(view[k][1]).encode())
        parts["multiplayer_client"] = {"count": len(keys), "sha1": h.hexdigest()}
    # The behavior variables STR syncs (STR's own lists + STR Behavior Configs): both clients must
    # list the same variables, or the partner's animation state is decoded against the wrong list.
    h = hashlib.sha1()
    keys = sorted(k for k in view if k.startswith("skyrimtogetherrebornbehaviors/") and not per_player(k))
    for k in keys:
        h.update(k.encode())
        h.update(_sha1(view[k][1]).encode())
    parts["str_behavior_vars"] = {"count": len(keys), "sha1": h.hexdigest()}
    total = hashlib.sha1(json.dumps(parts, sort_keys=True).encode()).hexdigest()
    return {"coop_fingerprint": total[:12], "target": manifest.get("meta", {}).get("target_game_version"), "parts": parts}


def diff_fingerprints(a: dict, b: dict) -> list[str]:
    out = []
    if a["coop_fingerprint"] == b["coop_fingerprint"]:
        return ["identical"]
    pa, pb = a["parts"], b["parts"]
    if pa["game_exe"] != pb["game_exe"]:
        out.append("different SkyrimSE.exe builds")
    la = [x[0] for x in pa["plugins"]]
    lb = [x[0] for x in pb["plugins"]]
    if la != lb:
        out.append(f"plugin lists differ: only A {sorted(set(la) - set(lb))}, only B {sorted(set(lb) - set(la))}"
                   + ("; same plugins, different order" if set(la) == set(lb) else ""))
    ha, hb = dict(map(tuple, pa["plugins"])), dict(map(tuple, pb["plugins"]))
    changed = [p for p in ha if p in hb and ha[p] != hb[p]]
    if changed:
        out.append(f"plugins with different contents: {changed}")
    for k in pa:
        if k not in ("game_exe", "plugins") and pa.get(k) != pb.get(k):
            out.append(f"{k} differ: {pa.get(k)} vs {pb.get(k)}")
    return out
