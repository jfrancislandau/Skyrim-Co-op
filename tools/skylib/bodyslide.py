"""Headless, deterministic BodySlide batch build (same result on every PC).

Writes conflict-free groups (one project per output file), points BodySlide at
this instance's Stock Game, and runs two batch builds through MO2's virtual file
system: CBBE with '- Zeroed Sliders -' and HIMBO with 'HIMBO Zero for OBody',
both with RaceMenu .tri morphs (needed by MorphSync Together).
"""
from __future__ import annotations

import contextlib
import hashlib
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from pathlib import Path

BUILDS = [
    {"group": "Coop CBBE", "preset": "- Zeroed Sliders -",
     "sources": ["CBBE Bodies", "CBBE Vanilla Outfits"], "prefer": ["=CBBE NeverNude"]},
    {"group": "Coop HIMBO", "preset": "HIMBO Zero for OBody",
     "sources": ["HIMBO Body for Vanilla", "HIMBO Basegame Refits"],
     "prefer": ["=HIMBO Body - Vanilla Nevernude", "(No Skirt Bones)", "(USSEP)"]},
]
TOOL_MOD = "BodySlide and Outfit Studio"
OUTPUT_MOD = "BodySlide Output"
START_WAIT, GONE_WAIT, BUILD_WAIT = 300, 60, 900     # seconds: until Mod Organizer has started the build, after it has ended, for the whole build


def _enabled_mods(profile_dir: Path) -> list[str]:
    lines = (profile_dir / "modlist.txt").read_text(encoding="utf-8").splitlines()
    return [l[1:].strip() for l in lines if l.startswith("+")]


def _scan(mods_dir: Path, enabled: list[str]):
    sets, groups = {}, {}
    for name in enabled:
        mod = mods_dir / name
        for f in sorted(mod.glob("CalienteTools/BodySlide/SliderSets/*.osp")):
            try:
                root = ET.parse(f).getroot()
            except ET.ParseError:
                continue
            for s in root.findall("SliderSet"):
                out = (s.findtext("OutputPath") or "").lower().replace("/", "\\") + "\\" + (s.findtext("OutputFile") or "").lower()
                sets[s.get("name")] = out
        for f in sorted(mod.glob("CalienteTools/BodySlide/SliderGroups/*.xml")):
            if f.name == "Coop Groups.xml":
                continue
            for g in ET.parse(f).getroot().findall("Group"):
                groups.setdefault(g.get("name"), []).extend(m.get("name") for m in g.findall("Member"))
    return sets, groups


def _pick(members: list[str], sets: dict, prefer: list[str]) -> list[str]:
    by_out: dict[str, list[str]] = {}
    for m in members:
        if m in sets and m not in by_out.get(sets[m], []):
            by_out.setdefault(sets[m], []).append(m)
    chosen = []
    for cands in by_out.values():
        if len(cands) == 1:
            chosen.append(cands[0])
            continue
        for p in prefer:
            hit = [c for c in cands if (c == p[1:] if p.startswith("=") else p in c)]
            if hit:
                chosen.append(hit[0])
                break
        else:
            chosen.append(sorted(cands)[0])
    return sorted(chosen)


def write_config(inst) -> Path:
    bs_dir = inst.mods_dir / TOOL_MOD / "CalienteTools" / "BodySlide"
    cfg = bs_dir / "Config.xml"
    data = str(inst.game_path / "Data") + "\\"
    tree = ET.parse(cfg)
    root = tree.getroot()
    root.find("TargetGame").text = "4"            # 4 = Skyrim Special Edition
    root.find("WarnMissingGamePath").text = "false"
    root.find("GameDataPaths/SkyrimSpecialEdition").text = data
    root.find("GameDataPath").text = data
    tree.write(cfg, encoding="utf-8")
    return bs_dir


