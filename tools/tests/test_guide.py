"""Does the guide for new people still fit the setup? python -I tools/tests/test_guide.py

FRIEND_SETUP.md (README.md of the public repo) names sizes, numbers of files, buttons and messages. This compares them with
the download list and with the scripts that show them. And the guides may only send people to files that a release has.
Reads only."""
from __future__ import annotations

import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import friend  # noqa: E402

GUIDE = re.sub(r"\s+", " ", (ROOT / "FRIEND_SETUP.md").read_text(encoding="ascii"))   # its lines break anywhere
SCRIPTS = "\n".join((ROOT / "tools" / n).read_text(encoding="utf-8") for n in
                    ("setup.ps1", "update.ps1", "friend-setup-window.ps1", "launcher.ps1", "friend-host.ps1", "friend-send-logs.ps1", "voices-setup.ps1", "friend.py"))
# Bold words that are not in our scripts: names, Windows, Nexus, the game
OTHERS = {"Windows 10 or 11", "Skyrim Special Edition", "Steam", "English", "Nexus Mods", "The makers", "The player who hosts", "SkyrimCoop-Setup.cmd", "Keep",
          "More info > Run anyway", "You can leave it on", "You can turn it off yourself", "Issues", "i", "Slow download", "Fast download", "Standard download",
          "End", "Load", "New", "F2", "Player Manager", "Make leader", "Disconnect", "Connect", "^"}


def test_numbers():
    need = friend.lock_entries()
    clicks = [x for x in need if not friend.direct_link(x)]
    size = lambda list_: sum(x["size"] for x in list_)  # noqa: E731
    everything = round(friend.disk_need(None)[0] / 1e9)
    for words in (f"{len(clicks)} files from Nexus, about {friend.gb(size(clicks))}, one click each",
                  f"About {friend.gb(sum(d['bytes'] for d in friend.DEPOTS))} from Steam",
                  f"About {friend.gb(size(need) - size(clicks) + friend.MO2_SIZE)} more comes by itself",
                  f"{friend.hours(size(clicks)).capitalize()} of downloading with a free account",
                  f"About {everything} GB while it installs",
                  f"About {math.ceil(sum(sorted(x['size'] for x in clicks)[-6:]) / 5e9) * 5} GB, if that is another drive",   # the six biggest at once
                  f"needs Steam's Skyrim {friend.GAME_VERSION}"):
        assert words in GUIDE, f"the guide should say: {words}"
    both = round((friend.disk_need(None)[0] + sum(d["bytes"] for d in friend.DEPOTS)) / 1e9)   # Steam on the same drive
    assert f"that makes about {both} GB there" in GUIDE, both
    assert f"It needs about {everything} GB free ({both} GB if Steam is on the same drive)" in SCRIPTS and f"$NeedGB = {everything} " in SCRIPTS, \
        "setup.ps1 asks for the folder with another size"
    adult = [x["mo2_name"] for x in clicks if x.get("adult")]
    assert len(adult) == 5 and all(any(k in n for k in ("CBBE", "HIMBO")) for n in adult) and "Five files are marked as adult" in GUIDE, adult


def test_buttons_and_messages():
    bold = {b.strip("`:?.,") for b in re.findall(r"\*\*(.+?)\*\*", GUIDE) if not re.search(r"[a-z\"][:?]$|\"", b) or b.endswith("this time?")}
    lost = sorted(b for b in bold - OTHERS if b not in SCRIPTS and not re.fullmatch(r"Copy line \d", b))
    assert not lost, f"not in any script: {lost}"
    assert "'Copy line {0}'" in SCRIPTS
    for words in ("Steam is still downloading or updating it", "Steam has an update for Skyrim waiting", "Skyrim is open", "Verify integrity",
                  "Nothing has arrived in ", "There is a Mod Organizer of your own in ", "Only your friend can talk to NPCs", "SIGNATURE CHECK FAILED", "Content blocking",
                  "not set up on either PC yet", "Page open", "Downloaded", "Another version", "Not complete", "Damaged", "Not on Nexus", "ContentCatalog.txt.1_7_backup"):
        assert words in GUIDE and words in SCRIPTS, words
    assert "matches the makers' release" in SCRIPTS and "does not match the makers' release" in GUIDE


