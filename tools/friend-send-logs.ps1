<#
Send logs: puts the logs needed to fix a problem on this PC into one zip on the Desktop,
with Skyrim Together's server join details and every password, key and token taken out.
Run by the launcher's "Send logs" button, or by hand:
    powershell -ExecutionPolicy Bypass -File tools\friend-send-logs.ps1

In the zip (the newest few of each, each file cut to its last part; 24 MB of text at most before zipping):
  summary.txt        Windows, graphics card, free disk, the installed release, and what was left out
  updater\           the newest .work\update-logs, my-fingerprint.json, the updater's state, friend.py status
  skse\              SKSE crash logs (newest 3), skse64.log and the SKSE plugins' logs
  skyrim-together\   tp_client.log and cef_debug.log, from every place Mod Organizer may have put them
  voice-relay\       the AI voice relay's saved settings (password removed), its log, if any, and how long Mantella's
                     answers took (the times only, not what was said)
  mod-organizer\     Mod Organizer's own logs
  papyrus\           the game's script log, if it is turned on

What is taken out, before a file is cut to size:
  - in Skyrim Together's logs, each "connect" line and the 3 lines after it (tp_client.log writes the server
    address, the port and the password there, the password on a line of its own);
  - every password this PC has saved (the voice relay's, which is the server password; on the host, STServer.ini's);
  - the value of anything named like a password, secret, token or API key, and common key formats.
A last check removes any file that still looks like it holds one of those.

