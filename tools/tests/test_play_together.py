"""Offline test of how two players get together: the invite, who leads the party, and what the two windows say.
Run: python -I tools/tests/test_play_together.py [folder for pictures of the windows]   (Windows PowerShell 5.1 and node)

launcher.ps1 and friend-host.ps1 run in throwaway installs on a desktop of their own; the game, the server and the voice relay are
stand-ins, and the clipboard is a file. The script in Skyrim Together's menu is the real one, in a pretend menu."""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_voices_setup as v  # noqa: E402
from test_pc_and_downloads import web  # noqa: E402

TOOLS, HIDE = v.TOOLS, v.HIDE
AUTOJOIN = TOOLS.parent / "modlist" / "patches" / "str-autojoin" / "coop-autojoin.js"
PICK = "MO2/overwrite/SkyrimTogetherReborn/UI/coop-session.js"


def functions(script: str, *names: str) -> str:
    src = (TOOLS / script).read_text(encoding="ascii")
    return "\n".join(re.search(rf"(?ms)^function {f}[ (].*?^\}}\r?$|^function {f}\b[^\n]*\}}\r?$", src)[0] for f in names)


def powershell(d: Path, code: str) -> list[str]:
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"run-{time.monotonic_ns()}.ps1"
    f.write_text("$ErrorActionPreference = 'Stop'\n" + code, encoding="ascii")
    r = subprocess.run([str(v.PS), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(f)], capture_output=True, text=True, creationflags=HIDE,
                       env={k: x for k, x in os.environ.items() if k.upper() != "PSMODULEPATH"})
    assert r.returncode == 0 and not r.stderr, r.stderr
    return r.stdout.splitlines()


# ---------------------------------------------------------------- the invite, and who leads

class Player:
    """A PC with the launcher's and the host window's own functions, and what Skyrim Together's menu remembers there."""

    def __init__(self, name: str):
        self.d, self.store, self.password = v.root / "lead" / name, {}, f"{name}-pass-word"
        (self.d / ".work").mkdir(parents=True)
        (self.d / "MO2" / "overwrite").mkdir(parents=True)
        (self.d / "STServer.ini").write_text(f"sPassword={self.password}\n")

    def ps(self, code: str) -> list[str]:
        return powershell(self.d, functions("friend-host.ps1", "Read-Json", "Get-Password", "Test-Joined", "Save-Lead", "Get-Invite") + "\n" + functions("launcher.ps1", "Get-GamePickFile", "Write-GamePick", "Read-Invite") + r'''
$Root = $PSScriptRoot; $Work = "$Root\.work"; $JoinState = "$Work\mantella_mirror.json"; $ServerIni = "$Root\STServer.ini"; $Port = $ServerPort = 10578
$LeadState = "$Work\party-leader.json"; $Saves = "$Root\MO2\profiles\Coop\saves"
$LocalSettings = "$Root\MO2\mods\Local Settings (per player)"; $Utf8 = New-Object System.Text.UTF8Encoding $false
''' + code)

    def invite(self, address: str) -> str:
        return self.ps(f"Get-Invite '{address}'")[0]

    def host(self) -> None:
        """Play on the PC that hosts: Start-Hosting, then the game."""
        self.ps(f"Save-Lead\nWrite-GamePick '127.0.0.1' '{self.password}' $false")

    def join(self, invite: str) -> None:
        """What Join friend does with the invite."""
        self.ps(f"$inv = Read-Invite '{invite}'\n"
                "[IO.File]::WriteAllText($JoinState, (@{ host = $inv.host; password = $inv.password } | ConvertTo-Json), $Utf8)\n"
                "Write-GamePick $inv.host $inv.password $true $inv.follow")

    def again(self, address: str, password: str) -> None:
        """What Play does the next time."""
        self.ps(f"Write-GamePick '{address}' '{password}' $false")


