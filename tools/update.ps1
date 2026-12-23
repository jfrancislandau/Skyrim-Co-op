<#
Skyrim co-op kit: one-click installer and rolling updater for the second player's PC.

  Update.cmd                           install or update everything, then prove this PC matches the makers' release
  Update.cmd -Check                    only check whether the host has published something newer
  Update.cmd -From <zip|folder|url>    use that release instead of GitHub (offline, or a file the host sent)
  Update.cmd -NoPause -Unattended      for scripts and Claude: never waits for a person
  -EventFile <f> -AnswerFile <f>       for the setup window (tools\friend-setup-window.ps1), which runs this hidden:
                                       what happens goes to <f> as JSON lines, and the person's answers come back
                                       from the window instead of the keyboard (see "events" below)

Every run does the same steps and skips whatever is already done, so it is always safe to run again
(after a reboot, a closed window, or a failed download):
  1. fetch the host's latest release from GitHub and check its signature against the key this PC
     already trusts (kit\update-pubkey.xml), so only the host can change this PC
  2. update this updater, then copy the release's files into this folder and delete the ones the host removed
  3. run the host's one-time changes (kit\migrations\*.ps1)
  4. bring the PC to the host's exact state with tools\friend.py: prerequisites, Steam depots, Mod Organizer,
     Stock Game, mod downloads (it opens each Nexus page for you), removals, install, verify. A new PC gets a look
     at itself and at what is coming first (Show-FirstPage)

Exit codes: 0 = identical to the makers' release, 1 = failed, 2 = waiting for the person (Steam, Nexus), 3 = update available (-Check)
Logs: .work\update-logs\
#>
[CmdletBinding()]
param(
    [string]$From,
    [switch]$Check,
    [switch]$Force,
    [switch]$NoPause,
    [switch]$Unattended,
    [string]$DownloadsDir,
    [string]$StagedRelease,
    [string]$EventFile,
    [string]$AnswerFile
)

$UpdaterVersion = 2
$ErrorActionPreference = 'Stop'
if (-not $DownloadsDir -and $env:SKYCOOP_DOWNLOADS_DIR) { $DownloadsDir = $env:SKYCOOP_DOWNLOADS_DIR }   # testing only: never the real Downloads
$Root = Split-Path -Parent $PSScriptRoot
$Work = Join-Path $Root '.work'
$UpdDir = Join-Path $Work 'update'
$Snapshot = Join-Path $UpdDir 'previous'
$StateFile = Join-Path $Work 'update-state.json'
$CheckFile = Join-Path $Work 'update-check.json'
$FriendPy = Join-Path $Root 'tools\friend.py'
$PubKeyFile = Join-Path $Root 'kit\update-pubkey.xml'
$SourceFile = Join-Path $Root 'kit\update-source.json'
$Profile_ = Join-Path $Root 'MO2\profiles\Coop'
$RegKey = 'HKCU:\Software\SkyrimCoop'   # tools\setup.ps1 looks there for this folder
$Utf8 = New-Object System.Text.UTF8Encoding $false
# $Gui: a person answers through the setup window instead of this (hidden) console
$Gui = (-not $Unattended) -and [bool]$AnswerFile
$Interactive = (-not $Unattended) -and ($Gui -or ([Environment]::UserInteractive -and -not [Console]::IsInputRedirected))
$script:Python = $null
$script:Transcript = $false
$script:LogFile = $null
$script:FailText = $null
$script:Mutex = $null
$script:OnFriendLine = $null
$script:Said = ''

try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch {}
$ProgressPreference = 'SilentlyContinue'   # Windows PowerShell's progress bar makes downloads 10x slower
try { [Console]::OutputEncoding = $Utf8 } catch {}

# ------------------------------------------------------------------ events for the setup window
# With -EventFile, everything this window shows also goes to that file, one JSON object per line ("t" says what):
#   log     {text, color}                 a line of output
#   stage   {id, state, text}             id: release prereqs depots mo2 stock downloads install bodyslide verify
#                                         shortcut; state: current, done or failed
#   release {latest, built, notes, installed}
#   ask     {id, kind, ...}               the person is needed. kind: confirm {text, detail}, person {text, items,
#                                         links}, steam {lines, detail}, downloads {items: archive mod size url,
#                                         own_files: this updater knows the answer "folder"; folder: the one it watches},
#                                         pc {checks: id name state text stop link; lines; can_start} (the first page)
#   note    {id, text}                    news for the open question (the Steam check)
#   dl      {id, archive, state}          a Nexus page was opened, or its file arrived (state: opened, done)
#   dlinfo  {id, items: archive state; loading; notes}   what the browser is doing. state: loading, version, incomplete,
#                                         damaged, gone, held (arrived, but it can't be taken yet); every other file is
#                                         as "dl" said. notes: sentences to show
#   dlcopy  {id, state, text}             the person's own files are copied (state: step, end)
#   finish  {code, text, log}             the end, with the exit code below
# With -AnswerFile the window appends {"id": <ask id>, "answer": ...} lines there: confirm: yes/no; person and
# steam: check/stop; downloads: more/all/reopen/open (with "archive")/folder (with "path")/stop; pc: start/check/stop.
# During an update the window can be older than this file: it leaves out events it doesn't know, but nobody would ever
# answer a question it can't show. SKYCOOP_WINDOW_LEVEL says what it can (2: the pc page).
$script:AnswerPos = 0
$script:Answers = New-Object System.Collections.Generic.List[object]   # arrived, and not used yet
$script:AskSeq = 0
$script:WindowPid = 0
if ($env:SKYCOOP_WINDOW_PID) { [void][int]::TryParse($env:SKYCOOP_WINDOW_PID, [ref]$script:WindowPid) }
$script:WindowLevel = 1
if ($env:SKYCOOP_WINDOW_LEVEL) { [void][int]::TryParse($env:SKYCOOP_WINDOW_LEVEL, [ref]$script:WindowLevel) }

function Emit([hashtable]$E) {
    if (-not $EventFile) { return }
    $line = (ConvertTo-Json -InputObject $E -Compress -Depth 6) + "`n"
    for ($i = 0; $i -lt 40; $i++) {
        try { [IO.File]::AppendAllText($EventFile, $line, $Utf8); return } catch { Start-Sleep -Milliseconds 50 }
    }
}

function Set-Stage([string]$Id, [string]$State, [string]$Text = '') { Emit @{ t = 'stage'; id = $Id; state = $State; text = $Text } }

function Read-Answers {
    <# Put the window's answers that arrived since the last call into $script:Answers. They stay there until somebody uses
       them: the person may click more than once while this script is busy. The same click twice counts once. #>
    if (-not $AnswerFile -or -not (Test-Path -LiteralPath $AnswerFile)) { return }
    try {
        $fs = New-Object IO.FileStream($AnswerFile, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]'ReadWrite, Delete')
        try {
            if ($fs.Length -le $script:AnswerPos) { return }
            [void]$fs.Seek($script:AnswerPos, [IO.SeekOrigin]::Begin)
            $buf = New-Object byte[] ([int]($fs.Length - $script:AnswerPos))
            $n = $fs.Read($buf, 0, $buf.Length)
        } finally { $fs.Dispose() }
    } catch { return }
    if ($n -le 0) { return }
    $last = [Array]::LastIndexOf($buf, [byte]10, $n - 1)
    if ($last -lt 0) { return }   # only whole lines
    $script:AnswerPos += $last + 1
    foreach ($l in $Utf8.GetString($buf, 0, $last).Split("`n")) {
        if (-not $l.Trim()) { continue }
        try { $a = $l | ConvertFrom-Json } catch { continue }
        $same = @($script:Answers | Where-Object { $_.id -eq $a.id -and $_.answer -eq $a.answer -and $_.archive -eq $a.archive -and $_.path -eq $a.path })
        if ($same.Count -eq 0) { $script:Answers.Add($a) }
    }
}

function Get-NextAnswer([string]$Id, [string]$Only = '') {
    <# Take the next answer to question $Id, or $null. "stop" goes before the others: nothing else matters then. With
       $Only just that answer is taken, and the others wait. #>
    Read-Answers
    $mine = @($script:Answers | Where-Object { [string]$_.id -eq $Id })
    $a = @($mine | Where-Object { [string]$_.answer -eq 'stop' }) + $mine | Where-Object { -not $Only -or [string]$_.answer -eq $Only } | Select-Object -First 1
    if ($a) { [void]$script:Answers.Remove($a) }
    return $a
}

function New-Question([string]$Kind, [hashtable]$Data) {
    <# Show the person a question in the window. Returns its id, for Wait-Answer. #>
    $script:AskSeq++
    $id = '{0}-{1}' -f $PID, $script:AskSeq   # the process id keeps ids unique when a newer updater takes over
    $Data.t = 'ask'; $Data.kind = $Kind; $Data.id = $id
    Emit $Data
    return $id
}

function Test-WindowGone { return ($script:WindowPid -gt 0 -and -not (Get-Process -Id $script:WindowPid -ErrorAction SilentlyContinue)) }