Windows PowerShell 5.1, ASCII only (it ships to the second player's PC with the kit).
  -OutDir <dir>       where the zip goes (default: the Desktop, or env SKYCOOP_SENDLOGS_OUTDIR)
  -ResultFile <file>  also write the outcome as JSON (the launcher reads it)
  -NoExplorer         don't open Explorer on the zip (the launcher does that itself)
  -NoClipboard        don't put the zip on the clipboard
Test hooks: env SKYCOOP_SENDLOGS_NOSHOW=1 means -NoExplorer -NoClipboard; -Root (a kit folder), -Documents
(or env SKYCOOP_SENDLOGS_DOCUMENTS) and -MaxReadBytes (how much of a huge file is read).
Exit code 0 when the zip was made, 1 when not.
#>
param(
    [string]$OutDir,
    [string]$ResultFile,
    [switch]$NoExplorer,
    [switch]$NoClipboard,
    [string]$Root,
    [string]$Documents,
    [int]$StatusTimeout = 60,
    [long]$MaxReadBytes = 32MB
)
$ErrorActionPreference = 'Stop'
if (-not $Root) { $Root = Split-Path -Parent $PSScriptRoot }
$Root = [IO.Path]::GetFullPath($Root)
if (-not $Documents) { $Documents = $env:SKYCOOP_SENDLOGS_DOCUMENTS }
if (-not $Documents) { $Documents = [Environment]::GetFolderPath('MyDocuments') }
if (-not $OutDir) { $OutDir = $env:SKYCOOP_SENDLOGS_OUTDIR }
if (-not $OutDir) { $OutDir = [Environment]::GetFolderPath('Desktop') }
if ($env:SKYCOOP_SENDLOGS_NOSHOW -eq '1') { $NoExplorer = $true; $NoClipboard = $true }

$Mo2 = Join-Path $Root 'MO2'
$Work = Join-Path $Root '.work'
$Skyrim = Join-Path $Documents 'My Games\Skyrim Special Edition'
$Name = 'SkyrimCoop-logs-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
$Stage = Join-Path ([IO.Path]::GetTempPath()) $Name
$Utf8 = New-Object System.Text.UTF8Encoding($false)
$Marker = '<redacted>'
$JoinMarker = '[send-logs: 4 lines removed here: the server address, port and password]'
$Budget = 24MB          # characters of text in the zip, before compression
$script:Used = 0
$script:Sections = 0    # Skyrim Together join sections removed
$script:Values = 0      # other secret values blanked
$Included = New-Object System.Collections.Generic.List[object]
$Notes = New-Object System.Collections.Generic.List[string]

# A name like password / secret / token / API key, then = or :, then a value (not one already blanked).
$KeyValue = New-Object System.Text.RegularExpressions.Regex(
    '(\w*(?:passw(?:or)?d|pwd|secret|token|api[_-]?key|apikey|access[_-]?key|private[_-]?key)\w*["'']?[ \t]*[:=][ \t]*["'']?)([^"''\s<][^"''\r\n]*)',
    [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)
# Common key formats (the same ones tools\scan-secrets.ps1 refuses to publish).
$TokenPatterns = @(
    '\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}',
    'github_pat_[A-Za-z0-9_]{30,}',
    '\bsk-[A-Za-z0-9_\-]{20,}',
    '\bAKIA[0-9A-Z]{16}\b',
    '\bxox[abposr]-[A-Za-z0-9\-]{10,}',
    '\bAIza[0-9A-Za-z_\-]{35}\b',
    '<D>[A-Za-z0-9+/=]{40,}</D>'
)
$ScanOnly = @('-----BEGIN [A-Z ]*PRIVATE KEY-----')

# ------------------------------------------------------------------ secrets this PC knows
function Get-KnownSecrets {
    $s = New-Object System.Collections.Generic.List[string]
    # The voice relay saves the Skyrim Together server password here (launcher: Join friend).
    $mm = Join-Path $Work 'mantella_mirror.json'
    try {
        if (Test-Path -LiteralPath $mm) {
            $j = [IO.File]::ReadAllText($mm) | ConvertFrom-Json
            if ($j.password) { $s.Add([string]$j.password) }
        }
    } catch {}
    # On a PC that has hosted: the server's own config, and a test server's copy.
    foreach ($ini in (Join-Path $Root 'Server\config\STServer.ini'), (Join-Path $Work 'testserver\config\STServer.ini')) {
        try {
            if (Test-Path -LiteralPath $ini) {
                foreach ($l in [IO.File]::ReadAllLines($ini)) { if ($l -match '^\s*s(Admin)?Password\s*=\s*(.+?)\s*$') { $s.Add($Matches[2]) } }
            }
        } catch {}
    }
    # Longest first, so a password that contains a shorter one is blanked whole.
    return @($s | Where-Object { $_ -and $_.Length -ge 4 } | Select-Object -Unique | Sort-Object { $_.Length } -Descending)
}
$Secrets = Get-KnownSecrets

# ------------------------------------------------------------------ reading and cleaning one file
function Read-Shared([string]$Path) {
    # Reads a file that another program may still have open (the game, Mod Organizer, the browser in the game).
    $fs = [IO.File]::Open($Path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]'ReadWrite, Delete')
    $cut = $false
    try {
        if ($fs.Length -gt $MaxReadBytes) { [void]$fs.Seek(-$MaxReadBytes, [IO.SeekOrigin]::End); $cut = $true }
        $sr = New-Object IO.StreamReader($fs, [Text.Encoding]::UTF8, $true)
        $text = $sr.ReadToEnd()
    } finally { $fs.Dispose() }
    if ($cut) {
        # Read from the middle of the file: drop the partial first line and the 3 after it, so a Skyrim Together
        # join section cut in half can't leave its password line behind without the "connect" line before it.
        $pos = 0
        for ($k = 0; $k -lt 4 -and $pos -ge 0; $k++) { $pos = $text.IndexOf("`n", $pos); if ($pos -ge 0) { $pos++ } }
        if ($pos -lt 0) { $text = '' } else { $text = $text.Substring($pos) }
    }
    return @{ text = $text; cut = $cut }
}

function Remove-JoinDetails([string]$Text) {
    # tp_client.log: "connect", then the address, the port and the password, each on a line of its own.
    if ($Text -notmatch '(?i)\bconnect\b') { return $Text }
    $sb = New-Object System.Text.StringBuilder
    $skip = 0
    foreach ($l in ($Text -split "`r?`n")) {
        if ($l -match '(?i)\bconnect\b') {
            if ($skip -eq 0) { [void]$sb.AppendLine($JoinMarker); $script:Sections++ }
            $skip = 3
            continue
        }
        if ($skip -gt 0) { $skip--; continue }
        [void]$sb.AppendLine($l)
    }
    return $sb.ToString()
}

function Protect-Text([string]$Text, [switch]$JoinLog) {
    if ($JoinLog) { $Text = Remove-JoinDetails $Text }
    foreach ($sec in $Secrets) {
        if ($Text.Contains($sec)) {
            $script:Values += ([regex]::Matches($Text, [regex]::Escape($sec))).Count
            $Text = $Text.Replace($sec, $Marker)
        }
    }
    $n = $KeyValue.Matches($Text).Count
    if ($n) { $script:Values += $n; $Text = $KeyValue.Replace($Text, '$1' + $Marker) }
    foreach ($p in $TokenPatterns) {
        $m = [regex]::Matches($Text, $p)
        if ($m.Count) { $script:Values += $m.Count; $Text = [regex]::Replace($Text, $p, $Marker) }
    }
    return $Text
}

function Get-Tail([string]$Text, [long]$Max) {
    if ($Text.Length -le $Max) { return $Text }
    $t = $Text.Substring($Text.Length - [int]$Max)
    $i = $t.IndexOf("`n")
    if ($i -ge 0) { $t = $t.Substring($i + 1) }
    return $t
}

function Add-LogFile([string]$Src, [string]$Dest, [long]$Max = 1MB, [switch]$JoinLog) {
    # One text file into the bundle: cleaned first, then cut to its last $Max characters.
    if (-not $Src -or -not (Test-Path -LiteralPath $Src -PathType Leaf)) { return }
    if ($script:Used -ge $Budget) { $Notes.Add("left out (the zip is full): $Src"); return }
    try { $r = Read-Shared $Src } catch { $Notes.Add("could not read $Src : $($_.Exception.Message)"); return }
    $text = Protect-Text $r.text -JoinLog:$JoinLog
    $len = (Get-Item -LiteralPath $Src).Length
    $room = [Math]::Min($Max, $Budget - $script:Used)
    $cut = $r.cut
    if ($text.Length -gt $room) { $text = Get-Tail $text $room; $cut = $true }
    if ($cut) { $text = "[send-logs: only the end of this file, which is $([Math]::Round($len / 1KB)) KB]`r`n" + $text }
    $path = Join-Path $Stage $Dest
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $path) | Out-Null
    [IO.File]::WriteAllText($path, $text, $Utf8)
    $script:Used += $text.Length
    $Included.Add([pscustomobject]@{ file = $Dest; from = $Src; kb = [Math]::Round($len / 1KB, 1); cut = $cut })
}