def play(*players: Player, wait: int = 40) -> list[list]:
    """The games of these players on one server: what each one's menu did, in the first seconds after both are in."""
    d = v.root / "lead"
    test = (TOOLS / "tests" / "coop-autojoin.test.js").read_text(encoding="utf-8").replace("\r\n", "\n")
    (d / "play.js").write_text('const fs = require("fs"), vm = require("vm");\nconst [, , file, script] = process.argv;\nconst src = fs.readFileSync(script, "utf8");\n'
                               + re.search(r"(?ms)^function makeEnv.*?^\}$", test)[0] + r'''
const job = JSON.parse(fs.readFileSync(file, "utf8"));
const envs = job.players.map((p) => {
  const e = makeEnv(p.store);
  e.ctx.document = { createElement: () => ({}), head: { appendChild: (tag) => { vm.runInContext(p.pick, e.ctx); tag.onload(); } } };   // coop-session.js
  e.load();
  e.fire("enterGame"); e.advance(15000);
  return e;
});
envs.forEach((e, i) => { e.fire("connect"); e.fire("setLocalPlayerId", i + 1); });
if (envs.length > 1) envs.forEach((e, i) => e.fire("playerConnected", 2 - i, "Other"));
envs.forEach((e) => e.advance(job.wait * 1000));
console.log(JSON.stringify(envs.map((e) => ({ store: e.store, server: e.connects()[0][1], parties: e.count("launchParty") }))));
''', encoding="ascii")
    job = d / f"job-{time.monotonic_ns()}.json"
    job.write_text(json.dumps({"wait": wait, "players": [{"store": p.store, "pick": v.read(p.d / PICK)} for p in players]}))
    r = subprocess.run(["node", str(d / "play.js"), str(job), str(AUTOJOIN)], capture_output=True, text=True, creationflags=HIDE)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    for p, o in zip(players, out, strict=True):
        p.store = o["store"]
        (p.d / "MO2" / "profiles" / "Coop" / "saves").mkdir(parents=True, exist_ok=True)
        (p.d / "MO2" / "profiles" / "Coop" / "saves" / "Autosave1.ess").write_bytes(b"save")
    return [[o["server"], o["parties"] > 0] for o in out]


def who_leads() -> None:
    """Exactly one of the two starts the party, and it stays the same one when they swap who hosts."""
    a, b = Player("anna"), Player("ben")
    for p in (a, b):                                       # both hosted alone first
        p.host()
        play(p)
        assert p.store["coop-autojoin.leads"] == "1"
    first = a.invite("203.0.113.7")
    assert first == "Skyrim Co-op invite  Address: 203.0.113.7:10578  Password: anna-pass-word  Leader: the sender", first
    # as it was: an invite that says nothing. Both games want to start the party, and the server takes whoever is first
    b.join(first.split("  Leader")[0])
    kept = dict(b.store)
    assert play(a, b) == [["127.0.0.1", True], ["203.0.113.7", True]]
    b.store = kept
    b.join(first)
    b.join(first.split("  Leader")[0])               # joined again, from the saved address, before the game ever ran
    assert play(a, b) == [["127.0.0.1", True], ["203.0.113.7", False]]
    a.host(), b.again("203.0.113.7", a.password)           # Play on both, the next day
    assert play(a, b) == [["127.0.0.1", True], ["203.0.113.7", False]]
    # they swap: the other one's invite takes nothing away from the leader
    second = b.invite("203.0.113.9")
    assert second.endswith("Password: ben-pass-word"), second
    b.host(), a.join(second)
    assert play(a, b) == [["203.0.113.9", True], ["127.0.0.1", False]]
    # and back
    a.host(), b.join(a.invite("203.0.113.7"))
    assert play(a, b) == [["127.0.0.1", True], ["203.0.113.7", False]]
    # the usual way: only one of them ever hosted. And an old launcher reads the new invite as before
    c, e = Player("cleo"), Player("emil")
    c.host(), e.join(c.invite("203.0.113.8"))
    assert play(c, e) == [["127.0.0.1", True], ["203.0.113.8", False]]
    # one joined by hand with an older version, which left nothing but saves there: that PC's invite must not take the lead away
    f, g = Player("fay"), Player("gil")
    g.store["coop-autojoin.target"] = json.dumps({"host": "203.0.113.8", "port": 10578, "password": f.password})
    f.host()
    assert play(f, g) == [["127.0.0.1", True], ["203.0.113.8", False]]
    for _ in range(2):
        g.host(), f.join(g.invite("203.0.113.9"))
        assert play(f, g) == [["203.0.113.9", True], ["127.0.0.1", False]]
        f.host(), g.join(f.invite("203.0.113.8"))
        assert play(f, g) == [["127.0.0.1", True], ["203.0.113.8", False]]
    # both hosted alone with a release from before the note: that invite can't say who leads, and both games go on as leader (the guides say what to do)
    h, i = Player("hugo"), Player("iris")
    for p in (h, i):
        p.host()
        play(p)
        (p.d / ".work" / "party-leader.json").unlink()
    h.host()
    assert "Leader" not in h.invite("203.0.113.8")
    i.join(h.invite("203.0.113.8"))
    assert play(h, i) == [["127.0.0.1", True], ["203.0.113.8", True]]
    old = re.search(r"Address:\s*([A-Za-z0-9.\-]+)(?::\d+)?\s+Password:\s*(\S+)", first)
    assert old.groups() == ("203.0.113.7", "anna-pass-word")
    print("ok - one leader, the same one whoever hosts, also when both hosted alone first or one joined by hand")


