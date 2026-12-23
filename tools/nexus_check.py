"""Does every file of the download list still exist? Read-only: it asks Nexus Mods' public API (no account, no key) and
the second links on GitHub, downloads nothing and changes nothing. Host only.

  python -I tools/nexus_check.py            # the needed files, and what a new player would run into
  python -I tools/nexus_check.py --all      # the files that are switched off too
  python -I tools/nexus_check.py --brief    # only what needs a look, and the count (publish-update.ps1 -CheckOnly)

gone      the page is hidden, or the file isn't on it: nobody new can get it. Replace the mod, or ask its author
link      our link leads to another file than the one in the list (Nexus knows it under another number)
adult     Nexus marks the page as adult and our list doesn't say so: the setup can't tell a new player about it
archived  the author put the file into the archive. A link with the file's number is said to work still (not tried)
old       the author offers something newer; the old file can still be downloaded
Archived and old are only for information.

Exit code: 0 fine, 1 something needs a look, 2 Nexus can't be reached or doesn't answer as expected.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from skylib import nexus  # noqa: E402

LOCK = ROOT / "modlist" / "downloads.lock.json"


def other_link(x: dict) -> tuple[str, str] | None:
    """What is wrong with an archive's link outside Nexus: ("gone", ...), ("size", ...), or None."""
    url = x.get("direct_url") or x.get("github_url")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method="HEAD", headers={"User-Agent": "modlist-file-check/1.0"}), timeout=30) as r:
            size = int(r.headers.get("Content-Length") or x["size"])
        return None if size == x["size"] else ("size", f"it has {size} bytes there now, not {x['size']}")
    except urllib.error.HTTPError as e:
        return ("gone", f"the site answers {e.code}") if e.code in (404, 410) else ("unknown", f"the site answers {e.code}")
    except (OSError, ValueError) as e:
        return "unknown", f"not reachable ({e})"


def check(entries: list[dict]) -> tuple[list[str], list[str], dict[str, int]]:
    """(what needs a look, what is good to know, how many files in each state). Raises when Nexus can't be reached."""
    look, info, count = [], [], {}
    on_nexus = [x for x in entries if x.get("nexus")]
    pages = nexus.look_up([(x["nexus"]["mod"], x["nexus"]["file"]) for x in on_nexus])
    numbers = nexus.numbers_by_md5([x["md5"] for x in on_nexus])
    for x in on_nexus:
        mod, file = x["nexus"]["mod"], x["nexus"]["file"]
        p, where = pages[file], f"{x['mo2_name']}: {x['archive']}  (mod {mod}, file {file})"
        count[p["state"]] = count.get(p["state"], 0) + 1
        if p["state"] == nexus.GONE:
            look.append(f"gone      {where}: the page is {p['page']}" if p["page"] != "published" else f"gone      {where}: the file isn't on the page")
        elif p["state"] == nexus.ARCHIVED:
            info.append(f"archived  {where}")
        elif p["state"] == nexus.OLD:
            info.append(f"old       {where}")
        if numbers.get(x["md5"]) and file not in numbers[x["md5"]]:
            look.append(f"link      {where}: this file is number {', '.join(map(str, sorted(numbers[x['md5']])))} on Nexus")
        if p["adult"] and not x.get("adult") and p["state"] != nexus.GONE:
            look.append(f"adult     {where}: Nexus marks the page as adult; put \"adult\": true into the list, so the setup can say it")
    outside = [x for x in entries if x.get("direct_url") or x.get("github_url")]
    with ThreadPoolExecutor(8) as pool:
        for x, bad in zip(outside, pool.map(other_link, outside)):
            if bad:
                (info if bad[0] == "unknown" else look).append(f"{bad[0]:<9} {x['mo2_name']}: {x.get('direct_url') or x['github_url']}: {bad[1]}")
    count["outside Nexus"] = len(outside)
    return look, info, count


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--all", action="store_true", help="the switched off files too")
    ap.add_argument("--brief", action="store_true", help="print only what needs a look, and the count")
    ap.add_argument("--lock", type=Path, default=LOCK, help=argparse.SUPPRESS)
    a = ap.parse_args()
    entries = [x for x in json.loads(a.lock.read_text(encoding="utf-8-sig"))["archives"] if a.all or x["enabled"]]
    try:
        look, info, count = check(entries)
    except Exception as e:   # no network, Nexus is down, or it changed its API: nothing is known then
        print(f"Nexus can't be asked right now: {type(e).__name__}: {e}")
        return 2
    for line in look if a.brief else look + info:
        print(line)
    print(f"{len(entries)} files: " + ", ".join(f"{n} {k}" for k, n in count.items()) + (f"; {len(look)} need a look" if look else "; nothing needs a look"))
    return 1 if look else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
