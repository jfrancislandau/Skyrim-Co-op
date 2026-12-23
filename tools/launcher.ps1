<#
Skyrim Co-op launcher: the window both players use to pick who hosts, play, update and check the co-op setup.
Opened by the "Skyrim Co-op" shortcut or Launcher.cmd (on the usual host's PC: "Skyrim Co-op Host", through
tools\host-launcher.ps1). There is one launcher at a time: opening it again brings back the one that is running (also
when it sits by the clock as an icon). It looks and works the same on both PCs; only Update differs (below).

  Play            starts the session the way it was last picked (the Server line says which): on the PC that hosts, the
                  server if it isn't running, then the game; on the other PC, the game. Both: the AI voice relay, and
                  Skyrim joins the picked server by itself after the save loads (SkyrimTogetherReborn\UI\coop-session.js,
                  read by coop-autojoin.js in the game). The first time it asks who hosts, and opens Host this session
                  or Join friend: the invite goes from one to the other
  Update          player 2's PC: opens the update window (tools\friend-setup-window.ps1 -Mode Update), which installs
                  anything new, then verifies; the launcher shows the result when that window closes. A kit without the
                  update window runs tools\update.ps1 in a console window instead.
                  The usual host's PC, where the releases are made: compares its mods with the published release
  Host this session  tools\friend-host.ps1: runs the server on this PC, and makes the invite for the other player
  Join friend     the other player runs the server: takes their invite, then plays. The address and password stay in
                  .work\mantella_mirror.json for the next time
  AI voices       starts the voice relay (tools\mantella_mirror.py host or join) when its window was closed. Each PC
                  with the voices setup (mantella_mirror.py setup-host) runs its own Mantella, and both hear every line
  Set up AI voices  only on a PC without that setup, next to its AI voices line: tools\voices-setup.ps1, a window that does
                  it step by step (also there while a setup was started and not finished)
  Open folder     this folder
  Send logs       tools\friend-send-logs.ps1: a zip of the logs on the Desktop, passwords taken out, copied for Discord

While Skyrim runs, the window turns into an icon by the clock: the Skyrim Together dragon with a dot that is
  green   playing, and the AI voice relay is connected to the other player (or waits for them, on the PC that hosts)
  orange  the AI voice relay is off or not connected, or an update was published while you play
  red     the server you were hosting on this PC stopped
  gray    Skyrim is starting
Hover for details, click to open the window, right-click for a menu. A notification says when the voice relay
connects or drops, when an update is published (checked every 15 minutes while you play) and when Send logs is done. Closing or minimizing the window then sends it back to the icon; Exit launcher (right-click) really
quits. When Skyrim closes the window comes back. The first time, the icon asks Windows to keep it on the taskbar
rather than behind the ^ arrow (only while Windows has no choice recorded for it, so moving it back behind the arrow
sticks).

