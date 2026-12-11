<#
Skyrim Co-op launcher: a small window to play, update and check the co-op setup.
Opened by the "Skyrim Co-op" desktop shortcut or Launcher.cmd. There is one launcher at a time: opening it again
brings back the one that is running (also when it sits by the clock as an icon).

  Play            starts Mod Organizer's "Skyrim Together Reborn" (asks first if an update is waiting)
  Update          opens the update window (tools\friend-setup-window.ps1 -Mode Update): installs anything new from
                  the host, then verifies; the launcher shows the result when that window closes. A kit without the
                  update window runs tools\update.ps1 in a console window instead.
  AI voice relay  tools\mantella_mirror.py join: hear the host's AI NPC voices (keep it open while playing)
  Open folder     the kit folder
  Send logs to host  tools\friend-send-logs.ps1: a zip of the logs on the Desktop, passwords taken out, copied for Discord

While Skyrim runs, the window turns into an icon by the clock: the Skyrim Together dragon with a dot that is
  green   playing, and the AI voice relay is connected to the host (or was never set up on this PC)
  orange  the AI voice relay is off or not connected to the host, or the host published an update while you play
  gray    Skyrim is starting
Hover for details, click to open the window, right-click for a menu. A notification says when the voice relay
connects or drops, when the host publishes an update (checked every 15 minutes while you play) and when Send logs to
host is done. Closing or minimizing the window then sends it back to the icon; Exit launcher (right-click) really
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
$Root = Split-Path -Parent $PSScriptRoot
$Work = Join-Path $Root '.work'
$LauncherPath = $PSCommandPath
$UpdatePs1 = Join-Path $Root 'tools\update.ps1'
$SetupWindowPs1 = Join-Path $Root 'tools\friend-setup-window.ps1'
$SendLogsPs1 = Join-Path $Root 'tools\friend-send-logs.ps1'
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
'@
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
    return 'py'
}

$ui = @{ proc = $null; procKind = $null; procStart = $null; check = $null; checkAt = [datetime]::MinValue; checkData = $null; logs = $null
    available = $false; matches = $false; installed = $false; keepNote = $false; inTick = $false; tick = 0
    tray = $false; gameSeen = $false; gameStart = $null; launchedAt = $null; gameGone = 0; exiting = $false
    trayText = $null; trayLevel = $null; seen = $null; relayRun = 0; availSeen = $null; balloon = $null; balloonZip = $null; promoteTries = 0 }