# ---------------------------------------------------------------- what the windows say

def host_lines() -> None:
    """The AI voices line of Host this session: it promises only what is set up, like the launcher's."""
    case = r'''
$Root = $PSScriptRoot; $Work = "$Root\.work"; [void](New-Item -ItemType Directory -Force $Work); $Now = Get-Date
$VoicesState = "$Work\mantella_voices.json"; $VoicesSetupState = "$Work\voices-setup.json"; $PeerState = "$Work\mantella_peer.json"
$green = 'green'; $orange = 'orange'; $gray = 'gray'
function Get-HostRelay { if ($Relay) { return , @([pscustomobject]@{ CreationDate = $Now.AddMinutes(-5) }) }; return , @() }
function Test-RelayConnected { return $Up }
function Say([string]$Name, [bool]$On, [bool]$Relay, [bool]$Up, [hashtable]$Files, [bool]$IsSource) {
    Remove-Item "$Work\*" -ErrorAction SilentlyContinue
    foreach ($f in $Files.Keys) { [IO.File]::WriteAllText("$Work\$f.json", $Files[$f]) }
    "$Name | $((Get-VoiceLine $On) -join ' | ')"
}
$own = @{ mantella_voices = '{"ready": true}' }; $yes = @{ mantella_peer = '{"voices": true}' }; $no = @{ mantella_peer = '{"voices": false}' }; $open = @{ 'voices-setup' = '{"done": false}' }
Say 'nothing' $false $false $false @{}
Say 'own' $false $false $false $own
Say 'nothing on' $true $true $false @{}
Say 'own on' $true $true $false $own
Say 'makers on' $true $true $false @{} $true
Say 'unfinished on' $true $true $false ($own + $open)
Say 'own linked' $true $true $true ($own + $no)
Say 'peer linked' $true $true $true $yes
Say 'none linked' $true $true $true $no
Say 'unknown linked' $true $true $true @{}
Say 'closed' $true $false $false $own
'''
    got = dict(l.split(" | ", 1) for l in powershell(v.root / "host-lines", functions("friend-host.ps1", "Read-Json", "Test-RunsVoices", "Get-PeerVoices", "Get-VoiceLine") + case))
    not_here = "AI voices: not set up on this PC. If your friend has them, you hear them too. | gray"
    assert got == {
        "nothing": not_here, "own": "AI voices: start with the server | gray",
        "nothing on": not_here, "unfinished on": not_here,
        "own on": "AI voices: ready, waiting for the other player | gray", "makers on": "AI voices: ready, waiting for the other player | gray",
        "own linked": "AI voices: connected. You both hear every AI NPC. | green", "peer linked": "AI voices: connected. Only your friend can talk to NPCs. | green",
        "none linked": "AI voices: not set up on either PC yet | gray", "unknown linked": "AI voices: connected, but not set up on this PC | green",
        "closed": "AI voices: the relay window is closed. Click AI voices in the Skyrim Co-op window. | orange"}, got
    launcher = (TOOLS / "launcher.ps1").read_text(encoding="ascii")
    for line in ("own on", "own linked", "peer linked", "none linked", "unknown linked"):
        assert got[line].split(" | ")[0] in launcher, f"the two windows say it differently: {got[line]}"
    print("ok - Host this session says only what is set up")


def news() -> None:
    texts = {"New: the setup asks less": "the setup asks less", "What's new: a map": "a map", " new : x": "x", "A new sword: 5 of them": "A new sword: 5 of them", "News: y": "News: y", "": ""}
    quoted = ", ".join("'" + t.replace("'", "''") + "'" for t in texts)
    got = powershell(v.root / "news", functions("launcher.ps1", "Get-News") + f"\nforeach ($t in {quoted}) {{ \"[$(Get-News ([pscustomobject]@{{ notes = $t }}))]\" }}")
    assert got == [f"[{x}]" for x in texts.values()], got
    print("ok - the news says New once")