function Wait-Answer([string]$Id, [double]$Seconds = -1) {
    <# The window's answer to question $Id (an object with .answer), or $null after $Seconds (-1: no limit). #>
    $until = [datetime]::MaxValue
    if ($Seconds -ge 0) { $until = (Get-Date).AddSeconds($Seconds) }
    $n = 0
    while ((Get-Date) -lt $until) {
        $a = Get-NextAnswer $Id
        if ($a) { return $a }
        $n++
        if ($n % 20 -eq 0 -and (Test-WindowGone)) {
            Finish 2 'The setup window was closed. Nothing is lost: open it again to continue.'
        }
        Start-Sleep -Milliseconds 250
    }
    return $null
}

function Open-Url([string]$Url) {
    if ($env:SKYCOOP_NO_BROWSER) { Say "   (testing, SKYCOOP_NO_BROWSER: not opening $Url)" 'DarkGray'; return }   # testing only
    Start-Process $Url
}

# ------------------------------------------------------------------ output
function Say([string]$Text, [string]$Color = 'Gray') { Write-Host $Text -ForegroundColor $Color; Emit @{ t = 'log'; text = $Text; color = $Color } }
function Step([string]$Text) { Write-Host ''; Write-Host "== $Text" -ForegroundColor Cyan; Emit @{ t = 'log'; text = "== $Text"; color = 'Cyan' } }
function Person([string]$Text) { Write-Host ''; Write-Host "YOUR TURN: $Text" -ForegroundColor Yellow; Emit @{ t = 'log'; text = "YOUR TURN: $Text"; color = 'Yellow' } }

function Finish([int]$Code, [string]$Text) {
    if ($Text) {
        $color = 'Yellow'
        if ($Code -eq 0) { $color = 'Green' } elseif ($Code -eq 1) { $color = 'Red' }
        Write-Host ''
        Write-Host $Text -ForegroundColor $color
    }
    $t = $Text; if (-not $t) { $t = $script:FailText }
    Emit @{ t = 'finish'; code = $Code; text = $t; log = $script:LogFile }
    if ($script:Transcript) { try { Stop-Transcript | Out-Null } catch {} }
    if ($Interactive -and -not $NoPause -and -not $Gui) { [void](Read-Host 'Press Enter to close this window') }
    exit $Code
}

function Ask([string]$Question, [string]$Detail = '') {
    # Yes unless the person types n. Without a person (Claude, scripts) the answer is yes: they ran the updater.
    if (-not $Interactive) { return $true }
    if ($Gui) { return ([string](Wait-Answer (New-Question 'confirm' @{ text = $Question; detail = $Detail })).answer -eq 'yes') }
    $a = Read-Host "$Question [Y/n]"
    return -not ($a -match '^\s*n')
}

function Wait-Person([string]$Text) {
    if (-not $Interactive) { Finish 2 'Waiting for the person: do the step above, then run Update again.' }
    [void](Read-Host $Text)
}

