<#
Skyrim co-op kit: one-click installer and rolling updater for the second player's PC.

  Update.cmd                           install or update everything, then prove this PC matches the host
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
     Stock Game, mod downloads (it opens each Nexus page for you), removals, install, verify

Exit codes: 0 = identical to the host, 1 = failed, 2 = waiting for the person (Steam, Nexus), 3 = update available (-Check)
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
#                                         links}, steam {lines, detail}, downloads {items: archive mod size url}
#   note    {id, text}                    news for the open question (the Steam check)
#   dl      {id, archive, state}          a Nexus page was opened, or its file arrived (state: opened, done)
#   finish  {code, text, log}             the end, with the exit code below
# With -AnswerFile the window appends {"id": <ask id>, "answer": ...} lines there: confirm: yes/no; person and
# steam: check/stop; downloads: more/all/reopen/open (with "archive")/stop.
$script:AnswerPos = 0
$script:AskSeq = 0
$script:WindowPid = 0
if ($env:SKYCOOP_WINDOW_PID) { [void][int]::TryParse($env:SKYCOOP_WINDOW_PID, [ref]$script:WindowPid) }

function Emit([hashtable]$E) {
    if (-not $EventFile) { return }
    $line = (ConvertTo-Json -InputObject $E -Compress -Depth 6) + "`n"
    for ($i = 0; $i -lt 40; $i++) {
        try { [IO.File]::AppendAllText($EventFile, $line, $Utf8); return } catch { Start-Sleep -Milliseconds 50 }
    }
}

function Set-Stage([string]$Id, [string]$State, [string]$Text = '') { Emit @{ t = 'stage'; id = $Id; state = $State; text = $Text } }

function Read-Answers {
    <# The window's answers that arrived since the last call. #>
    $out = New-Object System.Collections.Generic.List[object]
    if (-not $AnswerFile -or -not (Test-Path -LiteralPath $AnswerFile)) { return , $out }
    try {
        $fs = New-Object IO.FileStream($AnswerFile, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]'ReadWrite, Delete')
        try {
            if ($fs.Length -le $script:AnswerPos) { return , $out }
            [void]$fs.Seek($script:AnswerPos, [IO.SeekOrigin]::Begin)
            $buf = New-Object byte[] ([int]($fs.Length - $script:AnswerPos))
            $n = $fs.Read($buf, 0, $buf.Length)
        } finally { $fs.Dispose() }
    } catch { return , $out }
    if ($n -le 0) { return , $out }
    $last = [Array]::LastIndexOf($buf, [byte]10, $n - 1)
    if ($last -lt 0) { return , $out }   # only whole lines
    $script:AnswerPos += $last + 1
    foreach ($l in $Utf8.GetString($buf, 0, $last).Split("`n")) {
        if ($l.Trim()) { try { $out.Add(($l | ConvertFrom-Json)) } catch {} }
    }
    return , $out
}

function New-Question([string]$Kind, [hashtable]$Data) {
    <# Show the person a question in the window. Returns its id, for Wait-Answer. #>
    $script:AskSeq++
    $id = '{0}-{1}' -f $PID, $script:AskSeq   # the process id keeps ids unique when a newer updater takes over
    $Data.t = 'ask'; $Data.kind = $Kind; $Data.id = $id
    Emit $Data
    return $id
}