def chapter(name: str) -> str:
    return re.search(rf"## {re.escape(name)} (.*?)(?= ## |$)", GUIDE)[1]


def test_first_game():
    """The joining player can't start without an invite, so it is made and sent before that."""
    first = chapter("The first time you play")
    order = [first.find(w) for w in ("**Host this session**", "**Start hosting**", "**Copy invite**", "click **Play**", "wait for that invite", "**Join friend**",
                                     "Only one of you clicks **This PC hosts**", "Click **New**")]
    assert -1 not in order and order == sorted(order), order
    for name in ("The first time you play", "Play together"):   # the PC that hosts has two of them
        assert "the server and the AI voices" in chapter(name) and "black windows" in chapter(name).lower(), name


def test_both_hosted_alone():
    """Only an invite that says who leads settles it then. One of a PC with saves from an older release doesn't (friend-host.ps1, Save-Lead)."""
    assert "$text += '  Leader: the sender'" in SCRIPTS
    coop, claude = (re.sub(r"\s+", " ", (ROOT / f).read_text(encoding="ascii")) for f in ("COOP_GUIDE.md", "FRIEND_CLAUDE.md"))
    for text, start in ((chapter("The first time you play"), "already played alone"), (coop, "If you both hosted alone before"), (claude, "also when both hosted alone before")):
        part = text[text.index(start) - 100:][:650]
        for words in ("Leader: the sender", "older release", "both games may count as leader"):
            assert words in part, (words, part)
    for text in (chapter("The first time you play"), coop, claude):
        assert "**Make leader** on the other one" in text and "again the next time" in text


def test_not_getting_in():
    """What the windows say when the other player can't join, and what the guide says to that."""
    together = chapter("Play together")
    for words in ("by hand. The text stays orange", "If your address changes one day, **Play** says so", "The player who hosts may have a new internet address"):
        assert words in together, words
    assert "by hand? Then send the invite." in SCRIPTS and "Your internet address is new" in SCRIPTS and "Invite: your address is new" in SCRIPTS
    said = (ROOT / "modlist" / "patches" / "str-autojoin" / "coop-autojoin.js").read_text(encoding="utf-8")
    assert '"Can\'t reach " + where(a.target) + " yet.' in said and '"Can\'t reach ... yet"' in together
    for service in re.findall(r"'https://([a-z.]+)/'", (ROOT / "tools" / "friend-host.ps1").read_text(encoding="ascii")):   # who is asked for the address
        assert service in chapter("What it changes on your PC") and service in (ROOT / "COOP_GUIDE.md").read_text(encoding="ascii"), service
    coop = (ROOT / "COOP_GUIDE.md").read_text(encoding="ascii")
    # Join friend is off while Skyrim runs (launcher.ps1), and a new address can come in the middle of a game
    for text in (together[together.index("It worked before"):], coop[coop.index("- **The chat keeps saying"):], coop[coop.index("- *Your address is new*"):]):
        order = [text.find(w) for w in ("**Copy invite**", "closes Skyrim", "**Join friend**")]
        assert -1 not in order and order == sorted(order) and order[2] < 500, (order, text[:500])
    assert "skymod.py" not in coop[coop.index("## When something goes wrong"):coop.index("## Only on the makers' PC")], "nobody told them where to type that"