def new_pc(name: str, port: int = 10578, look: int = 120) -> v.PC:
    """A PC where everything is installed and nobody has played yet. Its clipboard is a file. port: of its server, when a test starts one.
    look: after so many seconds Host this session looks the address up again."""
    pc = v.PC(name)
    for f in ("launcher.ps1", "friend-host.ps1"):
        code = (TOOLS / f).read_bytes().decode("ascii")
        by_hand = r'(\s|")(\.[\\/])?tools[\\/]mantella_mirror\.py'   # Join friend stops this PC's relays: never a real one started by hand
        assert code.count(by_hand) == 1
        code = code.replace(by_hand, "no such relay")
        for old, new in {"launcher.ps1": [("[System.Windows.Forms.Clipboard]::GetText()", "[IO.File]::ReadAllText((Join-Path $Root 'clipboard.txt'))")],
                         "friend-host.ps1": [("[System.Windows.Forms.Clipboard]::SetText($txtInvite.Text)", "[IO.File]::WriteAllText((Join-Path $Root 'clipboard.txt'), $txtInvite.Text)")]
                         + [("$Port = 10578", f"$Port = {port}"), ("$LookAgain = 120", f"$LookAgain = {look}"),
                            ("function Get-ZeroTierAddress {", "function Get-ZeroTierAddress { return [string](Get-Content (Join-Path $Root 'zerotier.txt') -ErrorAction SilentlyContinue)")]}[f]:
            assert code.count(old) == 1, old
            code = code.replace(old, new)
        (pc.d / "tools" / f).write_bytes(code.encode("ascii"))
    (pc.d / "tools" / "mantella_mirror.py").write_text("import time\ntime.sleep(600)\n")   # a relay that opens no port
    (pc.d / "clipboard.txt").write_text("something else")
    return pc


def windows(shots: Path) -> None:
    d = v.Desktop()
    pc = new_pc("first-game")
    game = pc.t / "no-game.exe"
    l = d.start(pc, "launcher.ps1", "-TestGameExe", str(game))
    d.sees(l, "Server: pick who hosts")
    # My friend hosts, or Join friend, without an invite: it says what to do
    d.click(l, "Play")
    d.sees(l, "only one of you clicks This PC hosts")
    d.click(l, "My friend hosts")
    d.sees(l, "You need your friend's invite first.")
    d.click(l, "OK")
    d.click(l, "Join friend")
    d.sees(l, "Your friend clicks Host this session, Start hosting and Copy invite")
    d.click(l, "OK")
    assert not (pc.d / PICK).exists() and not (pc.d / ".work" / "session.json").exists()
    # This PC hosts, for the first time: the window with the invite opens, not the game
    d.click(l, "Play")
    d.click(l, "This PC hosts")
    _, h = v.wait("Host this session", lambda: next(iter(d.windows("Host this session")), None))
    v.pids.append(h)
    d.sees(l, "In Host this session, click Start hosting and send the invite. Then click Play here.")
    d.sees(h, "AI voices: not set up on this PC. If your friend has them, you hear them too.")
    assert not (pc.d / PICK).exists() and not (pc.d / ".work" / "host-session.json").exists(), "Play started something"
    d.close(h, "Host this session")
    # with the invite: the box holds it, and OK starts the game, which follows the other player
    (pc.d / "clipboard.txt").write_text("here you go\nSkyrim Co-op invite  Address: 203.0.113.7:10578  Password: abcd-efgh-jkmn  Leader: the sender\n")
    d.click(l, "Join friend")
    d.sees(l, "Paste the invite your friend copied")
    d.click(l, "OK")
    pick = v.wait("the game knows the server", lambda: v.read(pc.d / PICK))
    assert '"host":"203.0.113.7"' in pick and "setItem('coop-autojoin.leads', '0')" in pick, pick
    assert json.loads((pc.d / ".work" / "mantella_mirror.json").read_text()) == {"host": "203.0.113.7", "password": "abcd-efgh-jkmn"}
    subprocess.run(["taskkill", "/PID", str(l), "/F"], capture_output=True, creationflags=HIDE)

    # the invite this PC made itself is not the one to join with
    own = new_pc("own-invite")
    (own.d / "Server" / "config").mkdir(parents=True)
    (own.d / "Server" / "config" / "STServer.ini").write_text("sPassword=mine-mine-mine\n")
    (own.d / ".work" / "party-leader.json").write_text('{"leads": true}')
    (own.d / "clipboard.txt").write_text("Skyrim Co-op invite  Address: 203.0.113.9:10578  Password: mine-mine-mine  Leader: the sender")
    (own.d / ".work" / "update-check.json").write_text(json.dumps({"available": True, "latest": "20261224-1200-abc", "notes": "New: the setup asks less", "error": None}))
    l = d.start(own, "launcher.ps1", "-TestGameExe", str(game))
    d.sees(l, "What's new: the setup asks less")           # the news, too
    d.click(l, "Join friend")
    d.sees(l, "An update is out")
    d.click(l, "No")
    d.sees(l, "You need your friend's invite first.")
    d.click(l, "OK")
    # Play asks about the update once, not again before the invite
    d.click(l, "Play")
    d.sees(l, "An update is out")
    d.click(l, "No")
    d.sees(l, "only one of you clicks This PC hosts")
    d.click(l, "My friend hosts")
    d.sees(l, "You need your friend's invite first.")
    d.click(l, "OK")
    # after an update it speaks only of this PC
    (own.d / "tools" / "friend-setup-window.ps1").write_text("Start-Sleep 5\nexit 0\n")
    d.click(l, "Update")
    d.sees(l, "Updating in the update window")
    d.sees(l, "Update finished: this PC matches the release. The other player needs to click Update too.")

    # a PC that hosts, with a stand-in server and relay: what the window says while it runs, and its invite
    s = own.d / "Server" / "SkyrimTogetherServer.exe"
    shutil.copy2(v.root / "windowed.exe", s)
    s.with_suffix(".plan").write_text("sleep 600000")
    v.procs.append(subprocess.Popen([str(s)], creationflags=HIDE))
    v.procs.append(subprocess.Popen([sys.executable, "-I", str(own.d / "tools" / "mantella_mirror.py"), "host"], creationflags=HIDE))
    time.sleep(1.5)
    (own.d / ".work" / "host-session.json").write_text(json.dumps({"ok": True, "message": "Hosting.", "address": "203.0.113.9", "router": "ok", "routerNote": "", "voices": "other", "stale": False}))
    h = d.start(own, "friend-host.ps1")
    d.sees(h, "in its own black window. Leave that one open.")
    d.sees(h, "AI voices: not set up on this PC.")
    d.sees(h, "Skyrim Co-op invite  Address: 203.0.113.9:10578  Password: mine-mine-mine  Leader: the sender")
    assert "Stop hosting" in d.parts(h, True)
    shots.mkdir(parents=True, exist_ok=True)
    pictures = [d.start(own, "friend-host.ps1", "-Snapshot", str(shots / "host.png")), d.start(pc, "launcher.ps1", "-Snapshot", str(shots / "launcher.png"))]
    v.wait("the pictures", lambda: not any(v.alive(p) for p in pictures))
    print("ok - the windows: no dead end without an invite, and the first host gets the invite before the game")