# ------------------------------------------------------------------ quick checks
# Each returns an array (the leading comma stops PowerShell unrolling it: a lone object has no .Count in 5.1).
function Get-Game { return , @(Get-Process -Name $GameNames -ErrorAction SilentlyContinue | Where-Object { $GameExes -contains $_.Path }) }
function Get-Relay {
    return , @(Get-CimInstance Win32_Process -Filter "Name LIKE 'python%'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -match 'mantella_mirror\.py"?\s+join' })
}
function Get-RelayPort {
    $m = Read-Json $MirrorState
    try { if ($m -and $m.port) { return [int]$m.port } } catch {}
    return $RelayPort
}
# Is the AI voice relay connected to the host's? (an open TCP connection to the relay port)
function Test-RelayConnected([int]$Port) {
    try {
        return @([System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpConnections() |
            Where-Object { $_.RemoteEndPoint.Port -eq $Port -and "$($_.State)" -eq 'Established' }).Count -gt 0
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
$form.ClientSize = Sz 600 350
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
$box.Size = Sz 560 118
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
$lblHost = New-BoxLabel 48 22
$lblNote = New-BoxLabel 72 38
$lblNote.ForeColor = [System.Drawing.Color]::DimGray
$lblNote.Font = New-Object System.Drawing.Font('Segoe UI', 9)

$btnPlay = New-Button 20 210 270 56 'Play'
$btnPlay.Font = New-Object System.Drawing.Font('Segoe UI Semibold', 13)
$btnUpdate = New-Button 310 210 270 56 'Update'
$btnUpdate.Font = New-Object System.Drawing.Font('Segoe UI Semibold', 13)
$btnVoice = New-Button 20 278 131 34 'AI voice relay'
$btnFolder = New-Button 163 278 131 34 'Open folder'
$btnGuide = New-Button 306 278 131 34 'Co-op guide'
$btnLogs = New-Button 449 278 131 34 'Send logs to host'
$foot = New-Label 20 322 560 20 'Ask the host for the server address and password. Something wrong? Click Send logs to host.' (New-Object System.Drawing.Font('Segoe UI', 8.5))
$foot.ForeColor = [System.Drawing.Color]::Gray

$green = [System.Drawing.Color]::FromArgb(24, 128, 56)
$orange = [System.Drawing.Color]::FromArgb(196, 98, 0)
$red = [System.Drawing.Color]::FromArgb(180, 30, 30)

# ------------------------------------------------------------------ status
function Update-Local {
    $info = Read-Json (Join-Path $Root 'kit\kit-info.json')
    $us = Read-Json (Join-Path $Work 'update-state.json')
    $fs = Read-Json (Join-Path $Work 'friend-state.json')
    $kitId = $null; if ($info) { $kitId = [string]$info.kit_id }
    $mine = $kitId; if ($us -and $us.release) { $mine = [string]$us.release }
    $ui.mine = $mine
    $ui.installed = $fs -and $fs.installed_kit -and (Test-Path -LiteralPath $Mo2)
    $ui.matches = $fs -and $kitId -and $fs.verified_kit -eq $kitId -and $fs.identical -eq $true
    if (-not $ui.installed) {
        $lblMine.Text = 'This PC: not installed yet. Click Update to install everything.'
        $lblMine.ForeColor = $orange
    } elseif ($ui.matches) {
        $lblMine.Text = "This PC: release from $(Format-Release $mine), identical to the host"
        $lblMine.ForeColor = $green
    } elseif ($fs -and $fs.verified_kit -eq $kitId -and $fs.identical -eq $false) {
        $lblMine.Text = "This PC: release from $(Format-Release $mine). Differences found: click Update."
        $lblMine.ForeColor = $red
    } else {
        $lblMine.Text = "This PC: release from $(Format-Release $mine), not finished: click Update."
        $lblMine.ForeColor = $orange
    }
}

# A note the person should read (the result of an update, of a game session) stays until their next click
function Set-Note([string]$Text) { if (-not $ui.keepNote) { $lblNote.Text = $Text } }

function Show-Check {
    $c = Read-Json (Join-Path $Work 'update-check.json')
    $ui.checkData = $c
    $ui.available = $false
    if (-not $c) { $lblHost.Text = 'Host: not checked yet'; $lblHost.ForeColor = [System.Drawing.Color]::DimGray; return }
    if ($c.error) {
        $lblHost.Text = 'Host: could not check for updates (offline?)'
        $lblHost.ForeColor = [System.Drawing.Color]::DimGray
        Set-Note ([string]$c.error)
        return
    }
    if ($c.available) {
        $ui.available = $true
        $lblHost.Text = "Host: new release from $(Format-Release $c.latest). Click Update to get it."
        $lblHost.ForeColor = $orange
        if ($c.notes) { Set-Note "What's new: $($c.notes)" } else { Set-Note ('Checked for updates at ' + (Get-Date).ToString('h:mm tt')) }
        # Published while you play: say so once per release (not for one that was already waiting when Skyrim started)
        if ($ui.tray -and $ui.availSeen -ne [string]$c.latest) {
            $ui.availSeen = [string]$c.latest
            $what = ''; if ($c.notes) { $what = " What's new: $($c.notes)" }
            Show-Balloon 'show' 'Skyrim Co-op: the host published an update' ("When you finish playing, open the launcher and click Update (Skyrim Together may refuse to connect until you do).$what") 'Info' 15000
        }
    } else {
        $lblHost.Text = 'Host: same release. You are up to date.'
        $lblHost.ForeColor = $green
        Set-Note ('Checked for updates at ' + (Get-Date).ToString('h:mm tt'))
    }
}

function Start-Check {
    if ($ui.check -and -not $ui.check.HasExited) { return }
    $ui.checkAt = Get-Date
    $lblHost.Text = 'Host: checking for updates ...'
    $lblHost.ForeColor = [System.Drawing.Color]::DimGray
    $ui.check = Start-Process -FilePath $PsExe -WindowStyle Hidden -PassThru -ArgumentList @(
        '-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$UpdatePs1`"", '-Check', '-NoPause', '-Unattended')
}

function Update-Buttons {
    $game = (Get-Game).Count -gt 0
    $busy = [bool]$ui.proc
    if ($game) { $btnPlay.Text = 'Skyrim is running'; $btnPlay.Enabled = $false }
    elseif (Test-Launching) { $btnPlay.Text = 'Starting Skyrim ...'; $btnPlay.Enabled = $false }
    else { $btnPlay.Text = 'Play'; $btnPlay.Enabled = -not $busy }
    $btnUpdate.Enabled = -not $busy -and -not $game
    if ($busy) { $btnUpdate.Text = 'Updating ...' } else { $btnUpdate.Text = 'Update' }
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
# Skyrim closed: close the helpers, then move its per-player files out of overwrite, in the background
function Start-AfterGame {
    try {
        Write-AfterLog 'Skyrim closed: tidy-overwrite --close-helpers'
        $cmdLine = '/d /s /c ""{0}" -I -X utf8 "{1}" {2} >> "{3}" 2>&1"' -f (Get-Python), $Skymod, (@(Get-SkymodArgs @('tidy-overwrite', '--close-helpers')) -join ' '), $AfterLog
        $null = Start-Process -FilePath $env:ComSpec -ArgumentList $cmdLine -WindowStyle Hidden -WorkingDirectory $Root -PassThru
    } catch { Write-AfterLog "tidy-overwrite could not start: $($_.Exception.Message)" }
}

# ------------------------------------------------------------------ buttons
function Start-Update {
    if ($ui.proc) { return }
    $ui.keepNote = $false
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
    Update-Buttons
    $h = Get-LauncherHash
    if ($h -and $LauncherHash -and $h -ne $LauncherHash) {
        $lblNote.Text = 'The update changed this launcher: opening the new one ...'
        Restart-Launcher
        return
    }
    $msg = $null
    if ($code -eq 0 -and $quick) { $msg = 'An update window was already open: carry on there.' }
    elseif ($code -eq 0 -and $ui.matches) { $msg = 'Update finished: this PC matches the host.' }
    elseif ($code -eq 0) { $msg = 'The update window closed.' }
    elseif ($code -eq 1) { $msg = 'The update did not finish. Click Update to try again, or Send logs to host.' }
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

function Start-Game {
    if ((Get-Game).Count -gt 0) { return }
    Close-Helpers
    if ($TestGameExe) {
        Write-AfterLog 'test: Mod Organizer not started (-TestGameExe)'
        $lblNote.Text = 'Test: Mod Organizer is not started; start the stand-in game.'
    } else {
        Start-Process -FilePath $Mo2 -WorkingDirectory (Split-Path -Parent $Mo2) -ArgumentList @('-p', 'Coop', '"moshortcut://:Skyrim Together Reborn"')
        $lblNote.Text = 'Starting Skyrim Together through Mod Organizer ...'
    }
    $ui.launchedAt = Get-Date
    $ui.gameSeen = $false
    Update-Buttons
    Enter-Tray $true
}

$btnPlay.Add_Click({
    $ui.keepNote = $false
    if ((Get-Game).Count -gt 0) { return }
    if (-not $ui.installed -or -not (Test-Path -LiteralPath $Mo2)) {
        [void][System.Windows.Forms.MessageBox]::Show($form, 'Skyrim Co-op is not installed yet. Click Update first.', $Title)
        return
    }
    if ($ui.available -or -not $ui.matches) {
        $why = 'This PC does not match the host yet'
        if ($ui.available) { $why = 'The host has published an update' }
        $r = [System.Windows.Forms.MessageBox]::Show($form, "$why, so Skyrim Together may refuse to connect.`n`nUpdate first?", $Title,
            [System.Windows.Forms.MessageBoxButtons]::YesNoCancel, [System.Windows.Forms.MessageBoxIcon]::Question)
        if ($r -eq [System.Windows.Forms.DialogResult]::Yes) { Start-Update; return }
        if ($r -eq [System.Windows.Forms.DialogResult]::Cancel) { return }
    }
    Start-Game
})

function Start-Voice {
    $ui.keepNote = $false
    if ((Get-Relay).Count -gt 0) { $lblNote.Text = 'The AI voice relay is already running in its own window.'; return }
    $mirror = Join-Path $Root 'tools\mantella_mirror.py'
    $args2 = @('-I', "`"$mirror`"", 'join')
    if (-not (Test-Path -LiteralPath $MirrorState)) {
        Add-Type -AssemblyName Microsoft.VisualBasic
        $hostAddr = [Microsoft.VisualBasic.Interaction]::InputBox(
            "The host's address (the same one you connect Skyrim Together to). The relay window then asks for the server password once; it is remembered after that.",
            'AI voice relay', '')
        if (-not $hostAddr.Trim()) { return }
        $args2 += @($hostAddr.Trim(), '--save')
    }
    Start-Process -FilePath (Get-Python) -WorkingDirectory $Root -ArgumentList $args2
    $lblNote.Text = 'Voice relay started in its own window: leave it open while you play.'
}
$btnVoice.Add_Click({ Start-Voice })

function Open-Folder { Start-Process -FilePath 'explorer.exe' -ArgumentList "`"$Root`"" }
$btnFolder.Add_Click({ Open-Folder })

# Send logs to host: friend-send-logs.ps1 runs hidden (it takes up to a minute), copies the zip to the clipboard
# and writes $LogsResult; the timer then shows the outcome and opens Explorer on the zip. While Skyrim runs (the
# window is hidden) the outcome is a notification by the tray icon instead: a box would sit behind the game, and
# Explorer would take the focus from it; clicking the notification opens Explorer.
# Test hook: env SKYCOOP_SENDLOGS_NOSHOW=1 leaves the clipboard and Explorer alone (the script reads it too).
function Start-SendLogs {
    if ($ui.logs -and -not $ui.logs.HasExited) { return }
    $ui.keepNote = $false
    if (-not (Test-Path -LiteralPath $SendLogsPs1)) {
        [void][System.Windows.Forms.MessageBox]::Show($form, 'tools\friend-send-logs.ps1 is missing. Click Update first.', 'Send logs to host')
        return
    }
    try { if (Test-Path -LiteralPath $LogsResult) { Remove-Item -LiteralPath $LogsResult -Force } } catch {}
    $ui.logs = Start-Process -FilePath $PsExe -WindowStyle Hidden -PassThru -ArgumentList @(
        '-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$SendLogsPs1`"", '-NoExplorer', '-ResultFile', "`"$LogsResult`"")
    $btnLogs.Enabled = $false
    $btnLogs.Text = 'Collecting ...'
    $miLogs.Enabled = $false
    $lblNote.Text = 'Collecting the logs for the host (this takes up to a minute) ...'
}

function Show-SendLogs {
    $btnLogs.Enabled = $true
    $btnLogs.Text = 'Send logs to host'
    $miLogs.Enabled = $true
    $r = Read-Json $LogsResult
    if (-not $r) { $r = [pscustomobject]@{ ok = $false; zip = $null; message = 'Collecting the logs stopped without saying why.' } }
    $lblNote.Text = [string]$r.message
    if ($ui.tray -and -not $form.Visible) {
        if ($r.ok) {
            $ui.balloonZip = [string]$r.zip
            Show-Balloon 'logs' 'Skyrim Co-op: logs ready for the host' ("$($r.message) Click here to see the file.") 'Info' 20000
        } else {
            Show-Balloon 'show' 'Skyrim Co-op: could not collect the logs' ([string]$r.message) 'Warning' 20000
        }
        return
    }
    if (-not $r.ok) {
        [void][System.Windows.Forms.MessageBox]::Show($form, "$($r.message)`n`nTell the host, or send the newest file in .work\update-logs by hand.",
            'Send logs to host', [System.Windows.Forms.MessageBoxButtons]::OK, [System.Windows.Forms.MessageBoxIcon]::Warning)
        return
    }
    [void][System.Windows.Forms.MessageBox]::Show($form, "$($r.message)`n`nPasswords and keys were taken out first. Click OK to see the file.",
        'Send logs to host', [System.Windows.Forms.MessageBoxButtons]::OK, [System.Windows.Forms.MessageBoxIcon]::Information)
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
$miRelay = Add-MenuItem 'AI voice relay' { Show-Launcher }
$miHost = Add-MenuItem 'Host' { Show-Launcher }
[void]$menu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator))
$miOpen = Add-MenuItem 'Open launcher' { Show-Launcher }
$miOpen.Font = New-Object System.Drawing.Font($menu.Font, [System.Drawing.FontStyle]::Bold)
$miVoice = Add-MenuItem 'Start AI voice relay' { Start-Voice }
$miLogs = Add-MenuItem 'Send logs to host' { Start-SendLogs }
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

# The icon's status rows: text and level ok / warn / info (gray)
function New-Line([string]$Text, [string]$Level) { return @{ text = $Text; level = $Level } }
function Get-TrayLines {
    $l = @{}
    $l.relayRunning = (Get-Relay).Count -gt 0
    $l.connected = $l.relayRunning -and (Test-RelayConnected (Get-RelayPort))
    if ($l.connected) { $l.relay = New-Line 'AI voice relay: connected to the host' 'ok' }
    elseif ($l.relayRunning) { $l.relay = New-Line 'AI voice relay: not connected to the host' 'warn' }
    elseif (Test-Path -LiteralPath $MirrorState) { $l.relay = New-Line 'AI voice relay: off (no AI NPC voices)' 'warn' }
    else { $l.relay = New-Line 'AI voice relay: not set up' 'info' }
    $c = $ui.checkData
    if (-not $c) { $l.host = New-Line 'Host: not checked for updates yet' 'info' }
    elseif ($c.error) { $l.host = New-Line 'Host: could not check for updates' 'info' }
    elseif ($c.available) { $l.host = New-Line 'Host: published an update. Update after playing' 'warn' }
    else { $l.host = New-Line 'Host: same release as this PC' 'ok' }
    return $l
}

function Update-Tray {
    if (-not $ui.tray) { return }
    $l = Get-TrayLines
    # the dot: gray while Skyrim starts, otherwise orange if the relay or an update needs a look
    $level = 'ok'
    if (-not $ui.gameSeen) { $level = 'info' }
    elseif ($l.relay.level -eq 'warn' -or $l.host.level -eq 'warn') { $level = 'warn' }
    if ($level -ne $ui.trayLevel) { $tray.Icon = Get-TrayIcon $level; $ui.trayLevel = $level; Write-Trace "tray dot: $level" }

    $head = 'Skyrim Co-op: playing'
    if (-not $ui.gameSeen) { $head = 'Skyrim Co-op: starting Skyrim ...' }
    $miTitle.Text = $head
    $miRelay.Text = $l.relay.text; $miRelay.Image = Get-DotImage $l.relay.level
    $miHost.Text = $l.host.text; $miHost.Image = Get-DotImage $l.host.level
    $miVoice.Visible = -not $l.relayRunning
    Set-TrayText ((@($head, $l.relay.text, $l.host.text)) -join "`n")

    # Say so when the voice relay connects or drops (not for what it was when the icon appeared)
    if ($null -eq $ui.seen) { $ui.seen = @{ connected = $l.connected }; $ui.relayRun = 0; return }
    if ($l.connected -ne $ui.seen.connected) {
        $ui.relayRun++
        if ($ui.relayRun -ge 2) {   # the same twice in a row, so a blip says nothing
            $ui.seen.connected = $l.connected
            $ui.relayRun = 0
            if ($l.connected) { Show-Balloon 'show' 'Skyrim Co-op' 'The AI voice relay connected to the host: AI NPC voices will play.' 'Info' 8000 }
            else { Show-Balloon 'show' 'Skyrim Co-op' "The AI voice relay lost the host. It keeps trying in its own window; AI NPC voices won't play until it is back." 'Warning' 10000 }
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
    try { Update-Buttons } catch {}
}

function Enter-Tray([bool]$Hide) {
    if (-not $ui.tray) {
        $ui.tray = $true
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
        if ($crash) { $lblNote.Text = "Skyrim crashed at $when. Click Send logs to host so the host can see why." }
        else { $lblNote.Text = "Skyrim closed at $when." }
    }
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
        # Send logs: runs in tray mode too (the result is then a notification)
        if ($ui.logs -and $ui.logs.HasExited) { $ui.logs = $null; Show-SendLogs }
        Update-Game
        if ($ui.tray -and ($ui.tick % 6) -eq 0) { Update-Tray }
        # Look for a new release now and then: every 15 minutes while playing, every 30 with the window open
        $every = $CheckEvery.window; if ($ui.tray) { $every = $CheckEvery.tray }
        if (-not $ui.proc -and -not $ui.check -and ((Get-Date) - $ui.checkAt).TotalMinutes -ge $every) { Start-Check }
        if ($form.Visible) { Update-Buttons }
    } catch {
        try { $lblNote.Text = "Status error: $($_.Exception.Message)" } catch {}
    } finally { $ui.inTick = $false }
})

# ------------------------------------------------------------------ start
Update-Local
if ($Snapshot) {
    Show-Check
    $form.StartPosition = [System.Windows.Forms.FormStartPosition]::Manual
    $form.Location = New-Object System.Drawing.Point(-3000, -3000)
    $form.ShowInTaskbar = $false
    $form.Show()
    [System.Windows.Forms.Application]::DoEvents()
    $bmp = New-Object System.Drawing.Bitmap($form.Width, $form.Height)
    $form.DrawToBitmap($bmp, (New-Object System.Drawing.Rectangle(0, 0, $form.Width, $form.Height)))
    $bmp.Save($Snapshot, [System.Drawing.Imaging.ImageFormat]::Png)
    $form.Close()
    # the three tray icons, actual size and then 6 times larger
    $n = [System.Windows.Forms.SystemInformation]::SmallIconSize.Width
    $z = 6
    $levels = 'ok', 'warn', 'info'
    $strip = New-Object System.Drawing.Bitmap((($n + 8) * 3 + ($n * $z + 8) * 3), ($n * $z + 8))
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