function Add-Text([string]$Dest, [string]$Text) {
    $path = Join-Path $Stage $Dest
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $path) | Out-Null
    [IO.File]::WriteAllText($path, (Protect-Text $Text), $Utf8)
    $script:Used += $Text.Length
    $Included.Add([pscustomobject]@{ file = $Dest; from = '(made now)'; kb = [Math]::Round($Text.Length / 1KB, 1); cut = $false })
}

function Get-Newest([string]$Dir, [string]$Filter) {
    if (-not (Test-Path -LiteralPath $Dir -PathType Container)) { return @() }
    return @(Get-ChildItem -LiteralPath $Dir -File -Filter $Filter -Force -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending)
}

function Read-Json([string]$Path) {
    try { if (Test-Path -LiteralPath $Path) { return ([IO.File]::ReadAllText($Path) | ConvertFrom-Json) } } catch {}
    return $null
}

function Invoke-Captured([string]$Exe, [string]$Arguments, [int]$Seconds) {
    # Runs a program with no window and returns what it printed (stopped after $Seconds).
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $Exe
    $psi.Arguments = $Arguments
    $psi.WorkingDirectory = $Root
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.EnvironmentVariables['PYTHONIOENCODING'] = 'utf-8'
    try { $p = [System.Diagnostics.Process]::Start($psi) } catch { return "could not start $Exe : $($_.Exception.Message)" }
    $out = $p.StandardOutput.ReadToEndAsync()
    $err = $p.StandardError.ReadToEndAsync()
    if (-not $p.WaitForExit($Seconds * 1000)) {
        try { $p.Kill() } catch {}
        return "(stopped after $Seconds seconds)"
    }
    $p.WaitForExit()
    return ($out.Result + $err.Result).TrimEnd()
}

