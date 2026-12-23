"""Build the "Co-op Mantella Range" mod: Mantella conversations work only near the NPC (host only).

  python -I tools/mantella_range.py            # build into MO2/mods/Co-op Mantella Range, record sha256
  python -I tools/mantella_range.py --check    # build twice and compare first
  python -I tools/mantella_range.py --out DIR  # build somewhere else, touching neither MO2 nor the recorded sha256

It writes a light plugin with one quest, its script that checks the distance at the start of a conversation and watches it
from then on (tools/mantella-range/CoopMantellaRange.psc), and the scripts of three Mantella spells: MantellaEffectScript
hands the Mantella spell to that quest, and End Conversation and Remove NPC now ignore the other player's casts, which
Skyrim Together repeats on this PC. They replace Mantella's files, so this mod must be above Mantella in Mod Organizer.
tools/papyrus.py compiles all four. What they do is in the scripts and in MANTELLA.md.
Test: python -I tools/tests/test_mantella_range.py

It stops if a Mantella update changed one of the three: then ours must do what the new one does (for MantellaEffectScript,
SpellHit in CoopMantellaRange.psc).
Check too that MantellaConversation.psc, MantellaRepository.psc and OnSpellCast in MantellaListenerScript.psc still work as
CoopMantellaRange.psc expects.
"""
from __future__ import annotations

import argparse
import hashlib
import shutil
import struct
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import papyrus  # noqa: E402

PROJECT = HERE.parent
SRC = HERE / "mantella-range"
MANTELLA_SCRIPTS = {   # those we replace: sha1 of Mantella 0.14's .psc
    "MantellaEffectScript": "8623a217c28765045e6285a339ae4ab34e64f1c0",
    "MantellaEndConversationScript": "e39e0e854c2e1d8ab610144a118ff96369b1d333",
    "MantellaRemoveNpcEffect": "491c106c86effc129397ba14da90730135d3856b",
}
SCRIPTS = ("CoopMantellaRange", *MANTELLA_SCRIPTS)
MOD_NAME = "Co-op Mantella Range"
PLUGIN = MOD_NAME + ".esp"
SHA_FILE = PROJECT / "modlist" / "mantella-range.sha256"
MANTELLA_QUEST = 0x03D41A   # MantellaConversation in Mantella.esp, with the script of that name


def plugin() -> bytes:
    """Skyrim.esm and Mantella.esp as masters, and one start-game-enabled quest that carries the script."""
    def sub(sig: str, data: bytes) -> bytes:
        return struct.pack("<4sH", sig.encode(), len(data)) + data

    def record(sig: str, flags: int, form: int, data: bytes) -> bytes:
        return struct.pack("<4sIIIIHH", sig.encode(), len(data), flags, form, 0, 44, 0) + data

    def name(text: str) -> bytes:
        return struct.pack("<H", len(text)) + text.encode()

    z = lambda text: text.encode() + b"\0"
    link = struct.pack("<HhI", 0, -1, 0x01000000 | MANTELLA_QUEST)   # no alias, form in the second master
    script = name("CoopMantellaRange") + struct.pack("<BH", 0, 1) + name("Conversation") + struct.pack("<BB", 1, 1) + link
    vmad = struct.pack("<hhH", 5, 2, 1) + script + struct.pack("<BHHH", 2, 0, 0, 0)   # no fragments, no alias scripts
    quest = record("QUST", 0, 0x02000800, b"".join((
        sub("EDID", z("CoopMantellaRangeQuest")),
        sub("VMAD", vmad),
        # start game enabled, "starts enabled" as the Creation Kit sets it, run once. No stages: Skyrim Together syncs
        # every quest that has some.
        sub("DNAM", struct.pack("<HBBII", 0x111, 0, 0xFF, 0, 0)),
        sub("NEXT", b""),
        sub("ANAM", struct.pack("<I", 0)))))
    group = struct.pack("<4sI4sIIHH", b"GRUP", 24 + len(quest), b"QUST", 0, 0, 0, 0) + quest
    masters = b"".join(sub("MAST", z(m)) + sub("DATA", bytes(8)) for m in ("Skyrim.esm", "Mantella.esp"))
    head = record("TES4", 0x200, 0, sub("HEDR", struct.pack("<fII", 1.7, 2, 0x801)) + sub("CNAM", z("skyrim-coop tools/mantella_range.py"))
                  + sub("SNAM", z("Mantella conversations work only near the NPC.")) + masters)
    return head + group


def check_mantella(install: Path = PROJECT) -> None:
    for name, sha1 in MANTELLA_SCRIPTS.items():
        theirs = install / "MO2" / "mods" / "Mantella" / "Scripts" / "Source" / f"{name}.psc"
        if theirs.is_file() and hashlib.sha1(theirs.read_bytes()).hexdigest() != sha1:
            raise SystemExit(f"Mantella changed {theirs.name}: update tools/mantella-range/{theirs.name} and MANTELLA_SCRIPTS first")


def build(out: Path) -> dict[str, str]:
    """Write the mod's files into out and return their sha256 by relative path."""
    files = {PLUGIN: plugin()}
    for s in SCRIPTS:
        source = (SRC / f"{s}.psc").read_text(encoding="ascii")   # also turns CRLF into LF: git may check it out either way
        files[f"Scripts/{s}.pex"] = papyrus.compile_script(source)
        files[f"Source/Scripts/{s}.psc"] = source.encode("ascii")
    for rel, data in files.items():
        (out / rel).parent.mkdir(parents=True, exist_ok=True)
        (out / rel).write_bytes(data)
    return {rel: hashlib.sha256(data).hexdigest() for rel, data in files.items()}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="build twice and compare hashes")
    ap.add_argument("--out", type=Path, help="write the mod here instead of into MO2")
    a = ap.parse_args()
    check_mantella()
    with tempfile.TemporaryDirectory() as tmp:
        new = Path(tmp) / "a"
        hashes = build(new)
        if a.check:
            same = build(Path(tmp) / "b") == hashes
            print("determinism:", "IDENTICAL" if same else "DIFFERENT")
            if not same:
                return 1
        out = a.out or PROJECT / "MO2" / "mods" / MOD_NAME
        shutil.copytree(new, out, dirs_exist_ok=True)
    (out / "meta.ini").write_text("[General]\nmodid=0\nversion=generated\ncomments=tools/mantella_range.py\n", encoding="utf-8")
    if not a.out:
        SHA_FILE.write_text("".join(f"{h}  {rel}\n" for rel, h in hashes.items()), encoding="utf-8")
    print(f"installed into {out} (plugin sha256 {hashes[PLUGIN][:16]})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