function Wait-Answer([string]$Id, [double]$Seconds = -1) {
    <# The window's answer to question $Id (an object with .answer), or $null after $Seconds (-1: no limit). #>
    $until = [datetime]::MaxValue
    if ($Seconds -ge 0) { $until = (Get-Date).AddSeconds($Seconds) }
    $n = 0
    while ((Get-Date) -lt $until) {
        foreach ($a in (Read-Answers)) { if ([string]$a.id -eq $Id) { return $a } }
        $n++
        if ($n % 20 -eq 0 -and $script:WindowPid -gt 0 -and -not (Get-Process -Id $script:WindowPid -ErrorAction SilentlyContinue)) {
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
        throw 'another update is already running for this folder (in the setup window or another window). Let it finish (or close it), then run Update again.'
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
        foreach ($k in 'verified_release', 'identical', 'python', 'shortcut', 'applied') {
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
            $out = & $exe @pre -c 'import sys; print(sys.executable) if sys.version_info >= (3, 10) else None' 2>$null
            if ($LASTEXITCODE -eq 0 -and $out) {
                $p = ([string]($out | Select-Object -Last 1)).Trim()
                if ($p -and (Test-Path -LiteralPath $p)) { return $p }
            }
        } catch {}
    }
    return $null
}

function Install-WithWinget([string]$Id, [string]$What, [switch]$User) {
    if ($env:SKYCOOP_NO_INSTALLS) { throw "$What is missing (SKYCOOP_NO_INSTALLS is set, so nothing is installed)" }
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        Person "$What is missing and this PC has no winget to install it. Install $What yourself, then run Update again."
        Finish 2 'Waiting for the person.'
    }
    if (-not (Ask "Install $What now (with winget)?" 'Windows may ask you to approve the install: click Yes there.')) { Finish 2 "$What is needed. Run Update again when you want to install it." }
    Say "installing $What (approve the Windows prompt if one appears) ..."
    $a = @('install', '-e', '--id', $Id, '--accept-package-agreements', '--accept-source-agreements')
    if ($User) { $a += @('--scope', 'user') }
    $ErrorActionPreference = 'Continue'
    & winget @a 2>&1 | ForEach-Object { $l = "$_".Trim(); if ($l -and $l -notmatch '^[\-\\|/ ]+$' -and $l -notmatch '[\u2580-\u259F]') { Say "   $l" } }
    return $LASTEXITCODE
}

function Ensure-Python {
    $script:Python = Find-Python
    if ($script:Python) { $script:State.python = $script:Python; return }
    Step 'Python'
    [void](Install-WithWinget 'Python.Python.3.12' 'Python 3.12' -User)
    $script:Python = Find-Python
    if (-not $script:Python) { throw 'Python 3.10 or newer is still not found after installing it. Restart the PC and run Update again.' }
    $script:State.python = $script:Python
    Save-State
}