SERVER = '''using System.Net; using System.Net.Sockets; using System.Threading;
class S { static void Main() { var u = new UdpClient(new IPEndPoint(IPAddress.Loopback, PORT)); Thread.Sleep(600000); } }'''
# The router: router.txt holds its address on the internet; without that file it doesn't answer. slow.txt: it takes its time
UPNP = '''param([switch]$Close)
$d = Split-Path -Parent $PSScriptRoot
[IO.File]::AppendAllText("$d\\asked.txt", "close: $Close`n")
if ((Test-Path "$d\\slow.txt") -and -not $Close) { Start-Sleep 60 }
if (Test-Path "$d\\router.txt") { "  external address: $(Get-Content "$d\\router.txt")"; exit 0 }
Write-Warning "the router did not answer UPnP"
exit 1
'''


def hosting_pc(name: str, port: int, look: int = 120) -> v.PC:
    """A PC that can host: a stand-in server that listens, a voice relay that runs, and a router."""
    pc = new_pc(name, port, look)
    (pc.d / "server.cs").write_text(SERVER.replace("PORT", str(port)))
    (pc.d / "Server" / "config").mkdir(parents=True)
    subprocess.run([str(v.CSC), "/nologo", "/target:winexe", f"/out:{pc.d / 'Server' / 'SkyrimTogetherServer.exe'}", str(pc.d / "server.cs")], check=True, capture_output=True, creationflags=HIDE)
    (pc.d / "Server" / "config" / "STServer.ini").write_text("sPassword=mine-mine-mine\n")
    (pc.d / "tools" / "server_sync.py").write_text("print('ok')\n")
    assert re.search(r'Write-Warning "the router did not answer UPnP[^\n]*\n    exit 1', (TOOLS / "upnp.ps1").read_text(encoding="ascii"))
    (pc.d / "tools" / "upnp.ps1").write_text(UPNP)
    v.procs.append(subprocess.Popen([sys.executable, "-I", str(pc.d / "tools" / "mantella_mirror.py"), "host"], creationflags=HIDE))
    return pc