# ------------------------------------------------------------------ this PC in a few lines
function Get-SystemText {
    $o = New-Object System.Collections.Generic.List[string]
    $o.Add("Skyrim Co-op logs from $env:COMPUTERNAME, made $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') (UTC$(Get-Date -Format 'zzz'))")
    $o.Add('')
    $us = Read-Json (Join-Path $Work 'update-state.json')
    $fs = Read-Json (Join-Path $Work 'friend-state.json')
    $ki = Read-Json (Join-Path $Root 'kit\kit-info.json')
    $rel = 'unknown'; if ($us -and $us.release) { $rel = [string]$us.release }
    $kit = 'unknown'; if ($ki -and $ki.kit_id) { $kit = [string]$ki.kit_id }
    $o.Add("Release installed:  $rel   (kit $kit)")
    if ($fs) { $o.Add("Last check:         verified kit $($fs.verified_kit), identical to the makers' release: $($fs.identical), fingerprint $($fs.fingerprint)") }
    $o.Add("Install folder:     $Root")
    $o.Add("Documents folder:   $Documents")
    try {
        $os = Get-CimInstance Win32_OperatingSystem
        $cv = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion' -ErrorAction SilentlyContinue
        $o.Add("Windows:            $($os.Caption) $($cv.DisplayVersion), build $($os.BuildNumber).$($cv.UBR), $($os.OSArchitecture)")
        $o.Add("Memory:             $([Math]::Round($os.TotalVisibleMemorySize / 1MB, 1)) GB, $([Math]::Round($os.FreePhysicalMemory / 1MB, 1)) GB free now")
    } catch { $o.Add("Windows:            ($($_.Exception.Message))") }
    try { foreach ($c in @(Get-CimInstance Win32_Processor)) { $o.Add("Processor:          $($c.Name.Trim()) ($($c.NumberOfCores) cores)") } } catch {}
    try {
        foreach ($v in @(Get-CimInstance Win32_VideoController)) {
            $res = ''; if ($v.CurrentHorizontalResolution) { $res = ", $($v.CurrentHorizontalResolution)x$($v.CurrentVerticalResolution) at $($v.CurrentRefreshRate) Hz" }
            $o.Add("Graphics:           $($v.Name), driver $($v.DriverVersion)$res")
        }
        # The real video memory (Win32_VideoController stops counting at 4 GB).
        $cls = 'HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}'
        foreach ($k in @(Get-ChildItem $cls -ErrorAction SilentlyContinue | Where-Object { $_.PSChildName -match '^\d{4}$' })) {
            $p = Get-ItemProperty $k.PSPath -ErrorAction SilentlyContinue
            $mem = $p.'HardwareInformation.qwMemorySize'
            if ($mem -and $p.DriverDesc) { $o.Add("Video memory:       $($p.DriverDesc): $([Math]::Round([double]$mem / 1GB, 1)) GB") }
        }
    } catch {}
    $installDrive = [IO.Path]::GetPathRoot($Root)
    foreach ($d in [IO.DriveInfo]::GetDrives()) {
        try {
            if ($d.DriveType -ne 'Fixed' -or -not $d.IsReady) { continue }
            $mark = ''; if ($d.Name -eq $installDrive) { $mark = '   <- Skyrim Co-op is here' }
            $o.Add("Disk $($d.Name):           $([Math]::Round($d.AvailableFreeSpace / 1GB, 1)) GB free of $([Math]::Round($d.TotalSize / 1GB, 1)) GB$mark")
        } catch {}
    }
    $o.Add("PowerShell:         $($PSVersionTable.PSVersion)")
    $py = 'py'; if ($us -and $us.python -and (Test-Path -LiteralPath ([string]$us.python))) { $py = [string]$us.python }
    $o.Add("Python:             $(Invoke-Captured $py '--version' 15)  ($py)")
    $running = @()
    foreach ($n in 'SkyrimTogether', 'SkyrimSE', 'ModOrganizer', 'TPProcess', 'steam') {
        $c = @(Get-Process -Name $n -ErrorAction SilentlyContinue).Count
        if ($c) { $running += "$n x$c" }
    }
    try {
        $relay = @(Get-CimInstance Win32_Process -Filter "Name LIKE 'py%'" -ErrorAction Stop | Where-Object { $_.CommandLine -match 'mantella_mirror' }).Count
        if ($relay) { $running += 'voice relay' }
    } catch {}
    if (-not $running) { $running = @('none of the game, Mod Organizer, Steam or the voice relay') }
    $o.Add("Running now:        $($running -join ', ')")
    return ,$o
}

