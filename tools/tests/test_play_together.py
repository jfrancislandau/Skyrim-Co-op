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
        return powershell(self.d, functions("friend-host.ps1", "Read-Json", "Get-Password", "Get-Invite") + "\n" + functions("launcher.ps1", "Get-GamePickFile", "Write-GamePick", "Read-Invite") + r'''
$Root = $PSScriptRoot; $Work = "$Root\.work"; $JoinState = "$Work\mantella_mirror.json"; $ServerIni = "$Root\STServer.ini"; $Port = $ServerPort = 10578
$LocalSettings = "$Root\MO2\mods\Local Settings (per player)"; $Utf8 = New-Object System.Text.UTF8Encoding $false
''' + code)

    def invite(self, address: str) -> str:
        return self.ps(f"Get-Invite '{address}'")[0]

    def host(self) -> None:
        self.ps(f"Write-GamePick '127.0.0.1' '{self.password}' $false")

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
    job.write_text(json.dumps({"wait": wait, "players": [{"store": p.store, "pick": (p.d / PICK).read_text(encoding="utf-8")} for p in players]}))
    r = subprocess.run(["node", str(d / "play.js"), str(job), str(AUTOJOIN)], capture_output=True, text=True, creationflags=HIDE)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    for p, o in zip(players, out, strict=True):
        p.store = o["store"]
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
    old = re.search(r"Address:\s*([A-Za-z0-9.\-]+)(?::\d+)?\s+Password:\s*(\S+)", first)
    assert old.groups() == ("203.0.113.7", "anna-pass-word")
    print("ok - one leader, the same one whoever hosts, also when both hosted alone first")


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


def new_pc(name: str, port: int = 10578) -> v.PC:
    """A PC where everything is installed and nobody has played yet. Its clipboard is a file. port: of its server, when a test starts one."""
    pc = v.PC(name)
    for f in ("launcher.ps1", "friend-host.ps1"):
        code = (TOOLS / f).read_bytes().decode("ascii")
        by_hand = r'(\s|")(\.[\\/])?tools[\\/]mantella_mirror\.py'   # Join friend stops this PC's relays: never a real one started by hand
        assert code.count(by_hand) == 1
        code = code.replace(by_hand, "no such relay")
        for old, new in {"launcher.ps1": [("[System.Windows.Forms.Clipboard]::GetText()", "[IO.File]::ReadAllText((Join-Path $Root 'clipboard.txt'))")],
                         "friend-host.ps1": [("[System.Windows.Forms.Clipboard]::SetText($txtInvite.Text)", "[IO.File]::WriteAllText((Join-Path $Root 'clipboard.txt'), $txtInvite.Text)")]
                         + [("$Port = 10578", f"$Port = {port}"), ("function Get-ZeroTierAddress {", "function Get-ZeroTierAddress { return ''")] * (port != 10578)}[f]:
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
    (own.d / "clipboard.txt").write_text("Skyrim Co-op invite  Address: 203.0.113.9:10578  Password: mine-mine-mine  Leader: the sender")
    (own.d / ".work" / "update-check.json").write_text(json.dumps({"available": True, "latest": "20261224-1200-abc", "notes": "New: the setup asks less", "error": None}))
    l = d.start(own, "launcher.ps1", "-TestGameExe", str(game))
    d.sees(l, "What's new: the setup asks less")           # the news, too
    d.click(l, "Join friend")
    d.sees(l, "An update is out")
    d.click(l, "No")
    d.sees(l, "You need your friend's invite first.")
    d.click(l, "OK")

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
class S { static void Main() { var u = new UdpClient(new IPEndPoint(IPAddress.Loopback, 20578)); Thread.Sleep(600000); } }'''


def no_upnp() -> None:
    """The router opens no ports by itself: with ports forwarded by hand there is an invite all the same. And when this PC's
    address on the internet changes, both windows say that the other player needs a new one."""
    d = v.Desktop()
    pc = new_pc("no-upnp", 20578)
    (v.root / "server.cs").write_text(SERVER)
    (pc.d / "Server" / "config").mkdir(parents=True)
    subprocess.run([str(v.CSC), "/nologo", "/target:winexe", f"/out:{pc.d / 'Server' / 'SkyrimTogetherServer.exe'}", str(v.root / "server.cs")], check=True, capture_output=True, creationflags=HIDE)
    (pc.d / "Server" / "config" / "STServer.ini").write_text("sPassword=mine-mine-mine\n")
    (pc.d / "tools" / "server_sync.py").write_text("print('ok')\n")
    warning = "the router did not answer UPnP"
    assert re.search(rf'Write-Warning "{warning}[^\n]*\n    exit 1', (TOOLS / "upnp.ps1").read_text(encoding="ascii"))
    (pc.d / "tools" / "upnp.ps1").write_text(f'Write-Warning "{warning}"\nexit 1\n')
    v.procs.append(subprocess.Popen([sys.executable, "-I", str(pc.d / "tools" / "mantella_mirror.py"), "host"], creationflags=HIDE))
    sent, last = pc.d / ".work" / "host-invite.json", pc.d / ".work" / "host-session.json"
    invite = lambda a: f"Skyrim Co-op invite  Address: {a}:20578  Password: mine-mine-mine  Leader: the sender"  # noqa: E731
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
    finally:                             # the server isn't a child of the window, so the end of the test wouldn't find it
        for line in v.running(pc.d):
            subprocess.run(["taskkill", "/PID", line.split()[0], "/F"], capture_output=True, creationflags=HIDE)
    print("ok - no UPnP: an invite for ports forwarded by hand, and a new address is said in both windows")


def main() -> int:
    shots = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else v.root / "shots"
    try:
        (v.root / "standin.cs").write_text(v.STANDIN)
        for name, kind in (("console", "exe"), ("windowed", "winexe")):
            subprocess.run([str(v.CSC), "/nologo", f"/target:{kind}", f"/out:{v.root / name}.exe", str(v.root / "standin.cs")], check=True, capture_output=True, creationflags=HIDE)
        with ThreadPoolExecutor(5) as pool:
            tests = [pool.submit(who_leads), pool.submit(host_lines), pool.submit(news), pool.submit(windows, shots), pool.submit(no_upnp)]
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
