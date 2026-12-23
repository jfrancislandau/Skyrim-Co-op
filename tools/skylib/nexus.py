"""What Nexus Mods says about the files of the download list: read-only, through its public API, without an account.

Used by tools/nexus_check.py (the publisher, before a release) and friend.py pages (a new player whose page brings
nothing). Nothing is downloaded and nothing about the person is sent, only the numbers of the files.
"""
from __future__ import annotations

import json
import os
import re
import urllib.request
from difflib import SequenceMatcher

API = "https://api.nexusmods.com/v2/graphql"
GAME = 1704  # Skyrim Special Edition
GONE, ARCHIVED, OLD, CURRENT = "gone", "archived", "old", "current"
CATEGORIES = {"ARCHIVED": ARCHIVED, "OLD_VERSION": OLD, "REMOVED": GONE, "DELETED": GONE}


def ask(query: str, timeout: float = 30) -> dict:
    url = os.environ.get("SKYCOOP_NEXUS_API") or API   # testing only: a stand-in on this PC
    req = urllib.request.Request(url, data=json.dumps({"query": query}).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": "modlist-file-check/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        out = json.loads(r.read())
    if out.get("errors") or not out.get("data"):
        raise RuntimeError(f"Nexus answered: {str(out.get('errors'))[:300]}")
    return out["data"]


def _by_uid(what: str, fields: str, numbers: list[int], timeout: float) -> list[dict]:
    out = []
    for i in range(0, len(numbers), 50):
        uids = json.dumps([str((GAME << 32) | n) for n in numbers[i:i + 50]])
        out += ask(f"query {{ {what}(uids: {uids}, count: 50) {{ nodes {{ {fields} }} }} }}", timeout)[what]["nodes"]
    return out


def look_up(files: list[tuple[int, int]], timeout: float = 30) -> dict[int, dict]:
    """{file number: {"state", "page", "name", "version", "adult"}} for (mod number, file number) pairs. "gone" is a
    page that isn't public any more, or a file that isn't on it. Raises when Nexus can't be reached."""
    pages = {m["modId"]: m for m in
             _by_uid("modsByUid", "modId name status adultContent", sorted({m for m, _ in files}), timeout)}
    there = {f["fileId"]: f for f in
             _by_uid("modFilesByUid", "fileId modId category name version", sorted({f for _, f in files}), timeout)}
    out = {}
    for mod, file in files:
        page, f = pages.get(mod) or {}, there.get(file) or {}
        state = GONE if page.get("status") != "published" or f.get("modId") != mod else CATEGORIES.get(f["category"], CURRENT)
        out[file] = {"state": state, "page": page.get("status") or "missing", "name": f.get("name") or page.get("name"),
                     "version": f.get("version"), "adult": bool(page.get("adultContent"))}
    return out


def numbers_by_md5(md5s: list[str], timeout: float = 30) -> dict[str, set[int]]:
    """{md5: the file numbers Nexus has it under}. Not every old file is in there."""
    out: dict[str, set[int]] = {}
    for i in range(0, len(md5s), 50):
        for h in ask(f"query {{ fileHashes(md5s: {json.dumps(md5s[i:i + 50])}) {{ md5 modFileId gameId }} }}", timeout)["fileHashes"]:
            if h["gameId"] == GAME:
                out.setdefault(h["md5"], set()).add(h["modFileId"])
    return out


# --------------------------------------------------------------------------- names of downloaded files
def _plain(name: str) -> str:
    name = re.sub(r"\s*\(\d+\)(?=\.\w+$)", "", name.lower())   # "x (1).7z": the browser's second copy
    return re.sub(r"[^a-z0-9]+", "", re.sub(r"\.(7z|zip|rar)$", "", name))


def _title(name: str, mod: int) -> str | None:
    """The part before the page number of a name as Nexus makes them, or None when it isn't from that page:
    "SkyUI-12604-5-2SE-1612042187.7z" (until 2026, the oldest without the last number) and
    "SKSE64 30379 2.2.8 2026-08-20T08-07Z s6Og0dF9H.7z"."""
    m = re.match(rf"(.+?)-{mod}-[\w. ()-]+$", name) or \
        re.match(rf"(.+?) {mod} (?:.* )?\d{{4}}-\d\d-\d\dT\d\d-\d\dZ", name, re.I)
    return m.group(1) if m else None


def meant(name: str, entries: list[dict]) -> tuple[dict | None, bool]:
    """(the entry of the list that a file in Downloads is meant for, whether it's named exactly like it). A file of the
    right page with another name is another version of it. The name decides nothing else: files are taken by size and
    MD5."""
    plain = _plain(name)
    for x in entries:
        want = _plain(x["archive"])
        if plain == want or (len(want) > 12 and plain.startswith(want)):   # a browser's own ending, while it loads
            return x, True
    close = []
    for x in entries:
        mod = (x.get("nexus") or {}).get("mod")
        title = _title(name, mod) if mod else None
        if title:
            close.append((SequenceMatcher(None, title.lower(), (_title(x["archive"], mod) or x["archive"]).lower()).ratio(), x))
    return (max(close, key=lambda c: c[0])[1], False) if close else (None, False)