def write_groups(inst, bs_dir: Path) -> dict[str, int]:
    sets, groups = _scan(inst.mods_dir, _enabled_mods(inst.profile_dir))
    root = ET.Element("SliderGroups")
    counts = {}
    for b in BUILDS:
        members = [m for src in b["sources"] for m in groups.get(src, [])]
        chosen = _pick(members, sets, b["prefer"])
        g = ET.SubElement(root, "Group", name=b["group"])
        for m in chosen:
            ET.SubElement(g, "Member", name=m)
        counts[b["group"]] = len(chosen)
    (bs_dir / "SliderGroups").mkdir(exist_ok=True)
    ET.ElementTree(root).write(bs_dir / "SliderGroups" / "Coop Groups.xml", encoding="utf-8", xml_declaration=True)
    return counts


def output_hash(out: Path) -> tuple[int, str]:
    h = hashlib.sha1()
    files = sorted(p for p in out.rglob("*") if p.is_file() and p.name != "meta.ini")
    for p in files:
        h.update(p.relative_to(out).as_posix().lower().encode())
        h.update(hashlib.sha1(p.read_bytes()).digest())
    return len(files), h.hexdigest()


def run(inst, work: Path, log=print) -> tuple[int, str]:
    stamp = inst.mods_dir / TOOL_MOD / ".skymod-stamp"
    stamp_text = stamp.read_text(encoding="utf-8") if stamp.exists() else None
    bs_dir = write_config(inst)
    counts = write_groups(inst, bs_dir)
    log(f"groups: {counts}")
    out = inst.mods_dir / OUTPUT_MOD
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    exe = inst.game_path / "Data" / "CalienteTools" / "BodySlide" / "BodySlide.exe"  # virtual path under MO2
    work.mkdir(exist_ok=True)
    runlog = work / "bodyslide_run.log"
    lines = ["@echo off", f'echo start > "{runlog}"']
    for b in BUILDS:
        lines.append(f'start "" /wait "{exe}" --groupbuild "{b["group"]}" --targetdir "{out}" --preset "{b["preset"]}" --trimorphs')
        lines.append(f'echo {b["group"]} exit %errorlevel% >> "{runlog}"')
    bat = work / "run_bodyslide.bat"
    bat.write_text("\r\n".join(lines) + "\r\n", encoding="ascii")
    runlog.unlink(missing_ok=True)      # the one of an earlier run would look like a finished build
    # Not waited for: when Mod Organizer can't start the build, it shows a message and stays until somebody closes that
    mo = subprocess.Popen([str(inst.root / "ModOrganizer.exe"), "-p", inst.profile, "run", "-a", f'/c "{bat}"', r"C:\Windows\System32\cmd.exe"])
    begin, gone = time.time(), None
    while True:
        txt = runlog.read_text(encoding="utf-8", errors="replace") if runlog.exists() else ""
        if all(f'{b["group"]} exit' in txt for b in BUILDS):
            break
        now = time.time()
        if gone is None and mo.poll() is not None:
            gone = now                  # it may have handed the build to a Mod Organizer that was open already
        if not txt and (now - begin > START_WAIT or gone and now - gone > GONE_WAIT):
            raise RuntimeError("Mod Organizer did not start BodySlide")
        if now - begin > BUILD_WAIT:
            raise RuntimeError(f"BodySlide did not finish within {BUILD_WAIT // 60} minutes")
        time.sleep(min(3, GONE_WAIT / 4))
    with contextlib.suppress(subprocess.TimeoutExpired):
        mo.wait(GONE_WAIT)              # it writes the mod list when it ends, and skymod build changes that list next
    if stamp_text is not None:
        stamp.write_text(stamp_text, encoding="utf-8")  # config edits are generated, not host edits to ship
    (out / "meta.ini").write_text("[General]\nmodid=0\nversion=generated\ncomments=skymod bodyslide (regenerate on every PC)\n", encoding="utf-8")
    n, digest = output_hash(out)
    log(f"BodySlide output: {n} files, sha1 {digest[:12]}")
    return n, digest