function Lock-Folder {
    <# One update at a time per kit folder: the setup window, the launcher and Update.cmd could all start one. #>
    $sha = [Security.Cryptography.SHA256]::Create()
    $key = ([BitConverter]::ToString($sha.ComputeHash($Utf8.GetBytes($Root.TrimEnd('\').ToLowerInvariant())))).Replace('-', '').Substring(0, 16).ToLowerInvariant()
    $sha.Dispose()
    $script:Mutex = New-Object System.Threading.Mutex($false, "Local\SkyrimCoopUpdate_$key")
    $got = $false
    try { $got = $script:Mutex.WaitOne(0) } catch { $got = $true }   # abandoned by an updater that was closed: ours now
    if (-not $got) {
        $script:Mutex.Dispose(); $script:Mutex = $null
        throw 'another update is already running for this folder (in the setup window or another window). Let it finish (or close it), then try again.'
    }
}

function Unlock-Folder {
    if ($script:Mutex) { try { $script:Mutex.ReleaseMutex() } catch {}; $script:Mutex.Dispose(); $script:Mutex = $null }
}

# ------------------------------------------------------------------ files and json
function Read-Json([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return $null }
    return ([IO.File]::ReadAllText($Path, [Text.Encoding]::UTF8) | ConvertFrom-Json)
}

function Write-Json([string]$Path, $Object) {
    $dir = Split-Path -Parent $Path
    if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    [IO.File]::WriteAllText($Path, ($Object | ConvertTo-Json -Depth 8), $Utf8)
}

function Get-Sha256([string]$Path) {
    # .NET directly: Get-FileHash lives in a module that fails to load when PowerShell 7 started this window
    $sha = [Security.Cryptography.SHA256]::Create()
    $fs = [IO.File]::OpenRead($Path)
    try { return ([BitConverter]::ToString($sha.ComputeHash($fs))).Replace('-', '').ToLowerInvariant() }
    finally { $fs.Dispose(); $sha.Dispose() }
}

function Remove-Tree([string]$Path) {
    if (Test-Path -LiteralPath $Path) { Remove-Item -LiteralPath $Path -Recurse -Force }
}

function Get-State {
    $s = Read-Json $StateFile
    $h = @{ release = $null; files = @(); migrations = @{}; updater = $UpdaterVersion }
    if ($s) {
        if ($s.release) { $h.release = [string]$s.release }
        if ($s.files) { $h.files = @($s.files) }
        if ($s.migrations) { foreach ($p in $s.migrations.PSObject.Properties) { $h.migrations[$p.Name] = $p.Value } }
        foreach ($k in 'verified_release', 'identical', 'python', 'shortcut', 'applied', 'started') {
            if ($null -ne $s.$k) { $h[$k] = $s.$k }
        }
    }
    return $h
}

function Save-State { $script:State.updater = $UpdaterVersion; Write-Json $StateFile $script:State }

# ------------------------------------------------------------------ INI helper (for migrations)
function Set-IniValue {
    <# Set [Section] Key=Value in an INI file, keeping its other lines, comments, BOM and line endings. #>
    param([Parameter(Mandatory = $true)][string]$Path, [Parameter(Mandatory = $true)][string]$Section,
          [Parameter(Mandatory = $true)][string]$Key, [Parameter(Mandatory = $true)][AllowEmptyString()][string]$Value)
    $raw = [byte[]]@()
    if (Test-Path -LiteralPath $Path) { $raw = [IO.File]::ReadAllBytes($Path) }
    $bom = $raw.Length -ge 3 -and $raw[0] -eq 0xEF -and $raw[1] -eq 0xBB -and $raw[2] -eq 0xBF
    $skip = 0; if ($bom) { $skip = 3 }
    $text = [Text.Encoding]::UTF8.GetString($raw, $skip, $raw.Length - $skip)
    $nl = "`r`n"; if ($text.Length -gt 0 -and -not $text.Contains("`r`n")) { $nl = "`n" }
    $lines = New-Object System.Collections.Generic.List[string]
    if ($text.Length -gt 0) { foreach ($l in ($text -split "`r?`n")) { $lines.Add($l) } }
    if ($lines.Count -gt 0 -and $lines[$lines.Count - 1] -eq '') { $lines.RemoveAt($lines.Count - 1) }
    $inSection = $false; $sectionAt = -1; $lastInSection = -1; $done = $false
    for ($i = 0; $i -lt $lines.Count; $i++) {
        $t = $lines[$i].Trim()
        if ($t -match '^\[(.+)\]$') {
            $inSection = ($Matches[1].Trim() -ieq $Section)
            if ($inSection) { $sectionAt = $i; $lastInSection = $i }
            continue
        }
        if (-not $inSection) { continue }
        if ($t -ne '') { $lastInSection = $i }
        if ($t -match '^([^=;#]+?)\s*=' -and $Matches[1].Trim() -ieq $Key) { $lines[$i] = "$Key=$Value"; $done = $true; break }
    }
    if (-not $done) {
        if ($sectionAt -ge 0) { $lines.Insert($lastInSection + 1, "$Key=$Value") }
        else { $lines.Add("[$Section]"); $lines.Add("$Key=$Value") }
    }
    $out = $Utf8.GetBytes((($lines.ToArray()) -join $nl) + $nl)
    if ($bom) { $out = [byte[]](0xEF, 0xBB, 0xBF) + $out }
    $dir = Split-Path -Parent $Path
    if ($dir -and -not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    [IO.File]::WriteAllBytes($Path, $out)
}

# ------------------------------------------------------------------ Python and friend.py
function Find-Python {
    $cands = New-Object System.Collections.Generic.List[string]
    if ($script:State -and $script:State.python) { $cands.Add([string]$script:State.python) }
    foreach ($c in 'py', 'python', 'python3') {
        $cmd = Get-Command $c -CommandType Application -ErrorAction SilentlyContinue |
            Where-Object { $_.Source -notlike '*\WindowsApps\*' } | Select-Object -First 1
        if ($cmd) { $cands.Add($cmd.Source) }
    }
    foreach ($pat in "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe", "$env:ProgramFiles\Python3*\python.exe", 'C:\Python3*\python.exe') {
        Get-ChildItem -Path $pat -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | ForEach-Object { $cands.Add($_.FullName) }
    }
    $ErrorActionPreference = 'Continue'
    foreach ($exe in $cands) {
        if (-not (Test-Path -LiteralPath $exe)) { continue }
        $pre = @(); if ((Split-Path -Leaf $exe) -ieq 'py.exe') { $pre = @('-3') }
        try {
            # No quotes inside the code: Windows PowerShell 5.1 mangles quotes in arguments to programs.
            # -X utf8: this script reads UTF-8, and Python alone would print a user folder with an umlaut in another code page.
            $out = & $exe @pre -X utf8 -c 'import sys; print(sys.executable) if sys.version_info >= (3, 10) else None' 2>$null
            if ($LASTEXITCODE -eq 0 -and $out) {
                $p = ([string]($out | Select-Object -Last 1)).Trim()
                if ($p -and (Test-Path -LiteralPath $p)) { return $p }
            }
        } catch {}
    }
    return $null
}

# What winget installs, by the names of friend.py check_prereqs. url: the program's own page or file, for a PC where winget is
# missing or fails. From python.org it is the last 3.12 with an installer: Find-Python knows where that one goes.
$Programs = @{
    'Python 3.12' = @{ id = 'Python.Python.3.12'; why = 'The setup needs Python to look at your PC, so this comes first.'
        url = 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe'; button = 'Get Python'
        how = 'Click "Get Python", start the file that your browser downloads from python.org, and click "Install Now" in it.' }
    '7-Zip' = @{ id = '7zip.7zip'; why = 'It unpacks the mods.'
        url = 'https://www.7-zip.org/'; button = 'Get 7-Zip'
        how = 'Click "Get 7-Zip", then the first "Download" on that page (64-bit x64), and start that file.' }
    'Visual C++ 2015-2022 x64 runtime' = @{ id = 'Microsoft.VCRedist.2015+.x64'; why = 'Some of the mods need it. It comes from Microsoft.'
        url = 'https://aka.ms/vc14/vc_redist.x64.exe'; button = 'Get Visual C++'
        how = 'Click "Get Visual C++" and start the file that your browser downloads.' }
}

function Test-Winget { return [bool](Get-Command winget -ErrorAction SilentlyContinue) }

function Install-WithWinget([string]$What, [switch]$User) {
    if ($env:SKYCOOP_NO_INSTALLS) { throw "$What is missing (SKYCOOP_NO_INSTALLS is set, so nothing is installed)" }
    if (-not (Ask "Install $What now (with winget)?" "$($Programs[$What].why) Windows may ask you to approve the install: click Yes there.")) {
        $t = "$What is needed to go on."
        if (-not $Gui) { $t += ' Run Update again when you want to install it.' }   # the window says itself how to go on
        Finish 2 $t
    }
    Say "installing $What (approve the Windows prompt if one appears) ..."
    $a = @('install', '-e', '--id', $Programs[$What].id, '--accept-package-agreements', '--accept-source-agreements')
    if ($User) { $a += @('--scope', 'user') }
    $ErrorActionPreference = 'Continue'
    & winget @a 2>&1 | ForEach-Object { $l = "$_".Trim(); if ($l -and $l -notmatch '^[\-\\|/ ]+$' -and $l -notmatch '[\u2580-\u259F]') { Say "   $l" } }
    return $LASTEXITCODE
}

function Wait-ByHand([string[]]$Names, [bool]$Again) {
    <# This PC has no winget, or winget couldn't bring these: the person installs them. The caller looks again afterwards. #>
    $from = ($Names | ForEach-Object { "$_ from $($Programs[$_].url)" }) -join ' and '
    Person "the setup can't install this on this PC by itself: $from"
    if (-not $Interactive) { Finish 2 "Waiting for the person: install $from, then run Update again." }
    if (-not $Gui) {
        foreach ($n in $Names) { Open-Url $Programs[$n].url }
        Wait-Person 'Press Enter here when that is done'
        return
    }
    $text = "Please install this: the setup can't do it on this PC."
    if ($Again) { $text = 'It is not there yet. Please install it, then look again.' }
    $id = New-Question 'person' @{ text = $text; links = @($Names | ForEach-Object { @{ label = $Programs[$_].button; url = $Programs[$_].url } })
                                   items = @($Names | ForEach-Object { "${_}: $($Programs[$_].why) $($Programs[$_].how)" }) }
    if ([string](Wait-Answer $id).answer -eq 'stop') { Finish 2 "Stopped for now. This is still missing: $($Names -join ' and ')." }
}

function Ensure-Python {
    $script:Python = Find-Python
    if (-not $script:Python) {
        Step 'Python'
        if (Test-Winget) { [void](Install-WithWinget 'Python 3.12' -User); $script:Python = Find-Python }
        for ($again = $false; -not $script:Python; $again = $true) { Wait-ByHand 'Python 3.12' $again; $script:Python = Find-Python }
    }
    $script:State.python = $script:Python
    Save-State
}

# friend.py arguments always go in as one array (friend 'install', '--previous', $dir): PowerShell would
# read a bare --previous as one of its own parameters.
function Invoke-Friend([string[]]$A) {
    <# Run tools\friend.py, showing its output. Returns the exit code; the last line is in $script:Said. #>
    $ErrorActionPreference = 'Continue'
    $script:Said = ''
    & $script:Python -I -u $FriendPy $A 2>&1 | ForEach-Object {
        $l = "$_"
        Say "   $l"
        if ($l.Trim()) { $script:Said = $l.Trim() }
        if ($script:OnFriendLine) { & $script:OnFriendLine $l }
    }
    return $LASTEXITCODE
}

function Invoke-FriendQuiet([string[]]$A) {
    <# Run friend.py and return its output lines (stdout and stderr) instead of showing them. #>
    $ErrorActionPreference = 'Continue'
    $lines = @(& $script:Python -I -u $FriendPy $A 2>&1 | ForEach-Object { "$_" })
    return , $lines
}

function Invoke-FriendJson([string[]]$A) {
    $ErrorActionPreference = 'Continue'
    $out = & $script:Python -I -u $FriendPy $A 2>$null
    if (-not $out) { return $null }
    try { return (($out -join "`n") | ConvertFrom-Json) } catch { return $null }
}

function Require-Friend([string[]]$A) {
    $code = Invoke-Friend $A
    if ($code -ne 0) { throw "$($script:Said) (tools\friend.py $($A[0]), exit $code; more in the lines above)" }   # its last line says why
}

function Get-Status {
    $s = Invoke-FriendJson @('status', '--json')
    if (-not $s) { [void](Invoke-Friend @('status')); throw 'tools\friend.py status failed (see above)' }
    return $s
}

function Get-Stage($Status, [string]$Name) { return ($Status.stages | Where-Object { $_.stage -eq $Name } | Select-Object -First 1) }

# ------------------------------------------------------------------ release: fetch, verify
function Test-Signature([byte[]]$Data, [byte[]]$Signature, [string]$KeyXml) {
    $rsa = New-Object System.Security.Cryptography.RSACryptoServiceProvider
    try {
        $rsa.PersistKeyInCsp = $false
        $rsa.FromXmlString($KeyXml)
        return $rsa.VerifyData($Data, $Signature, [Security.Cryptography.HashAlgorithmName]::SHA256,
                               [Security.Cryptography.RSASignaturePadding]::Pkcs1)
    } finally { $rsa.Dispose() }
}

function Find-ReleaseRoot([string]$Dir) {
    if (Test-Path -LiteralPath (Join-Path $Dir 'release.json')) { return $Dir }
    $sub = @(Get-ChildItem -LiteralPath $Dir -Directory -Force)
    foreach ($d in $sub) { if (Test-Path -LiteralPath (Join-Path $d.FullName 'release.json')) { return $d.FullName } }
    throw "no release.json in ${Dir}: that is not a release of this kit"
}

function Test-Release([string]$Dir) {
    <# Check the signature on release.json, then that every file is exactly the one the host signed. Returns release.json. #>
    $relFile = Join-Path $Dir 'release.json'
    $sigFile = Join-Path $Dir 'release.sig'
    if (-not (Test-Path -LiteralPath $sigFile)) { throw 'the release has no signature (release.sig): refusing it' }
    $bytes = [IO.File]::ReadAllBytes($relFile)
    $sig = [Convert]::FromBase64String(([IO.File]::ReadAllText($sigFile)).Trim())
    if (Test-Path -LiteralPath $PubKeyFile) {
        $key = [IO.File]::ReadAllText($PubKeyFile)
    } else {
        # First run with no trusted key yet (a kit older than the updater): trust the one that comes with it.
        $key = [IO.File]::ReadAllText((Join-Path $Dir 'kit\update-pubkey.xml'))
        Say 'no key of the makers on this PC yet: trusting the one in this release from now on' 'Yellow'
    }
    if (-not (Test-Signature $bytes $sig $key)) {
        throw 'SIGNATURE CHECK FAILED: this release was not signed by the makers. Nothing was changed. Tell the makers.'
    }
    $rel = [Text.Encoding]::UTF8.GetString($bytes) | ConvertFrom-Json
    $want = @{}
    foreach ($p in $rel.files.PSObject.Properties) { $want[$p.Name] = [string]$p.Value }
    $base = (Resolve-Path -LiteralPath $Dir).ProviderPath.TrimEnd('\')
    $seen = 0
    foreach ($f in Get-ChildItem -LiteralPath $base -Recurse -File -Force) {
        $r = $f.FullName.Substring($base.Length + 1).Replace('\', '/')
        if ($r -eq 'release.json' -or $r -eq 'release.sig' -or $r.StartsWith('.git/')) { continue }
        if (-not $want.ContainsKey($r)) { throw "the release holds a file the makers did not sign: $r" }
        if ((Get-Sha256 $f.FullName) -ne $want[$r]) { throw "a file was changed after the makers signed the release: $r" }
        $seen++
    }
    if ($seen -ne $want.Count) { throw "the release is incomplete: $($want.Count - $seen) signed file(s) are missing" }
    return $rel
}

function Get-SourceUrl {
    if ($env:SKYCOOP_SOURCE_URL) { return $env:SKYCOOP_SOURCE_URL }   # testing only
    $cfg = Read-Json $SourceFile
    if (-not $cfg -or -not $cfg.github) { throw "no update source in ${SourceFile}: get SkyrimCoop-Setup.cmd from the makers again and run it" }
    $branch = 'main'; if ($cfg.branch) { $branch = $cfg.branch }
    return "https://codeload.github.com/$($cfg.github)/zip/refs/heads/$branch"
}

function Get-Release {
    <# Returns @{ dir; rel } for the verified release. #>
    if ($StagedRelease) { return @{ dir = $StagedRelease; rel = (Test-Release $StagedRelease) } }
    $src = $From
    if (-not $src) { $src = Get-SourceUrl }
    $name = 'staging'; if ($Check) { $name = 'check' }   # the launcher's check may run while an update does
    $staging = Join-Path $UpdDir $name
    New-Item -ItemType Directory -Force -Path $UpdDir | Out-Null
    $zip = $null
    if ($src -match '^https?://') {
        $zip = Join-Path $UpdDir "$name.zip"
        Say "downloading $src"
        for ($try = 1; ; $try++) {
            try { Invoke-WebRequest -Uri $src -OutFile $zip -UseBasicParsing -Headers @{ 'User-Agent' = 'SkyrimCoopUpdater' }; break }
            catch { if ($try -ge 3) { throw "could not download the release: $($_.Exception.Message)" }; Start-Sleep -Seconds (3 * $try) }
        }
    } elseif (Test-Path -LiteralPath $src -PathType Container) {
        $dir = Find-ReleaseRoot (Resolve-Path -LiteralPath $src).ProviderPath
        return @{ dir = $dir; rel = (Test-Release $dir) }
    } elseif (Test-Path -LiteralPath $src) {
        $zip = (Resolve-Path -LiteralPath $src).ProviderPath
    } else { throw "not found: $src" }
    Remove-Tree $staging
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::ExtractToDirectory($zip, $staging)
    $dir = Find-ReleaseRoot $staging
    return @{ dir = $dir; rel = (Test-Release $dir) }
}

function Format-Notes([string]$Text) {
    <# "What's new:" stands before the notes in every window, and most notes start with "New:" themselves: say it once. #>
    $t = ($Text -replace "^\s*(what's\s+)?new:\s*", '').Trim()
    if ($t) { $t = $t.Substring(0, 1).ToUpperInvariant() + $t.Substring(1) }
    return $t
}

# ------------------------------------------------------------------ apply the release's files
$NotCopied = @('release.json', 'release.sig', '.gitattributes')

function Get-FirstRunFiles {
    <# Before the updater existed, the kit was a zip extracted here: every file in these folders came from it. #>
    $out = @()
    foreach ($d in 'tools', 'modlist', 'kit', 'research') {
        $p = Join-Path $Root $d
        if (-not (Test-Path -LiteralPath $p)) { continue }
        foreach ($f in Get-ChildItem -LiteralPath $p -Recurse -File -Force) {
            $r = $f.FullName.Substring($Root.TrimEnd('\').Length + 1).Replace('\', '/')
            if ($r -match '__pycache__/|\.pyc$' -or $r -eq 'modlist/root_files.json') { continue }
            $out += $r
        }
    }
    return $out
}

function Sync-Release([string]$Dir, $Rel, [string]$OldKit) {
    <# $OldKit: the kit that was here before this run, by its kit-info.json, or ''. Without one, what lies in these folders isn't
       from an old kit but the person's own: it stays. #>
    $new = @($Rel.files.PSObject.Properties | ForEach-Object { $_.Name } | Where-Object { $NotCopied -notcontains $_ })
    $added = 0; $changed = 0; $removed = 0
    foreach ($r in $new) {
        $dst = Join-Path $Root $r
        $src = Join-Path $Dir $r
        if (Test-Path -LiteralPath $dst) {
            if ((Get-Sha256 $dst) -eq [string]$Rel.files.$r) { continue }
            $changed++
        } else { $added++ }
        $parent = Split-Path -Parent $dst
        if (-not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
        Copy-Item -LiteralPath $src -Destination $dst -Force
    }
    $old = @($script:State.files)
    if (-not $script:State.release -and $old.Count -eq 0 -and $OldKit -and $OldKit -ne [string]$Rel.release) { $old = Get-FirstRunFiles }
    $keep = New-Object 'System.Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase)
    foreach ($r in $new) { [void]$keep.Add($r) }
    foreach ($r in $old) {
        if ($keep.Contains($r)) { continue }
        $p = Join-Path $Root $r
        if (Test-Path -LiteralPath $p -PathType Leaf) { Remove-Item -LiteralPath $p -Force; $removed++; Say "   removed $r" }
        if ($r -like 'kit/profile/*') {   # a profile file the host dropped: drop it from the MO2 profile as well
            $name = $r.Substring(12)
            $pp = Join-Path $Profile_ $name
            if ($name -ine 'SkyrimPrefs.ini' -and (Test-Path -LiteralPath $pp -PathType Leaf)) { Remove-Item -LiteralPath $pp -Force }
        }
        $parent = Split-Path -Parent $p
        while ($parent -and $parent.Length -gt $Root.Length -and (Test-Path -LiteralPath $parent) -and
               -not (Get-ChildItem -LiteralPath $parent -Force | Select-Object -First 1)) {
            Remove-Item -LiteralPath $parent -Force
            $parent = Split-Path -Parent $parent
        }
    }
    $script:State.files = $new
    Say ("   {0} file(s) added, {1} updated, {2} removed" -f $added, $changed, $removed)
}

function Save-Snapshot {
    <# The lists as they were before this release, so friend.py can remove what the host dropped. #>
    Remove-Tree $Snapshot
    New-Item -ItemType Directory -Force -Path $Snapshot | Out-Null
    foreach ($f in 'modlist\install.json', 'modlist\downloads.lock.json', 'kit\kit-info.json') {
        $p = Join-Path $Root $f
        if (Test-Path -LiteralPath $p) { Copy-Item -LiteralPath $p -Destination $Snapshot }
    }
}

# ------------------------------------------------------------------ one-time changes from the host
function Invoke-Migrations([string]$Phase) {
    <# kit\migrations\NNNN-name.ps1 run before the install steps, NNNN-name.after.ps1 after the install.
       Each runs once on this PC (remembered by file name) and gets $Kit with the paths below. #>
    $dir = Join-Path $Root 'kit\migrations'
    if (-not (Test-Path -LiteralPath $dir)) { return }
    $kit = @{
        Root = $Root; MO2 = (Join-Path $Root 'MO2'); Profile = $Profile_; Mods = (Join-Path $Root 'MO2\mods')
        StockGame = (Join-Path $Root 'MO2\Stock Game'); Downloads = (Join-Path $Root 'MO2\downloads')
        # Interactive: a console a person can answer (Read-Host); false under the setup window, which runs this hidden
        Python = $script:Python; Interactive = ($Interactive -and -not $Gui); Desktop = [Environment]::GetFolderPath('Desktop')
    }
    foreach ($m in Get-ChildItem -LiteralPath $dir -Filter '*.ps1' -File | Sort-Object Name) {
        $after = $m.Name -like '*.after.ps1'
        if (($Phase -eq 'after') -ne $after) { continue }
        if ($script:State.migrations.ContainsKey($m.Name)) { continue }
        Step "One-time change from the makers: $($m.BaseName)"
        & $m.FullName -Kit $kit
        $script:State.migrations[$m.Name] = (Get-Date).ToString('s')
        Save-State
    }
}

# ------------------------------------------------------------------ steps that need the person
function Show-FirstPage {
    <# Only on a new PC: what it looks like and what is coming, before anything big starts. The setup window waits for
       Start, once; a console or a script only prints it (Ensure-Prerequisites stops what can't go on). #>
    if ($script:State.started -or $script:State.verified_release) { return }
    $marks = @{ ok = 'ok'; todo = 'please do this'; info = 'good to know' }
    $colors = @{ ok = 'Gray'; todo = 'Yellow'; info = 'White' }
    while ($true) {
        $pc = (Get-Status).pc
        if (-not $pc -or -not $pc.new -or -not $pc.checks) { return }
        Step 'This PC'
        foreach ($c in $pc.checks) { Say "   [$($marks[[string]$c.state])] $($c.name): $($c.text)" $colors[[string]$c.state] }
        Step 'What is coming'
        foreach ($l in $pc.coming.lines) { Say "   - $l" }
        if (-not $Gui -or $script:WindowLevel -lt 2) { return }
        $id = New-Question 'pc' @{ checks = @($pc.checks); lines = @($pc.coming.lines); can_start = [bool]$pc.can_start }
        $a = [string](Wait-Answer $id).answer
        if ($a -eq 'stop') {
            $t = 'Stopped for now. Nothing big has started yet.'
            if ($pc.other_folder) { $t += ' If you want another folder or drive, start SkyrimCoop-Setup.cmd again: it asks you once more.' }
            Finish 2 $t
        }
        if ($a -eq 'start' -and $pc.can_start) { $script:State.started = (Get-Date).ToString('s'); Save-State; Save-Place; return }
    }
}

function Ensure-Prerequisites {
    <# Returns the last friend.py status. #>
    $asked = $false
    for ($round = 1; ; $round++) {
        $s = Get-Status
        $bad = @($s.prereqs | Where-Object { -not $_.ok })
        if ($bad.Count -eq 0) { return $s }
        Step 'Prerequisites'
        $auto = @($bad | Where-Object { $Programs.ContainsKey($_.name) } | ForEach-Object { $_.name })
        $manual = @($bad | Where-Object { -not $Programs.ContainsKey($_.name) })
        if ($auto.Count -gt 0) {   # on a page of their own: the window has two buttons for links
            if ($round -le 2 -and (Test-Winget)) { foreach ($n in $auto) { [void](Install-WithWinget $n) } }
            else { Wait-ByHand $auto $asked; $asked = $true }
            continue
        }
        Person 'these need you (this window cannot do them):'
        foreach ($p in $manual) { Say "   - $($p.name): $($p.detail)" 'Yellow' }
        if ($Gui) {
            $links = @()
            if ($manual | Where-Object { $_.name -eq 'Steam' }) { $links += @{ label = 'Get Steam'; url = 'https://store.steampowered.com/about/' } }
            if ($manual | Where-Object { $_.name -eq 'Skyrim Special Edition (Steam)' }) { $links += @{ label = 'Install Skyrim in Steam'; url = 'steam://install/489830' } }
            if ($s.directx_setup) { $links += @{ label = 'Install DirectX files'; url = [string]$s.directx_setup } }
            $id = New-Question 'person' @{ text = 'These need you: setup cannot do them by itself.'; links = $links
                                           items = @($manual | ForEach-Object { "$($_.name): $($_.detail)" }) }
            if ([string](Wait-Answer $id).answer -eq 'stop') { Finish 2 "Stopped for now. This is still to do: $(($manual | ForEach-Object { $_.name }) -join ', ')." }
            continue
        }
        if ($Interactive) {
            if ($manual | Where-Object { $_.name -eq 'Steam' }) { Open-Url 'https://store.steampowered.com/about/' }
            elseif ($manual | Where-Object { $_.name -eq 'Skyrim Special Edition (Steam)' }) { Open-Url 'steam://install/489830' }
        }
        Wait-Person 'Press Enter here when that is done'
    }
}

function Ensure-Depots($s) {
    <# Returns the last friend.py status. #>
    while ($true) {
        if ((Get-Stage $s 'steam_depots').ok) { return $s }
        Step 'Steam depots'
        Person 'this setup runs the 1.6.1170 game exe, which Steam only hands out through its console.'
        Say '   Steam must be running and signed in to the account that owns Skyrim Special Edition.'
        foreach ($l in $s.depot_lines) { Say "      $l" 'White' }
        if (-not $Interactive) { Finish 2 'Waiting for the person: paste those lines into Steam''s console (steam://open/console), then run Update again.' }
        if ($Gui) {
            # The window has the console and copy buttons; this checks every 30 seconds, or when it says "check".
            $id = New-Question 'steam' @{ lines = @($s.depot_lines); detail = @((Get-Stage $s 'steam_depots').detail) }
            while ($true) {
                $a = Wait-Answer $id 30
                if ($a -and [string]$a.answer -eq 'stop') { Finish 2 'Stopped for now. The two lines for Steam are still to do.' }
                Emit @{ t = 'note'; id = $id; text = 'Checking the Steam files ...' }
                $s = Get-Status
                if ((Get-Stage $s 'steam_depots').ok) { Say '   both Steam depots are here' 'Green'; return $s }
                Emit @{ t = 'note'; id = $id; text = ('Not there yet (checked {0}; checking again every 30 seconds): {1}' -f
                                                       (Get-Date).ToString('h:mm tt'), (@((Get-Stage $s 'steam_depots').detail) -join '; ')) }
            }
        }
        Open-Url 'steam://open/console'
        foreach ($l in $s.depot_lines) {
            try { Set-Clipboard -Value $l } catch {}
            Say ''
            Say "Copied to the clipboard: $l" 'White'
            [void](Read-Host "In Steam's console, paste it (Ctrl+V) and press Enter. When Steam says 'Depot download complete', press Enter here")
        }
        $s = Get-Status
    }
}

function Format-Size([double]$Bytes) {   # 1 GB is 1000 MB, as in friend.py and on the first page
    if ($Bytes -ge 1e9) { return '{0:N2} GB' -f ($Bytes / 1e9) }
    if ($Bytes -ge 1e6) { return '{0:N1} MB' -f ($Bytes / 1e6) }
    return '{0:N0} KB' -f [Math]::Max([double]1, $Bytes / 1e3)
}

function Get-Missing {
    $m = Invoke-FriendJson @('downloads', '--json')
    if ($null -eq $m) { return @() }
    return @($m)
}

function Invoke-Adopt([double]$Since = 0) {
    <# Pick up finished downloads. Returns what friend.py saw (its cmd_adopt), or $null when that failed. #>
    $a = @('adopt', '--json'); if ($DownloadsDir) { $a += @('--from', $DownloadsDir) }
    if ($Since -gt 0) { $a += @('--since', [string][long]$Since) }
    $r = Invoke-FriendJson $a
    if ($r) { foreach ($n in @($r.placed)) { Say "   got $n" 'Green' } }
    return $r
}

# How many pages and downloads at a time. The next page opens as soon as a download has started, so there are always a few
# pages to click on. A free account gets 1.5 to 3 MB/s for all its downloads together: more at once is not faster, each one
# only takes longer and is more likely to break off. Browsers also keep at most six connections to one server, so a seventh
# download would just stand still.
$PagesToClick = 4
$MaxLoading = 6
$QuietSeconds = 180   # so long nothing may happen before the person hears about it
$HeldSeconds = 30     # so long another program may have a finished file open (the browser itself, a virus scan)
if ($env:SKYCOOP_QUIET_SECONDS) { $QuietSeconds = [int]$env:SKYCOOP_QUIET_SECONDS; $HeldSeconds = [Math]::Min($HeldSeconds, $QuietSeconds) }   # testing only

function New-DownloadRun($Miss) {
    <# Everything the download step remembers between two looks. opened: archive -> when its page was opened. #>
    return @{ all = @($Miss); miss = @($Miss); opened = @{}; done = @{}; pages = $PagesToClick; most = $MaxLoading; report = $null
              since = [DateTimeOffset]::UtcNow.AddHours(-12).ToUnixTimeSeconds(); parts = @{}; moved = (Get-Date); asked = @{}
              nexus = @{}; own = ''; ownAt = (Get-Date); sent = ''; held = @{} }
}

function Update-Downloads($D, [string]$Id) {
    <# Pick up what is finished, and see what the browser is doing. #>
    $r = Invoke-Adopt $D.since
    if (-not $r) { return }
    $now = Get-Date
    $parts = @{}
    foreach ($p in @($r.arriving)) {
        $old = $D.parts[[string]$p.file]
        $at = $now
        $size = "$($p.bytes) $($p.changed)"   # a browser may take the full size at once: then only the time moves on
        if ($old -and $old.size -eq $size) { $at = $old.at }
        elseif (-not $old -and -not $D.report) { $at = [datetime]::MinValue }   # lay there before: counts when it grows
        else { $D.moved = $now }
        $parts[[string]$p.file] = @{ size = $size; at = $at; archive = [string]$p.archive }
    }
    $D.parts = $parts
    $held = @{}   # archive -> since when it lies there complete and can't be taken
    foreach ($n in @($r.held)) {
        if (-not $n) { continue }
        if ($D.held.ContainsKey($n)) { $held[$n] = $D.held[$n] } else { $held[$n] = $now; $D.moved = $now }
    }
    $D.held = $held
    $D.report = $r
    $left = @{}
    foreach ($n in @($r.missing)) { $left[[string]$n] = $true }
    foreach ($x in $D.all) {
        if ($left.ContainsKey($x.archive) -or $D.done.ContainsKey($x.archive)) { continue }
        $D.done[$x.archive] = $true
        $D.moved = $now
        if ($Id) { Emit @{ t = 'dl'; id = $Id; archive = $x.archive; state = 'done' } }
    }
    $D.miss = @($D.all | Where-Object { $left.ContainsKey($_.archive) })
}

function Get-Loading($D) {
    <# The downloads that are really running: names (archive -> true) and how many can't be told apart (other). #>
    $names = @{}; $other = 0
    foreach ($p in $D.parts.Values) {
        if (((Get-Date) - $p.at).TotalSeconds -ge $QuietSeconds) { continue }
        if ($p.archive) { $names[$p.archive] = $true } else { $other++ }
    }
    return @{ names = $names; other = $other; all = $names.Count + $other }
}

function Get-WaitingPages($D) {
    <# Open pages that nobody has clicked on yet, as far as this can tell. #>
    $l = Get-Loading $D
    return @($D.miss | Where-Object { $D.opened.ContainsKey($_.archive) -and -not $l.names.ContainsKey($_.archive) -and
        -not $D.held.ContainsKey($_.archive) -and $D.nexus[$_.archive] -ne 'gone' })
}

function Open-Page($D, $X, [string]$Id) {
    Open-Url $X.url
    if ($Id -and -not $D.opened.ContainsKey($X.archive)) { Emit @{ t = 'dl'; id = $Id; archive = $X.archive; state = 'opened' } }
    $D.opened[$X.archive] = Get-Date
    $D.moved = Get-Date
}

function Open-NextPages($D, [string]$Id) {
    if ($D.report -and $D.report.full) { return }   # first there has to be room for what is here
    $l = Get-Loading $D
    $idle = [Math]::Max(0, @(Get-WaitingPages $D).Count - $l.other)
    $n = [Math]::Min($D.pages - $idle, $D.most - $idle - $l.all)
    if ($n -le 0) { return }
    foreach ($x in @($D.miss | Where-Object { -not $D.opened.ContainsKey($_.archive) -and -not $l.names.ContainsKey($_.archive) -and
        -not $D.held.ContainsKey($_.archive) } | Select-Object -First $n)) {
        Open-Page $D $x $Id
    }
}

function Add-MorePages($D) {
    <# The person asked for more: from now on that many. #>
    $l = Get-Loading $D
    $idle = [Math]::Max(0, @(Get-WaitingPages $D).Count - $l.other)
    $D.pages = $idle + 4
    $D.most = $idle + $l.all + 4
}

function Join-Names($List) {
    $n = @($List | ForEach-Object { $_.mod } | Select-Object -Unique)
    $t = ($n | Select-Object -First 3) -join ', '
    if ($n.Count -gt 3) { $t += " and $($n.Count - 3) more" }
    return $t
}

function Get-DownloadNotes($D) {
    <# Sentences for the person about anything that would otherwise be a silent wait. The most important ones first. #>
    $now = Get-Date
    $again = 'Press R to open its page again'; if ($Gui) { $again = 'Double-click it in the list to open its page again' }
    $notes = @()
    if ($D.own -and ($now - $D.ownAt).TotalMinutes -lt 5) { $notes += $D.own }
    if ($D.report -and $D.report.full) { $notes += "There is no room left on $($D.report.drive). Make some, then it goes on by itself. What you have downloaded is fine: leave it there." }
    else {
        $busy = @($D.miss | Where-Object { $D.held.ContainsKey($_.archive) -and ($now - $D.held[$_.archive]).TotalSeconds -ge $HeldSeconds })
        if ($busy.Count -gt 0) { $notes += "Downloaded, but another program still has it open: $(Join-Names $busy). It goes on by itself when that is done. If it takes long, close the program that uses it." }
    }
    $gone = @($D.miss | Where-Object { $D.nexus[$_.archive] -eq 'gone' })
    if ($gone.Count -gt 0) { $notes += "No longer on Nexus: $(Join-Names $gone). Please tell the makers. The other files can still come." }
    $l = Get-Loading $D
    $wrong = @(Get-WrongFiles $D)
    foreach ($w in ($wrong | Select-Object -First 2)) {
        $x = @($D.all | Where-Object { $_.archive -eq $w.archive })[0]
        if ($w.why -eq 'version') { $notes += "$($w.mod): `"$($w.file)`" is another version. $again; it leads to the right file." }
        elseif ($w.why -eq 'incomplete') { $notes += "$($w.mod): the download stopped too early ($(Format-Size $w.bytes) of $(Format-Size $x.size)). $again and download it once more." }
        else { $notes += "$($w.mod): the file arrived damaged. $again and download it once more." }
    }
    if ($wrong.Count -gt 2) { $notes += "The same with $($wrong.Count - 2) more file(s)." }
    $minutes = [int][Math]::Floor(($now - $D.moved).TotalMinutes)
    $quiet = ($now - $D.moved).TotalSeconds -ge $QuietSeconds
    $known = @{}; foreach ($w in $wrong) { $known[$w.archive] = $true }
    $waiting = @(Get-WaitingPages $D | Where-Object { -not $known.ContainsKey($_.archive) })
    $long = @($waiting | Where-Object { ($now - $D.opened[$_.archive]).TotalSeconds -ge $QuietSeconds -and -not $D.report.full })
    $stuck = @($D.parts.Values | Where-Object { $_.archive -and -not $l.names.ContainsKey($_.archive) } | ForEach-Object { $_.archive })
    $stuck = @($D.miss | Where-Object { $stuck -contains $_.archive })
    if ($stuck.Count -gt 0) { $notes += "Standing still in your browser: $(Join-Names $stuck). Open its download list (Ctrl+J) and click Resume or Retry." }
    if ($long.Count -gt 0 -and $quiet -and $l.all -eq 0) {
        $pages = "open pages: $(Join-Names $long). If a page is closed, press R."; $own = 'F'
        if ($Gui) { $pages = 'open pages; if one is closed, click Reopen pages.'; $own = '"I already have the files"' }   # the list says which are open
        $time = "$minutes minutes"; if ($minutes -le 1) { $time = 'a minute' }
        $notes += "Nothing has arrived in $($D.report.folder) for $time. Click `"Slow download`" on the $pages " +
            "If your browser saves somewhere else, make it save to that folder, and get what you have already with $own."
    } elseif ($long.Count -gt 0) { $notes += "Still waiting for your click: $(Join-Names $long)." }
    $kept = @($long | Where-Object { $D.nexus[$_.archive] -eq 'archived' })
    if ($kept.Count -gt 0) { $notes += "Put into the archive by its author: $(Join-Names $kept). If the page shows no download, please tell the makers." }
    $adult = @($waiting | Where-Object { $_.adult })
    if ($adult.Count -gt 0) { $notes += "Marked as adult on Nexus: $(Join-Names $adult). If the page shows no download, allow adult content in your Nexus settings (Content blocking) and open it again." }
    return , $notes
}

function Get-WrongFiles($D) {
    <# Files in Downloads that are meant for a missing one but aren't it. One per missing file, and not while it is loading
       again; another version counts only when its page was opened here. #>
    if (-not $D.report) { return }
    $l = Get-Loading $D
    $seen = @{}
    foreach ($w in @($D.report.wrong)) {
        if (-not $w -or $seen.ContainsKey($w.archive) -or $l.names.ContainsKey($w.archive) -or $D.held.ContainsKey($w.archive)) { continue }
        if ($w.why -eq 'version' -and -not $D.opened.ContainsKey($w.archive)) { continue }
        $seen[$w.archive] = $true
        $w
    }
}

function Find-GonePages($D) {
    <# A page that brings nothing for long: does Nexus still have the file? Asked once, and again after a quarter of an hour. #>
    $now = Get-Date
    $ask = @(Get-WaitingPages $D | Where-Object { $_.file -and ($now - $D.opened[$_.archive]).TotalSeconds -ge $QuietSeconds -and
        (-not $D.asked.ContainsKey($_.archive) -or ($now - $D.asked[$_.archive]).TotalMinutes -ge 15) } | Select-Object -First 50)
    if ($ask.Count -eq 0) { return }
    $r = Invoke-FriendJson @('pages', '--files', (($ask | ForEach-Object { [string]$_.file }) -join ','))
    foreach ($x in $ask) {
        $D.asked[$x.archive] = $now
        $n = [string]$x.file
        if ($r -and $r.$n) { $D.nexus[$x.archive] = [string]$r.$n }
    }
}

function Send-DownloadInfo($D, [string]$Id) {
    <# The notes and what the browser is doing, when either changed. In a console the notes are printed. #>
    $notes = Get-DownloadNotes $D
    $l = Get-Loading $D
    $items = @()
    foreach ($n in $l.names.Keys) { $items += @{ archive = $n; state = 'loading' } }
    foreach ($w in @(Get-WrongFiles $D)) { if ($w) { $items += @{ archive = [string]$w.archive; state = [string]$w.why } } }
    foreach ($x in $D.miss) {
        if ($D.held.ContainsKey($x.archive)) { $items += @{ archive = $x.archive; state = 'held' } }
        elseif ($D.nexus[$x.archive] -eq 'gone') { $items += @{ archive = $x.archive; state = 'gone' } }
    }
    $key = (@($notes) + @($items | ForEach-Object { "$($_.archive)=$($_.state)" } | Sort-Object) + $l.all) -join '|'
    if ($key -eq $D.sent) { return }
    $D.sent = $key
    if ($Id) { Emit @{ t = 'dlinfo'; id = $Id; items = @($items); loading = $l.all; notes = @($notes) } }
    else { foreach ($t in $notes) { Say "   $t" 'Yellow' } }
}

function Copy-OwnFiles($D, [string]$Path, [string]$Id) {
    <# The person has the files already: friend.py own-files copies those that match and leaves the folder as it is. Stop, and
       closing the window, work in the middle of a big file too. #>
    Say "   looking for your own files in $Path"
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $script:Python
    $psi.Arguments = '-I -u "{0}" own-files --json --from "{1}"' -f $FriendPy, ($Path -replace '(\\+)$', '$1$1')   # E:\ would swallow the quote
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = $Utf8
    $p = [System.Diagnostics.Process]::Start($psi)
    $errors = $p.StandardError.ReadToEndAsync()
    $next = $p.StandardOutput.ReadLineAsync()
    $end = ''; $n = 0
    while ($true) {
        if ($next.Wait(250)) {
            $line = $next.Result
            if ($null -eq $line) { break }
            $next = $p.StandardOutput.ReadLineAsync()
            $e = $null; try { $e = $line | ConvertFrom-Json } catch {}
            if (-not $e) { continue }
            if ($e.t -eq 'copied') { Say "   $($e.text)" 'Green'; if ($Id) { $D.done[[string]$e.archive] = $true; Emit @{ t = 'dl'; id = $Id; archive = $e.archive; state = 'done' } } }
            elseif ($e.t -eq 'result') { $end = [string]$e.text }
            elseif ($Id) { Emit @{ t = 'dlcopy'; id = $Id; state = 'step'; text = [string]$e.text } }
            else { Say "   $($e.text)" }
        }
        $stop = $false
        if ($Id) { $stop = [bool](Get-NextAnswer $Id 'stop') }   # other clicks wait until the copying is done
        $n++
        if (-not $stop -and $n % 20 -eq 0) { $stop = Test-WindowGone }
        if ($stop) {
            try { $p.Kill(); [void]$p.WaitForExit(5000) } catch {}
            Finish 2 'Stopped for now. The files that are copied completely are kept.'
        }
    }
    $p.WaitForExit()
    if (-not $end) {
        Say ([string]$errors.Result) 'DarkGray'
        $end = 'Looking through that folder did not work. Please try it again, or download the files.'
    }
    Say "   $end" 'White'
    $D.own = "Your own files: $end"
    $D.ownAt = $D.moved = Get-Date
    if ($Id) { Emit @{ t = 'dlcopy'; id = $Id; state = 'end'; text = $end } }
}

function Wait-Downloads($Miss) {
    <# The setup window's version of the loop in Ensure-Downloads: the same pages and the same pickup, with the window's
       buttons instead of keys, and events for each page opened, each file that arrives and everything that needs a word. #>
    $d = New-DownloadRun $Miss
    Update-Downloads $d ''
    $id = New-Question 'downloads' @{ own_files = $true; folder = [string]$d.report.folder; items = @($d.all | ForEach-Object { @{ archive = $_.archive; mod = $_.mod; size = $_.size; url = $_.url } }) }
    while ($true) {
        Open-NextPages $d $id
        Send-DownloadInfo $d $id
        $a = Wait-Answer $id 8
        if ($a) {
            switch ([string]$a.answer) {
                'stop' { Finish 2 'Stopped for now. Finished downloads are kept.' }
                'more' { Add-MorePages $d }
                'all' { $d.pages = 100000; $d.most = 200000 }
                'reopen' { foreach ($x in @(Get-WaitingPages $d)) { Open-Page $d $x $id } }
                'open' {
                    $x = @($d.miss | Where-Object { $_.archive -eq [string]$a.archive }) | Select-Object -First 1
                    if ($x) { Open-Page $d $x $id }
                }
                'folder' { Copy-OwnFiles $d ([string]$a.path) $id }
            }
        }
        Update-Downloads $d $id
        if ($d.miss.Count -eq 0) { Say '   all downloads are here' 'Green'; return }
        Find-GonePages $d
    }
}

function Ensure-Downloads {
    # @() around every call: Windows PowerShell 5.1 turns a one-item list into a bare object with no .Count
    $miss = @(Get-Missing)
    if ($miss.Count -eq 0) { return }
    Step 'Downloads'
    $seen = Invoke-Adopt   # what the person has already isn't fetched again
    $miss = @(Get-Missing)
    if ($miss | Where-Object { $_.source -eq 'direct' -or $_.github }) { [void](Invoke-Friend @('fetch-direct')); $miss = @(Get-Missing) }
    if ($miss.Count -eq 0) { return }
    $total = Format-Size ($miss | Measure-Object -Property size -Sum).Sum
    Person ("{0} mod file(s) ({1}) have to come from Nexus Mods, and Nexus only lets a person start them." -f $miss.Count, $total)
    Say '   1. Sign in at nexusmods.com in your browser (a free account works).'
    Say '   2. On each page this window opens, click "Slow download" (or "Fast download" with Premium).'
    Say '      Files over 500 MB: pick "Standard download" in the pop-up. If it offers the Nexus app or Vortex, pick the plain browser download.'
    Say '      If a pop-up lists required mods, just continue to the download.'
    Say "   3. Leave the files in your Downloads folder$(if ($seen.folder) { " ($($seen.folder))" })."
    Say '      The next page opens as soon as a download has started, and each finished file is picked up by itself.'
    foreach ($x in $miss) { Say ("      {0,-40} {1,10}  {2}" -f $x.mod, (Format-Size $x.size), $x.url) }
    if (-not $Interactive) {
        $d = New-DownloadRun $miss
        Update-Downloads $d ''
        Send-DownloadInfo $d ''
        Finish 2 'Waiting for the person: download the files above, then run Update again.'
    }
    if ($Gui) { Wait-Downloads $miss; return }
    Say ''
    Say 'Keys: [N] open the next page now   [A] open all remaining pages   [R] reopen pages still waiting   [Q] stop for now' 'White'
    Say '      [F] I already have the files: copy them from a folder or stick (for your own files only: the mods'' authors don''t allow passing them on)' 'White'
    $d = New-DownloadRun $miss
    Update-Downloads $d ''
    while ($true) {
        Open-NextPages $d ''
        Say ("   {0} file(s) still to come; {1} page(s) open and waiting, {2} download(s) running" -f $d.miss.Count, @(Get-WaitingPages $d).Count, (Get-Loading $d).all)
        Send-DownloadInfo $d ''
        $deadline = (Get-Date).AddSeconds(15)
        while ((Get-Date) -lt $deadline) {
            if ([Console]::KeyAvailable) {
                $k = [Console]::ReadKey($true).Key
                if ($k -eq 'Q') { Finish 2 'Stopped. Finished files are kept: run Update again to continue where you left off.' }
                if ($k -eq 'N') { $d.pages++; $d.most++; break }
                if ($k -eq 'A') { $d.pages = 100000; $d.most = 200000; break }
                if ($k -eq 'R') { foreach ($x in @(Get-WaitingPages $d)) { Open-Page $d $x '' }; break }
                if ($k -eq 'F') {
                    $dir = (Read-Host 'Folder or stick with your files, for example E:\Skyrim (Enter: go back)').Trim().Trim('"')
                    if ($dir) { Copy-OwnFiles $d $dir '' }
                    break
                }
            }
            Start-Sleep -Milliseconds 250
        }
        Update-Downloads $d ''
        if ($d.miss.Count -eq 0) { Say '   all downloads are here' 'Green'; return }
        Find-GonePages $d
    }
}

# ------------------------------------------------------------------ desktop shortcut
function Get-LauncherIcon {
    # The Skyrim Together dragon, as on the host's launcher; the Skyrim icon until that mod is installed
    foreach ($f in 'MO2\mods\Skyrim Together Reborn\SkyrimTogetherReborn\SkyrimTogether.exe', 'MO2\Stock Game\SkyrimSE.exe', 'MO2\ModOrganizer.exe') {
        $p = Join-Path $Root $f
        if (Test-Path -LiteralPath $p) { return $p }
    }
    return $null
}

function Test-Started([string]$Dir) {   # as in tools\setup.ps1
    if (Test-Path -LiteralPath (Join-Path $Dir 'MO2')) { return $true }
    try { $s = Read-Json (Join-Path $Dir '.work\update-state.json') } catch { return $false }
    return [bool]($s.started -or $s.verified_release)
}

function Save-Place {
    <# So SkyrimCoop-Setup.cmd finds this folder again, also after a stop in the middle. It goes on here without asking only
       when something was started here (setup.ps1 Test-Started): before that, the folder is just what its question suggests.
       A folder where something was started stays noted until something is started in another one. #>
    try {
        $noted = ''
        try { $noted = [string](Get-ItemProperty -LiteralPath $RegKey -ErrorAction Stop).InstallDir } catch {}
        if ($noted -and $noted -ne $Root -and -not (Test-Started $Root) -and (Test-Path -LiteralPath $noted) -and (Test-Started $noted)) { return }
        if (-not (Test-Path -LiteralPath $RegKey)) { New-Item -Path $RegKey -Force | Out-Null }
        Set-ItemProperty -LiteralPath $RegKey -Name 'InstallDir' -Value $Root
    } catch {}
}

function Ensure-Shortcut {
    <# Made once: if the person deletes it, it stays deleted. If it is there but its launcher is gone, the install folder was
       moved: then it is written again, for this folder. One that works, or leads to something else, stays as it is. #>
    $what = 'made'
    try {
        $file = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Skyrim Co-op.lnk'
        if ($script:State.shortcut -and -not (Test-Path -LiteralPath $file)) { return }
        $ws = New-Object -ComObject WScript.Shell
        $lnk = $ws.CreateShortcut($file)
        if ($script:State.shortcut) {
            if ($lnk.Arguments -notmatch '-File "([^"]+\\tools\\launcher\.ps1)"' -or [IO.File]::Exists($Matches[1])) { return }
            $what = 'this folder was moved: corrected'
        }
        $lnk.TargetPath = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
        $lnk.Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$(Join-Path $Root 'tools\launcher.ps1')`""
        $lnk.WorkingDirectory = $Root
        $icon = Get-LauncherIcon
        if ($icon) { $lnk.IconLocation = "$icon,0" }
        $lnk.Description = 'Play, update and check the Skyrim co-op setup'
        $lnk.Save()
        $script:State.shortcut = $true
        Save-State
        Say "   $what the 'Skyrim Co-op' shortcut on your desktop" 'Green'
    } catch { Say "   could not make the desktop shortcut ($($_.Exception.Message)); use Launcher.cmd in $Root" 'Yellow' }
}

# ------------------------------------------------------------------ main
try {
    New-Item -ItemType Directory -Force -Path (Join-Path $Work 'update-logs') | Out-Null
    if (-not $Check) {
        try {
            $script:LogFile = Join-Path $Work ("update-logs\update-{0}.log" -f (Get-Date -Format 'yyyyMMdd-HHmmss'))
            Start-Transcript -Path $script:LogFile | Out-Null
            $script:Transcript = $true
        } catch {}
    }
    $script:State = Get-State
    $info = Read-Json (Join-Path $Root 'kit\kit-info.json')
    $installed = $script:State.release
    if (-not $installed -and $info) { $installed = [string]$info.kit_id }

    if (-not $Check) {
        Say ''
        Say 'Skyrim co-op: install and update' 'White'
        Say "folder: $Root"
        Set-Stage 'release' 'current' 'Getting the latest release'
        Lock-Folder
        # Nothing of the kit was ever installed here, so this MO2 is the person's own. A new setup file never comes to such a
        # folder (setup.ps1 Get-Place); an older one does, and the steps below would take that Mod Organizer over.
        if (-not $script:State.release -and -not $info -and (Test-Path -LiteralPath (Join-Path $Root 'MO2'))) {
            Finish 1 ("There is a Mod Organizer of your own in $Root (the folder MO2), so nothing was installed. Your SkyrimCoop-Setup.cmd is " +
                      'an older one. Please download the new one from the makers'' page and start it: it uses a folder of its own.')
        }
        Step 'Getting the latest release'
    }
    try { $r = Get-Release }
    catch {
        if ($Check) { Write-Json $CheckFile @{ checked = (Get-Date).ToString('s'); error = $_.Exception.Message; installed = $installed }; exit 1 }
        throw
    }
    $rel = $r.rel
    $latest = [string]$rel.release
    $news = Format-Notes ([string]$rel.notes)

    if ($Check) {
        # Release names start with their date and time. GitHub can serve the last release for some minutes after a new one is out:
        # a PC that has the new one isn't told that the old one is an update.
        $named = '^\d{8}-\d{4}-'
        $older = $latest -match $named -and $installed -match $named -and [string]::CompareOrdinal($latest, 0, $installed, 0, 13) -lt 0
        $avail = $latest -ne $installed -and -not $older
        Write-Json $CheckFile @{ checked = (Get-Date).ToString('s'); latest = $latest; latest_built = $rel.built
                                notes = $news; installed = $installed; available = $avail; error = $null }
        if ($avail) { Write-Host "Update available: $latest (this PC has $installed)"; exit 3 }
        Write-Host "Up to date: $latest"
        exit 0
    }
    Say "   release $latest, built $($rel.built), signature OK" 'Green'
    if ($news -and $latest -ne $installed) { Say "   what's new: $news" 'White' }
    Emit @{ t = 'release'; latest = $latest; built = [string]$rel.built; notes = $news; installed = [string]$installed }

    # A newer updater comes first: install it and hand this run over to it.
    $newUpdater = Join-Path $r.dir 'tools\update.ps1'
    if (-not $StagedRelease -and (Test-Path -LiteralPath $newUpdater) -and (Get-Sha256 $newUpdater) -ne (Get-Sha256 $PSCommandPath)) {
        Say '   this release has a newer updater: switching to it'
        Copy-Item -LiteralPath $newUpdater -Destination $PSCommandPath -Force
        $cmdNew = Join-Path $r.dir 'Update.cmd'
        if (Test-Path -LiteralPath $cmdNew) { Copy-Item -LiteralPath $cmdNew -Destination (Join-Path $Root 'Update.cmd') -Force }
        $pass = @('-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $PSCommandPath, '-StagedRelease', $r.dir)
        if ($Force) { $pass += '-Force' }
        if ($NoPause) { $pass += '-NoPause' }
        if ($Unattended) { $pass += '-Unattended' }
        if ($DownloadsDir) { $pass += @('-DownloadsDir', $DownloadsDir) }
        if ($EventFile) { $pass += @('-EventFile', $EventFile) }
        if ($AnswerFile) { $pass += @('-AnswerFile', $AnswerFile) }
        if ($script:Transcript) { try { Stop-Transcript | Out-Null } catch {}; $script:Transcript = $false }
        Unlock-Folder   # the new updater takes the lock
        & (Get-Process -Id $PID).Path @pass
        exit $LASTEXITCODE
    }

    Step 'Updating the kit files'
    if ($latest -ne $script:State.release) { Save-Snapshot }
    elseif (-not $Force) { Say '   this release is already applied: checking that everything is in place' }
    $oldKit = ''; if ($info) { $oldKit = [string]$info.kit_id }
    Sync-Release $r.dir $rel $oldKit
    $script:State.release = $latest
    $script:State.applied = (Get-Date).ToString('s')
    Save-State
    Save-Place
    Set-Stage 'release' 'done' "release $latest"

    Set-Stage 'prereqs' 'current' 'Checking Python, 7-Zip and Visual C++'
    Ensure-Python
    Say "   Python: $($script:Python)"
    Show-FirstPage
    Invoke-Migrations 'before'
    $s = Ensure-Prerequisites
    Set-Stage 'prereqs' 'done'
    Set-Stage 'depots' 'current' "Checking the game files from Steam"
    $s = Ensure-Depots $s
    Set-Stage 'depots' 'done'
    Set-Stage 'mo2' 'current' 'Mod Organizer 2.5.2'
    if (-not (Get-Stage $s 'mo2').ok) { Step 'Mod Organizer'; Require-Friend @('mo2') }
    Set-Stage 'mo2' 'done'
    Set-Stage 'stock' 'current' 'A private copy of the game'
    if (-not (Get-Stage $s 'stock_game').ok) { Step 'Stock Game (a private copy of the game)'; Require-Friend @('stock-game') }
    Set-Stage 'stock' 'done'
    Set-Stage 'downloads' 'current' 'Mod downloads'
    Ensure-Downloads
    Set-Stage 'downloads' 'done'
    Set-Stage 'install' 'current' 'Installing the mods'
    $prev = @(); if (Test-Path -LiteralPath $Snapshot) { $prev = @('--previous', $Snapshot) }
    Step 'Removing what the makers dropped'
    Require-Friend (@('prune') + $prev)
    Step 'Installing'
    # friend.py install rebuilds the BodySlide meshes near its end: show that as its own step
    $script:BodySlideSeen = $false
    $script:OnFriendLine = { param($l) if (-not $script:BodySlideSeen -and $l -match 'BodySlide body meshes') {
        $script:BodySlideSeen = $true; Set-Stage 'install' 'done'; Set-Stage 'bodyslide' 'current' 'BodySlide body meshes' } }
    Require-Friend (@('install') + $prev)
    $script:OnFriendLine = $null
    Invoke-Migrations 'after'
    Set-Stage 'install' 'done'
    Set-Stage 'bodyslide' 'done'
    Set-Stage 'verify' 'current' 'Checking this PC against the release'
    Step 'Checking this PC against the release'
    $code = Invoke-Friend @('verify')
    $script:State.verified_release = $latest
    $script:State.identical = ($code -eq 0)
    Save-State
    if ($code -eq 0) { Set-Stage 'verify' 'done' } else { Set-Stage 'verify' 'failed' 'differences from the release' }
    Set-Stage 'shortcut' 'current' 'Desktop shortcut'
    Ensure-Shortcut
    Set-Stage 'shortcut' 'done'
    if ($code -eq 0) {
        Finish 0 "All done: this PC matches the makers' release ($latest). Play from the 'Skyrim Co-op' shortcut."
    }
    Finish 1 "This PC does not match the makers' release yet. Send the makers .work\update-logs (newest file) and my-fingerprint.json."
} catch {
    $script:FailText = "FAILED: $($_.Exception.Message)"
    Say ''
    Say $script:FailText 'Red'
    if ($_.InvocationInfo) { Say "   at line $($_.InvocationInfo.ScriptLineNumber): $($_.InvocationInfo.Line.Trim())" 'DarkGray' }
    Say 'Nothing is lost: fix what it says (or send the makers the newest file in .work\update-logs) and try again.'
    Finish 1 ''
}