def test_remove_again():
    """Nobody loses their own Ollama models or their own Mantella by following the steps."""
    remove, voices = chapter("Remove it again"), chapter("Talk to NPCs: the AI voices")
    assert "Then close both windows, Host this session and Skyrim Co-op" in remove
    yes, no = remove.index("**Yes:** keep it"), remove.index("**No:** Windows Settings > Apps: remove Ollama. Then delete the folder `.ollama`")
    mirror = (ROOT / "tools" / "mantella_mirror.py").read_text(encoding="utf-8")
    for what in ("OLLAMA_MODEL", "OLLAMA_BASE_MODEL"):
        assert yes < remove.index(f"`ollama rm {re.search(rf'(?m)^{what} = .(.+?)[\"\']', mirror)[1]}`") < no, what
    assert remove.count("remove Ollama") == 1 and "`Mantella`: delete it only if you never used Mantella outside the co-op" in remove
    file = re.search(r'CHARACTER_FILE = "(.+?)"', mirror)[1]
    for text in (remove, voices, chapter("What it changes on your PC"), mirror, SCRIPTS):
        assert "config.ini.before-coop" in text
    assert file in remove and "the window says so before you start" in voices


def test_missing_programs():
    page = GUIDE[GUIDE.index("### 3. The first page"):GUIDE.index("### 4. Your turn")]
    assert "no Python yet, it asks for that first" in page
    turn = GUIDE[GUIDE.index("### 4. Your turn"):GUIDE.index("### 5.")]
    for words in ("**Yes, install it**", "Please install this: the setup can't do it on this PC.", "**Get Python**", "**Get 7-Zip**", "**Get Visual C++**", "Microsoft Store"):
        assert words in turn, words
    for words in ("Please install this: the setup can't do it on this PC.", "button = 'Get Python'", "button = 'Get 7-Zip'", "button = 'Get Visual C++'"):
        assert words in SCRIPTS, words
    assert r"*\WindowsApps\*" in SCRIPTS, "the Store's Python is of use now: change step 4"


def test_folder_and_going_on():
    """Until Start, the setup file asks for the folder again. Afterwards it goes on there, and so do the buttons."""
    folder = GUIDE[GUIDE.index("### 2. Choose the folder"):GUIDE.index("### 3. The first page")]
    for words in ("until you click **Start**", "start `SkyrimCoop-Setup.cmd` again. It asks once more", "If that is orange"):
        assert words in folder, words
    assert "function Test-Started" in SCRIPTS and "it asks you once more" in SCRIPTS
    # The kit has its folder for itself, so the guide may say "Delete the install folder"
    assert "or a folder with other things in it, the setup makes a folder `SkyrimCoop` there and uses only that one" in folder
    assert 'the window says "This folder belongs to Skyrim", and **Install here** stays grey' in folder and '"This folder belongs to Skyrim. ' in SCRIPTS
    assert "It gets a folder of its own there: " in SCRIPTS and "**Open folder** to see which one the install folder is" in chapter("Remove it again")
    assert "click **Continue now**, or double-click `SkyrimCoop-Setup.cmd` again later" in GUIDE and "start SkyrimCoop-Setup.cmd again later" in SCRIPTS
    assert "click **Update** again later" in chapter("Updates") and "click Update in Skyrim Co-op later" in SCRIPTS
    assert '"the host" where they mean' not in GUIDE and not re.search(r"(?i)\b(tell|send|ask|match(es)?|identical to|different from) the host\b", SCRIPTS), \
        "the windows say \"the makers\""


def test_moving():
    """The setup file in the moved folder sets the shortcut right (update.ps1), and the next Play the voices (mantella_mirror.py)."""
    move = chapter("Move it to another folder")
    order = [move.find(w) for w in ("**Stop hosting**", "close both windows", "Move the whole install folder. Don't copy it", "the `SkyrimCoop-Setup.cmd` that is in the folder",
                                    "**All done** before you play", "shortcut leads to the new place", "they follow when you click **Play**")]
    assert -1 not in order and order == sorted(order), order
    kit = (ROOT / "tools" / "make-friend-kit.ps1").read_text(encoding="utf-8")   # it is in every release, and an update puts it into the folder
    assert 'Join-Path $kit "SkyrimCoop-Setup.cmd"' in kit and "SkyrimCoop-Setup" not in re.search(r"(?m)^\$NotCopied = .*", SCRIPTS)[0]
    assert "this folder was moved: corrected" in SCRIPTS and "see *Move it to another folder*, step 3" in chapter("If something goes wrong")