Before Play, and again when Skyrim closes, it closes Skyrim Together's leftover browser helpers (TPProcess.exe from
this folder: they outlive the game and lock its mod folder). When Skyrim closes it also moves the files the game made
for this PC only (shader cache, Skyrim Together's browser cache, plugin settings) from Mod Organizer's overwrite into
the "Local Settings (per player)" mod: tools\skymod.py close-helpers / tidy-overwrite, output in .work\after-game.log.

After an update that changed this launcher, it reopens itself so the new one runs.
Runs under Windows PowerShell 5.1; keep this file ASCII-only (5.1 reads files without a BOM as ANSI).

-Snapshot <file.png>  draws the window to a picture and exits (for testing); the tray icons go to <file>-tray.png.
-TestGameExe <exe>    (testing) treats that program as the game, so the icon can be tried without Skyrim. Play then
                      starts nothing (no Mod Organizer), the window stays off screen so a test never covers a game,
                      it uses its own single-window lock, and the skymod steps only report what they would do (--dry-run).
#>
param([string]$Snapshot, [string]$TestGameExe)
$ErrorActionPreference = 'Stop'
# Claude's shell sets this, and a launcher opened from there hands it on to the game and Mantella.exe. cmd then no longer
# finds FaceFXWrapper.exe in its own folder, so every AI line comes without its lip file (2026-12-22).
Remove-Item -LiteralPath Env:\NoDefaultCurrentDirectoryInExePath -ErrorAction SilentlyContinue
$Root = Split-Path -Parent $PSScriptRoot
$Work = Join-Path $Root '.work'
$LauncherPath = $PSCommandPath
$IsSource = -not (Test-Path -LiteralPath (Join-Path $Root 'kit\kit-info.json'))   # the usual host's PC: releases are made here
$Mirror = Join-Path $Root 'tools\mantella_mirror.py'
$ServerIni = Join-Path $Root 'Server\config\STServer.ini'
$SessionFile = Join-Path $Work 'session.json'        # who hosts, as last picked: {mode: host | join}
$HostResult = Join-Path $Work 'host-session.json'    # what tools\friend-host.ps1 -Start came to
$HostInvite = Join-Path $Work 'host-invite.json'     # the last invite that Copy invite copied there: {address, router}
$LocalSettings = Join-Path $Root 'MO2\mods\Local Settings (per player)'
$SourcePrint = Join-Path $Work 'source-fingerprint.json'
$AppId = 'SkyrimCoop.HostLauncher'   # on the usual host's shortcut too, so the window groups under the pinned button
$ServerPort = 10578
$UpdatePs1 = Join-Path $Root 'tools\update.ps1'
$SetupWindowPs1 = Join-Path $Root 'tools\friend-setup-window.ps1'
$SendLogsPs1 = Join-Path $Root 'tools\friend-send-logs.ps1'
$HostPs1 = Join-Path $Root 'tools\friend-host.ps1'
$VoicesState = Join-Path $Work 'mantella_voices.json'   # written by mantella_mirror.py (setup-host, check --ready): this PC runs its own Mantella
$VoicesSetupPs1 = Join-Path $Root 'tools\voices-setup.ps1'
$VoicesSetupState = Join-Path $Work 'voices-setup.json'   # written by voices-setup.ps1: {done, cannot}
$PeerState = Join-Path $Work 'mantella_peer.json'       # written by the voice relay while it is connected: {voices}, does the other PC run one too?
$OllamaApp = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama app.exe'
$ServerExe = Join-Path $Root 'Server\SkyrimTogetherServer.exe'
$Skymod = Join-Path $Root 'tools\skymod.py'
$LogsResult = Join-Path $Work 'send-logs-result.json'
$AfterLog = Join-Path $Work 'after-game.log'
$MirrorState = Join-Path $Work 'mantella_mirror.json'
$PsExe = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
$Mo2 = Join-Path $Root 'MO2\ModOrganizer.exe'
$StrExe = Join-Path $Root 'MO2\mods\Skyrim Together Reborn\SkyrimTogetherReborn\SkyrimTogether.exe'
$SkyrimExe = Join-Path $Root 'MO2\Stock Game\SkyrimSE.exe'
# The game: Skyrim Together runs it inside SkyrimTogether.exe (there is no SkyrimSE.exe process); SkyrimSE.exe is a solo start
$GameExes = @($StrExe, $SkyrimExe)
if ($TestGameExe) { $GameExes = @($TestGameExe) }
$GameNames = @($GameExes | ForEach-Object { [IO.Path]::GetFileNameWithoutExtension($_) })
$SkseLogs = Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'My Games\Skyrim Special Edition\SKSE'
$RelayPort = 10579     # tools\mantella_mirror.py: the host's voice relay listens here, unless the saved setup names another port
$LaunchWait = 120      # seconds to wait for Skyrim to appear after Play
$Title = 'Skyrim Co-op'
$Utf8 = New-Object System.Text.UTF8Encoding $false
$CheckEvery = @{ window = 30.0; tray = 15.0 }   # minutes between looks for a new release
if ($TestGameExe -and $env:SKYCOOP_TEST_CHECK_SECONDS) {
    $CheckEvery.window = [double]$env:SKYCOOP_TEST_CHECK_SECONDS / 60
    $CheckEvery.tray = $CheckEvery.window
}

# Testing (-TestGameExe): what the icon does goes to .work\launcher-test.log too (a test desktop has no taskbar to show it)
function Write-Trace([string]$Text) {
    if (-not $TestGameExe) { return }
    try { [IO.File]::AppendAllText((Join-Path $Work 'launcher-test.log'), ("{0}  {1}`r`n" -f (Get-Date -Format 'HH:mm:ss'), $Text)) } catch {}
}

try {
    Add-Type -Namespace SkyCoopFriend -Name Win -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
[DllImport("user32.dll")] public static extern bool AllowSetForegroundWindow(int pid);
[DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern uint PrivateExtractIcons(string file, int index, int cx, int cy, IntPtr[] icons, uint[] ids, uint n, uint flags);
[DllImport("user32.dll")] public static extern bool DestroyIcon(IntPtr h);
[DllImport("shell32.dll")] public static extern int SetCurrentProcessExplicitAppUserModelID([MarshalAs(UnmanagedType.LPWStr)] string id);
'@
    if ($IsSource) { [void][SkyCoopFriend.Win]::SetCurrentProcessExplicitAppUserModelID($AppId) }
} catch {}

function Get-Sha256([byte[]]$Bytes) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try { return ([BitConverter]::ToString($sha.ComputeHash($Bytes))).Replace('-', '').ToLowerInvariant() }
    finally { $sha.Dispose() }
}

# ------------------------------------------------------------------ one launcher per kit folder
# A second start (the shortcut, Launcher.cmd) asks the running launcher to show itself, even from the tray icon.
$mutex = $null
$showEvent = $null
if (-not $Snapshot) {
    $lockName = 'Local\SkyrimCoopLauncher_' + (Get-Sha256 ($Utf8.GetBytes($Root.TrimEnd('\').ToLowerInvariant()))).Substring(0, 16)
    if ($TestGameExe) { $lockName += '.Test' }
    $created = $false
    $mutex = [System.Threading.Mutex]::new($true, $lockName, [ref]$created)
    if (-not $created) {
        # this process was started by a click, so it may let the running launcher come to the front
        try { [void][SkyCoopFriend.Win]::AllowSetForegroundWindow(-1) } catch {}
        try { ([System.Threading.EventWaitHandle]::OpenExisting("$lockName.Show")).Set() | Out-Null; Start-Sleep -Milliseconds 600 } catch {}
        return
    }
    $showEvent = New-Object System.Threading.EventWaitHandle($false, [System.Threading.EventResetMode]::AutoReset, "$lockName.Show")
}

try { [void][SkyCoopFriend.Win]::SetProcessDPIAware() } catch {}
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()

function Read-Json([string]$Path) {
    try { if (Test-Path -LiteralPath $Path) { return ([IO.File]::ReadAllText($Path) | ConvertFrom-Json) } } catch {}
    return $null
}

function Format-Release([string]$Id) {
    # 20261203-2215-593dfc240f68 -> Dec 3, 2026 10:15 PM
    if ($Id -match '^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})') {
        try { return ([datetime]::new([int]$Matches[1], [int]$Matches[2], [int]$Matches[3], [int]$Matches[4], [int]$Matches[5], 0)).ToString('MMM d, yyyy h:mm tt', [Globalization.CultureInfo]::InvariantCulture) } catch {}
    }
    if ($Id) { return $Id }
    return 'unknown'
}

# This launcher's own file: after an update that changed it, the launcher reopens itself
function Get-LauncherHash { try { return Get-Sha256 ([IO.File]::ReadAllBytes($LauncherPath)) } catch { return $null } }
$LauncherHash = Get-LauncherHash

# A program with no console window. Not Start-Process -WindowStyle Hidden for a script that opens a window: Windows
# applies that to the first window the new process shows, which is the script's own window, so it never appears.
function New-NoConsole([string]$Exe, [string]$Arguments) {
    $si = New-Object System.Diagnostics.ProcessStartInfo($Exe, $Arguments)
    $si.UseShellExecute = $false
    $si.CreateNoWindow = $true
    $si.WorkingDirectory = $Root
    return $si
}

# The Python the updater found (update-state.json), else the py launcher
function Get-Python {
    $us = Read-Json (Join-Path $Work 'update-state.json')
    if ($us -and $us.python -and (Test-Path -LiteralPath ([string]$us.python))) { return [string]$us.python }
    if (Get-Command py -CommandType Application -ErrorAction SilentlyContinue) { return 'py' }
    return 'python'
}

$ui = @{ voices = $null; job = $null; jobRestart = $false; sourceSame = $null; proc = $null; procKind = $null; procStart = $null; check = $null; checkAt = [datetime]::MinValue; checkData = $null; logs = $null; preparing = $false
    available = $false; matches = $false; installed = $false; keepNote = $false; inTick = $false; tick = 0
    tray = $false; gameSeen = $false; gameStart = $null; launchedAt = $null; gameGone = 0; exiting = $false
    hosting = $false; trayText = $null; trayLevel = $null; seen = $null; relayRun = 0; availSeen = $null; balloon = $null; balloonZip = $null; promoteTries = 0 }

# ------------------------------------------------------------------ quick checks
# Each returns an array (the leading comma stops PowerShell unrolling it: a lone object has no .Count in 5.1).
function Get-Game { return , @(Get-Process -Name $GameNames -ErrorAction SilentlyContinue | Where-Object { $GameExes -contains $_.Path }) }
# The voice relays of this folder (one started by hand with a relative path counts too)
function Get-Relay {
    return , @(Get-CimInstance Win32_Process -Filter "Name LIKE 'python%'" -ErrorAction SilentlyContinue | Where-Object {
        $c = [string]$_.CommandLine
        $c -match 'mantella_mirror\.py"?\s+(join|host)(\s|$)' -and
            ($c.IndexOf($Mirror, [StringComparison]::OrdinalIgnoreCase) -ge 0 -or $c -match '(\s|")(\.[\\/])?tools[\\/]mantella_mirror\.py') })
}
# 'host': on the PC that runs the server, waits for the other one; 'join': connects to it; 'old': a kind that is gone
function Get-RelayKind($Relay) {
    if ($Relay.CommandLine -match '\s--(listen|to)(\s|$)') { return 'old' }
    if ($Relay.CommandLine -match 'mantella_mirror\.py"?\s+host') { return 'host' }
    return 'join'
}
# The server, when this PC hosts the session
function Get-Server { return , @(Get-Process -Name SkyrimTogetherServer -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $ServerExe }) }
function Test-RunsVoices { return $IsSource -or (Test-Path -LiteralPath $VoicesState) }
# Was Set up AI voices started here and not finished? Then nobody knows yet whether the voices work.
function Test-VoicesUnfinished {
    $s = Read-Json $VoicesSetupState
    return [bool]($s -and $s.done -eq $false)
}
# Offer Set up AI voices? Not where they are set up already (also by hand), but again while a setup isn't finished.
function Test-OffersVoices {
    if ($IsSource -or -not $ui.installed -or -not (Test-Path -LiteralPath $VoicesSetupPs1)) { return $false }
    if (-not (Test-RunsVoices)) { return $true }
    return Test-VoicesUnfinished
}
# Does the other PC run its own Mantella? $null: not known (an older version there never says, or they just connected)
function Get-PeerVoices($Relays) {
    try {
        $at = (Get-Item -LiteralPath $PeerState).LastWriteTime
        if (@($Relays | Where-Object { $_.CreationDate -gt $at }).Count -gt 0) { return $null }   # left by an earlier relay
        $p = Read-Json $PeerState
        if ($p -and $p.voices -is [bool]) { return $p.voices }
    } catch {}
    return $null
}

# ------------------------------------------------------------------ who hosts
# 'host': this PC; 'join': the other player; '': not picked yet. A server running here settles it.
function Get-Mode {
    if ((Get-Server).Count -gt 0) { return 'host' }
    $s = Read-Json $SessionFile
    if ($s -and @('host', 'join') -contains $s.mode) { return [string]$s.mode }
    return ''
}
function Set-Mode([string]$Mode) {
    New-Item -ItemType Directory -Force $Work | Out-Null
    [IO.File]::WriteAllText($SessionFile, (@{ mode = $Mode } | ConvertTo-Json), $Utf8)
}
# The other player's server, from their last invite: {host, password}
function Get-JoinTarget {
    $m = Read-Json $MirrorState
    if ($m -and $m.host -and $m.password) { return $m }
    return $null
}
function Get-ServerPassword {
    try { foreach ($l in [IO.File]::ReadAllLines($ServerIni)) { if ($l -match '^\s*sPassword\s*=\s*(.*?)\s*$') { return $Matches[1] } } } catch {}
    return ''
}
# Where the game finds the pick: the Local Settings (per player) mod when Mod Organizer has it switched on. Player 2's
# PC may not have that mod (it is never shipped), so there it goes to overwrite, which the game always sees.
function Get-GamePickFile {
    $places = @($LocalSettings, (Join-Path $Root 'MO2\overwrite')) | ForEach-Object { Join-Path $_ 'SkyrimTogetherReborn\UI\coop-session.js' }
    $on = $false
    try { $on = (Test-Path -LiteralPath $LocalSettings) -and [IO.File]::ReadAllLines((Join-Path $Root 'MO2\profiles\Coop\modlist.txt')) -contains '+Local Settings (per player)' } catch {}
    if ($on) { return @{ file = $places[0]; other = $places[1] } }
    return @{ file = $places[1]; other = $places[0] }
}
# Tell the game which server to join (coop-autojoin.js takes each id once, so a server joined by hand later is kept).
# $Follow: the other player leads the party. coop-autojoin.js notes once whether this PC's first server was its own, and
# then this player leads for good. Two players who both hosted alone first would both be noted as leader, and the party
# (with the quests) would go to whoever runs the server that day. The invite says when that is so (Read-Invite), and this
# file, which the game loads before it connects, then takes the note back.
function Write-GamePick([string]$Server, [string]$Password, [bool]$Again, [bool]$Follow) {
    $at = Get-GamePickFile
    $old = $null
    foreach ($f in $at.other, $at.file) {
        try { if ([IO.File]::ReadAllText($f) -match 'COOP_SESSION = (\{.*\});') { $old = $Matches[1] | ConvertFrom-Json } } catch {}
    }
    $Follow = $Follow -or ($old -and $old.follow -and $old.host -eq $Server)   # joined again before the game ever read it
    if ($Again -or -not $old -or $old.host -ne $Server -or $old.password -ne $Password) {
        $old = [ordered]@{ id = "$([datetime]::UtcNow.Ticks)"; host = $Server; port = $ServerPort; password = $Password; follow = $Follow }
    }
    $js = "// Written by the Skyrim Co-op window: the server Skyrim joins by itself.`nwindow.COOP_SESSION = $($old | ConvertTo-Json -Compress);`n"
    if ($Follow) { $js += "try { localStorage.setItem('coop-autojoin.leads', '0'); } catch (e) {}`n" }
    New-Item -ItemType Directory -Force (Split-Path -Parent $at.file) | Out-Null
    [IO.File]::WriteAllText($at.file, $js, $Utf8)
    if (Test-Path -LiteralPath $at.other) { Remove-Item -LiteralPath $at.other -Force }   # a leftover in overwrite would win
}

function Get-RelayPort {
    $m = Read-Json $MirrorState
    try { if ($m -and $m.port) { return [int]$m.port } } catch {}
    return $RelayPort
}
# Is the AI voice relay connected to the other player's? (an open TCP connection to the relay port; to ours when we wait for them)
function Test-RelayConnected([int]$Port, [bool]$Waiting) {
    try {
        return @([System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpConnections() | Where-Object {
            $end = $_.RemoteEndPoint; if ($Waiting) { $end = $_.LocalEndPoint }
            $end.Port -eq $Port -and "$($_.State)" -eq 'Established' -and -not $_.RemoteEndPoint.Address.Equals($_.LocalEndPoint.Address) }).Count -gt 0
    } catch { return $false }
}
# Waiting for Skyrim to appear after Play?
function Test-Launching { return [bool]($ui.launchedAt -and -not $ui.gameSeen -and ((Get-Date) - $ui.launchedAt).TotalSeconds -lt $LaunchWait) }

# ------------------------------------------------------------------ window
# Layout numbers are for 100% display scaling; S() scales them to this screen (fonts, in points, scale by themselves).
$g = [System.Drawing.Graphics]::FromHwnd([IntPtr]::Zero)
$Scale = $g.DpiX / 96.0
$g.Dispose()
function S([double]$V) { return [int][Math]::Round($V * $Scale) }
function Pt([double]$X, [double]$Y) { return New-Object System.Drawing.Point((S $X), (S $Y)) }
function Sz([double]$W, [double]$H) { return New-Object System.Drawing.Size((S $W), (S $H)) }

$font = New-Object System.Drawing.Font('Segoe UI', 10)
$form = New-Object System.Windows.Forms.Form
$form.Text = $Title
$form.AutoScaleMode = [System.Windows.Forms.AutoScaleMode]::None
$form.ClientSize = Sz 600 418
$form.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::FixedSingle
$form.MaximizeBox = $false
$form.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterScreen
$form.Font = $font
$form.BackColor = [System.Drawing.Color]::FromArgb(250, 250, 248)
# The Skyrim Together dragon (the shortcut uses it too); the Skyrim icon until that mod is installed
$AppIconFile = $null
foreach ($exe in $StrExe, $SkyrimExe) {
    try { if (Test-Path -LiteralPath $exe) { $form.Icon = [System.Drawing.Icon]::ExtractAssociatedIcon($exe); $AppIconFile = $exe; break } } catch {}
}

function New-Label([int]$X, [int]$Y, [int]$W, [int]$H, [string]$Text, [System.Drawing.Font]$Font = $font) {
    $l = New-Object System.Windows.Forms.Label
    $l.Location = Pt $X $Y
    $l.Size = Sz $W $H
    $l.Text = $Text
    $l.Font = $Font
    $l.AutoEllipsis = $true
    $form.Controls.Add($l)
    return $l
}

function New-Button([int]$X, [int]$Y, [int]$W, [int]$H, [string]$Text) {
    $b = New-Object System.Windows.Forms.Button
    $b.Location = Pt $X $Y
    $b.Size = Sz $W $H
    $b.Text = $Text
    $b.FlatStyle = [System.Windows.Forms.FlatStyle]::System
    $form.Controls.Add($b)
    return $b
}

[void](New-Label 20 10 560 38 'Skyrim Co-op' (New-Object System.Drawing.Font('Segoe UI Semibold', 17)))
$sub = New-Label 22 50 560 20 'Modded Skyrim Special Edition with Skyrim Together Reborn' (New-Object System.Drawing.Font('Segoe UI', 9))
$sub.ForeColor = [System.Drawing.Color]::DimGray

$box = New-Object System.Windows.Forms.GroupBox
$box.Text = 'Status'
$box.Location = Pt 20 78
$box.Size = Sz 560 144
$form.Controls.Add($box)
function New-BoxLabel([int]$Y, [int]$H) {
    $l = New-Object System.Windows.Forms.Label
    $l.Location = Pt 12 $Y
    $l.Size = Sz 536 $H
    $l.AutoEllipsis = $true
    $box.Controls.Add($l)
    return $l
}
$lblMine = New-BoxLabel 24 22
$lblServer = New-BoxLabel 48 22
$lblVoice = New-BoxLabel 72 22
$btnSetVoices = New-Object System.Windows.Forms.Button   # only where the voices aren't set up: Show-Session shows it
$btnSetVoices.Location = Pt 408 71
$btnSetVoices.Size = Sz 140 26
$btnSetVoices.Text = 'Set up AI voices'
$btnSetVoices.Font = New-Object System.Drawing.Font('Segoe UI', 9)
$btnSetVoices.FlatStyle = [System.Windows.Forms.FlatStyle]::System
$btnSetVoices.Visible = $false
$box.Controls.Add($btnSetVoices)
$lblNote = New-BoxLabel 98 38
$lblNote.ForeColor = [System.Drawing.Color]::DimGray
$lblNote.Font = New-Object System.Drawing.Font('Segoe UI', 9)

$btnPlay = New-Button 20 236 270 56 'Play'
$btnPlay.Font = New-Object System.Drawing.Font('Segoe UI Semibold', 13)
$form.ActiveControl = $btnPlay   # what Enter clicks: not the button in the status box
$btnUpdate = New-Button 310 236 270 56 'Update'
$btnUpdate.Font = New-Object System.Drawing.Font('Segoe UI Semibold', 13)
$btnHost = New-Button 20 304 270 34 'Host this session'
$btnJoin = New-Button 310 304 270 34 'Join friend'
$btnVoice = New-Button 20 346 131 34 'AI voices'
$btnFolder = New-Button 163 346 131 34 'Open folder'
$btnGuide = New-Button 306 346 131 34 'Co-op guide'
$btnLogs = New-Button 449 346 131 34 'Send logs'
$foot = New-Label 20 390 560 20 'One of you hosts and sends the invite, the other joins. Something wrong? Click Send logs.' (New-Object System.Drawing.Font('Segoe UI', 8.5))
$foot.ForeColor = [System.Drawing.Color]::Gray

$green = [System.Drawing.Color]::FromArgb(24, 128, 56)
$orange = [System.Drawing.Color]::FromArgb(196, 98, 0)
$red = [System.Drawing.Color]::FromArgb(180, 30, 30)
$gray = [System.Drawing.Color]::DimGray
$levelColor = @{ ok = $green; warn = $orange; bad = $red; info = $gray }
function Set-Line($Label, [string]$Text, [string]$Level) { if ($Label.Text -ne $Text) { $Label.Text = $Text }; $Label.ForeColor = $levelColor[$Level] }

# ------------------------------------------------------------------ status
function Update-Local {
    if ($IsSource) {
        $ui.installed = Test-Path -LiteralPath $Mo2
        $ui.matches = $true
        $rel = Read-Json (Join-Path $Root 'Release\release.json')
        $ui.mine = $null; if ($rel) { $ui.mine = [string]$rel.release }
        return
    }
    $info = Read-Json (Join-Path $Root 'kit\kit-info.json')
    $us = Read-Json (Join-Path $Work 'update-state.json')
    $fs = Read-Json (Join-Path $Work 'friend-state.json')
    $kitId = $null; if ($info) { $kitId = [string]$info.kit_id }
    $mine = $kitId; if ($us -and $us.release) { $mine = [string]$us.release }
    $ui.mine = $mine
    $ui.installed = $fs -and $fs.installed_kit -and (Test-Path -LiteralPath $Mo2)
    $ui.matches = $fs -and $kitId -and $fs.verified_kit -eq $kitId -and $fs.identical -eq $true
    $ui.differs = $fs -and $fs.verified_kit -eq $kitId -and $fs.identical -eq $false
}

# The first line: is this PC on the same mods as the other one?
function Show-Mine {
    $when = Format-Release $ui.mine
    $busy = $ui.check -and -not $ui.check.HasExited
    if ($IsSource) {
        if ($busy) { Set-Line $lblMine 'This PC: comparing its mods with the published release ...' 'info' }
        elseif ($null -eq $ui.sourceSame) { Set-Line $lblMine "This PC: makes the releases. The last one is from $when." 'info' }
        elseif ($ui.sourceSame) { Set-Line $lblMine "This PC: same mods as the release from $when" 'ok' }
        else { Set-Line $lblMine 'This PC: the mods changed since the last release. Publish them before you play.' 'warn' }
        return
    }
    $c = $ui.checkData
    if (-not $ui.installed) { Set-Line $lblMine 'This PC: not installed yet. Click Update to install everything.' 'warn' }
    elseif ($ui.available) { Set-Line $lblMine "This PC: a new release from $(Format-Release $c.latest) is out. Click Update." 'warn' }
    elseif ($ui.differs) { Set-Line $lblMine "This PC: release from $when. Differences found: click Update." 'bad' }
    elseif (-not $ui.matches) { Set-Line $lblMine "This PC: release from $when, not finished: click Update." 'warn' }
    elseif ($busy) { Set-Line $lblMine "This PC: release from $when. Checking for updates ..." 'ok' }
    elseif ($c -and -not $c.error) { Set-Line $lblMine "This PC: release from $when, up to date" 'ok' }
    else { Set-Line $lblMine "This PC: release from $when (could not check for updates)" 'info' }
}

# A note the person should read (the result of an update, of a game session) stays until their next click
function Set-Note([string]$Text) { if (-not $ui.keepNote) { $lblNote.Text = $Text } }

# What an update brings, as the makers wrote it. Their text often starts with "New:" itself.
function Get-News($Check) { return ([string]$Check.notes) -replace "^\s*(What's new|New)\s*:\s*", '' }

function Show-Check {
    if ($IsSource) { Show-SourceCheck; return }
    $c = Read-Json (Join-Path $Work 'update-check.json')
    $ui.checkData = $c
    $ui.available = $c -and -not $c.error -and [bool]$c.available
    Show-Mine
    if (-not $c) { return }
    if ($c.error) { Set-Note ([string]$c.error); return }
    if (-not $ui.available) { Set-Note ('Checked for updates at ' + (Get-Date).ToString('h:mm tt')); return }
    if ($c.notes) { Set-Note "What's new: $(Get-News $c)" } else { Set-Note ('Checked for updates at ' + (Get-Date).ToString('h:mm tt')) }
    # Published while you play: say so once per release (not for one that was already waiting when Skyrim started)
    if ($ui.tray -and $ui.availSeen -ne [string]$c.latest) {
        $ui.availSeen = [string]$c.latest
        $what = ''; if ($c.notes) { $what = " What's new: $(Get-News $c)" }
        Show-Balloon 'show' 'Skyrim Co-op: an update was published' ("When you finish playing, open the launcher and click Update (Skyrim Together may refuse to connect until you do).$what") 'Info' 15000
    }
}

function Start-Check {
    if ($IsSource) { return }   # nothing to fetch: the releases are made here
    if ($ui.check -and -not $ui.check.HasExited) { return }
    $ui.checkAt = Get-Date
    $ui.check = Start-Process -FilePath $PsExe -WindowStyle Hidden -PassThru -ArgumentList @(
        '-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$UpdatePs1`"", '-Check', '-NoPause', '-Unattended')
    Show-Mine
}

# Update on the usual host's PC: are its mods still the published ones? (what the other player's game is compared with)
function Start-SourceCheck {
    if ($ui.check -and -not $ui.check.HasExited) { return }
    try { if (Test-Path -LiteralPath $SourcePrint) { Remove-Item -LiteralPath $SourcePrint -Force } } catch {}
    $ui.sourceSame = $null
    $ui.check = [System.Diagnostics.Process]::Start((New-NoConsole (Get-Python) ('-I -X utf8 "{0}" fingerprint --out "{1}"' -f $Skymod, $SourcePrint)))
    $lblNote.Text = 'Comparing every mod with the published release (up to a few minutes) ...'
    Show-Mine
}
function Show-SourceCheck {
    $here = Read-Json $SourcePrint
    $pub = Read-Json (Join-Path $Root 'Release\host-fingerprint.json')
    if (-not $here -or -not $pub) { $lblNote.Text = 'Could not compare the mods with the published release.'; $ui.keepNote = $true; Show-Mine; return }
    $ui.sourceSame = [string]$here.coop_fingerprint -eq [string]$pub.coop_fingerprint
    if ($ui.sourceSame) { $lblNote.Text = 'Your friend gets exactly these mods with Update. Nothing to do.' }
    else { $lblNote.Text = "Your friend's game may refuse to join until the change is published: ask Claude to publish an update." }
    $ui.keepNote = $true
    Show-Mine
}

function Update-Buttons {
    $game = (Get-Game).Count -gt 0
    $busy = [bool]$ui.proc -or [bool]$ui.job -or $ui.preparing
    $launching = -not $game -and (Test-Launching)
    if ($game) { $btnPlay.Text = 'Skyrim is running' }
    elseif ($launching) { $btnPlay.Text = 'Starting Skyrim ...' }
    elseif ($ui.preparing) { $btnPlay.Text = 'Getting ready ...' }
    elseif ($ui.job) { $btnPlay.Text = 'Starting the server ...' }
    else { $btnPlay.Text = 'Play' }
    $free = -not $busy -and -not $game -and -not $launching
    $btnPlay.Enabled = $free
    $btnJoin.Enabled = $free
    $btnUpdate.Enabled = $free -and -not ($IsSource -and $ui.check)
    if ($ui.proc) { $btnUpdate.Text = 'Updating ...' } elseif ($IsSource -and $ui.check) { $btnUpdate.Text = 'Checking ...' } else { $btnUpdate.Text = 'Update' }
}

# The Server and AI voices lines
function Show-Session {
    $l = Get-Lines
    Set-Line $lblServer $l.server.text $l.server.level
    Set-Line $lblVoice $l.relay.text $l.relay.level
    $offer = [bool](Test-OffersVoices)
    $w = 536; if ($offer) { $w = 392 }
    $lblVoice.Width = S $w
    $btnSetVoices.Visible = $offer
    $btnSetVoices.Enabled = -not $ui.proc   # an update may be changing Mantella right now
}

# ------------------------------------------------------------------ skymod steps around a game session
# Logged to .work\after-game.log. A test (-TestGameExe) only reports what they would do.
function Get-SkymodArgs([string[]]$Step) {
    $a = @($Step)
    if ($TestGameExe) { $a += '--dry-run' }
    return $a
}
function Write-AfterLog([string]$Text) {
    try {
        New-Item -ItemType Directory -Force $Work | Out-Null
        [IO.File]::AppendAllText($AfterLog, ("{0}  {1}`r`n" -f (Get-Date -Format 's'), $Text))
    } catch {}
}
# Before Play: a leftover helper would hold the Skyrim Together folder. Quick (well under a second), so it runs here and now.
# Run with redirected output and no console: after an update the launcher itself may run without one.
function Close-Helpers {
    try {
        $si = New-NoConsole (Get-Python) ('-I -X utf8 "{0}" {1}' -f $Skymod, (@(Get-SkymodArgs @('close-helpers')) -join ' '))
        $si.RedirectStandardOutput = $true
        $si.RedirectStandardError = $true
        $p = [System.Diagnostics.Process]::Start($si)
        $err = $p.StandardError.ReadToEndAsync()
        $out = $p.StandardOutput.ReadToEnd()
        [void]$p.WaitForExit(30000)
        Write-AfterLog ('before Play: ' + ($out + $err.Result).Trim())
    } catch { Write-AfterLog "before Play: close-helpers failed: $($_.Exception.Message)" }
}
# Skyrim closed: close the helpers, then move its per-player files out of overwrite, in the background. Then close
# Mantella.exe, once it has written what the NPCs remember: it outlives the game and would go on listening.
function Start-AfterGame {
    try {
        Write-AfterLog 'Skyrim closed: tidy-overwrite --close-helpers, then backend --after-game'
        $cmdLine = '/d /s /c ""{0}" -I -X utf8 "{1}" {2} >> "{3}" 2>&1 & "{0}" -I -X utf8 "{4}" {5} --log "{3}""' -f (Get-Python), $Skymod,
            (@(Get-SkymodArgs @('tidy-overwrite', '--close-helpers')) -join ' '), $AfterLog, $Mirror, (@(Get-SkymodArgs @('backend', '--after-game')) -join ' ')
        $null = Start-Process -FilePath $env:ComSpec -ArgumentList $cmdLine -WindowStyle Hidden -WorkingDirectory $Root -PassThru
    } catch { Write-AfterLog "tidy-overwrite could not start: $($_.Exception.Message)" }
}

# ------------------------------------------------------------------ buttons
function Start-Update {
    if ($ui.proc) { return }
    $ui.keepNote = $false
    if ($IsSource) { Start-SourceCheck; Update-Buttons; return }
    if ((Get-Game).Count -gt 0) {
        [void][System.Windows.Forms.MessageBox]::Show($form, 'Close Skyrim first: the update changes files the game is using.', $Title)
        return
    }
    $ui.procStart = Get-Date
    if (Test-Path -LiteralPath $SetupWindowPs1) {
        # the update window shows the steps and asks what it needs to; this launcher waits for it to close
        $ui.proc = [System.Diagnostics.Process]::Start((New-NoConsole $PsExe "-NoLogo -NoProfile -ExecutionPolicy Bypass -File `"$SetupWindowPs1`" -Mode Update"))
        $ui.procKind = 'window'
        $lblNote.Text = 'Updating in the update window: follow what it says there.'
    } else {
        $ui.proc = Start-Process -FilePath $PsExe -PassThru -ArgumentList @(
            '-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$UpdatePs1`"")
        $ui.procKind = 'console'
        $lblNote.Text = 'Updating in the other window: follow what it says there.'
    }
    $null = $ui.proc.Handle   # Windows PowerShell 5.1 only keeps the exit code when the handle was opened
    Write-Trace "update: started ($($ui.procKind), pid $($ui.proc.Id))"
    Update-Buttons
}

# The update window (or console) closed: show what came of it
function Complete-Update {
    $code = $null
    try { $code = $ui.proc.ExitCode } catch {}
    $quick = $ui.procStart -and ((Get-Date) - $ui.procStart).TotalSeconds -lt 4
    $ui.proc = $null; $ui.procKind = $null; $ui.procStart = $null
    Update-Local
    Show-Mine
    Update-Buttons
    $h = Get-LauncherHash
    if ($h -and $LauncherHash -and $h -ne $LauncherHash) {
        $lblNote.Text = 'The update changed this launcher: opening the new one ...'
        Restart-Launcher
        return
    }
    $msg = $null
    if ($code -eq 0 -and $quick) { $msg = 'An update window was already open: carry on there.' }
    elseif ($code -eq 0 -and $ui.matches) { $msg = 'Update finished: this PC matches the release. The other player needs to click Update too.' }
    elseif ($code -eq 0) { $msg = 'The update window closed.' }
    elseif ($code -eq 1) { $msg = 'The update did not finish. Click Update to try again, or Send logs.' }
    elseif ($code -eq 2) { $msg = 'The update stopped before the end. Click Update to carry on where it stopped.' }
    if ($msg) { $lblNote.Text = $msg; $ui.keepNote = $true }
    Write-Trace "update: exit code $code; note: $($lblNote.Text)"
    Start-Check
    if (-not $ui.tray -and -not $quick) { Show-Launcher }
}

function Restart-Launcher {
    $a = "-NoLogo -NoProfile -ExecutionPolicy Bypass -File `"$LauncherPath`""
    if ($TestGameExe) { $a += " -TestGameExe `"$TestGameExe`"" }
    try { if ($script:mutex) { $script:mutex.ReleaseMutex(); $script:mutex.Dispose(); $script:mutex = $null } } catch {}
    try { [void][SkyCoopFriend.Win]::AllowSetForegroundWindow(-1) } catch {}
    try { [void][System.Diagnostics.Process]::Start((New-NoConsole $PsExe $a)); Write-Trace 'reopened the changed launcher' } catch { Write-Trace "reopen failed: $($_.Exception.Message)" }
    Exit-Launcher
}

$btnUpdate.Add_Click({ Start-Update })

# Before Play: a Mantella.exe left from an earlier game is closed (it would run without what an update changed), and
# Mantella.exe is in place where the voices are set up (hidden elsewhere: it can't work there, and an update that
# reinstalls Mantella brings it back). Then the voice relay for this session. One that faces the wrong way, or
# runs an older mantella_mirror.py or voices setup, is replaced. None of this may stop Play. Returns what the person should know, or nothing.
function Initialize-Voice([string]$Mode) {
    if ($TestGameExe) { Write-AfterLog 'test: Mantella.exe and the voice relay left alone (-TestGameExe)'; return }
    $warn = $null
    try {
        $si = New-NoConsole (Get-Python) ('-I -X utf8 "{0}" backend' -f $Mirror)
        $si.RedirectStandardOutput = $true
        $si.RedirectStandardError = $true
        $p = [System.Diagnostics.Process]::Start($si)
        $err = $p.StandardError.ReadToEndAsync()
        $out = $p.StandardOutput.ReadToEndAsync()
        # Usually well under a second. Longer only when an earlier game's Mantella.exe hasn't saved its last conversation yet:
        # then say so and keep the window alive, but let nobody click in it.
        if (-not $p.WaitForExit(2000)) {
            try {
                $ui.preparing = $true
                $form.Enabled = $false
                Update-Buttons
                do {
                    $lblNote.Text = 'Finishing your last conversation with an NPC first (up to 2 minutes) ...'
                    [System.Windows.Forms.Application]::DoEvents()
                } until ($p.WaitForExit(100))
            } finally { $ui.preparing = $false; $form.Enabled = $true }
        }
        $p.WaitForExit()
        Write-AfterLog ('before Play: ' + ($out.Result + $err.Result).Trim())
        if ($p.ExitCode -ne 0) { $warn = 'Mantella.exe is not ready on this PC (see .work\after-game.log).' }
    } catch {
        Write-AfterLog "before Play: the Mantella.exe step failed: $($_.Exception.Message)"
        $warn = 'Mantella.exe is not ready on this PC (see .work\after-game.log).'
    }
    try {
        # one from before the voices were set up here doesn't share this PC's lines yet
        $since = @($Mirror, $VoicesState | Where-Object { Test-Path -LiteralPath $_ } | ForEach-Object { (Get-Item -LiteralPath $_).LastWriteTime } | Sort-Object)[-1]
        $right = 0
        foreach ($r in (Get-Relay)) {
            if ((Get-RelayKind $r) -eq $Mode -and $r.CreationDate -ge $since) { $right++ }
            else { Stop-Process -Id $r.ProcessId -Force; Write-AfterLog "before Play: stopped a voice relay (pid $($r.ProcessId)): this session needs a current '$Mode'" }
        }
        if ($right -eq 0) { Start-Relay $Mode }
    } catch {
        Write-AfterLog "before Play: the voice relay did not start: $($_.Exception.Message)"
        $warn = 'The AI voice relay did not start: click AI voices.'
    }
    return $warn
}

# The relay in its own window, and Ollama first where this PC runs its own Mantella
function Start-Relay([string]$Mode) {
    if ((Test-RunsVoices) -and @(Get-Process -Name 'ollama', 'ollama app' -ErrorAction SilentlyContinue).Count -eq 0 -and (Test-Path -LiteralPath $OllamaApp)) {
        Start-Process -FilePath $OllamaApp -WorkingDirectory (Split-Path -Parent $OllamaApp)
    }
    Start-Process -FilePath (Get-Python) -WorkingDirectory $Root -ArgumentList @('-I', "`"$Mirror`"", $Mode)
}

# Mod Organizer shows the game its plugin list and settings in these two folders, but only in folders that exist. Skyrim
# makes them when it starts, so where it has never run, the first start would have no mods.
function Initialize-GameFolders([string]$AppData, [string]$Documents) {
    foreach ($d in (Join-Path $AppData 'Skyrim Special Edition'), (Join-Path $Documents 'My Games\Skyrim Special Edition')) {
        if (-not (Test-Path -LiteralPath $d)) { [void][IO.Directory]::CreateDirectory($d) }
    }
}

# Skyrim Together keeps the path of SkyrimSE.exe here. Without one its first start asks for it (and suggests the Steam
# copy, which is another version); one from an earlier install it would use without a word.
$GamePathKey = 'HKCU:\Software\TiltedPhoques\TiltedEvolution\Skyrim Special Edition'
function Set-GamePath([string]$Key, [string]$Exe) {
    if (-not (Test-Path -LiteralPath $Exe)) { return }
    $want = [ordered]@{ TitlePath = (Split-Path -Parent $Exe); TitleExe = $Exe }
    if (-not (Test-Path -LiteralPath $Key)) { New-Item -Path $Key -Force | Out-Null }
    $now = Get-ItemProperty -LiteralPath $Key
    foreach ($name in $want.Keys) {
        if ([string]$now.$name -ne $want[$name]) { Set-ItemProperty -LiteralPath $Key -Name $name -Value $want[$name] }
    }
}

function Start-Game([string]$Mode) {
    if ((Get-Game).Count -gt 0) { return }
    $lblNote.Text = 'Getting ready ...'
    $lblNote.Refresh()
    Close-Helpers
    $voiceWarn = Initialize-Voice $Mode
    try {
        if ($Mode -eq 'host') { Write-GamePick '127.0.0.1' (Get-ServerPassword) $false }
        else { $t = Get-JoinTarget; Write-GamePick ([string]$t.host) ([string]$t.password) $false }
    } catch { Write-AfterLog "before Play: could not tell the game which server to join: $($_.Exception.Message)" }
    if ($TestGameExe) {
        Write-AfterLog 'test: Mod Organizer not started (-TestGameExe)'
        $lblNote.Text = 'Test: Mod Organizer is not started; start the stand-in game.'
    } else {
        try { Initialize-GameFolders ([Environment]::GetFolderPath('LocalApplicationData')) ([Environment]::GetFolderPath('MyDocuments')) }
        catch { Write-AfterLog "before Play: could not make the game's folders: $($_.Exception.Message)" }
        try { Set-GamePath $GamePathKey $SkyrimExe }
        catch { Write-AfterLog "before Play: could not tell Skyrim Together where the game is: $($_.Exception.Message)" }
        Start-Process -FilePath $Mo2 -WorkingDirectory (Split-Path -Parent $Mo2) -ArgumentList @('-p', 'Coop', '"moshortcut://:Skyrim Together Reborn"')
        $lblNote.Text = 'Starting Skyrim Together through Mod Organizer ...'
        if ($voiceWarn) { $lblNote.Text = $voiceWarn }
    }
    $ui.launchedAt = Get-Date
    $ui.gameSeen = $false
    Update-Buttons
    Enter-Tray $true
}

# Installed and up to date? Asks what to do when an update is waiting. $true: go on.
function Test-Ready {
    $ui.keepNote = $false
    if ($ui.proc -or $ui.job -or (Get-Game).Count -gt 0) { return $false }
    if (-not $ui.installed) {
        [void][System.Windows.Forms.MessageBox]::Show($form, 'Skyrim Co-op is not installed yet. Click Update first.', $Title)
        return $false
    }
    if ($ui.available -or -not $ui.matches) {
        $why = 'This PC is not on the release yet'
        if ($ui.available) { $why = 'An update is out' }
        $r = [System.Windows.Forms.MessageBox]::Show($form, "$why, so Skyrim Together may refuse to connect.`n`nUpdate first?", $Title,
            [System.Windows.Forms.MessageBoxButtons]::YesNoCancel, [System.Windows.Forms.MessageBoxIcon]::Question)
        if ($r -eq [System.Windows.Forms.DialogResult]::Yes) { Start-Update; return $false }
        if ($r -eq [System.Windows.Forms.DialogResult]::Cancel) { return $false }
    }
    return $true
}

# The first Play: who hosts? Returns 'host', 'join' or ''.
function Select-Mode {
    $d = New-Object System.Windows.Forms.Form
    $d.Text = 'Who hosts this time?'
    $d.AutoScaleMode = [System.Windows.Forms.AutoScaleMode]::None
    $d.ClientSize = Sz 420 194
    $d.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::FixedDialog
    $d.MaximizeBox = $false; $d.MinimizeBox = $false; $d.ShowInTaskbar = $false
    $d.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterParent
    $d.Font = $font; $d.BackColor = $form.BackColor
    $t = New-Object System.Windows.Forms.Label
    $t.Location = Pt 20 14; $t.Size = Sz 380 62
    $t.Text = 'The server runs on one of your two PCs, so only one of you clicks This PC hosts. Play remembers your answer; Host this session and Join friend change it.'
    $d.Controls.Add($t)
    $i = 0
    foreach ($c in @(@('This PC hosts', 'Yes'), @('My friend hosts', 'No'))) {
        $b = New-Object System.Windows.Forms.Button
        $b.Location = Pt (20 + 195 * $i) 88; $b.Size = Sz 185 48
        $b.Text = $c[0]; $b.DialogResult = [System.Windows.Forms.DialogResult]$c[1]
        $b.FlatStyle = [System.Windows.Forms.FlatStyle]::System
        $d.Controls.Add($b); $i++
    }
    $b = New-Object System.Windows.Forms.Button
    $b.Location = Pt 300 150; $b.Size = Sz 100 30; $b.Text = 'Cancel'
    $b.DialogResult = [System.Windows.Forms.DialogResult]::Cancel; $b.FlatStyle = [System.Windows.Forms.FlatStyle]::System
    $d.Controls.Add($b); $d.CancelButton = $b
    $r = $d.ShowDialog($form)
    $d.Dispose()
    if ($r -eq [System.Windows.Forms.DialogResult]::Yes) { return 'host' }
    if ($r -eq [System.Windows.Forms.DialogResult]::No) { return 'join' }
    return ''
}

function Invoke-Play {
    if (-not (Test-Ready)) { return }
    $mode = Get-Mode
    if (-not $mode) {
        $mode = Select-Mode
        if (-not $mode) { return }
        if ($mode -eq 'host') {   # the first time the other player still needs the invite, and that window makes it
            Open-Hosting
            $lblNote.Text = 'In Host this session, click Start hosting and send the invite. Then click Play here.'
            $ui.keepNote = $true
            return
        }
    }
    if ($mode -eq 'host') { Start-HostJob $false; return }
    if (-not (Get-JoinTarget)) { Invoke-Join -Asked; return }
    Set-Mode 'join'
    Start-Game 'join'
}
$btnPlay.Add_Click({ Invoke-Play })

# Play on the PC that hosts: tools\friend-host.ps1 -Start in the background (server, router, voices), then the game.
# It leaves a running server alone; when that one runs an older mod setup, Play asks before restarting it.
function Start-HostJob([bool]$Restart) {
    $a = "-NoLogo -NoProfile -ExecutionPolicy Bypass -File `"$HostPs1`" -Start -ResultFile `"$HostResult`""
    if (-not $Restart) { $a += ' -KeepServer' }
    try { if (Test-Path -LiteralPath $HostResult) { Remove-Item -LiteralPath $HostResult -Force } } catch {}
    $ui.job = [System.Diagnostics.Process]::Start((New-NoConsole $PsExe $a))
    $lblNote.Text = 'Getting the server, the router and the AI voices ready (up to a minute) ...'
    Update-Buttons
}
function Complete-HostJob {
    $ui.job = $null
    $r = Read-Json $HostResult
    $yesNo = [System.Windows.Forms.MessageBoxButtons]::YesNo
    if ($r -and $r.stale) {
        $a = [System.Windows.Forms.MessageBox]::Show($form, "The server is running an older mod setup than this PC, so it may turn players away.`n`nRestart it with the current mods first? Anyone connected must reconnect.`n`nNo: play with the server as it is.",
            $Title, [System.Windows.Forms.MessageBoxButtons]::YesNoCancel, [System.Windows.Forms.MessageBoxIcon]::Question)
        if ($a -eq [System.Windows.Forms.DialogResult]::Yes) { Start-HostJob $true; return }
        if ($a -eq [System.Windows.Forms.DialogResult]::Cancel) { $lblNote.Text = ''; Update-Buttons; return }
    } elseif (-not $r -or -not $r.ok) {
        $why = 'Starting it stopped without saying why.'; if ($r) { $why = [string]$r.message }
        $lblNote.Text = 'The server did not start. Host this session shows what is wrong.'; $ui.keepNote = $true
        Update-Buttons
        [void][System.Windows.Forms.MessageBox]::Show($form, "The server did not start: $why", $Title, [System.Windows.Forms.MessageBoxButtons]::OK, [System.Windows.Forms.MessageBoxIcon]::Warning)
        return
    }
    $sent = Read-Json $HostInvite
    # ZeroTier's address today, the router's in the invite: the router just didn't answer, so the old invite may well work
    $unsure = $sent -and $r.router -eq 'zerotier' -and $sent.router -ne 'zerotier'
    if ($r.address -and $sent -and $sent.address -and $sent.address -ne $r.address -and -not $unsure) {
        Open-Hosting
        $lblNote.Text = 'Your internet address is new, so the old invite no longer works. In Host this session, click Copy invite and send it. Then click Play here.'
        $ui.keepNote = $true
        Update-Buttons
        return
    }
    # Ports that were forwarded by hand: nothing can check them, and whoever copied the invite there has read about it
    $known = $r.router -eq 'hand' -and $sent -and $sent.router -eq 'hand'
    if ($r.routerNote -and -not $r.stale -and -not $known) {
        $what = "Your server runs, but the other player can't reach it yet."; if ($r.address) { $what = 'Your server runs, but the other player may not get through.' }
        $a = [System.Windows.Forms.MessageBox]::Show($form, "$what $($r.routerNote)`n`nStart the game anyway?", $Title, $yesNo, [System.Windows.Forms.MessageBoxIcon]::Warning)
        if ($a -ne [System.Windows.Forms.DialogResult]::Yes) { $lblNote.Text = 'The server runs. Host this session shows the router problem.'; $ui.keepNote = $true; Update-Buttons; return }
    }
    Start-Game 'host'
}

# Join friend: the invite their "Host this session" window copies, on one line:
#   Skyrim Co-op invite  Address: 1.2.3.4:10578  Password: abcd-efgh-jkmn  Leader: the sender
# The last part is only there when that PC knows that its player leads (friend-host.ps1, Get-Invite). follow: see Write-GamePick
function Read-Invite([string]$Text) {
    if ("$Text" -notmatch 'Address:\s*([A-Za-z0-9.\-]+)(?::\d+)?\s+Password:\s*(\S+)') { return $null }
    $inv = @{ host = $Matches[1]; password = $Matches[2] }
    $inv.follow = $Text -match 'Leader:\s*the sender'
    return $inv
}
function Invoke-Join([switch]$Asked) {   # Asked: Play has just asked about the update
    if (-not $Asked -and -not (Test-Ready)) { return }
    $saved = Get-JoinTarget
    $default = ''
    if ($saved) { $default = [string]$saved.host }
    try {
        $clip = [System.Windows.Forms.Clipboard]::GetText()
        $found = Read-Invite $clip
        if ($found -and $found.password -cne (Get-ServerPassword)) { $default = $clip.Trim() }   # not the one this PC made
    } catch {}
    if (-not $default) {   # an empty box would be a dead end
        [void][System.Windows.Forms.MessageBox]::Show($form, "You need your friend's invite first.`n`nYour friend clicks Host this session, Start hosting and Copy invite, and sends it to you. Copy the whole invite, then click Join friend.", 'Join friend')
        return
    }
    Add-Type -AssemblyName Microsoft.VisualBasic
    $text = [Microsoft.VisualBasic.Interaction]::InputBox(
        "Paste the invite your friend copied from their Host this session window.`n`nSame server as last time? Leave the address as it is and click OK.", 'Join friend', $default).Trim()
    if (-not $text) { return }
    $inv = Read-Invite $text
    if (-not $inv -and $saved -and ($text -replace ':\d+$', '') -eq [string]$saved.host) { $inv = @{ host = [string]$saved.host; password = [string]$saved.password } }
    if (-not $inv) {
        [void][System.Windows.Forms.MessageBox]::Show($form, "That isn't a whole invite. Ask your friend to click Copy invite in their Host this session window and send it to you. It has an address and a password in it.", $Title)
        return
    }
    if ((Get-Server).Count -gt 0) {
        $r = [System.Windows.Forms.MessageBox]::Show($form, 'This PC is hosting. Stop its server and join your friend instead? Anyone connected to it is disconnected.', $Title,
            [System.Windows.Forms.MessageBoxButtons]::OKCancel, [System.Windows.Forms.MessageBoxIcon]::Question)
        if ($r -ne [System.Windows.Forms.DialogResult]::OK) { return }
        # stops the server at once, then closes the router's ports, which takes a few seconds: no need to wait for that
        [void][System.Diagnostics.Process]::Start((New-NoConsole $PsExe "-NoLogo -NoProfile -ExecutionPolicy Bypass -File `"$HostPs1`" -Stop"))
        $until = (Get-Date).AddSeconds(15)
        while ((Get-Server).Count -gt 0 -and (Get-Date) -lt $until) { Start-Sleep -Milliseconds 150 }
        if ((Get-Server).Count -gt 0) { $lblNote.Text = 'The server did not stop. Try Host this session > Stop hosting.'; $ui.keepNote = $true; return }
    }
    New-Item -ItemType Directory -Force $Work | Out-Null
    [IO.File]::WriteAllText($MirrorState, (@{ host = $inv.host; password = $inv.password } | ConvertTo-Json), $Utf8)   # the relay reads it too
    foreach ($p in (Get-Relay)) { try { Stop-Process -Id $p.ProcessId -Force } catch {} }   # one that is connected to another address
    Set-Mode 'join'
    try { Write-GamePick $inv.host $inv.password $true $inv.follow } catch {}
    Start-Game 'join'
}
$btnJoin.Add_Click({ Invoke-Join })

function Start-Voice {
    $ui.keepNote = $false
    $mode = Get-Mode
    if (-not $mode) { $lblNote.Text = 'Pick who hosts first: Host this session or Join friend. The AI voices start with it.'; return }
    if ($mode -eq 'join' -and -not (Get-JoinTarget)) { $lblNote.Text = "Click Join friend first: the AI voices need your friend's invite."; return }
    if (@((Get-Relay) | Where-Object { (Get-RelayKind $_) -eq $mode }).Count -gt 0) { $lblNote.Text = 'The AI voice relay is already running in its own window.'; return }
    foreach ($p in (Get-Relay)) { try { Stop-Process -Id $p.ProcessId -Force } catch {} }
    Start-Relay $mode
    $lblNote.Text = 'AI voice relay started in its own window: leave it open while you play.'
}
$btnVoice.Add_Click({ Start-Voice })

# Set up AI voices: its own window. It keeps itself to one per folder, so a second click brings it to the front.
function Open-VoicesSetup {
    $ui.keepNote = $false
    try { [void][SkyCoopFriend.Win]::AllowSetForegroundWindow(-1) } catch {}
    $p = [System.Diagnostics.Process]::Start((New-NoConsole $PsExe "-NoLogo -NoProfile -ExecutionPolicy Bypass -File `"$VoicesSetupPs1`""))
    if (-not $ui.voices) { $ui.voices = $p }
}
function Complete-VoicesSetup {
    $ui.voices = $null
    if (Test-OffersVoices) { return }   # closed before the end: the button stays
    $lblNote.Text = 'The AI voices are set up on this PC. Click Play, then talk to an NPC.'
    $ui.keepNote = $true
    Show-Session
}
$btnSetVoices.Add_Click({ Open-VoicesSetup })

# Host this session: its own window, with the steps, the server and the invite
function Open-Hosting {
    if (-not (Test-Path -LiteralPath $HostPs1)) {
        [void][System.Windows.Forms.MessageBox]::Show($form, 'tools\friend-host.ps1 is missing. Click Update first.', $Title)
        return
    }
    if (-not $ui.installed) {
        [void][System.Windows.Forms.MessageBox]::Show($form, 'Skyrim Co-op is not installed yet. Click Update first.', $Title)
        return
    }
    try { [void][SkyCoopFriend.Win]::AllowSetForegroundWindow(-1) } catch {}
    [void][System.Diagnostics.Process]::Start((New-NoConsole $PsExe "-NoLogo -NoProfile -ExecutionPolicy Bypass -File `"$HostPs1`""))
}
$btnHost.Add_Click({ Open-Hosting })

function Open-Folder { Start-Process -FilePath 'explorer.exe' -ArgumentList "`"$Root`"" }
$btnFolder.Add_Click({ Open-Folder })

# Send logs: friend-send-logs.ps1 runs hidden (it takes up to a minute), copies the zip to the clipboard
# and writes $LogsResult; the timer then shows the outcome and opens Explorer on the zip. While Skyrim runs (the
# window is hidden) the outcome is a notification by the tray icon instead: a box would sit behind the game, and
# Explorer would take the focus from it; clicking the notification opens Explorer.
# Test hook: env SKYCOOP_SENDLOGS_NOSHOW=1 leaves the clipboard and Explorer alone (the script reads it too).
function Start-SendLogs {
    if ($ui.logs -and -not $ui.logs.HasExited) { return }
    $ui.keepNote = $false
    if (-not (Test-Path -LiteralPath $SendLogsPs1)) {
        [void][System.Windows.Forms.MessageBox]::Show($form, 'tools\friend-send-logs.ps1 is missing. Click Update first.', 'Send logs')
        return
    }
    try { if (Test-Path -LiteralPath $LogsResult) { Remove-Item -LiteralPath $LogsResult -Force } } catch {}
    $ui.logs = Start-Process -FilePath $PsExe -WindowStyle Hidden -PassThru -ArgumentList @(
        '-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$SendLogsPs1`"", '-NoExplorer', '-ResultFile', "`"$LogsResult`"")
    $btnLogs.Enabled = $false
    $btnLogs.Text = 'Collecting ...'
    $miLogs.Enabled = $false
    $lblNote.Text = 'Collecting the logs (this takes up to a minute) ...'
}

function Show-SendLogs {
    $btnLogs.Enabled = $true
    $btnLogs.Text = 'Send logs'
    $miLogs.Enabled = $true
    $r = Read-Json $LogsResult
    if (-not $r) { $r = [pscustomobject]@{ ok = $false; zip = $null; message = 'Collecting the logs stopped without saying why.' } }
    $lblNote.Text = [string]$r.message
    if ($ui.tray -and -not $form.Visible) {
        if ($r.ok) {
            $ui.balloonZip = [string]$r.zip
            Show-Balloon 'logs' 'Skyrim Co-op: logs ready to send' ("$($r.message) Click here to see the file.") 'Info' 20000
        } else {
            Show-Balloon 'show' 'Skyrim Co-op: could not collect the logs' ([string]$r.message) 'Warning' 20000
        }
        return
    }
    if (-not $r.ok) {
        [void][System.Windows.Forms.MessageBox]::Show($form, "$($r.message)`n`nSend the newest file in .work\update-logs by hand instead.",
            'Send logs', [System.Windows.Forms.MessageBoxButtons]::OK, [System.Windows.Forms.MessageBoxIcon]::Warning)
        return
    }
    [void][System.Windows.Forms.MessageBox]::Show($form, "$($r.message)`n`nPasswords and keys were taken out first. Click OK to see the file.",
        'Send logs', [System.Windows.Forms.MessageBoxButtons]::OK, [System.Windows.Forms.MessageBoxIcon]::Information)
    if ($env:SKYCOOP_SENDLOGS_NOSHOW -ne '1' -and $r.zip -and (Test-Path -LiteralPath ([string]$r.zip))) {
        Start-Process -FilePath 'explorer.exe' -ArgumentList "/select,`"$($r.zip)`""
    }
}
$btnLogs.Add_Click({ Start-SendLogs })
$btnGuide.Add_Click({
    $g = Join-Path $Root 'COOP_GUIDE.md'
    if (Test-Path -LiteralPath $g) { Start-Process -FilePath 'notepad.exe' -ArgumentList "`"$g`"" }
})

# ------------------------------------------------------------------ status icon (while Skyrim runs)
$dotColor = @{
    ok = [System.Drawing.Color]::FromArgb(46, 160, 67); warn = [System.Drawing.Color]::FromArgb(240, 140, 0)
    bad = [System.Drawing.Color]::FromArgb(218, 54, 51); info = [System.Drawing.Color]::FromArgb(150, 150, 150)
}

# The app icon at N x N pixels, taken from the exe at that size when it can be (sharper than shrinking the 32 x 32 one)
function Get-AppBitmap([int]$N) {
    if ($AppIconFile) {
        try {
            $h = New-Object IntPtr[] 1
            $ids = New-Object uint32[] 1
            if ([SkyCoopFriend.Win]::PrivateExtractIcons($AppIconFile, 0, $N, $N, $h, $ids, 1, 0) -eq 1 -and $h[0] -ne [IntPtr]::Zero) {
                try {
                    $b = ([System.Drawing.Icon]::FromHandle($h[0])).ToBitmap()
                    if ($b.Width -eq $N) { return $b }
                    return New-Object System.Drawing.Bitmap($b, $N, $N)
                } finally { [void][SkyCoopFriend.Win]::DestroyIcon($h[0]) }
            }
        } catch {}
    }
    if ($form.Icon) { return New-Object System.Drawing.Bitmap($form.Icon.ToBitmap(), $N, $N) }
    return New-Object System.Drawing.Bitmap($N, $N)
}

# The app icon with a status dot in its bottom right corner, one per level
$trayIcons = @{}
function Get-TrayIcon([string]$Level) {
    if ($trayIcons[$Level]) { return $trayIcons[$Level] }
    $n = [System.Windows.Forms.SystemInformation]::SmallIconSize.Width
    $bmp = Get-AppBitmap $n
    $gr = [System.Drawing.Graphics]::FromImage($bmp)
    $gr.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $d = [single][Math]::Round($n * 0.54)
    $ring = [single][Math]::Max(1.0, $n / 12.0)
    $x = [single]($n - $d)
    $gr.FillEllipse([System.Drawing.Brushes]::White, $x, $x, $d - 0.25, $d - 0.25)
    $brush = New-Object System.Drawing.SolidBrush($dotColor[$Level])
    $gr.FillEllipse($brush, $x + $ring, $x + $ring, $d - 2 * $ring - 0.25, $d - 2 * $ring - 0.25)
    $brush.Dispose(); $gr.Dispose()
    $trayIcons[$Level] = [System.Drawing.Icon]::FromHandle($bmp.GetHicon())   # kept for the life of the launcher
    $bmp.Dispose()
    return $trayIcons[$Level]
}

# A coloured dot for the status rows of the menu
$dotImages = @{}
function Get-DotImage([string]$Level) {
    if ($dotImages[$Level]) { return $dotImages[$Level] }
    $n = S 16; $d = [single](S 10); $o = [single](($n - $d) / 2.0)
    $bmp = New-Object System.Drawing.Bitmap($n, $n)
    $gr = [System.Drawing.Graphics]::FromImage($bmp)
    $gr.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $brush = New-Object System.Drawing.SolidBrush($dotColor[$Level])
    $gr.FillEllipse($brush, $o, $o, $d, $d)
    $brush.Dispose(); $gr.Dispose()
    $dotImages[$Level] = $bmp
    return $bmp
}

$tray = New-Object System.Windows.Forms.NotifyIcon
$tray.Icon = $form.Icon
$menu = New-Object System.Windows.Forms.ContextMenuStrip
$menu.ImageScalingSize = Sz 16 16
function Add-MenuItem([string]$Text, [scriptblock]$OnClick) {
    $m = New-Object System.Windows.Forms.ToolStripMenuItem($Text)
    $m.Add_Click($OnClick)
    [void]$menu.Items.Add($m)
    return $m
}
# the status rows open the window too
$miTitle = Add-MenuItem 'Skyrim Co-op' { Show-Launcher }
$miServer = Add-MenuItem 'Server' { Open-Hosting }
$miRelay = Add-MenuItem 'AI voices' { Show-Launcher }
$miHost = Add-MenuItem 'Updates' { Show-Launcher }
[void]$menu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator))
$miOpen = Add-MenuItem 'Open launcher' { Show-Launcher }
$miOpen.Font = New-Object System.Drawing.Font($menu.Font, [System.Drawing.FontStyle]::Bold)
$miVoice = Add-MenuItem 'Start AI voice relay' { Start-Voice }
$miLogs = Add-MenuItem 'Send logs' { Start-SendLogs }
$miFolder = Add-MenuItem 'Open folder' { Open-Folder }
[void]$menu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator))
$miExit = Add-MenuItem 'Exit launcher' { Exit-Launcher }
$tray.ContextMenuStrip = $menu
$menu.Add_Opening({ try { Update-Tray } catch {} })
$tray.Add_MouseClick({ param($s, $e) if ($e.Button -eq [System.Windows.Forms.MouseButtons]::Left) { Show-Launcher } })
$tray.Add_BalloonTipClicked({
    if ($ui.balloon -eq 'logs' -and $ui.balloonZip -and $env:SKYCOOP_SENDLOGS_NOSHOW -ne '1' -and (Test-Path -LiteralPath $ui.balloonZip)) {
        Start-Process -FilePath 'explorer.exe' -ArgumentList "/select,`"$($ui.balloonZip)`""
    } else { Show-Launcher }
})

# A notification by the icon; $Action says what clicking it does ('logs': show the zip, 'show': open the window)
function Show-Balloon([string]$Action, [string]$Head, [string]$Text, [string]$Icon = 'Info', [int]$Ms = 10000) {
    if (-not $tray.Visible) { return }
    if ($Text.Length -gt 250) { $Text = $Text.Substring(0, 247) + '...' }
    Write-Trace "balloon ($Icon, click: $Action): $Head | $Text"
    $ui.balloon = $Action
    $tray.ShowBalloonTip($Ms, $Head, $Text, [System.Windows.Forms.ToolTipIcon]$Icon)
}

# NotifyIcon.Text stops at 63 characters in .NET Framework, though Windows takes 127: set the field behind it.
$nfi = [System.Reflection.BindingFlags]'NonPublic, Instance'
function Set-TrayText([string]$Text) {
    if ($Text.Length -gt 127) { $Text = $Text.Substring(0, 127) }
    if ($ui.trayText -eq $Text) { return }
    $ui.trayText = $Text
    Write-Trace ('tray tip: ' + $Text.Replace("`n", ' / '))
    try {
        [System.Windows.Forms.NotifyIcon].GetField('text', $nfi).SetValue($tray, $Text)
        if ($tray.Visible) { [void][System.Windows.Forms.NotifyIcon].GetMethod('UpdateIcon', $nfi).Invoke($tray, @($true)) }
    } catch {
        if ($Text.Length -gt 63) { $Text = $Text.Substring(0, 63) }
        $tray.Text = $Text
    }
}

# The status rows, for the window and the icon: text and level ok / warn / bad / info (gray)
function New-Line([string]$Text, [string]$Level) { return @{ text = $Text; level = $Level } }
function Get-Lines {
    $l = @{ mode = Get-Mode }
    $srv = Get-Server
    $l.serverOn = $srv.Count -gt 0
    if ($l.serverOn) { $ui.hosting = $true }
    if ($ui.job) { $l.server = New-Line 'Server: starting (up to a minute) ...' 'info' }
    elseif ($l.serverOn) { $l.server = New-Line "Server: runs on this PC since $($srv[0].StartTime.ToString('h:mm tt')). Host this session has the invite." 'ok' }
    elseif ($ui.tray -and $ui.hosting) { $l.server = New-Line 'Server: stopped. Host this session starts it again' 'bad' }
    elseif ($l.mode -eq 'host') { $l.server = New-Line 'Server: this PC hosts, as last time. Play starts it.' 'info' }
    elseif ($l.mode -eq 'join') { $l.server = New-Line "Server: your friend hosts. Play joins them$(if ($ui.tray) { '' } else { ', as last time' })." 'info' }
    else { $l.server = New-Line 'Server: pick who hosts: Host this session or Join friend.' 'warn' }

    $relays = Get-Relay
    $kinds = @($relays | ForEach-Object { Get-RelayKind $_ })
    $l.relayRunning = $kinds.Count -gt 0
    $waiting = $kinds -contains 'host'   # the other PC connects to this one
    $port = $RelayPort; if (-not $waiting) { $port = Get-RelayPort }
    $l.connected = $l.relayRunning -and (Test-RelayConnected $port $waiting)
    $own = Test-RunsVoices
    $open = (Test-OffersVoices) -and (Test-VoicesUnfinished)
    $l.peer = $null; if ($l.connected) { $l.peer = Get-PeerVoices $relays }
    $l.voices = ($own -and -not $open) -or $l.peer   # is there a PC that can start AI conversations, as far as known here?
    if ($l.connected -and $own -and $open) { $l.relay = New-Line 'AI voices: connected, but the setup is not finished yet' 'info' }
    elseif ($l.connected -and $own) { $l.relay = New-Line 'AI voices: connected. You both hear every AI NPC.' 'ok' }
    elseif ($l.connected -and $l.peer) { $l.relay = New-Line "AI voices: connected. Only your friend can talk to NPCs." 'ok' }
    elseif ($l.connected -and $l.peer -eq $false) { $l.relay = New-Line 'AI voices: not set up on either PC yet' 'info' }
    elseif ($l.connected) { $l.relay = New-Line 'AI voices: connected, but not set up on this PC' 'ok' }
    elseif ($waiting -and -not $own) { $l.relay = New-Line 'AI voices: waiting for the other player' 'info' }
    elseif ($waiting) { $l.relay = New-Line 'AI voices: ready, waiting for the other player' 'info' }
    elseif ($l.relayRunning) { $l.relay = New-Line "AI voices: not connected to your friend yet (it keeps trying)" 'warn' }
    elseif ($ui.tray -and $ui.gameSeen) { $l.relay = New-Line "AI voices: the relay is off, so you won't hear each other's NPCs" 'warn' }
    elseif ($open) { $l.relay = New-Line 'AI voices: the setup is not finished yet' 'info' }
    elseif (-not $own) { $l.relay = New-Line 'AI voices: not set up on this PC' 'info' }
    else { $l.relay = New-Line 'AI voices: start with Play' 'info' }

    $c = $ui.checkData
    if ($IsSource) { $l.host = New-Line 'Updates: made on this PC' 'info' }
    elseif (-not $c) { $l.host = New-Line 'Updates: not checked yet' 'info' }
    elseif ($c.error) { $l.host = New-Line 'Updates: could not check' 'info' }
    elseif ($c.available) { $l.host = New-Line 'Updates: one is out. Update after playing' 'warn' }
    else { $l.host = New-Line 'Updates: up to date' 'ok' }
    return $l
}

# What the notification says when the voice relay connects. It asks for the setup only where that can help.
function Get-ConnectedText($L) {
    if ($L.voices) { return 'The AI voices are connected: you both hear every AI NPC.' }
    if ($L.peer -ne $false) { return "The AI voices are connected, but they aren't set up on this PC." }
    $s = Read-Json $VoicesSetupState
    if ($s -and $s.cannot) { return 'The AI voices are not set up on either PC, so NPCs talk as usual.' }
    return 'The AI voices are not set up on either PC yet. When you finish playing, click Set up AI voices in the Skyrim Co-op window.'
}

function Update-Tray {
    if (-not $ui.tray) { return }
    $l = Get-Lines
    # the dot: gray while Skyrim starts, red when the server here stopped, orange if the relay or an update needs a look
    $level = 'ok'
    if (-not $ui.gameSeen) { $level = 'info' }
    elseif ($l.server.level -eq 'bad') { $level = 'bad' }
    elseif ($l.relay.level -eq 'warn' -or $l.host.level -eq 'warn') { $level = 'warn' }
    if ($level -ne $ui.trayLevel) { $tray.Icon = Get-TrayIcon $level; $ui.trayLevel = $level; Write-Trace "tray dot: $level" }

    $head = 'Skyrim Co-op: playing'
    if (-not $ui.gameSeen) { $head = 'Skyrim Co-op: starting Skyrim ...' }
    $miTitle.Text = $head
    $miServer.Text = $l.server.text; $miServer.Image = Get-DotImage $l.server.level
    $miRelay.Text = $l.relay.text; $miRelay.Image = Get-DotImage $l.relay.level
    $miHost.Text = $l.host.text; $miHost.Image = Get-DotImage $l.host.level
    $miVoice.Visible = -not $l.relayRunning
    $tip = @($head, ($l.server.text -replace '\. (Host|Play).*$', ''), $l.relay.text)
    Set-TrayText ($tip -join "`n")

    # Say so when the voice relay connects or drops (not for what it was when the icon appeared)
    if ($null -eq $ui.seen) { $ui.seen = @{ connected = $l.connected; server = $l.serverOn }; $ui.relayRun = 0; return }
    if ($ui.seen.server -and -not $l.serverOn) {
        Show-Balloon 'show' 'Skyrim Co-op: the server stopped' 'The other player has been disconnected. Click here, then Host this session > Start hosting.' 'Warning' 15000
    }
    $ui.seen.server = $l.serverOn
    if ($l.connected -ne $ui.seen.connected) {
        $ui.relayRun++
        if ($ui.relayRun -ge 2) {   # the same twice in a row, so a blip says nothing
            $ui.seen.connected = $l.connected
            $ui.relayRun = 0
            if ($l.connected) { Show-Balloon 'show' 'Skyrim Co-op' (Get-ConnectedText $l) 'Info' 8000 }
            else { Show-Balloon 'show' 'Skyrim Co-op' "The AI voice relay lost the other player. It keeps trying in its own window; until then you won't hear each other's NPCs." 'Warning' 10000 }
        }
    } else { $ui.relayRun = 0 }
}

# Windows 11 puts a new tray icon behind the ^ arrow. Ask for ours on the taskbar, but only while Windows has no
# choice recorded for it (no IsPromoted value), so moving it behind the arrow later sticks. Windows writes the entry
# a moment after the icon first shows, hence a few tries.
function Set-TrayPromoted {
    if ($TestGameExe) { return }   # a test leaves Windows' tray settings alone
    if ($ui.promoteTries -ge 10) { return }
    $ui.promoteTries++
    try {
        $id = [int][System.Windows.Forms.NotifyIcon].GetField('id', $nfi).GetValue($tray)
        foreach ($k in @(Get-ChildItem -LiteralPath 'HKCU:\Control Panel\NotifyIconSettings' -ErrorAction Stop)) {
            $p = Get-ItemProperty -LiteralPath $k.PSPath
            if ("$($p.ExecutablePath)" -notlike '*\WindowsPowerShell\v1.0\powershell.exe' -or "$($p.UID)" -ne "$id") { continue }
            if ($null -eq $p.IsPromoted) { Set-ItemProperty -LiteralPath $k.PSPath -Name IsPromoted -Value 1 -Type DWord }
            $ui.promoteTries = 99
            return
        }
    } catch { $ui.promoteTries = 99 }
}

function Show-Launcher {
    $form.TopMost = $true   # in front even when another program has the focus
    $form.Show()
    $form.WindowState = [System.Windows.Forms.FormWindowState]::Normal
    $form.Activate()
    $form.TopMost = $false
    try { Update-Buttons; Show-Session } catch {}
}

function Enter-Tray([bool]$Hide) {
    if (-not $ui.tray) {
        $ui.tray = $true
        $ui.hosting = $false
        $ui.seen = $null; $ui.relayRun = 0; $ui.trayLevel = $null; $ui.gameGone = 0
        $ui.availSeen = $null
        if ($ui.checkData -and $ui.checkData.available) { $ui.availSeen = [string]$ui.checkData.latest }   # known before Skyrim started
        Update-Tray
        $tray.Visible = $true
        Set-TrayPromoted
        Write-Trace "tray: in (window hidden: $Hide)"
    }
    if ($Hide) { $form.Hide() }
}

function Exit-Tray {
    $seen = $ui.gameSeen
    $start = $ui.gameStart
    $ui.tray = $false; $ui.gameSeen = $false; $ui.gameStart = $null; $ui.launchedAt = $null; $ui.gameGone = 0; $ui.seen = $null
    $tray.Visible = $false
    $when = (Get-Date).ToString('h:mm tt')
    if (-not $seen) {
        $lblNote.Text = "Skyrim did not start within $([int]($LaunchWait / 60)) minutes. If Mod Organizer shows a message, answer it there, then click Play again."
    } else {
        Start-AfterGame
        $crash = $null
        try {
            if ($start) {
                $crash = Get-ChildItem -LiteralPath $SkseLogs -Filter 'crash-*.log' -ErrorAction Stop |
                    Where-Object { $_.LastWriteTime -ge $start } | Sort-Object LastWriteTime | Select-Object -Last 1
            }
        } catch {}
        if ($crash) { $lblNote.Text = "Skyrim crashed at $when. Click Send logs so the reason can be found." }
        elseif ((Get-Server).Count -gt 0) { $lblNote.Text = "Skyrim closed at $when. Your server is still running: Host this session > Stop hosting when you are both done." }
        else { $lblNote.Text = "Skyrim closed at $when." }
    }
    # A relay that joined the other player's server is only for the game that just closed (it also keeps the AI model loaded)
    foreach ($p in @((Get-Relay) | Where-Object { (Get-RelayKind $_) -eq 'join' })) { try { Stop-Process -Id $p.ProcessId -Force } catch {} }
    $ui.keepNote = $true
    Write-Trace "tray: out; note: $($lblNote.Text)"
    Show-Launcher
}

function Exit-Launcher {
    $ui.exiting = $true
    $tray.Visible = $false
    $form.Close()
}

# Skyrim appeared: become the icon. Skyrim gone (twice in a row) or never came after Play: back to the window.
function Update-Game {
    $game = Get-Game
    if ($game.Count -gt 0) {
        if (-not $ui.gameSeen) {
            $ui.gameSeen = $true
            try { $ui.gameStart = $game[0].StartTime } catch { $ui.gameStart = Get-Date }
            if ($ui.tray) { Update-Tray }
        }
        $ui.gameGone = 0
        if (-not $ui.tray) { Enter-Tray $true }
    } elseif ($ui.tray -and -not (Test-Launching)) {
        $ui.gameGone++
        if ($ui.gameGone -ge 2) { Exit-Tray }
    }
}

# While Skyrim runs, closing or minimizing the window only hides it; the icon stays
$form.Add_Resize({ if ($ui.tray -and $form.WindowState -eq [System.Windows.Forms.FormWindowState]::Minimized) { $form.Hide() } })
$form.Add_FormClosing({
    param($s, $e)
    # X and Alt+F4 say UserClosing; a plain close message from another program (the taskbar's Close window) says None
    $r = $e.CloseReason
    if ($ui.tray -and -not $ui.exiting -and ($r -eq [System.Windows.Forms.CloseReason]::UserClosing -or $r -eq [System.Windows.Forms.CloseReason]::None)) {
        $e.Cancel = $true
        $form.Hide()
    }
})

# A second start of the launcher asks this one to show itself
$showTimer = New-Object System.Windows.Forms.Timer
$showTimer.Interval = 250
$showTimer.Add_Tick({ try { if ($showEvent -and $showEvent.WaitOne(0)) { Show-Launcher } } catch {} })

# ------------------------------------------------------------------ timer
$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 1000
$timer.Add_Tick({
    if ($ui.inTick) { return }   # a message box shown from a tick lets the timer tick again underneath it
    $ui.inTick = $true
    try {
        $ui.tick++
        if ($ui.check -and $ui.check.HasExited) { $ui.check = $null; Show-Check; if ($ui.tray) { Update-Tray } }
        if ($ui.proc -and $ui.proc.HasExited) { Complete-Update }
        if ($ui.job -and $ui.job.HasExited) { Complete-HostJob }
        if ($ui.voices -and $ui.voices.HasExited) { Complete-VoicesSetup }
        # Send logs: runs in tray mode too (the result is then a notification)
        if ($ui.logs -and $ui.logs.HasExited) { $ui.logs = $null; Show-SendLogs }
        Update-Game
        if ($ui.tray -and ($ui.tick % 6) -eq 0) { Update-Tray }
        # Look for a new release now and then: every 15 minutes while playing, every 30 with the window open
        $every = $CheckEvery.window; if ($ui.tray) { $every = $CheckEvery.tray }
        if (-not $ui.proc -and -not $ui.check -and ((Get-Date) - $ui.checkAt).TotalMinutes -ge $every) { Start-Check }
        if ($form.Visible) { Update-Buttons; if (($ui.tick % 3) -eq 0) { Show-Session } }
    } catch {
        try { $lblNote.Text = "Status error: $($_.Exception.Message)" } catch {}
    } finally { $ui.inTick = $false }
})

# ------------------------------------------------------------------ start
Update-Local
Show-Mine
if ($Snapshot) {
    if (-not $IsSource) { Show-Check }
    Show-Session
    $form.StartPosition = [System.Windows.Forms.FormStartPosition]::Manual
    $form.Location = New-Object System.Drawing.Point(-3000, -3000)
    $form.ShowInTaskbar = $false
    $form.Show()
    [System.Windows.Forms.Application]::DoEvents()
    $bmp = New-Object System.Drawing.Bitmap($form.Width, $form.Height)
    $form.DrawToBitmap($bmp, (New-Object System.Drawing.Rectangle(0, 0, $form.Width, $form.Height)))
    $bmp.Save($Snapshot, [System.Drawing.Imaging.ImageFormat]::Png)
    $form.Close()
    # the four tray icons, actual size and then 6 times larger
    $n = [System.Windows.Forms.SystemInformation]::SmallIconSize.Width
    $z = 6
    $levels = 'ok', 'warn', 'bad', 'info'
    $strip = New-Object System.Drawing.Bitmap((($n + 8) * 4 + ($n * $z + 8) * 4), ($n * $z + 8))
    $gr = [System.Drawing.Graphics]::FromImage($strip)
    $gr.Clear([System.Drawing.Color]::FromArgb(32, 32, 32))
    $gr.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::NearestNeighbor
    $gr.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::Half
    $x = 4
    foreach ($lv in $levels) { $gr.DrawIcon((Get-TrayIcon $lv), $x, 4); $x += $n + 8 }
    foreach ($lv in $levels) { $gr.DrawImage((Get-TrayIcon $lv).ToBitmap(), $x, 4, $n * $z, $n * $z); $x += $n * $z + 8 }
    $gr.Dispose()
    $strip.Save(([IO.Path]::ChangeExtension($Snapshot, $null).TrimEnd('.') + '-tray.png'), [System.Drawing.Imaging.ImageFormat]::Png)
    return
}
if ($TestGameExe) {
    $form.StartPosition = [System.Windows.Forms.FormStartPosition]::Manual
    $form.Location = New-Object System.Drawing.Point(-5000, -5000)
}
Update-Buttons
Show-Session
$g0 = Get-Game
if ($g0.Count -gt 0) {   # opened while Skyrim runs: show the window this time, with the icon beside it
    $ui.gameSeen = $true
    try { $ui.gameStart = $g0[0].StartTime } catch { $ui.gameStart = Get-Date }
    Enter-Tray $false
}
$form.Add_Shown({
    $form.TopMost = $true; $form.TopMost = $false; $form.Activate()   # in front (after an update reopened it, too)
    Start-Check; $timer.Start(); $showTimer.Start()
})
# Application.Run, not ShowDialog: hiding a dialog would end it
[System.Windows.Forms.Application]::Run($form)
$timer.Stop(); $showTimer.Stop()
$tray.Visible = $false
$tray.Dispose()
if ($mutex) { try { $mutex.ReleaseMutex() } catch {}; $mutex.Dispose() }
