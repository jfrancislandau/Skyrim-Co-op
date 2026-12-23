<#
Host this session: runs the Skyrim Together server on this PC, whichever of the two it is. Opened by "Host this
session" in the Skyrim Co-op window; Play there runs it without a window (-Start) when this PC hosts.

The window shows what to do, starts and stops the server, and makes the invite to paste to the other player. The
server and the AI voice relay run in their own windows, so closing this one leaves them running.

Start hosting does, in order:
  1. tools\server_sync.py: sets up Server\ from this PC's mods (the first time it also makes a server password), so the
     server's mod check compares players with what is installed here. A running server on an older mod setup restarts.
  2. starts Server\SkyrimTogetherServer.exe and waits until it listens on UDP 10578.
  3. tools\upnp.ps1: asks the router to forward UDP+TCP 10578 (the server) and TCP 10579 (AI voices) to this PC, and
     reads the public address from the router. A router that doesn't do this may have the ports forwarded by hand: then a
     web service says the address (Get-OutsideAddress), and the invite is made all the same.
  4. the AI voices: starts mantella_mirror.py host, which shares each PC's AI NPC lines with the other one, and Ollama
     if this PC runs its own Mantella (the makers' PC does; another after Set up AI voices in the Skyrim Co-op window).

Without a window (for Claude, or by hand):
  powershell -ExecutionPolicy Bypass -File tools\friend-host.ps1 -Start     # the four steps; exit code 0 when hosting
  powershell -ExecutionPolicy Bypass -File tools\friend-host.ps1 -Status    # what is running, and the address
  powershell -ExecutionPolicy Bypass -File tools\friend-host.ps1 -Stop      # stops the server and its relay, closes the ports
None of these print the server password; it is sPassword in Server\config\STServer.ini, and in the window's invite.

-ResultFile <file.json>  (internal) with -Start: also writes the outcome there, for the window and the launcher.
-KeepServer              (internal) with -Start: a running server on an older mod setup is reported (stale), not restarted.
-Snapshot <file.png>     draws the window to a picture and exits (for testing); it shows a made-up invite.
Runs under Windows PowerShell 5.1; keep this file ASCII-only (5.1 reads files without a BOM as ANSI).
#>
param([switch]$Start, [switch]$KeepServer, [switch]$Stop, [switch]$Status, [string]$ResultFile, [string]$Snapshot)
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Work = Join-Path $Root '.work'
$ServerDir = Join-Path $Root 'Server'
$ServerExe = Join-Path $ServerDir 'SkyrimTogetherServer.exe'
$ServerIni = Join-Path $ServerDir 'config\STServer.ini'
$SyncPy = Join-Path $Root 'tools\server_sync.py'
$UpnpPs1 = Join-Path $Root 'tools\upnp.ps1'
$Mirror = Join-Path $Root 'tools\mantella_mirror.py'
$Result = Join-Path $Work 'host-session.json'
$SessionFile = Join-Path $Work 'session.json'   # who hosts, as the launcher's Play remembers it
$IsSource = -not (Test-Path -LiteralPath (Join-Path $Root 'kit\kit-info.json'))   # the makers' PC
$VoicesState = Join-Path $Work 'mantella_voices.json'   # written by mantella_mirror.py setup-host
$VoicesSetupState = Join-Path $Work 'voices-setup.json'   # written by voices-setup.ps1: {done}
$PeerState = Join-Path $Work 'mantella_peer.json'       # written by the voice relay while it is connected: {voices}
$JoinState = Join-Path $Work 'mantella_mirror.json'     # the other player's server, once Join friend was used here: {host, password}
$SentState = Join-Path $Work 'host-invite.json'         # the last invite that was copied: {address, router}; launcher.ps1 reads it too
$OllamaApp = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama app.exe'
$PsExe = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
$StrExe = Join-Path $Root 'MO2\mods\Skyrim Together Reborn\SkyrimTogetherReborn\SkyrimTogether.exe'
$Port = 10578
$Title = 'Host this session'
$Utf8 = New-Object System.Text.UTF8Encoding $false

# ------------------------------------------------------------------ shared pieces
function Read-Json([string]$Path) {
    try { if (Test-Path -LiteralPath $Path) { return ([IO.File]::ReadAllText($Path) | ConvertFrom-Json) } } catch {}
    return $null
}
# The Python the updater found (update-state.json), else the py launcher
function Get-Python {
    $us = Read-Json (Join-Path $Work 'update-state.json')
    if ($us -and $us.python -and (Test-Path -LiteralPath ([string]$us.python))) { return [string]$us.python }
    if (Get-Command py -CommandType Application -ErrorAction SilentlyContinue) { return 'py' }
    return 'python'
}
# Each returns an array (the leading comma stops PowerShell unrolling it: a lone object has no .Count in 5.1).
function Get-Server { return , @(Get-Process -Name SkyrimTogetherServer -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $ServerExe }) }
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
function Get-HostRelay { return , @((Get-Relay) | Where-Object { (Get-RelayKind $_) -ne 'join' }) }
function Test-RunsVoices { return $IsSource -or (Test-Path -LiteralPath $VoicesState) }
# Does the other PC run its own Mantella? $null: not known (as in launcher.ps1)
function Get-PeerVoices($Relays) {
    try {
        $at = (Get-Item -LiteralPath $PeerState).LastWriteTime
        if (@($Relays | Where-Object { $_.CreationDate -gt $at }).Count -gt 0) { return $null }   # left by an earlier relay
        $p = Read-Json $PeerState
        if ($p -and $p.voices -is [bool]) { return $p.voices }
    } catch {}
    return $null
}
function Test-RelayConnected {
    try {
        return @([System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpConnections() |
            Where-Object { $_.LocalEndPoint.Port -eq 10579 -and "$($_.State)" -eq 'Established' }).Count -gt 0
    } catch { return $false }
}
function Get-Password {
    try {
        foreach ($l in [IO.File]::ReadAllLines($ServerIni)) { if ($l -match '^\s*sPassword\s*=\s*(.*?)\s*$') { return $Matches[1] } }
    } catch {}
    return ''
}
# What Copy invite copies; launcher.ps1 reads it on the other PC (Read-Invite). The player who hosts the first time the two
# play together leads the party from then on. A PC that never joined the other one is hosting that first time, or led all
# along: its invite says so, and the other game follows even if that player hosted alone before (launcher.ps1, Write-GamePick).
function Get-Invite([string]$Address) {
    $text = "Skyrim Co-op invite  Address: ${Address}:$Port  Password: $(Get-Password)"
    $joined = Read-Json $JoinState
    if (-not ($joined -and $joined.host)) { $text += '  Leader: the sender' }
    return $text
}
# An address nobody outside can reach: a home network's, or one an internet provider shares between customers
function Test-PrivateAddress([string]$Ip) {
    return $Ip -match '^(10\.|127\.|169\.254\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.|0\.)'
}
# This PC's address as the internet sees it, for a router that doesn't say it: two services that only answer with that
function Get-OutsideAddress {
    $urls = 'https://checkip.amazonaws.com/', 'https://api.ipify.org/'
    if ($env:SKYCOOP_ADDRESS_URL) { $urls = @($env:SKYCOOP_ADDRESS_URL) }   # testing only
    try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch {}
    $ProgressPreference = 'SilentlyContinue'
    foreach ($u in $urls) {
        try {
            $c = (Invoke-WebRequest -Uri $u -UseBasicParsing -TimeoutSec 8 -Headers @{ 'User-Agent' = 'SkyrimCoop' }).Content
            if ($c -is [byte[]]) { $c = [Text.Encoding]::ASCII.GetString($c) }   # an answer that doesn't say it is text
            $ip = ([string]$c).Trim()
            if ($ip -match '^\d{1,3}(\.\d{1,3}){3}$' -and -not (Test-PrivateAddress $ip)) { return $ip }
        } catch {}
    }
    return ''
}
function Get-RouterAddress {
    try { return [string](New-Object -ComObject HNetCfg.NATUPnP).StaticPortMappingCollection.Item($Port, 'UDP').ExternalIPAddress } catch { return '' }
}
function Get-ZeroTierAddress {
    try {
        $if = @(Get-NetAdapter -ErrorAction Stop | Where-Object { $_.Status -eq 'Up' -and "$($_.InterfaceDescription) $($_.Name)" -match 'ZeroTier' })
        if ($if) { return [string](@(Get-NetIPAddress -AddressFamily IPv4 -InterfaceIndex $if[0].ifIndex -ErrorAction Stop)[0].IPAddress) }
    } catch {}
    return ''
}
# Run a program without a window; returns its exit code and everything it printed
function Invoke-Quiet([string]$Exe, [string]$Arguments) {
    $si = New-Object System.Diagnostics.ProcessStartInfo($Exe, $Arguments)
    $si.UseShellExecute = $false; $si.CreateNoWindow = $true; $si.WorkingDirectory = $Root
    $si.RedirectStandardOutput = $true; $si.RedirectStandardError = $true
    $p = [System.Diagnostics.Process]::Start($si)
    $err = $p.StandardError.ReadToEndAsync()
    $out = $p.StandardOutput.ReadToEnd()
    $p.WaitForExit()
    return @{ code = $p.ExitCode; text = ($out + $err.Result).Trim() }
}
function Test-ServerListening([int]$ProcessId) {
    return @(Get-NetUDPEndpoint -LocalPort $Port -ErrorAction SilentlyContinue | Where-Object { $_.OwningProcess -eq $ProcessId }).Count -gt 0
}

# ------------------------------------------------------------------ start / stop / status
function Start-Hosting {
    $r = [ordered]@{ ok = $false; message = ''; address = ''; router = ''; routerNote = ''; voices = 'other'; stale = $false }
    foreach ($f in $SyncPy, $UpnpPs1, $Mirror) {
        if (-not (Test-Path -LiteralPath $f)) { $r.message = "$(Split-Path -Leaf $f) is missing. Click Update in the Skyrim Co-op window first."; return $r }
    }
    $py = Get-Python
    $srv = Get-Server
    if ($srv.Count -gt 0) {
        $c = Invoke-Quiet $py ('-I -X utf8 "{0}" --check' -f $SyncPy)
        if ($c.code -eq 3 -and $KeepServer) { $r.stale = $true }
        elseif ($c.code -eq 3) { Stop-Process -Id $srv[0].Id -Force; Start-Sleep -Seconds 2; $srv = Get-Server }   # older mods: start again
    }
    if ($srv.Count -eq 0) {
        $c = Invoke-Quiet $py ('-I -X utf8 "{0}"' -f $SyncPy)
        if ($c.code -ne 0) {
            # its output can name the new server password: leave that line out
            $tail = @($c.text -split "`r?`n" | Where-Object { $_.Trim() -and $_ -notmatch 'password' }) | Select-Object -Last 3
            $fix = 'Click Update in the Skyrim Co-op window, then try again.'; if ($IsSource) { $fix = 'Mods are missing or switched off on this PC.' }
            $r.message = "Could not set up the server from this PC's mods. $fix ($($tail -join ' '))"
            return $r
        }
        $p = Start-Process -FilePath $ServerExe -WorkingDirectory $ServerDir -PassThru
        $until = (Get-Date).AddSeconds(40)
        while (-not $p.HasExited -and -not (Test-ServerListening $p.Id) -and (Get-Date) -lt $until) { Start-Sleep -Milliseconds 500 }
        if ($p.HasExited) { $r.message = "The server closed right after it started. Is another program using port $Port`?"; return $r }
        if (-not (Test-ServerListening $p.Id)) { $r.message = "The server started but isn't listening on port $Port. Look at its window for an error."; return $r }
    }

    $u = Invoke-Quiet $PsExe ('-NoLogo -NoProfile -ExecutionPolicy Bypass -File "{0}"' -f $UpnpPs1)
    $ext = ''; if ($u.code -eq 0) { if ($u.text -match 'external address: (\d+\.\d+\.\d+\.\d+)') { $ext = $Matches[1] } else { $ext = Get-RouterAddress } }
    $zt = Get-ZeroTierAddress
    if ($ext -and -not (Test-PrivateAddress $ext)) {
        $r.router = 'ok'; $r.address = $ext
        if ($u.text -match 'second connection: ([^\r\n]+)') {
            $r.router = 'second'
            $r.routerNote = "The ports are open, but this PC is on a second internet connection too ($($Matches[1].Trim())), and Windows may answer the other player through that one. While you host, unplug the phone or turn off its hotspot."
        }
    }
    elseif ($zt) { $r.router = 'zerotier'; $r.address = $zt }
    elseif ($ext) {
        $r.router = 'shared'
        $r.routerNote = "Your router has no public address of its own (a second router, or your internet provider, sits in front of it), so nobody can reach this PC directly. Use ZeroTier: Co-op guide, Networking."
    } else {
        $r.address = Get-OutsideAddress
        if ($r.address) {
            $r.router = 'hand'
            $r.routerNote = "The router did not open the ports by itself. Did you forward UDP 10578 and TCP 10579 to this PC by hand? Then send the invite. If not, do that, or turn on UPnP in the router. Or use ZeroTier: Co-op guide, Networking."
        } else {
            $r.router = 'none'
            $r.routerNote = "The router did not open the ports by itself, and this PC could not find out its internet address. Is it online? Click Stop hosting, then Start hosting again."
        }
    }

    # AI voices: the relay waits for the other PC and shares lines both ways
    if (Test-RunsVoices) {
        $r.voices = 'host'
        if (@(Get-Process -Name 'ollama', 'ollama app' -ErrorAction SilentlyContinue).Count -eq 0 -and (Test-Path -LiteralPath $OllamaApp)) {
            Start-Process -FilePath $OllamaApp -WorkingDirectory (Split-Path -Parent $OllamaApp)
        }
    }
    $since = (Get-Item -LiteralPath $Mirror).LastWriteTime
    $right = 0
    foreach ($x in (Get-Relay)) {   # one that joined another PC, or runs an older mantella_mirror.py, is replaced
        if ((Get-RelayKind $x) -eq 'host' -and $x.CreationDate -ge $since) { $right++ } else { try { Stop-Process -Id $x.ProcessId -Force } catch {} }
    }
    if ($right -eq 0) { Start-Process -FilePath $py -WorkingDirectory $Root -ArgumentList @('-I', "`"$Mirror`"", 'host') }
    try { [IO.File]::WriteAllText($SessionFile, '{"mode": "host"}', $Utf8) } catch {}
    $r.ok = $true
    $r.message = 'Hosting.'
    return $r
}

# Server and relay first, so everyone is off at once; then the router, which can take several seconds. Returns what went wrong.
function Stop-Hosting {
    $had = (Get-Server).Count -gt 0
    foreach ($p in (Get-Server)) { try { Stop-Process -Id $p.Id -Force } catch {} }
    foreach ($p in (Get-HostRelay)) { try { Stop-Process -Id $p.ProcessId -Force } catch {} }
    if (-not $had) { return '' }
    try { if ((Invoke-Quiet $PsExe ('-NoLogo -NoProfile -ExecutionPolicy Bypass -File "{0}" -Close' -f $UpnpPs1)).code -eq 0) { return '' } } catch {}
    return "The router's ports could not be closed. Nothing listens on them now, and the next Start hosting uses them again."
}

if ($Start) {
    try { $r = Start-Hosting } catch { $r = [ordered]@{ ok = $false; message = $_.Exception.Message; address = ''; router = ''; routerNote = ''; voices = 'other'; stale = $false } }
    if ($ResultFile) {
        New-Item -ItemType Directory -Force $Work | Out-Null
        [IO.File]::WriteAllText($ResultFile, ($r | ConvertTo-Json), $Utf8)
    }
    "server:  $($r.message)"
    if ($r.address) { "address: $($r.address):$Port ($($r.router))" }
    if ($r.routerNote) { "router:  $($r.routerNote)" }
    if ($r.ok -and $r.address) { exit 0 }
    exit 1
}
if ($Stop) { $w = Stop-Hosting; 'Stopped the server and the voice relay.'; if ($w) { $w }; exit 0 }
if ($Status) {
    $s = Get-Server
    if ($s.Count -gt 0) { "server:  running since $($s[0].StartTime.ToString('g'))" } else { 'server:  not running' }
    $last = Read-Json $Result
    if ($s.Count -gt 0 -and $last -and $last.address) { "address: $($last.address):$Port ($($last.router))" }
    if ((Get-HostRelay).Count -eq 0) { 'voices:  no relay running' }
    elseif (Test-RunsVoices) { 'voices:  relay running; this PC runs its own Mantella' }
    else { 'voices:  relay running; Mantella is not set up on this PC' }
    exit 0
}

# ------------------------------------------------------------------ window
try {
    Add-Type -Namespace SkyCoopHosting -Name Win -MemberDefinition '[DllImport("user32.dll")] public static extern bool SetProcessDPIAware();'
    [void][SkyCoopHosting.Win]::SetProcessDPIAware()
} catch {}
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()

$mutex = $null
if (-not $Snapshot) {
    $sha = [Security.Cryptography.SHA256]::Create()
    $key = ([BitConverter]::ToString($sha.ComputeHash($Utf8.GetBytes($Root.TrimEnd('\').ToLowerInvariant())))).Replace('-', '').Substring(0, 16)
    $created = $false
    $mutex = [System.Threading.Mutex]::new($true, "Local\SkyrimCoopHosting_$key", [ref]$created)
    if (-not $created) {
        try { Add-Type -AssemblyName Microsoft.VisualBasic; [Microsoft.VisualBasic.Interaction]::AppActivate($Title) } catch {}
        return
    }
}

$g = [System.Drawing.Graphics]::FromHwnd([IntPtr]::Zero)
$Scale = $g.DpiX / 96.0
$g.Dispose()
function S([double]$V) { return [int][Math]::Round($V * $Scale) }
function Pt([double]$X, [double]$Y) { return New-Object System.Drawing.Point((S $X), (S $Y)) }
function Sz([double]$W, [double]$H) { return New-Object System.Drawing.Size((S $W), (S $H)) }

$font = New-Object System.Drawing.Font('Segoe UI', 10)
$small = New-Object System.Drawing.Font('Segoe UI', 9)
$form = New-Object System.Windows.Forms.Form
$form.Text = $Title
$form.AutoScaleMode = [System.Windows.Forms.AutoScaleMode]::None
$form.ClientSize = Sz 600 510
$form.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::FixedSingle
$form.MaximizeBox = $false
$form.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterScreen
$form.Font = $font
$form.BackColor = [System.Drawing.Color]::FromArgb(250, 250, 248)
try { if (Test-Path -LiteralPath $StrExe) { $form.Icon = [System.Drawing.Icon]::ExtractAssociatedIcon($StrExe) } } catch {}

function New-Label($Parent, [int]$X, [int]$Y, [int]$W, [int]$H, [string]$Text, [System.Drawing.Font]$Font = $font) {
    $l = New-Object System.Windows.Forms.Label
    $l.Location = Pt $X $Y
    $l.Size = Sz $W $H
    $l.Text = $Text
    $l.Font = $Font
    $Parent.Controls.Add($l)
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

[void](New-Label $form 20 10 560 38 'Host this session' (New-Object System.Drawing.Font('Segoe UI Semibold', 17)))
$sub = New-Label $form 22 50 560 20 'Both of you join the server on this PC. Keep the PC on while you play. You can close this window.' $small
$sub.ForeColor = [System.Drawing.Color]::DimGray

$steps = New-Object System.Windows.Forms.GroupBox
$steps.Text = 'What to do'
$steps.Location = Pt 20 78
$steps.Size = Sz 560 136
$form.Controls.Add($steps)
[void](New-Label $steps 12 24 536 20 '1.  Click Start hosting. If the Windows firewall asks (up to twice), click Allow.' $small)
[void](New-Label $steps 12 48 536 20 '2.  Click Copy invite and paste it to the other player in Discord (Ctrl+V).' $small)
[void](New-Label $steps 12 72 536 20 '3.  Click Play in the Skyrim Co-op window and load your save.' $small)
[void](New-Label $steps 12 96 536 34 '4.  Skyrim joins your own server by itself, about 15 seconds after the save has loaded. The other player clicks Join friend.' $small)

$btnStart = New-Button 20 226 560 48 'Start hosting'
$btnStart.Font = New-Object System.Drawing.Font('Segoe UI Semibold', 13)

$box = New-Object System.Windows.Forms.GroupBox
$box.Text = 'Status'
$box.Location = Pt 20 284
$box.Size = Sz 560 136
$form.Controls.Add($box)
$lblServer = New-Label $box 12 24 536 22 ''
$lblVoice = New-Label $box 12 48 536 22 ''
$lblRouter = New-Label $box 12 72 536 58 ''   # three lines: what went wrong goes here too
$lblRouter.Font = $small

$lblInvite = New-Label $form 20 434 424 22 'Invite'
$txtInvite = New-Object System.Windows.Forms.TextBox
$txtInvite.Location = Pt 20 460
$txtInvite.Size = Sz 560 26
$txtInvite.ReadOnly = $true
$txtInvite.Font = $small
$form.Controls.Add($txtInvite)
$btnCopy = New-Button 450 426 130 30 'Copy invite'
$foot = New-Label $form 20 488 560 18 'Send the invite only to the person you play with: it holds your address and the server password.' (New-Object System.Drawing.Font('Segoe UI', 8.5))
$foot.ForeColor = [System.Drawing.Color]::Gray

$green = [System.Drawing.Color]::FromArgb(24, 128, 56)
$orange = [System.Drawing.Color]::FromArgb(196, 98, 0)
$red = [System.Drawing.Color]::FromArgb(180, 30, 30)
$gray = [System.Drawing.Color]::DimGray
$ui = @{ job = $null; stopping = $false; last = $null; note = $null; tick = 0 }

function Set-Line($Label, [string]$Text, $Color) { if ($Label.Text -ne $Text) { $Label.Text = $Text }; $Label.ForeColor = $Color }

# The last start's outcome, when it is about the server that runs now. Play starts it without this window, and looks at the
# address again when it runs already: so this is read again and again.
function Read-Last($Server) {
    try { if ((Get-Item -LiteralPath $Result -ErrorAction Stop).LastWriteTime -gt $Server.StartTime) { return Read-Json $Result } } catch {}
    return $null
}

# The AI voices line: text and color. Like the Skyrim Co-op window (launcher.ps1, Get-Lines), it only promises voices that
# are set up. $On: the server runs
function Get-VoiceLine([bool]$On) {
    $s = Read-Json $VoicesSetupState
    $own = (Test-RunsVoices) -and -not ($s -and $s.done -eq $false)
    $relays = @(); if ($On) { $relays = Get-HostRelay }
    if ($On -and $relays.Count -eq 0) { return @('AI voices: the relay window is closed. Click AI voices in the Skyrim Co-op window.', $orange) }
    if ($On -and (Test-RelayConnected)) {
        if ($own) { return @('AI voices: connected. You both hear every AI NPC.', $green) }
        $peer = Get-PeerVoices $relays
        if ($peer) { return @('AI voices: connected. Only your friend can talk to NPCs.', $green) }
        if ($peer -eq $false) { return @('AI voices: not set up on either PC yet', $gray) }
        return @('AI voices: connected, but not set up on this PC', $green)
    }
    if (-not $own) { return @('AI voices: not set up on this PC. If your friend has them, you hear them too.', $gray) }
    if ($On) { return @('AI voices: ready, waiting for the other player', $gray) }
    return @('AI voices: start with the server', $gray)
}

function Show-State {
    $srv = Get-Server
    if ($srv.Count -gt 0 -and -not $ui.job) { $new = Read-Last $srv[0]; if ($new -and $new.ok) { $ui.last = $new } }
    if ($srv.Count -eq 0 -and -not $ui.job) { $ui.last = $null }
    $on = $srv.Count -gt 0
    $busy = [bool]$ui.job
    $last = $ui.last
    if ($busy -and $ui.stopping) { Set-Line $lblServer 'Server: stopping, and closing the ports in the router ...' $gray }
    elseif ($busy) { Set-Line $lblServer 'Server: starting (up to a minute) ...' $gray }
    elseif ($on) { Set-Line $lblServer "Server: runs since $($srv[0].StartTime.ToString('h:mm tt')) in its own black window. Leave that one open." $green }
    elseif ($ui.note) { Set-Line $lblServer 'Server: could not start' $red }
    else { Set-Line $lblServer 'Server: not running' $gray }

    $v = Get-VoiceLine ($on -and -not $busy)
    Set-Line $lblVoice $v[0] $v[1]

    $invite = ''
    if ($on -and -not $busy -and $last) {
        if ($last.router -eq 'ok') { Set-Line $lblRouter 'Router: the ports are open, so the other player can join.' $green }
        elseif ('second', 'hand' -contains $last.router) { Set-Line $lblRouter "Router: $($last.routerNote)" $orange }
        elseif ($last.router -eq 'zerotier') { Set-Line $lblRouter 'Router: not needed, the invite uses your ZeroTier address. The other player must be on the same ZeroTier network.' $green }
        else { Set-Line $lblRouter "Router: $($last.routerNote)" $red }
        if ($last.address) { $invite = Get-Invite $last.address }
    } elseif ($on -and -not $busy) { Set-Line $lblRouter 'Router: not checked yet. Stop and start hosting to make a new invite.' $orange }
    elseif ($ui.note -and -not $busy) { Set-Line $lblRouter $ui.note $red }
    else { Set-Line $lblRouter 'Router: checked when you start hosting' $gray }
    if ($txtInvite.Text -ne $invite) { $txtInvite.Text = $invite; $btnCopy.Text = 'Copy invite' }
    $sent = Read-Json $SentState
    if ($invite -and $sent -and $sent.address -and $sent.address -ne $last.address) { Set-Line $lblInvite 'Invite: your address is new, so please send it again.' $orange }
    else { Set-Line $lblInvite 'Invite' $form.ForeColor }
    $btnCopy.Enabled = [bool]$invite

    if ($busy) { $btnStart.Text = 'Starting ...'; if ($ui.stopping) { $btnStart.Text = 'Stopping ...' }; $btnStart.Enabled = $false }
    elseif ($on) { $btnStart.Text = 'Stop hosting'; $btnStart.Enabled = $true }
    else { $btnStart.Text = 'Start hosting'; $btnStart.Enabled = $true }
}

$btnStart.Add_Click({
    if ($ui.job) { return }
    if ((Get-Server).Count -gt 0) {
        $a = [System.Windows.Forms.MessageBox]::Show($form, 'Stop the server? Everyone playing is disconnected.', $Title,
            [System.Windows.Forms.MessageBoxButtons]::YesNo, [System.Windows.Forms.MessageBoxIcon]::Question)
        if ($a -ne [System.Windows.Forms.DialogResult]::Yes) { return }
        $si = New-Object System.Diagnostics.ProcessStartInfo($PsExe, "-NoLogo -NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Stop")
        $si.UseShellExecute = $false; $si.CreateNoWindow = $true; $si.WorkingDirectory = $Root
        $ui.stopping = $true; $ui.note = $null   # in the background: the router can take several seconds
        $ui.job = [System.Diagnostics.Process]::Start($si)
        Show-State
        return
    }
    $ui.note = $null; $ui.last = $null
    try { if (Test-Path -LiteralPath $Result) { Remove-Item -LiteralPath $Result -Force } } catch {}
    $si = New-Object System.Diagnostics.ProcessStartInfo($PsExe, "-NoLogo -NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Start -ResultFile `"$Result`"")
    $si.UseShellExecute = $false; $si.CreateNoWindow = $true; $si.WorkingDirectory = $Root
    $ui.job = [System.Diagnostics.Process]::Start($si)
    Show-State
})
$btnCopy.Add_Click({
    if (-not $txtInvite.Text) { return }
    try { [System.Windows.Forms.Clipboard]::SetText($txtInvite.Text); $btnCopy.Text = 'Copied' }
    catch { $txtInvite.Focus(); $txtInvite.SelectAll() }   # another program holds the clipboard: Ctrl+C by hand
    try { [IO.File]::WriteAllText($SentState, (@{ address = [string]$ui.last.address; router = [string]$ui.last.router } | ConvertTo-Json), $Utf8) } catch {}
    Show-State
})

$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 1000
$timer.Add_Tick({
    try {
        $ui.tick++
        if ($ui.job -and $ui.job.HasExited -and $ui.stopping) {
            $ui.job = $null; $ui.stopping = $false
            Show-State
        } elseif ($ui.job -and $ui.job.HasExited) {
            $ui.job = $null
            $ui.last = Read-Json $Result
            if (-not $ui.last) { $ui.note = 'Starting it stopped without saying why. Try again.' }
            elseif (-not $ui.last.ok) { $ui.note = [string]$ui.last.message }
            $btnCopy.Text = 'Copy invite'
            Show-State
        } elseif (($ui.tick % 3) -eq 0) { Show-State }
    } catch {}
})

if ($Snapshot) {
    $form.StartPosition = [System.Windows.Forms.FormStartPosition]::Manual
    $form.Location = New-Object System.Drawing.Point(-3000, -3000)
    $form.ShowInTaskbar = $false
    Show-State
    $txtInvite.Text = "Skyrim Co-op invite  Address: 203.0.113.177:$Port  Password: abcd-efgh-jkmn  Leader: the sender"
    $form.Show()
    [System.Windows.Forms.Application]::DoEvents()
    $bmp = New-Object System.Drawing.Bitmap($form.Width, $form.Height)
    $form.DrawToBitmap($bmp, (New-Object System.Drawing.Rectangle(0, 0, $form.Width, $form.Height)))
    $bmp.Save($Snapshot, [System.Drawing.Imaging.ImageFormat]::Png)
    $form.Close()
    return
}
Show-State
$form.Add_Shown({ $form.TopMost = $true; $form.TopMost = $false; $form.Activate(); $timer.Start() })
[System.Windows.Forms.Application]::Run($form)
$timer.Stop()
if ($mutex) { try { $mutex.ReleaseMutex() } catch {}; $mutex.Dispose() }