def test_your_downloads():
    """Only what is needed leaves the person's Downloads folder, whichever list they follow."""
    assert "moves the mod files it needs from your Downloads folder into the install folder. Everything else stays there." in chapter("What it changes on your PC")
    for name in ("DOWNLOADS.md", "tools/downloads_lock.py"):   # the second writes the first
        assert "then run `python -I tools/friend.py adopt`" in (ROOT / name).read_text(encoding="utf-8"), name


def shipped() -> set[str]:
    """What a release holds outside kit/, as make-friend-kit.ps1 copies it."""
    code = (ROOT / "tools" / "make-friend-kit.ps1").read_text(encoding="utf-8")
    lists = {to: re.findall(r'"([^"]+)"', names) for names, to in re.findall(r'foreach \(\$f in ([^)]+)\) \{ Copy-Item "\$root\\[^"]*\$f" "?\$kit(\\tools|\\modlist)?', code)}
    assert set(lists) == {"\\tools", "\\modlist", ""} and 'Filter "friend-*.ps1"' in code and "skylib\\*.py" in code, lists
    names = [f"tools/{n}" for n in lists["\\tools"]] + [f"modlist/{n}" for n in lists["\\modlist"]] + ["COOP_GUIDE.md", "DOWNLOADS.md", "MANTELLA.md", "Update.cmd", "Launcher.cmd"]
    names += [f"tools/{f.name}" for f in (ROOT / "tools").glob("friend-*.ps1")] + ["README.md", "CLAUDE.md", "research/RESEARCH_REPORT.md", "tools/", "modlist/"]
    names += [f.relative_to(ROOT).as_posix() for f in (ROOT / "modlist" / "patches").rglob("*")] + ["modlist/patches"]
    assert 'Copy-Item "$root\\modlist\\patches"' in code and 'Copy-Item "$root\\FRIEND_SETUP.md" "$kit\\README.md"' in code
    return {n.lower() for n in names}


def test_only_what_ships():
    """Strangers get these guides too: no link, script or name of a program that exists only on the makers' PC, unless it says so."""
    have = shipped()
    for name in ("COOP_GUIDE.md", "MANTELLA.md", "FRIEND_SETUP.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        anchors = {re.sub(r"[^a-z0-9 -]", "", h.lower()).replace(" ", "-") for h in re.findall(r"(?m)^#+ (.+)$", text)}
        links = re.findall(r"\]\(([^)]+)\)", text)
        assert not [x for x in links if x.startswith("#") and x[1:] not in anchors], name
        lost = [x for x in links if not x.startswith(("#", "https://")) and x.lower() not in have]
        for part in re.split(r"(?m)^(?=#+ )", text):                      # a chapter
            if re.search(r"[Oo]nly on the makers' PC", part):
                continue
            lost += [x for x in re.findall(r"\b(?:tools|modlist|research)[\\/][\w\\/.-]*", part) if x.replace("\\", "/").rstrip(".").lower() not in have]
            lost += re.findall(r"\bpwsh\b|CHANGE_PROCESS\.md|\bSolo\b.{0,3} profile|usual host|[Pp]layer 2", part)   # PowerShell 7 isn't there either
        assert not lost, (name, lost)
    coop = (ROOT / "COOP_GUIDE.md").read_text(encoding="ascii")
    verify = [l for l in coop.splitlines() if "Verify integrity" in l]
    assert len(verify) == 1 and "only when the setup asks for it" in verify[0], "the first page asks for it when Skyrim is older"
    assert "Verify integrity" in (ROOT / "tools" / "friend.py").read_text(encoding="utf-8")
    for who in ("**The makers**", "**The player who hosts**", "**The party leader** is the player who hosted the first time"):
        assert who in coop, who


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok   {name}")