def stop_all(pc: v.PC) -> None:
    """The server isn't a child of the window, so the end of the test wouldn't find it."""
    for line in v.running(pc.d):
        subprocess.run(["taskkill", "/PID", line.split()[0], "/F"], capture_output=True, creationflags=HIDE)


def invite_of(port: int):
    return lambda a: f"Skyrim Co-op invite  Address: {a}:{port}  Password: mine-mine-mine  Leader: the sender"


def new_address() -> None:
    """The router gets a new address while the server runs: Host this session finds it when it is opened and before it copies the invite."""
    d = v.Desktop()
    pc = hosting_pc("new-address", 20579, look=3)
    router, invite, copied, asked = pc.d / "router.txt", invite_of(20579), pc.d / "clipboard.txt", pc.d / "asked.txt"
    open_ = "Router: the ports are open, so the other player can join."
    try:
        router.write_text("203.0.113.50")
        h = d.start(pc, "friend-host.ps1")
        d.click(h, "Start hosting")
        d.sees(h, invite("203.0.113.50"), 90)
        d.click(h, "Copy invite")
        v.wait("the first invite is copied", lambda: copied.read_text() == invite("203.0.113.50"))
        # it is opened again, later in the evening
        for _ in range(5):   # a posted click on the X is lost while the window looks at the server and the voices, every 3 s
            if v.alive(h):
                d.close(h, "Host this session")
                time.sleep(1.2)
        assert not v.alive(h), "the window doesn't close"
        router.write_text("203.0.113.99")
        time.sleep(4)
        h = d.start(pc, "friend-host.ps1")
        d.sees(h, "Invite: your address is new, so please send it again.")
        d.sees(h, invite("203.0.113.99"))
        d.sees(h, open_)
        d.click(h, "Copy invite")
        v.wait("the new invite is copied", lambda: copied.read_text() == invite("203.0.113.99"))
        # it was open all the time, and shows what it knew: the click looks first, and copies only then
        router.write_text("203.0.113.77")
        time.sleep(4)
        d.click(h, "Copied")
        v.wait("the newest invite is copied", lambda: copied.read_text() == invite("203.0.113.77"))
        d.sees(h, "Copied")
        assert json.loads(v.read(pc.d / ".work" / "host-invite.json")) == {"address": "203.0.113.77", "router": "ok"}
        # Stop hosting doesn't wait for a slow router, and nothing opens the ports again behind its back
        (pc.d / "slow.txt").write_text("")
        time.sleep(4)
        d.click(h, "Copied")
        d.sees(h, "Router: looking up your internet address again")
        d.sees(h, "Checking ...")
        assert "Skyrim Co-op invite" not in "".join(d.parts(h))
        d.click(h, "Stop hosting")
        d.sees(h, "Stop the server?")
        d.click(h, "Yes")
        d.sees(h, "Server: not running", 20)
        assert asked.read_text().splitlines()[-1] == "close: True" and "close: True" not in asked.read_text().splitlines()[:-1], asked.read_text()
        v.wait("only the window is left", lambda: len([x for x in v.running(pc.d) if "powershell" in x]) == 1, 10)
        assert copied.read_text() == invite("203.0.113.77")
    finally:
        stop_all(pc)
    print("ok - a new address while the server runs: Host this session looks it up, and never copies the old one")