# friend.py arguments always go in as one array (friend 'install', '--previous', $dir): PowerShell would
# read a bare --previous as one of its own parameters.
function Invoke-Friend([string[]]$A) {
    <# Run tools\friend.py, showing its output. Returns the exit code. #>
    $ErrorActionPreference = 'Continue'
    & $script:Python -I -u $FriendPy $A 2>&1 | ForEach-Object {
        $l = "$_"
        Say "   $l"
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
    if ($code -ne 0) { throw "tools\friend.py $($A -join ' ') failed (exit $code); see the lines above" }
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
        Say 'no host key on this PC yet: trusting the one in this release from now on' 'Yellow'
    }
    if (-not (Test-Signature $bytes $sig $key)) {
        throw 'SIGNATURE CHECK FAILED: this release was not signed by the host. Nothing was changed. Tell the host.'
    }
    $rel = [Text.Encoding]::UTF8.GetString($bytes) | ConvertFrom-Json
    $want = @{}
    foreach ($p in $rel.files.PSObject.Properties) { $want[$p.Name] = [string]$p.Value }
    $base = (Resolve-Path -LiteralPath $Dir).ProviderPath.TrimEnd('\')
    $seen = 0
    foreach ($f in Get-ChildItem -LiteralPath $base -Recurse -File -Force) {
        $r = $f.FullName.Substring($base.Length + 1).Replace('\', '/')
        if ($r -eq 'release.json' -or $r -eq 'release.sig' -or $r.StartsWith('.git/')) { continue }
        if (-not $want.ContainsKey($r)) { throw "the release holds a file the host did not sign: $r" }
        if ((Get-Sha256 $f.FullName) -ne $want[$r]) { throw "a file was changed after the host signed the release: $r" }
        $seen++
    }
    if ($seen -ne $want.Count) { throw "the release is incomplete: $($want.Count - $seen) signed file(s) are missing" }
    return $rel
}

function Get-SourceUrl {
    if ($env:SKYCOOP_SOURCE_URL) { return $env:SKYCOOP_SOURCE_URL }   # testing only
    $cfg = Read-Json $SourceFile
    if (-not $cfg -or -not $cfg.github) { throw "no update source in ${SourceFile}: ask the host for SkyrimCoop-Setup.cmd" }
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

function Sync-Release([string]$Dir, $Rel) {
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
    if (-not $script:State.release -and $old.Count -eq 0) { $old = Get-FirstRunFiles }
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
        Step "One-time change from the host: $($m.BaseName)"
        & $m.FullName -Kit $kit
        $script:State.migrations[$m.Name] = (Get-Date).ToString('s')
        Save-State
    }
}

# ------------------------------------------------------------------ steps that need the person
$WingetFix = @{ '7-Zip' = '7zip.7zip'; 'Visual C++ 2015-2022 x64 runtime' = 'Microsoft.VCRedist.2015+.x64' }

function Ensure-Prerequisites {
    <# Returns the last friend.py status. #>
    for ($round = 1; ; $round++) {
        $s = Get-Status
        $bad = @($s.prereqs | Where-Object { -not $_.ok })
        if ($bad.Count -eq 0) { return $s }
        Step 'Prerequisites'
        $auto = @($bad | Where-Object { $WingetFix.ContainsKey($_.name) })
        $manual = @($bad | Where-Object { -not $WingetFix.ContainsKey($_.name) })
        if ($auto.Count -gt 0 -and $round -le 2) {
            foreach ($p in $auto) { [void](Install-WithWinget $WingetFix[$p.name] $p.name) }
            continue
        }
        if ($auto.Count -gt 0) { throw "could not install: $(($auto | ForEach-Object { $_.name }) -join ', ')" }
        Person 'these need you (this window cannot do them):'
        foreach ($p in $manual) { Say "   - $($p.name): $($p.detail)" 'Yellow' }
        if ($Gui) {
            $links = @()
            if ($manual | Where-Object { $_.name -eq 'Steam' }) { $links += @{ label = 'Get Steam'; url = 'https://store.steampowered.com/about/' } }
            if ($manual | Where-Object { $_.name -eq 'Skyrim Special Edition (Steam)' }) { $links += @{ label = 'Install Skyrim in Steam'; url = 'steam://install/489830' } }
            if ($s.directx_setup) { $links += @{ label = 'Install DirectX files'; url = [string]$s.directx_setup } }
            $id = New-Question 'person' @{ text = 'These need you: setup cannot do them by itself.'; links = $links
                                           items = @($manual | ForEach-Object { "$($_.name): $($_.detail)" }) }
            if ([string](Wait-Answer $id).answer -eq 'stop') { Finish 2 'Stopped for now. When that is done, run it again: it continues where it stopped.' }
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
                if ($a -and [string]$a.answer -eq 'stop') { Finish 2 'Stopped for now. Run it again after the Steam step: it continues where it stopped.' }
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

function Format-Size([double]$Bytes) {
    if ($Bytes -ge 1GB) { return '{0:N2} GB' -f ($Bytes / 1GB) }
    if ($Bytes -ge 1MB) { return '{0:N1} MB' -f ($Bytes / 1MB) }
    return '{0:N0} KB' -f [Math]::Max([double]1, $Bytes / 1KB)
}

function Get-Missing {
    $m = Invoke-FriendJson @('downloads', '--json')
    if ($null -eq $m) { return @() }
    return @($m)
}

function Invoke-Adopt {
    $a = @('adopt'); if ($DownloadsDir) { $a += @('--from', $DownloadsDir) }
    foreach ($l in (Invoke-FriendQuiet $a)) {
        if ($l -match '^adopted ') { Say "   got $($l.Substring(8))" 'Green' }
    }
}

function Wait-Downloads($Miss) {
    <# The setup window's version of the loop in Ensure-Downloads: the same 4 pages at a time and the same pickup,
       with the window's buttons instead of keys, and a "dl" event for each page opened and each file that arrives. #>
    $all = @($Miss)
    $id = New-Question 'downloads' @{ items = @($all | ForEach-Object { @{ archive = $_.archive; mod = $_.mod; size = $_.size; url = $_.url } }) }
    $opened = @{}; $done = @{}; $inFlight = 4
    while ($true) {
        $waiting = @($Miss | Where-Object { $opened.ContainsKey($_.archive) })
        $toOpen = @($Miss | Where-Object { -not $opened.ContainsKey($_.archive) })
        $n = [Math]::Max(0, $inFlight - $waiting.Count)
        foreach ($x in ($toOpen | Select-Object -First $n)) {
            Open-Url $x.url; $opened[$x.archive] = $true
            Emit @{ t = 'dl'; id = $id; archive = $x.archive; state = 'opened' }
        }
        $a = Wait-Answer $id 8
        if ($a) {
            switch ([string]$a.answer) {
                'stop' { Finish 2 'Stopped for now. Finished downloads are kept: run it again to continue where you left off.' }
                'more' { $inFlight = $waiting.Count + 4 }
                'all' { $inFlight = 100000 }
                'reopen' { foreach ($x in $waiting) { Open-Url $x.url } }
                'open' {
                    $x = @($Miss | Where-Object { $_.archive -eq [string]$a.archive }) | Select-Object -First 1
                    if ($x) {
                        Open-Url $x.url
                        if (-not $opened.ContainsKey($x.archive)) { $opened[$x.archive] = $true; Emit @{ t = 'dl'; id = $id; archive = $x.archive; state = 'opened' } }
                    }
                }
            }
        }
        Invoke-Adopt
        $Miss = @(Get-Missing)
        $left = @{}
        foreach ($x in $Miss) { $left[$x.archive] = $true }
        foreach ($x in $all) {
            if (-not $left.ContainsKey($x.archive) -and -not $done.ContainsKey($x.archive)) {
                $done[$x.archive] = $true
                Emit @{ t = 'dl'; id = $id; archive = $x.archive; state = 'done' }
            }
        }
        if ($Miss.Count -eq 0) { Say '   all downloads are here' 'Green'; return }
    }
}

function Ensure-Downloads {
    # @() around every call: Windows PowerShell 5.1 turns a one-item list into a bare object with no .Count
    $miss = @(Get-Missing)
    if ($miss.Count -eq 0) { return }
    Step 'Downloads'
    if ($miss | Where-Object { $_.source -eq 'direct' }) { [void](Invoke-Friend @('fetch-direct')) }
    Invoke-Adopt
    $miss = @(Get-Missing)
    if ($miss.Count -eq 0) { return }
    $total = Format-Size ($miss | Measure-Object -Property size -Sum).Sum
    Person ("{0} mod file(s) ({1}) have to come from Nexus Mods, and Nexus only lets a person start them." -f $miss.Count, $total)
    Say '   1. Sign in at nexusmods.com in your browser (a free account works).'
    Say '   2. On each page this window opens, click "Slow download" (or "Fast download" with Premium).'
    Say '      Files over 500 MB: pick "Standard download" in the pop-up. If it offers the Nexus app or Vortex, pick the plain browser download.'
    Say '      If a pop-up lists required mods, just continue to the download.'
    Say '   3. Leave the files in your Downloads folder. This window picks each one up when it finishes and opens the next page.'
    foreach ($x in $miss) { Say ("      {0,-40} {1,10}  {2}" -f $x.mod, (Format-Size $x.size), $x.url) }
    if (-not $Interactive) { Finish 2 'Waiting for the person: download the files above, then run Update again.' }
    if ($Gui) { Wait-Downloads $miss; return }
    Say ''
    Say 'Keys: [N] open the next page now   [A] open all remaining pages   [R] reopen pages still waiting   [Q] stop for now' 'White'
    $opened = @{}
    $inFlight = 4
    while ($true) {
        $waiting = @($miss | Where-Object { $opened.ContainsKey($_.archive) })
        $toOpen = @($miss | Where-Object { -not $opened.ContainsKey($_.archive) })
        $n = [Math]::Max(0, $inFlight - $waiting.Count)
        foreach ($x in ($toOpen | Select-Object -First $n)) { Open-Url $x.url; $opened[$x.archive] = $true }
        Say ("   {0} file(s) still to come; {1} page(s) open and waiting" -f $miss.Count, @($miss | Where-Object { $opened.ContainsKey($_.archive) }).Count)
        $deadline = (Get-Date).AddSeconds(15)
        while ((Get-Date) -lt $deadline) {
            if ([Console]::KeyAvailable) {
                $k = [Console]::ReadKey($true).Key
                if ($k -eq 'Q') { Finish 2 'Stopped. Finished files are kept: run Update again to continue where you left off.' }
                if ($k -eq 'N') { $inFlight++ ; break }
                if ($k -eq 'A') { $inFlight = 100000; break }
                if ($k -eq 'R') { foreach ($x in $waiting) { Open-Url $x.url }; break }
            }
            Start-Sleep -Milliseconds 250
        }
        Invoke-Adopt
        $miss = @(Get-Missing)
        if ($miss.Count -eq 0) { Say '   all downloads are here' 'Green'; return }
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

function Ensure-Shortcut {
    try {
        New-Item -Path 'HKCU:\Software\SkyrimCoop' -Force | Out-Null
        Set-ItemProperty -Path 'HKCU:\Software\SkyrimCoop' -Name 'InstallDir' -Value $Root
    } catch {}
    if ($script:State.shortcut) { return }   # made once; if the person deletes it, it stays deleted
    try {
        $desk = [Environment]::GetFolderPath('Desktop')
        $ws = New-Object -ComObject WScript.Shell
        $lnk = $ws.CreateShortcut((Join-Path $desk 'Skyrim Co-op.lnk'))
        $lnk.TargetPath = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
        $lnk.Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$(Join-Path $Root 'tools\launcher.ps1')`""
        $lnk.WorkingDirectory = $Root
        $icon = Get-LauncherIcon
        if ($icon) { $lnk.IconLocation = "$icon,0" }
        $lnk.Description = 'Play, update and check the Skyrim co-op setup'
        $lnk.Save()
        $script:State.shortcut = $true
        Save-State
        Say "   made the 'Skyrim Co-op' shortcut on your desktop" 'Green'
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
        Set-Stage 'release' 'current' "Getting the host's latest release"
        Lock-Folder
        Step "Getting the host's latest release"
    }
    try { $r = Get-Release }
    catch {
        if ($Check) { Write-Json $CheckFile @{ checked = (Get-Date).ToString('s'); error = $_.Exception.Message; installed = $installed }; exit 1 }
        throw
    }
    $rel = $r.rel
    $latest = [string]$rel.release

    if ($Check) {
        $avail = $latest -ne $installed
        Write-Json $CheckFile @{ checked = (Get-Date).ToString('s'); latest = $latest; latest_built = $rel.built
                                notes = $rel.notes; installed = $installed; available = $avail; error = $null }
        if ($avail) { Write-Host "Update available: $latest (this PC has $installed)"; exit 3 }
        Write-Host "Up to date: $latest"
        exit 0
    }
    Say "   release $latest, built $($rel.built), signature OK" 'Green'
    if ($rel.notes -and $latest -ne $installed) { Say "   what's new: $($rel.notes)" 'White' }
    Emit @{ t = 'release'; latest = $latest; built = [string]$rel.built; notes = [string]$rel.notes; installed = [string]$installed }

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
    Sync-Release $r.dir $rel
    $script:State.release = $latest
    $script:State.applied = (Get-Date).ToString('s')
    Save-State
    Set-Stage 'release' 'done' "release $latest"

    Set-Stage 'prereqs' 'current' 'Checking Python, 7-Zip and Visual C++'
    Ensure-Python
    Say "   Python: $($script:Python)"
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
    Step 'Removing what the host dropped'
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
    Set-Stage 'verify' 'current' 'Checking this PC against the host'
    Step 'Checking this PC against the host'
    $code = Invoke-Friend @('verify')
    $script:State.verified_release = $latest
    $script:State.identical = ($code -eq 0)
    Save-State
    if ($code -eq 0) { Set-Stage 'verify' 'done' } else { Set-Stage 'verify' 'failed' 'differences from the host' }
    Set-Stage 'shortcut' 'current' 'Desktop shortcut'
    Ensure-Shortcut
    Set-Stage 'shortcut' 'done'
    if ($code -eq 0) {
        Finish 0 "All done: this PC matches the host (release $latest). Play from the 'Skyrim Co-op' shortcut."
    }
    Finish 1 "This PC does not match the host yet. Send the host .work\update-logs (newest file) and my-fingerprint.json."
} catch {
    $script:FailText = "FAILED: $($_.Exception.Message)"
    Say ''
    Say $script:FailText 'Red'
    if ($_.InvocationInfo) { Say "   at line $($_.InvocationInfo.ScriptLineNumber): $($_.InvocationInfo.Line.Trim())" 'DarkGray' }
    Say 'Nothing is lost: fix what it says (or send the host the newest file in .work\update-logs) and run Update again.'
    Finish 1 ''
}