# ------------------------------------------------------------------ the last check
function Test-Bundle([string[]]$Files) {
    # Removes every file that still looks like it holds a secret; returns what it removed and why.
    $removed = @()
    foreach ($f in $Files) {
        $text = [IO.File]::ReadAllText($f)
        $rel = $f.Substring($Stage.Length + 1)
        $why = $null
        foreach ($sec in $Secrets) { if ($text.Contains($sec)) { $why = 'a password saved on this PC'; break } }
        if (-not $why) { foreach ($p in ($TokenPatterns + $ScanOnly)) { if ($text -match $p) { $why = 'a key or token'; break } } }
        if (-not $why -and $KeyValue.IsMatch($text)) { $why = 'a password, token or key value' }
        if (-not $why -and $rel -like 'skyrim-together\*' -and $text -match '(?i)\bconnect\b') { $why = 'Skyrim Together server join details' }
        if ($why) { Remove-Item -LiteralPath $f -Force; $removed += "$rel (it still looked like it held $why)" }
    }
    return $removed
}

function Set-ZipClipboard([string]$Path) {
    # As if the zip was copied in Explorer: Ctrl+V in Discord sends it.
    for ($i = 0; $i -lt 4; $i++) {
        try { Set-Clipboard -Path $Path; return $true } catch { Start-Sleep -Milliseconds 300 }
    }
    try {
        Add-Type -AssemblyName System.Windows.Forms
        $c = New-Object System.Collections.Specialized.StringCollection
        [void]$c.Add($Path)
        [System.Windows.Forms.Clipboard]::SetFileDropList($c)
        return $true
    } catch { return $false }
}

function Write-Result([hashtable]$R) {
    if (-not $ResultFile) { return }
    try {
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent ([IO.Path]::GetFullPath($ResultFile))) | Out-Null
        [IO.File]::WriteAllText($ResultFile, ($R | ConvertTo-Json -Depth 4), $Utf8)
    } catch {}
}