def zerotier() -> None:
    """ZeroTier, and a router that answers only sometimes: Play starts the game as long as the invite that was sent may still work."""
    d = v.Desktop()
    pc = hosting_pc("zerotier", 20580)
    router, zt, sent, invite = pc.d / "router.txt", pc.d / "zerotier.txt", pc.d / ".work" / "host-invite.json", invite_of(20580)

    def play() -> int:
        (pc.d / PICK).unlink(missing_ok=True)
        l = d.start(pc, "launcher.ps1", "-TestGameExe", str(pc.t / "no-game.exe"))
        d.click(l, "Play")
        return l

    def starts() -> None:
        l = play()
        v.wait("the game knows the server", lambda: v.read(pc.d / PICK))
        subprocess.run(["taskkill", "/PID", str(l), "/F"], capture_output=True, creationflags=HIDE)
    try:
        zt.write_text("10.147.17.5")
        h = d.start(pc, "friend-host.ps1")
        d.click(h, "Start hosting")
        d.sees(h, "Router: not needed, the invite uses your ZeroTier address.", 90)
        d.sees(h, invite("10.147.17.5"))
        d.click(h, "Copy invite")
        v.wait("the invite is noted", lambda: "zerotier" in v.read(sent))
        # the next evening the router answers: the invite with the ZeroTier address is as good as before
        router.write_text("203.0.113.7")
        starts()
        d.sees(h, invite("10.147.17.5"))
        assert "Invite" in d.parts(h) and json.loads(v.read(pc.d / ".work" / "host-session.json"))["address"] == "10.147.17.5"
        # the other way round: nobody knows whether the router's address still works, so Play starts the game too
        sent.write_text('{"address": "203.0.113.7", "router": "ok"}')
        router.unlink()
        starts()
        d.sees(h, "Invite: now with your ZeroTier address. Please send it.")
        # ZeroTier is off: that invite is dead, and Play says so
        sent.write_text('{"address": "10.147.17.5", "router": "zerotier"}')
        zt.unlink()
        router.write_text("203.0.113.7")
        l = play()
        d.sees(l, "Your internet address is new, so the old invite no longer works.")
        assert not (pc.d / PICK).exists()
        d.sees(h, "Invite: your address is new, so please send it again.")
    finally:
        stop_all(pc)
    print("ok - ZeroTier and a router that answers only sometimes: Play starts the game while the old invite may work")


def not_on_zerotier() -> None:
    """The host has ZeroTier for something else, and the other player doesn't have it. The router was silent once, so the invite had
    the ZeroTier address. Stop hosting and Start hosting ask the router again, and from then on every window has its address."""
    d = v.Desktop()
    pc = hosting_pc("not-on-zerotier", 20581, look=3)
    router, invite, copied, sent = pc.d / "router.txt", invite_of(20581), pc.d / "clipboard.txt", pc.d / ".work" / "host-invite.json"
    noted = lambda: json.loads(v.read(sent) or "{}")  # noqa: E731

    def again() -> None:
        d.click(h, "Stop hosting")
        d.sees(h, "Stop the server?")
        d.click(h, "Yes")
        d.sees(h, "Server: not running")
        d.click(h, "Start hosting")
        d.sees(h, "Skyrim Co-op invite", 90)
    try:
        (pc.d / "zerotier.txt").write_text("10.147.17.5")
        h = d.start(pc, "friend-host.ps1")
        d.click(h, "Start hosting")
        d.sees(h, "If not, turn on UPnP in the router or turn ZeroTier off, then click Stop hosting and Start hosting.", 90)
        d.click(h, "Copy invite")
        v.wait("the invite is noted", lambda: noted() == {"address": "10.147.17.5", "router": "zerotier"})
        # the router is as silent as before: that invite is still the one
        again()
        d.sees(h, invite("10.147.17.5"))
        assert "Invite" in d.parts(h) and noted()["router"] == "zerotier"
        # UPnP is on now
        router.write_text("203.0.113.7")
        again()
        d.sees(h, invite("203.0.113.7"))
        d.sees(h, "Router: the ports are open, so the other player can join.")
        d.sees(h, "Invite: your address is new, so please send it again.")
        # Play before that was done says so too, and doesn't bring the ZeroTier address back
        (pc.d / ".work" / "session.json").write_text('{"mode": "host"}')
        l = d.start(pc, "launcher.ps1", "-TestGameExe", str(pc.t / "no-game.exe"))
        d.click(l, "Play")
        d.sees(l, "Your internet address is new, so the old invite no longer works.")
        assert not (pc.d / PICK).exists()
        # and neither does the look before the invite is copied
        time.sleep(4)
        d.click(h, "Copy invite")
        v.wait("the new invite is noted", lambda: noted() == {"address": "203.0.113.7", "router": "ok"})
        assert copied.read_text() == invite("203.0.113.7")
        d.click(l, "Play")
        v.wait("the game knows the server", lambda: v.read(pc.d / PICK))
        d.sees(h, invite("203.0.113.7"))
    finally:
        stop_all(pc)
    print("ok - ZeroTier for something else: Stop hosting and Start hosting bring the router's address back, and it stays")


def no_upnp() -> None:
    """The router opens no ports by itself: with ports forwarded by hand there is an invite all the same. And when this PC's
    address on the internet changes, both windows say that the other player needs a new one."""
    d = v.Desktop()
    pc = hosting_pc("no-upnp", 20578)
    sent, last = pc.d / ".work" / "host-invite.json", pc.d / ".work" / "host-session.json"
    invite = invite_of(20578)
    router = "Router: The router did not open the ports by itself. "
    says = {"text": "<html>a page that isn't an address</html>"}
    try:
        with web(lambda path, body: says["text"].encode()) as (url, _):
            h = d.start(pc, "friend-host.ps1", SKYCOOP_ADDRESS_URL=url)
            d.click(h, "Start hosting")
            d.sees(h, "Server: runs since", 90)
            d.sees(h, "Router: The router did not open the ports by itself, and this PC could not find out its internet address.")
            assert "Skyrim Co-op invite" not in "".join(d.parts(h))
            says["text"] = "203.0.113.50\n"
            d.click(h, "Stop hosting")
            d.sees(h, "Stop the server?")
            d.click(h, "Yes")
            d.sees(h, "Server: not running")
            d.click(h, "Start hosting")
            d.sees(h, router + "Did you forward UDP 10578 and TCP 10579 to this PC by hand? Then send the invite.")
            d.sees(h, invite("203.0.113.50"))
            # Play before the invite was copied: it warns, and says what is missing
            (pc.d / ".work" / "session.json").write_text('{"mode": "host"}')
            l = d.start(pc, "launcher.ps1", "-TestGameExe", str(pc.t / "no-game.exe"), SKYCOOP_ADDRESS_URL=url)
            d.click(l, "Play")
            d.sees(l, "Your server runs, but the other player may not get through. The router did not open the ports by itself.")
            d.click(l, "No")
            d.click(h, "Copy invite")
            d.sees(h, "Copied")
            assert (pc.d / "clipboard.txt").read_text() == invite("203.0.113.50") and json.loads(sent.read_text()) == {"address": "203.0.113.50", "router": "hand"}
            # Known now, and the invite was sent: Play starts the game without a question
            assert not (pc.d / PICK).exists()
            d.click(l, "Play")
            assert '"host":"127.0.0.1"' in v.wait("the game knows the server", lambda: v.read(pc.d / PICK))
            subprocess.run(["taskkill", "/PID", str(l), "/F"], capture_output=True, creationflags=HIDE)
            # The next day the address is a new one. Play says so and shows the window with the new invite, which was open all the time
            (pc.d / PICK).unlink()
            says["text"] = "203.0.113.51"
            l = d.start(pc, "launcher.ps1", "-TestGameExe", str(pc.t / "no-game.exe"), SKYCOOP_ADDRESS_URL=url)
            d.click(l, "Play")
            d.sees(l, "Your internet address is new, so the old invite no longer works. In Host this session, click Copy invite and send it. Then click Play here.")
            d.sees(h, "Invite: your address is new, so please send it again.")
            d.sees(h, invite("203.0.113.51"))
            assert not (pc.d / PICK).exists() and json.loads(last.read_text())["address"] == "203.0.113.51"
            d.click(h, "Copy invite")
            v.wait("the new invite is noted", lambda: json.loads(v.read(sent) or "{}").get("address") == "203.0.113.51")
            v.wait("the word about the new address is gone", lambda: "Invite" in d.parts(h))
            assert (pc.d / "clipboard.txt").read_text() == invite("203.0.113.51")
            d.click(l, "Play")
            v.wait("the game knows the server", lambda: v.read(pc.d / PICK))
    finally:
        stop_all(pc)
    print("ok - no UPnP: an invite for ports forwarded by hand, and a new address is said in both windows")


def main() -> int:
    shots = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else v.root / "shots"
    try:
        (v.root / "standin.cs").write_text(v.STANDIN)
        for name, kind in (("console", "exe"), ("windowed", "winexe")):
            subprocess.run([str(v.CSC), "/nologo", f"/target:{kind}", f"/out:{v.root / name}.exe", str(v.root / "standin.cs")], check=True, capture_output=True, creationflags=HIDE)
        with ThreadPoolExecutor(8) as pool:
            tests = [pool.submit(t) for t in (who_leads, host_lines, news, no_upnp, new_address, zerotier, not_on_zerotier)] + [pool.submit(windows, shots)]
            failed = [e for t in tests if (e := t.exception())]
        for e in failed[1:]:
            v.traceback.print_exception(e)
        if failed:
            raise failed[0]
    finally:
        for pid in [p.pid for p in v.procs if p.poll() is None] + [p for p in v.pids if v.alive(p)]:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, creationflags=HIDE)
        time.sleep(0.5)
        shutil.rmtree(v.root, ignore_errors=True)
    print("all passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