# ------------------------------------------------------------------ collect
$result = @{ ok = $false; zip = $null; size = 0; files = 0; sections = 0; values = 0; removed = @(); clipboard = $false; message = '' }
try {
    if (Test-Path -LiteralPath $Stage) { Remove-Item -LiteralPath $Stage -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $Stage | Out-Null

    # Most useful first: the zip has a size limit, and what doesn't fit is listed in summary.txt.
    $skse = Join-Path $Skyrim 'SKSE'
    $sk = @(Get-Newest $skse '*.log')
    $crash = @($sk | Where-Object { $_.Name -like 'crash-*' })
    foreach ($f in @($crash | Select-Object -First 3)) { Add-LogFile $f.FullName "skse\$($f.Name)" 1MB }
    if ($crash.Count -gt 3) { $Notes.Add("SKSE crash logs: $($crash.Count) in all, the newest 3 are included") }
    Add-LogFile (Join-Path $skse 'skse64.log') 'skse\skse64.log' 1MB

    # Skyrim Together writes its logs through Mod Organizer: into Local Settings (per player) on the host, into
    # overwrite or the Stock Game on a fresh install, or into whatever mod overwrite was moved into.
    $strDirs = New-Object System.Collections.Generic.List[object]
    $strDirs.Add(@('local-settings', (Join-Path $Mo2 'mods\Local Settings (per player)\SkyrimTogetherReborn\logs')))
    $strDirs.Add(@('overwrite', (Join-Path $Mo2 'overwrite\SkyrimTogetherReborn\logs')))
    $strDirs.Add(@('stock-game', (Join-Path $Mo2 'Stock Game\Data\SkyrimTogetherReborn\logs')))
    if (Test-Path -LiteralPath (Join-Path $Mo2 'mods')) {
        foreach ($m in @(Get-ChildItem -LiteralPath (Join-Path $Mo2 'mods') -Directory -ErrorAction SilentlyContinue)) {
            if ($m.Name -eq 'Local Settings (per player)') { continue }
            $d = Join-Path $m.FullName 'SkyrimTogetherReborn\logs'
            if (Test-Path -LiteralPath $d) { $strDirs.Add(@(('mod-' + ($m.Name -replace '[^A-Za-z0-9]+', '-').Trim('-')), $d)) }
        }
    }
    $strFound = 0
    foreach ($pair in $strDirs) {
        $label = $pair[0]; $dir = $pair[1]
        $logs = @(Get-Newest $dir '*.log')
        if (-not $logs.Count) { continue }
        $strFound++
        foreach ($f in @($logs | Where-Object { $_.Name -like 'tp_client*' } | Select-Object -First 2)) { Add-LogFile $f.FullName "skyrim-together\$label\$($f.Name)" 3MB -JoinLog }
        foreach ($f in @($logs | Where-Object { $_.Name -notlike 'tp_client*' } | Select-Object -First 4)) { Add-LogFile $f.FullName "skyrim-together\$label\$($f.Name)" 1MB -JoinLog }
    }
    if (-not $strFound) { $Notes.Add('Skyrim Together: no logs found (has it been started on this PC?)') }

    $ul = @(Get-Newest (Join-Path $Work 'update-logs') '*.log')
    foreach ($f in @($ul | Select-Object -First 3)) { Add-LogFile $f.FullName "updater\$($f.Name)" 2MB }
    if ($ul.Count -gt 3) { $Notes.Add("updater logs: $($ul.Count) in all, the newest 3 are included") }
    Add-LogFile (Join-Path $Root 'my-fingerprint.json') 'updater\my-fingerprint.json' 2MB
    foreach ($n in 'update-state.json', 'friend-state.json', 'update-check.json') { Add-LogFile (Join-Path $Work $n) "updater\$n" 512KB }

    $friendPy = Join-Path $Root 'tools\friend.py'
    if (Test-Path -LiteralPath $friendPy) {
        $us = Read-Json (Join-Path $Work 'update-state.json')
        $py = 'py'; if ($us -and $us.python -and (Test-Path -LiteralPath ([string]$us.python))) { $py = [string]$us.python }
        Add-Text 'updater\friend-status.txt' ("python -I tools\friend.py status`r`n`r`n" + (Invoke-Captured $py "-I `"$friendPy`" status" $StatusTimeout))
    }

    # The AI voice relay keeps its settings (host, port and the server password) in .work; any log it writes too.
    Add-LogFile (Join-Path $Work 'mantella_mirror.json') 'voice-relay\mantella_mirror.json' 64KB
    foreach ($f in @(Get-Newest $Work '*.log' | Where-Object { $_.Name -match 'mantella|mirror|relay' } | Select-Object -First 3)) {
        Add-LogFile $f.FullName "voice-relay\$($f.Name)" 1MB
    }

    # How long Mantella's answers take on this PC. Only the timing part of each line: the log also holds what was said.
    $mlog = Join-Path $Documents 'My Games\Mantella\logging.log'
    if (Test-Path -LiteralPath $mlog) {
        $keep = '^[\d-]+ [\d:,]+ (STT: Speech (detected|ended)|LLM: Getting LLM response|LLM: LLM took [\d.]+ seconds|TTS: (Loading voice model|Model \w+ loaded)|INFO: Prompt sent to LLM \(\d+ tokens\))'
        $times = @((Read-Shared $mlog).text -split "`r?`n" | ForEach-Object { if ($_ -match $keep) { $Matches[0] } })
        if ($times.Count) { Add-Text 'voice-relay\mantella-times.txt' ((@($times | Select-Object -Last 1500) -join "`r`n") + "`r`n") }
    }

    foreach ($f in @($sk | Where-Object { $_.Name -notlike 'crash-*' -and $_.Name -ne 'skse64.log' } | Select-Object -First 80)) {
        Add-LogFile $f.FullName "skse\plugins\$($f.Name)" 256KB
    }
    foreach ($f in @(Get-Newest (Join-Path $Mo2 'logs') 'mo_interface*.log' | Select-Object -First 2)) { Add-LogFile $f.FullName "mod-organizer\$($f.Name)" 1MB }
    foreach ($f in @(Get-Newest (Join-Path $Skyrim 'Logs\Script') 'Papyrus.*.log' | Select-Object -First 1)) { Add-LogFile $f.FullName "papyrus\$($f.Name)" 1MB }
    foreach ($f in @(Get-Newest (Join-Path $Mo2 'logs') 'usvfs-*.log' | Select-Object -First 2)) { Add-LogFile $f.FullName "mod-organizer\$($f.Name)" 2MB }

    # The last check, then the summary (checked as well).
    $removed = @(Test-Bundle @(Get-ChildItem -LiteralPath $Stage -Recurse -File | ForEach-Object { $_.FullName }))
    $sum = Get-SystemText
    $sum.Add('')
    $sum.Add("Removed from the logs: $($script:Sections) Skyrim Together join sections (server address, port and password) and $($script:Values) other secret values.")
    # (no "secret:" or "password:" wording here: the summary goes through the same cleaning)
    foreach ($r in $removed) { $sum.Add("Left out by the last check: $r") }
    $sum.Add('')
    $sum.Add('In this zip:')
    foreach ($i in $Included) {
        if ($removed | Where-Object { $_.StartsWith($i.file + ' ') }) { continue }
        $c = ''; if ($i.cut) { $c = ' (only the end)' }
        $sum.Add("  $($i.file)   $($i.kb) KB$c   from $($i.from)")
    }
    if ($crash.Count) {
        $sum.Add('')
        $sum.Add('SKSE crash logs on this PC:')
        foreach ($f in @($crash | Select-Object -First 15)) { $sum.Add("  $($f.Name)   $($f.LastWriteTime.ToString('yyyy-MM-dd HH:mm'))") }
    }
    if ($Notes.Count) { $sum.Add(''); $sum.Add('Notes:'); foreach ($n in $Notes) { $sum.Add("  $n") } }
    Add-Text 'summary.txt' (($sum -join "`r`n") + "`r`n")
    $removed += @(Test-Bundle @(Join-Path $Stage 'summary.txt'))

    New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
    $zip = Join-Path $OutDir "$Name.zip"
    if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::CreateFromDirectory($Stage, $zip, [IO.Compression.CompressionLevel]::Optimal, $true)
    $size = (Get-Item -LiteralPath $zip).Length

    $result.ok = $true
    $result.zip = $zip
    $result.size = $size
    $result.files = @(Get-ChildItem -LiteralPath $Stage -Recurse -File).Count
    $result.sections = $script:Sections
    $result.values = $script:Values
    $result.removed = @($removed)
    if ($size -ge 1MB) { $mb = '{0:N1} MB' -f ($size / 1MB) } else { $mb = '{0:N0} KB' -f [Math]::Max(1, $size / 1KB) }
    if (-not $NoClipboard) { $result.clipboard = Set-ZipClipboard $zip }
    if ($result.clipboard) {
        $result.message = "Saved $Name.zip ($mb) on your Desktop and copied it. In Discord, open your chat with the other player and press Ctrl+V to send it."
    } else {
        $result.message = "Saved $Name.zip ($mb) on your Desktop. Drag it into your Discord chat with the other player."
    }
    if ($OutDir -ne [Environment]::GetFolderPath('Desktop')) { $result.message = $result.message.Replace('on your Desktop', "in $OutDir") }
    if ($size -gt 10MB) { $result.message += ' It is bigger than Discord allows without Nitro (10 MB): send it another way.' }
    if (-not $NoExplorer) { Start-Process -FilePath 'explorer.exe' -ArgumentList "/select,`"$zip`"" }
} catch {
    $result.ok = $false
    $result.message = "Could not collect the logs: $($_.Exception.Message)"
} finally {
    try { if (Test-Path -LiteralPath $Stage) { Remove-Item -LiteralPath $Stage -Recurse -Force } } catch {}
}
Write-Result $result
if ($result.ok) {
    Write-Host $result.message
    Write-Host "Taken out: $($result.sections) Skyrim Together join sections, $($result.values) other secret values. $($result.files) files."
    foreach ($r in $result.removed) { Write-Host "Left out by the last check: $r" }
    exit 0
}
Write-Host $result.message -ForegroundColor Red
exit 1
