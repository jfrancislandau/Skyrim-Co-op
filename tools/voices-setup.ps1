<#
Set up AI voices: makes this PC able to run its own Mantella, so its player can talk to NPCs with their microphone.
Opened by "Set up AI voices" in the Skyrim Co-op window. Nothing is installed before the person clicks in here.

  voices-setup.ps1               the window: what it does and costs, a look at this PC, the steps with progress, the microphone
  voices-setup.ps1 -Unattended   the same steps without a window, for Claude or by hand
  voices-setup.ps1 -CheckOnly    only looks whether this PC can do it; changes nothing (but see State)

The steps, each skipped when it is already done, so it can be stopped and started again at any time:
  pc      an NVIDIA card with 16 GB (the model takes 6 GB of it, the game about 7), free disk space, Skyrim closed
  ollama  Ollama, the program that runs the model: installed with winget for this Windows user, then started. Its settings
          are never changed. If it answers other devices on the network too (OLLAMA_HOST), the window says so
  sound   numpy for the Python that the launcher uses: the voice relay makes the quiet lines louder with it
  model   mantella_mirror.py setup-host --pull: the 6.6 GB model, and only when that is here Mantella's settings. Those are one
          file for the whole PC: the window says so first when a Mantella outside this folder uses them, and the old file is kept
  test    mantella_mirror.py check --reply: everything there, and an answer that runs completely on the card. Only then is
          this PC one that runs the voices (.work\mantella_voices.json); until then Play works as it did before
  mic     the person looks at their microphone (Windows' default one)

The window runs this script again, hidden, with -Unattended -EventFile <f> (what happens, one JSON object per line) and
-StopFile <f> (the window makes that file to stop it). When the window is closed, a download stops at once and goes on
the next time, but Ollama's installer may finish first. One window and one run at a time per folder.

Exit code: 0 = the voices work, 1 = something failed, 2 = the person has to do something first (or closed the window).
Log: .work\mantella-setup.log (Send logs takes it along; Windows user names, folder names, addresses and passwords are left out).
State: .work\voices-setup.json {done, cannot}. done: false while a setup was started and not finished, so the launcher offers it
again. cannot: "card" when this PC has no card that can run the voices, so the launcher doesn't ask for the setup.

Testing: -Snapshot <folder> draws every view with made-up values into pictures and exits. -ShotDir (or env
SKYCOOP_SHOT_DIR) saves a picture and state.json at each change of the real window. Env SKYCOOP_NO_BROWSER=1 opens no web
page or settings, SKYCOOP_NO_INSTALLS=1 installs nothing. Env SKYCOOP_VOICES_TOOLS=<folder>: nvidia-smi, winget and Ollama
are only looked for there, and that folder also says what this PC has (disk.txt, video.txt, skyrim-runs, ...).
Runs under Windows PowerShell 5.1; keep this file ASCII-only (5.1 reads files without a BOM as ANSI).
#>
param([switch]$Unattended, [switch]$CheckOnly, [string]$EventFile, [string]$StopFile, [string]$Snapshot, [string]$ShotDir)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$Root = Split-Path -Parent $PSScriptRoot
$Work = Join-Path $Root '.work'
$RunDir = Join-Path $Work 'voices-setup'
$LogFile = Join-Path $Work 'mantella-setup.log'    # Send logs takes .work\*mantella*.log
$StateFile = Join-Path $Work 'voices-setup.json'
$Mirror = Join-Path $Root 'tools\mantella_mirror.py'
$MantellaExe = Join-Path $Root 'MO2\mods\Mantella\SKSE\Plugins\MantellaSoftware\Mantella.exe'
$PsExe = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
$Ollama = 'http://127.0.0.1:11434'
$OllamaPort = ([Uri]$Ollama).Port
$OllamaApp = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama app.exe'
$Tools = $env:SKYCOOP_VOICES_TOOLS   # testing only
if ($Tools) { $OllamaApp = Join-Path $Tools 'ollama app.exe' }
$CardMb = 15000         # what a 16 GB card reports is 16000 or a little more
$ProgramGb = 6          # Ollama's download (2 GB) and what it unpacks
$ModelGb = 7
$SpareGb = 2
$Title = 'Set up AI voices'
$OwnMantella = 'replaces the settings of the Mantella you already use. The old ones are kept as config.ini.before-coop in Documents\My Games\Mantella'
$Utf8 = New-Object System.Text.UTF8Encoding $false
$Invariant = [Globalization.CultureInfo]::InvariantCulture

function Read-Json([string]$Path) {
    try { if (Test-Path -LiteralPath $Path) { return ([IO.File]::ReadAllText($Path) | ConvertFrom-Json) } } catch {}
    return $null
}

function Get-FolderKey([string]$Path) {
    # the same key the launcher, the update window and the updater use
    $sha = [Security.Cryptography.SHA256]::Create()
    try { return ([BitConverter]::ToString($sha.ComputeHash($Utf8.GetBytes($Path.TrimEnd('\').ToLowerInvariant())))).Replace('-', '').Substring(0, 16).ToLowerInvariant() }
    finally { $sha.Dispose() }
}

if ($Unattended -or $CheckOnly) {
    # ============================================================== the work (no window)
    try { [Console]::OutputEncoding = $Utf8 } catch {}
    # Events: check {items, missing, mantella}, step {id, state, text}, progress {done, total}, note {text}, warn {text},
    # finish {code, kind, head, text, items, detail, link}
    $script:End = $null
    $script:Stopped = $false
    $script:LookedAt = [datetime]::MinValue
    $script:LastLine = ''
    $script:WindowPid = 0
    if ($env:SKYCOOP_WINDOW_PID) { [void][int]::TryParse($env:SKYCOOP_WINDOW_PID, [ref]$script:WindowPid) }

    function Emit([hashtable]$E) {
        if (-not $EventFile) { return }
        $line = (ConvertTo-Json -InputObject $E -Compress -Depth 6) + "`n"
        for ($i = 0; $i -lt 40; $i++) {
            try { [IO.File]::AppendAllText($EventFile, $line, $Utf8); return } catch { Start-Sleep -Milliseconds 50 }
        }
    }

    # The log may end up in a chat or in public: no Windows user name, no folder that may have a person's name, no address, no login
    $Documents = ([string][Environment]::GetFolderPath('MyDocuments')).TrimEnd('\')
    function Hide-Private([string]$Text) {
        $Text = $Text -replace [regex]::Escape($Root), '<this folder>'
        if ($Documents) { $Text = $Text -replace [regex]::Escape($Documents), '<Documents>' }   # it can be moved to any place
        $Text = $Text -replace '(?i)(?<=Mantella config (?:written:|already set:|at) )(?!<Documents>)[^\r\n]*[\\/](?=config\.ini)', '...\'   # so can Mantella's settings
        if ($env:USERPROFILE) { $Text = $Text -replace [regex]::Escape($env:USERPROFILE), '%USERPROFILE%' }
        $Text = $Text -replace '(?i)([\\/]Users[\\/]+)(?!Public\b)[^\\/:*?"<>|\r\n]+', '$1<user>'
        # folders that people make themselves; what is in Windows' own ones helps to find a reason
        $Text = $Text -replace '(?i)\b([A-Z]:[\\/]+)(?!Windows\b|Program Files|ProgramData\b|Users\b)(?:[^\\/:*?"<>|\r\n]+[\\/]+)+', '$1...\'
        $Text = $Text -replace '(?i)\bOneDrive - [^\\/:*?"<>|\r\n]+', 'OneDrive'   # a school's or company's name
        if ("$env:USERNAME".Length -gt 2) { $Text = $Text -replace ('(?<![\w<%])' + [regex]::Escape($env:USERNAME) + '(?!\w)'), '<user>' }
        $Text = $Text -replace '(?i)(://)[^/\s:@]+:[^/\s@]+@', '$1<login>@'
        $Text = $Text -replace '(?<![\d.])(?!127\.0\.0\.1(?![\d.]))\d{1,3}(\.\d{1,3}){3}(?![\d.])', '<address>'
        return $Text -replace '(?i)(?<![0-9a-f:])(?!::1\b)(?:[0-9a-f]{0,4}:){3,}[0-9a-f]{0,4}', '<address>'
    }

    function Write-Log([string]$Text) {
        $Text = Hide-Private $Text
        try {
            New-Item -ItemType Directory -Force $Work | Out-Null
            [IO.File]::AppendAllText($LogFile, ("{0}  {1}`r`n" -f (Get-Date -Format 's'), $Text), $Utf8)
        } catch {}
    }
    function Say([string]$Text) { Write-Host $Text; if (-not $CheckOnly) { Write-Log $Text } }

    # The end of this run: what happened, and what the person can do. Caught at the bottom of this part.
    function Stop-Run([int]$Code, [string]$Kind, [string]$Head, [string]$Text, [string[]]$Items = @(), [hashtable]$Link = $null, [string]$Detail = '') {
        $script:End = @{ t = 'finish'; code = $Code; kind = $Kind; head = $Head; text = $Text; items = @($Items); link = $Link; detail = (Hide-Private $Detail) }
        throw 'END'
    }

    # Did the person close the window (or is it gone)?
    function Test-Stop {
        if (-not $script:Stopped -and ((Get-Date) - $script:LookedAt).TotalMilliseconds -ge 400) {
            $script:LookedAt = Get-Date
            if ($StopFile -and (Test-Path -LiteralPath $StopFile)) { $script:Stopped = $true }
            elseif ($script:WindowPid -gt 0 -and -not (Get-Process -Id $script:WindowPid -ErrorAction SilentlyContinue)) { $script:Stopped = $true }
        }
        return $script:Stopped
    }
    function Assert-GoOn {
        $script:LookedAt = [datetime]::MinValue
        if (Test-Stop) { Stop-Run 2 'stopped' 'Stopped' 'Nothing is lost: open Set up AI voices again and it goes on where it stopped.' }
        if (Test-Game) { Stop-Game }
    }

    # Run a program without a window and wait for it. $OnLine gets every line it prints and returns $true when that line is not
    # for the log. When the person closes the window meanwhile the program is stopped, unless it has to finish (an installer).
    function Invoke-Program([string]$Exe, [string]$Arguments, [scriptblock]$OnLine = $null, [int]$Seconds = 0, [switch]$MustFinish, [switch]$Quiet) {
        $si = New-Object System.Diagnostics.ProcessStartInfo($Exe, $Arguments)
        $si.UseShellExecute = $false; $si.CreateNoWindow = $true; $si.WorkingDirectory = $Root
        $si.RedirectStandardOutput = $true; $si.RedirectStandardError = $true
        $si.RedirectStandardInput = $true   # and closed: nobody could answer a question it asks
        $si.StandardOutputEncoding = $Utf8; $si.StandardErrorEncoding = $Utf8
        $lines = New-Object 'System.Collections.Generic.List[string]'
        $p = [System.Diagnostics.Process]::Start($si)
        $null = $p.Handle
        $p.StandardInput.Close()
        $readers = @($p.StandardOutput, $p.StandardError)
        $tasks = @($readers[0].ReadLineAsync(), $readers[1].ReadLineAsync())
        $start = Get-Date
        $gone = $null
        while ($tasks[0] -or $tasks[1]) {
            $any = $false
            foreach ($i in 0, 1) {
                while ($tasks[$i] -and $tasks[$i].IsCompleted) {
                    $any = $true
                    $l = $null; try { $l = $tasks[$i].Result } catch {}
                    if ($null -eq $l) { $tasks[$i] = $null; break }
                    $tasks[$i] = $readers[$i].ReadLineAsync()
                    $l = $l.TrimEnd()
                    if (-not $l.Trim()) { continue }
                    if ($OnLine -and (& $OnLine $l)) { continue }
                    $lines.Add($l)
                    $script:LastLine = $l.Trim()
                    if (-not $Quiet) { Write-Log "   $l" }
                }
            }
            if ($any) { continue }
            # something it started may keep its output open for ever
            if ($p.HasExited) { if (-not $gone) { $gone = Get-Date } elseif (((Get-Date) - $gone).TotalSeconds -gt 3) { break } }
            $late = $Seconds -gt 0 -and ((Get-Date) - $start).TotalSeconds -gt $Seconds
            if (-not $p.HasExited -and ($late -or ((Test-Stop) -and -not $MustFinish))) {
                try { & "$env:WINDIR\System32\taskkill.exe" /PID $p.Id /T /F 2>&1 | Out-Null } catch {}
                [void]$p.WaitForExit(5000)
                if (-not $late) { Assert-GoOn }
                return @{ code = -1; lines = $lines }
            }
            Start-Sleep -Milliseconds 60
        }
        $p.WaitForExit()
        return @{ code = $p.ExitCode; lines = $lines }
    }

    function Find-Program([string]$Name, [string[]]$Places = @()) {
        if ($Tools) { $f = Join-Path $Tools "$Name.exe"; if (Test-Path -LiteralPath $f) { return $f }; return $null }
        foreach ($f in $Places) { if (Test-Path -LiteralPath $f) { return $f } }
        $c = Get-Command "$Name.exe" -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($c) { return $c.Source }
        return $null
    }

    # The Python the updater found (update-state.json), else the py launcher: the one that runs the voice relay
    function Get-Python {
        $us = Read-Json (Join-Path $Work 'update-state.json')
        if ($us -and $us.python -and (Test-Path -LiteralPath ([string]$us.python))) { return [string]$us.python }
        if (Get-Command py -CommandType Application -ErrorAction SilentlyContinue) { return 'py' }
        return 'python'
    }

    function Test-Game {
        if ($Tools) { return Test-Path -LiteralPath (Join-Path $Tools 'skyrim-runs') }
        return @(Get-Process -Name SkyrimTogether, SkyrimSE, skse64_loader -ErrorAction SilentlyContinue).Count -gt 0
    }
    function Stop-Game {
        Stop-Run 2 'game' 'Close Skyrim first' 'At the end this setup tries the voices out, and that needs the graphics card for itself. Close Skyrim, then click Try again.'
    }

    # ---------------------------------------------------------- Ollama
    function Read-Ollama([string]$Path, [int]$Seconds = 3) {
        try {
            $q = [Net.WebRequest]::Create($Ollama + $Path)
            $q.Proxy = $null; $q.Timeout = 1000 * $Seconds; $q.ReadWriteTimeout = 1000 * $Seconds
            $r = $q.GetResponse()
            try { return ((New-Object IO.StreamReader($r.GetResponseStream(), $Utf8)).ReadToEnd() | ConvertFrom-Json) } finally { $r.Close() }
        } catch { return $null }
    }
    function Find-Ollama {
        if (Test-Path -LiteralPath $OllamaApp) { return $OllamaApp }
        return Find-Program 'ollama'
    }

    # An environment variable as a program that starts now gets it, not as this one got it
    function Get-Setting([string]$Name) {
        if (-not $Tools) {
            foreach ($where in 'User', 'Machine') { $v = [Environment]::GetEnvironmentVariable($Name, $where); if ($v) { return $v.Trim() } }
        }
        return ([string][Environment]::GetEnvironmentVariable($Name)).Trim()
    }

    # What OLLAMA_HOST makes of Ollama, read the way Ollama reads it. As it should be: only this PC, the usual port
    function Get-OllamaHost {
        $v = Get-Setting 'OLLAMA_HOST'
        $r = @{ set = [bool]$v; network = $false; port = $OllamaPort }
        if (-not $v) { return $r }
        if ($v -match '^http://') { $r.port = 80 } elseif ($v -match '^https://') { $r.port = 443 }
        $v = ($v -replace '^\w+://', '') -replace '/.*$', ''
        $name = $v.Trim('[', ']')
        if ($v -match '^\[(.*)\]:(\d+)$' -or $v -match '^([^:]*):(\d+)$') { $name = $Matches[1]; $r.port = [int]$Matches[2] }
        elseif (-not $v) { $name = '127.0.0.1' }
        $r.network = -not ($name -eq 'localhost' -or $name -like '127.*' -or $name -eq '::1')   # no name before the port: every address
        return $r
    }
    # Does a program here take connections on that port from other devices too?
    function Test-OnNetwork([int]$Port) {
        try {
            return @([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners() |
                Where-Object { $_.Port -eq $Port -and -not [Net.IPAddress]::IsLoopback($_.Address) }).Count -gt 0
        } catch { return $false }
    }
    # A sentence for the person when Ollama is open to the network, or ''
    function Get-NetworkWarning {
        $h = Get-OllamaHost
        if ($h.network) { return 'Ollama on this PC also answers other devices in your network (the Windows setting OLLAMA_HOST). The voices don''t need that. If you didn''t set it on purpose, delete OLLAMA_HOST in Windows'' environment variables.' }
        if (Test-OnNetwork $OllamaPort) { return 'Ollama on this PC also answers other devices in your network. The voices don''t need that: in Ollama''s settings, switch off "Expose Ollama to the network".' }
        return ''
    }

    # Where Ollama keeps its models: the variable, or the folder chosen in its own settings (only its log tells), or the usual one
    function Get-ModelsDir {
        if ($Tools) { return Join-Path $Tools 'models' }
        $v = Get-Setting 'OLLAMA_MODELS'
        if ($v) { return $v }
        try {
            $fs = [IO.File]::Open((Join-Path $env:LOCALAPPDATA 'Ollama\server.log'), 'Open', 'Read', 'ReadWrite, Delete')
            try {
                $sr = New-Object IO.StreamReader($fs, $Utf8)
                for ($i = 0; $i -lt 30 -and -not $sr.EndOfStream; $i++) {
                    if ($sr.ReadLine() -match '[ \[]OLLAMA_MODELS:(.+?) OLLAMA_[A-Z_]+:') { return $Matches[1].Replace('\\', '\') }
                }
            } finally { $fs.Dispose() }
        } catch {}
        return Join-Path $env:USERPROFILE '.ollama\models'
    }

    # What is here already: {ollama, model, gone (GB of a download that broke off), dir}
    function Get-Parts {
        $dir = Get-ModelsDir
        $r = @{ ollama = $false; model = $false; gone = 0.0; dir = $dir }
        $tags = Read-Ollama '/api/tags'
        $r.ollama = [bool]$tags -or [bool](Find-Ollama)
        if ($tags) { $r.model = @($tags.models | Where-Object { $_.name -match '^(mantella-qwen3\.5-9b(:latest)?|qwen3\.5:9b)$' }).Count -gt 0 }
        else { $r.model = [bool](@(Get-ChildItem -Path (Join-Path $dir 'manifests*\*\library\qwen3.5\9b'), (Join-Path $dir 'manifests*\*\library\mantella-qwen3.5-9b\latest') -ErrorAction SilentlyContinue).Count) }
        if (-not $r.model) {
            try {
                foreach ($f in @(Get-ChildItem -LiteralPath (Join-Path $dir 'blobs') -Filter '*-partial' -File -ErrorAction Stop)) {
                    # it has its full length from the start: only what is on the disk already counts
                    if (-not ('SkyCoopVoices.Disk' -as [type])) {
                        Add-Type -Namespace SkyCoopVoices -Name Disk -MemberDefinition '[DllImport("kernel32.dll", CharSet = CharSet.Unicode)] public static extern uint GetCompressedFileSizeW(string file, out uint high);'
                    }
                    $high = [uint32]0
                    $low = [SkyCoopVoices.Disk]::GetCompressedFileSizeW($f.FullName, [ref]$high)
                    $r.gone += ([double]$high * 4294967296 + $low) / 1GB
                }
            } catch {}
        }
        return $r
    }

    function Save-State($Done, [string]$Cannot = '') {
        New-Item -ItemType Directory -Force $Work | Out-Null
        $s = @{ done = $Done }; if ($Cannot) { $s.cannot = $Cannot }
        [IO.File]::WriteAllText($StateFile, ($s | ConvertTo-Json), $Utf8)
    }

    # ---------------------------------------------------------- can this PC do it?
    $StillWorks = 'You can still host, and you still hear the NPCs that the other player talks to.'

    # The NVIDIA card with the most memory {name, mb}; without one {why: none or driver, name}
    function Get-Card {
        $best = $null
        $smi = Find-Program 'nvidia-smi' @("$env:WINDIR\System32\nvidia-smi.exe", "$env:ProgramFiles\NVIDIA Corporation\NVSMI\nvidia-smi.exe")
        if ($smi) {
            foreach ($l in (Invoke-Program $smi '--query-gpu=name,memory.total --format=csv,noheader,nounits' -Seconds 30 -Quiet).lines) {
                if ($l -match '^\s*(.+?)\s*,\s*(\d+)\s*$') { if (-not $best -or [int]$Matches[2] -gt $best.mb) { $best = @{ name = $Matches[1]; mb = [int]$Matches[2] } } }
            }
        }
        if ($best) { return $best }
        $names = @()
        try {
            if ($Tools) { $names = @([IO.File]::ReadAllLines((Join-Path $Tools 'video.txt'))) }
            else { $names = @(Get-CimInstance Win32_VideoController | ForEach-Object { [string]$_.Name }) }
        } catch {}
        $names = @($names | Where-Object { $_ -and $_ -notmatch 'Microsoft|Virtual|Remote|Parsec|DisplayLink|Meta ' })
        $nv = @($names | Where-Object { $_ -match 'NVIDIA|GeForce|Quadro' })
        if ($nv.Count) { return @{ why = 'driver'; name = $nv[0] } }
        # a graphics card before the small one inside the processor
        $names = @(@($names | Where-Object { $_ -match '\b(RX|Arc)\b' }) + $names)
        $first = ''; if ($names.Count) { $first = $names[0] }
        return @{ why = 'none'; name = $first }
    }

    function Get-FreeGb([string]$Drive) {
        if ($Tools) { return [double]::Parse([IO.File]::ReadAllText((Join-Path $Tools 'disk.txt')).Trim(), $Invariant) }
        return (New-Object IO.DriveInfo($Drive)).AvailableFreeSpace / 1GB
    }

    # The drive with the least room for what is still missing: {drive, free, need}, in GB; need 0: everything is here
    function Get-Space($Parts) {
        $need = @{}
        if (-not $Parts.ollama) { $need[[IO.Path]::GetPathRoot($env:LOCALAPPDATA)] = [double]$ProgramGb }
        if (-not $Parts.model) {
            $d = [IO.Path]::GetPathRoot($Parts.dir)
            $need[$d] = [double]$need[$d] + [Math]::Max([double]0, $ModelGb - $Parts.gone)
        }
        $worst = @{ drive = ''; free = 0.0; need = 0.0 }
        foreach ($d in $need.Keys) {
            try { $free = Get-FreeGb $d } catch { continue }   # a network folder, say: Ollama tells if it is full
            $n = $need[$d] + $SpareGb
            if (-not $worst.drive -or $free - $n -lt $worst.free - $worst.need) { $worst = @{ drive = $d.TrimEnd('\'); free = $free; need = $n } }
        }
        return $worst
    }

    # Looks at this PC, tells the window what it found, and ends the run when something is in the way
    function Assert-PC {
        $items = New-Object System.Collections.Generic.List[object]
        $end = $null
        $card = Get-Card
        if ($card.why -eq 'driver') {
            $items.Add(@{ state = 'bad'; text = "Graphics card: $($card.name), but its driver doesn't answer" })
            $end = @(2, 'card-driver', 'The NVIDIA driver doesn''t answer', "This PC has an $($card.name), but its driver doesn't answer. Install the newest driver from nvidia.com, restart the PC, then click Check again.", @(),
                @{ label = 'Open nvidia.com'; url = 'https://www.nvidia.com/drivers' })
        } elseif ($card.why) {
            $what = 'No NVIDIA graphics card was found in this PC.'; if ($card.name) { $what = "This PC has this graphics card: $($card.name)." }
            $items.Add(@{ state = 'bad'; text = 'Graphics card: no NVIDIA card' })
            $end = @(2, 'card-none', 'The AI voices need an NVIDIA card', "$what The voices have only been tried with NVIDIA cards that have 16 GB of memory, so this setup leaves them out here.`n`n$StillWorks")
        } else {
            $gb = [Math]::Round($card.mb / 1024)
            if ($card.mb -ge $CardMb) { $items.Add(@{ state = 'ok'; text = "Graphics card: $($card.name), $gb GB" }) }
            else {
                $items.Add(@{ state = 'bad'; text = "Graphics card: $($card.name), $gb GB (16 GB needed)" })
                $end = @(2, 'card-small', 'This card has too little memory', "The $($card.name) in this PC has $gb GB of memory. The AI voices and Skyrim together need 16 GB: with less, the game would stutter.`n`n$StillWorks")
            }
        }
        $cannot = ''; if ($end -and $end[1] -ne 'card-driver') { $cannot = 'card' }
        $was = Read-Json $StateFile
        if ([string]$was.cannot -ne $cannot) { try { Save-State $was.done $cannot } catch {} }
        if (-not $end -and (-not (Test-Path -LiteralPath $Mirror) -or -not ((Test-Path -LiteralPath $MantellaExe) -or (Test-Path -LiteralPath "$MantellaExe.mohidden")))) {
            $items.Add(@{ state = 'bad'; text = 'Mantella, the mod behind the voices: not installed yet' })
            $end = @(2, 'kit', 'Install the mods first', 'Mantella, the mod behind the AI voices, isn''t installed on this PC yet. Click Update in the Skyrim Co-op window and let it finish. Then click Check again here.')
        }
        $parts = Get-Parts
        $space = Get-Space $parts
        if ($space.drive) {
            $text = 'Free disk space: {0:N0} GB on {1} (about {2:N0} GB needed)' -f [Math]::Floor($space.free), $space.drive, [Math]::Ceiling($space.need)
            if ($space.free -ge $space.need) { $items.Add(@{ state = 'ok'; text = $text }) }
            else {
                $items.Add(@{ state = 'bad'; text = $text })
                if (-not $end) {
                    $end = @(2, 'disk', "Not enough free space on $($space.drive)", ('The AI voices need about {0:N0} GB of free space on {1}, and there are {2:N0} GB now. Make some room, then click Check again.' -f
                        [Math]::Ceiling($space.need), $space.drive, [Math]::Floor($space.free)), @(), @{ label = 'Open storage settings'; url = 'ms-settings:storagesense' })
                }
            }
        }
        if (Test-Game) {
            $items.Add(@{ state = 'bad'; text = 'Skyrim is running' })
            if (-not $end) { $end = @(2, 'game', 'Close Skyrim first', 'At the end this setup tries the voices out, and that needs the graphics card for itself. Close Skyrim, then click Check again.') }
        }
        $warn = Get-NetworkWarning
        if ($warn) { $items.Add(@{ state = 'warn'; text = $warn }) }
        $get = @(); if (-not $parts.ollama) { $get += 'ollama' }; if (-not $parts.model) { $get += 'model' }
        $own = $false   # does this person use Mantella outside the co-op?
        if (-not $end) { try { $own = (Invoke-Program (Get-Python) ('-I -X utf8 "{0}" whose' -f $Mirror) -Seconds 30 -Quiet).lines -contains 'own' } catch {} }
        Emit @{ t = 'check'; items = $items.ToArray(); missing = $get; mantella = $own }
        foreach ($i in $items) { Say "   $($i.text)" }
        if ($own) { Say "   This $OwnMantella" }
        if ($end) { Stop-Run @end }
    }

    # ---------------------------------------------------------- the steps
    function Set-Step([string]$Id, [string]$State, [string]$Text) {
        Emit @{ t = 'step'; id = $Id; state = $State; text = $Text }
        if ($Text) { Say $Text }
    }
    $AskHelp = 'If it happens again, click Send logs in the Skyrim Co-op window, so the reason can be found.'
    $OllamaPage = @{ label = 'Open ollama.com'; url = 'https://ollama.com/download/windows' }

    function Install-Ollama {
        Set-Step 'ollama' 'current' 'Looking for Ollama ...'
        if ((Read-Ollama '/api/version') -or (Find-Ollama)) { return }
        $winget = $null
        if ($Tools -or -not $env:SKYCOOP_NO_INSTALLS) { $winget = Find-Program 'winget' }
        if (-not $winget) {
            Stop-Run 2 'no-winget' 'Please install Ollama yourself' 'Windows can''t install Ollama by itself on this PC. Click Open ollama.com, download Ollama for Windows and run it. You need no account. Then click Try again.' @() $OllamaPage
        }
        Set-Step 'ollama' 'current' 'Installing Ollama, the free program that runs the voices. It is about 2 GB, so this can take a few minutes. If Ollama opens a window of its own, just close it.'
        $size = @{ KB = 1e3; MB = 1e6; GB = 1e9 }
        $r = Invoke-Program $winget 'install -e --id Ollama.Ollama --source winget --silent --accept-package-agreements --accept-source-agreements' -MustFinish -Seconds 10800 -OnLine {
            param($l)
            if ($l -match '([\d.,]+)\s*([KMG]B)\s*/\s*([\d.,]+)\s*([KMG]B)') {
                try {
                    $done = [double]::Parse($Matches[1].Replace(',', '.'), $Invariant) * $size[$Matches[2]]
                    Emit @{ t = 'progress'; done = $done; total = [double]::Parse($Matches[3].Replace(',', '.'), $Invariant) * $size[$Matches[4]] }
                } catch {}
                return $true
            }
            return $l -match '^[\s\-\\|/]*$' -or $l -match '[\u2580-\u259F]'   # its little animation
        }
        if (-not (Find-Ollama)) {
            Stop-Run 2 'ollama-failed' 'Ollama could not be installed' "Check your internet connection and click Try again. If that doesn't help, click Open ollama.com, download Ollama for Windows and run it. Then click Try again." @() $OllamaPage "winget said ($($r.code)): $script:LastLine"
        }
        Say 'Ollama is installed.'
    }

    function Start-Ollama {
        $v = Read-Ollama '/api/version'
        if (-not $v) {
            Set-Step 'ollama' 'current' 'Starting Ollama ...'
            $app = Find-Ollama
            $running = @(Get-Process -Name 'ollama', 'ollama app' -ErrorAction SilentlyContinue | Where-Object { -not $Tools -or "$($_.Path)" -like "$Tools\*" }).Count
            if (-not $running) {
                # through the shell: it stays when this ends, so it must not get this script's output handles
                if ((Split-Path -Leaf $app) -eq 'ollama app.exe') { Start-Process -FilePath $app -ArgumentList '--hide', '--fast-startup' -WorkingDirectory (Split-Path -Parent $app) }
                else { Start-Process -FilePath $app -ArgumentList 'serve' -WindowStyle Hidden }
            }
            $wait = 90; if ($Tools -and $env:SKYCOOP_VOICES_WAIT) { $wait = [int]$env:SKYCOOP_VOICES_WAIT }
            $until = (Get-Date).AddSeconds($wait)
            while (-not ($v = Read-Ollama '/api/version')) {
                Assert-GoOn
                if ((Get-Date) -gt $until) {
                    if ((Get-OllamaHost).port -ne $OllamaPort) {
                        Stop-Run 2 'ollama-port' 'Ollama uses another address on this PC' 'Somebody set Ollama up with an address of its own (the Windows setting OLLAMA_HOST), so the voices can''t find it. Delete OLLAMA_HOST in Windows'' environment variables, restart the PC, then open this setup again.'
                    }
                    Stop-Run 2 'ollama-silent' 'Ollama doesn''t answer' 'Ollama is installed, but it didn''t start. Restart the PC, then open this setup again: it goes on from here.'
                }
                Start-Sleep -Milliseconds 700
            }
        }
        Say "Ollama $($v.version) is running."
        $warn = Get-NetworkWarning
        if ($warn) { Emit @{ t = 'warn'; text = $warn }; Say "NOTE: $warn" }
        Set-Step 'ollama' 'done' ''
    }

    # Without numpy everything works, only quieter: never a reason to stop
    function Install-Numpy([string]$Py) {
        Set-Step 'sound' 'current' 'Adding a small helper that makes the NPCs'' voices louder ...'
        $look = '-I -c "import numpy"'
        if ((Invoke-Program $Py $look -Quiet).code -ne 0) {
            if ($Tools -or -not $env:SKYCOOP_NO_INSTALLS) { [void](Invoke-Program $Py '-I -X utf8 -m pip install --disable-pip-version-check --no-input --only-binary numpy numpy') }
            if ((Invoke-Program $Py $look -Quiet).code -ne 0) {
                $quiet = 'The helper that makes NPCs louder could not be installed. If they are hard to hear, turn Music and Effects down in Skyrim''s sound settings.'
                Emit @{ t = 'warn'; text = $quiet }; Say "NOTE: $quiet"
            }
        }
        Set-Step 'sound' 'done' ''
    }

    function Install-Model([string]$Py) {
        Set-Step 'model' 'current' 'Getting the language model that thinks up what the NPCs say (6.6 GB).'
        $script:Tenth = -1
        $r = Invoke-Program $Py ('-I -X utf8 -u "{0}" setup-host --pull --progress --untested' -f $Mirror) -OnLine {
            param($l)
            if ($l -notmatch '^@pull (\d+) (\d+)$') { return $false }
            $done = [double]$Matches[1]; $total = [double]$Matches[2]
            Emit @{ t = 'progress'; done = $done; total = $total }
            $tenth = [Math]::Floor(10 * $done / $total)
            if ($tenth -ne $script:Tenth) { $script:Tenth = $tenth; Say "   $(10 * $tenth)%" }
            return $true
        }
        if ($r.code -eq 0) { Set-Step 'model' 'done' ''; return }
        $said = $r.lines -join "`n"
        $why = [string](@($r.lines | Where-Object { $_ -notmatch '^(Mantella config|Downloading )' }) | Select-Object -Last 1)
        $why = $why -replace '\s*Run setup-host.*$', ''   # that is for people who type commands
        if ($said -match 'newer version of Ollama') {
            Stop-Run 2 'ollama-old' 'Your Ollama is too old for this model' 'Click Open ollama.com, download Ollama for Windows and run it: it replaces the old version and keeps your models. Then click Try again.' @() $OllamaPage
        }
        if ($said -match 'no space left|not enough space|disk is full') {
            Stop-Run 2 'disk' 'The disk is full' 'Make some room (about 10 GB), then click Try again. The download goes on where it stopped.' @() @{ label = 'Open storage settings'; url = 'ms-settings:storagesense' }
        }
        if ($said -match 'not reachable') { Stop-Run 2 'ollama-silent' 'Ollama doesn''t answer' "Restart the PC, then open this setup again: it goes on from here. $AskHelp" @() $null $why }
        if ($said -match 'Ollama closed the connection') {
            Stop-Run 1 'download' 'The download stopped' "Ollama was closed, or it stopped by itself. Nothing is lost. Click Try again: Ollama starts again and the download goes on where it stopped. $AskHelp" @() $null $why
        }
        if ($said -match 'The download stopped|could not download') {
            Stop-Run 1 'download' 'The download stopped' "Nothing is lost. Check your internet connection and click Try again: it goes on where it stopped. $AskHelp" @() $null $why
        }
        Stop-Run 1 'model' 'The language model could not be set up' "Click Try again. $AskHelp" @() $null $why
    }

    # The programs that hold the most graphics memory, for the person to close: only shown, never logged
    function Get-CardUsers {
        if ($Tools) { try { return @([IO.File]::ReadAllLines((Join-Path $Tools 'gpu-use.txt'))) } catch { return @() } }
        try {
            $by = @{}
            foreach ($x in @(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUProcessMemory -OperationTimeoutSec 20 | Where-Object { $_.DedicatedUsage -gt 50MB })) {
                if ($x.Name -notmatch '^pid_(\d+)_') { continue }
                $p = Get-Process -Id ([int]$Matches[1]) -ErrorAction SilentlyContinue
                if (-not $p -or $p.ProcessName -match '^(ollama|llama-|dwm$|csrss$|explorer$|System$|powershell$)') { continue }
                $n = $p.ProcessName; if ($p.Description) { $n = [string]$p.Description }
                $by[$n] = [double]$by[$n] + [double]$x.DedicatedUsage
            }
            return @($by.GetEnumerator() | Where-Object { $_.Value -ge 300MB } | Sort-Object Value -Descending | Select-Object -First 4 |
                ForEach-Object { '{0} ({1:N1} GB)' -f $_.Key, ($_.Value / 1GB) })
        } catch { return @() }
    }

    function Test-Voices([string]$Py) {
        Set-Step 'test' 'current' 'Trying it out: the model is loaded onto the graphics card and answers once. The first time takes up to a minute.'
        $r = Invoke-Program $Py ('-I -X utf8 -u "{0}" check --reply --ready' -f $Mirror)
        $said = $r.lines -join "`n"
        $share = -1; $took = ''
        if ($said -match 'answered in ([\d.]+) s, (\d+)% on the GPU') { $took = $Matches[1]; $share = [int]$Matches[2] }
        if ($r.code -eq 0 -and $said -match 'all good') { Set-Step 'test' 'done' ''; return $took }
        if ($share -eq 0) {
            Stop-Run 2 'gpu-unused' 'The graphics card wasn''t used' 'The voices work, but on the processor, which is far too slow for a talk. A newer NVIDIA driver usually fixes this: install it, restart the PC, then open this setup again. Until then the voices stay off here, and you can play as before.' @() @{ label = 'Open nvidia.com'; url = 'https://www.nvidia.com/drivers' }
        }
        if ($share -gt 0 -and $share -le 99) {
            Stop-Run 2 'gpu-full' 'Something else fills the graphics card' "Only $share% of the voices' model fits on the card right now, so NPCs would take many seconds to answer. Close other programs that use it, such as browsers, other games and other AI apps. Then click Try again. Until then you can play as before." (Get-CardUsers)
        }
        $detail = @($r.lines | Where-Object { $_ -match 'PROBLEM' } | ForEach-Object { ($_ -replace '^\s*PROBLEM\s*', '').Trim() }) | Select-Object -First 1
        if (-not $detail) { $detail = $script:LastLine }
        if ($said -match 'did not answer') { Stop-Run 1 'no-answer' 'The voices didn''t answer' "Restart the PC, then open this setup again. $AskHelp" @() $null $detail }
        if ($said -match 'Mantella\.exe missing|voice slot missing|is not enabled in the Coop profile') {
            Stop-Run 2 'kit' 'Some mods are missing' 'Click Update in the Skyrim Co-op window and let it finish. Then click Try again here.' @() $null $detail
        }
        Stop-Run 1 'check' 'The voices aren''t ready yet' "Click Try again. $AskHelp" @() $null $detail
    }

    function Invoke-Setup {
        Set-Step 'pc' 'current' 'Looking at this PC ...'
        Assert-PC
        Set-Step 'pc' 'done' ''
        Save-State $false
        Assert-GoOn
        Install-Ollama
        Assert-GoOn
        Start-Ollama
        Assert-GoOn
        $py = Get-Python
        Install-Numpy $py
        Assert-GoOn
        Install-Model $py
        Assert-GoOn
        $took = Test-Voices $py
        Save-State $true
        Stop-Run 0 'ready' 'The AI voices work on this PC' "The test answer took $took seconds, all of it on your graphics card."
    }

    # One run at a time: an earlier one may still finish Ollama's installer after its window was closed
    $lock = $null
    try {
        if ($CheckOnly) { Assert-PC; Stop-Run 0 'can' 'This PC can run the AI voices' '' }
        try { if ((Get-Item -LiteralPath $LogFile -ErrorAction Stop).Length -gt 1MB) { [IO.File]::WriteAllLines($LogFile, @([IO.File]::ReadAllLines($LogFile) | Select-Object -Last 2000), $Utf8) } } catch {}
        Write-Log '---- Set up AI voices'
        $lock = New-Object System.Threading.Mutex($false, ('Local\SkyrimCoopVoicesRun_' + (Get-FolderKey $Root)))
        $until = (Get-Date).AddMinutes(30)
        $told = $false
        while ($true) {
            $got = $false
            try { $got = $lock.WaitOne(400) } catch { $got = $true }   # the other one was stopped: ours now
            if ($got) { break }
            if (-not $told) { $told = $true; Set-Step 'ollama' 'current' 'Ollama is still being installed from the last time. This goes on when that is done ...' }
            if (Test-Stop) { $lock.Dispose(); $lock = $null; Assert-GoOn }
            if ((Get-Date) -gt $until) { $lock.Dispose(); $lock = $null; Stop-Run 1 'busy' 'Another setup is still running' 'Restart the PC, then open this setup again.' }
        }
        Invoke-Setup
    } catch {
        if (-not $script:End) {
            Write-Log "unexpected: $($_.Exception.Message) (line $($_.InvocationInfo.ScriptLineNumber))"
            $script:End = @{ t = 'finish'; code = 1; kind = 'unexpected'; head = 'Something went wrong'; items = @(); link = $null; detail = (Hide-Private $_.Exception.Message)
                text = 'Nothing is lost: click Try again. If it happens again, click Send logs in the Skyrim Co-op window, so the reason can be found.' }
        }
    } finally { if ($lock) { try { $lock.ReleaseMutex() } catch {}; $lock.Dispose() } }
    $e = $script:End
    Say "$($e.head). $($e.text)"
    if ($e.detail) { Say "   $($e.detail)" }
    foreach ($i in $e.items) { Write-Host "   $i" }   # programs of this person that are running: not for the log
    if ($e.link) { Write-Host "   $($e.link.url)" }
    Emit $e
    exit $e.code
}

# ================================================================== the window
if (-not $ShotDir -and $env:SKYCOOP_SHOT_DIR) { $ShotDir = $env:SKYCOOP_SHOT_DIR }   # testing only
if ($Snapshot) { $ShotDir = $Snapshot }
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
try {
    Add-Type -Name Win -Namespace SkyCoopVoices -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
[DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);
[DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
[DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
'@
} catch {}

# One window per folder: starting it again brings the open one to the front
New-Item -ItemType Directory -Force -Path $RunDir | Out-Null
$HwndFile = Join-Path $RunDir 'window.hwnd'
$Mutex = $null
if (-not $Snapshot) {
    $Mutex = New-Object System.Threading.Mutex($false, ('Local\SkyrimCoopVoicesWindow_' + (Get-FolderKey $Root)))
    $owned = $false
    try { $owned = $Mutex.WaitOne(0) } catch { $owned = $true }   # abandoned by a window that crashed: ours now
    if (-not $owned) {
        try {
            $h = [IntPtr][long]([IO.File]::ReadAllText($HwndFile).Trim())
            if ([SkyCoopVoices.Win]::IsIconic($h)) { [void][SkyCoopVoices.Win]::ShowWindow($h, 9) }
            [void][SkyCoopVoices.Win]::SetForegroundWindow($h)
        } catch {}
        exit 0
    }
}
Get-ChildItem -LiteralPath $RunDir -File -ErrorAction SilentlyContinue | Where-Object { $_.Name -match '^(events|stop)-' -and $_.LastWriteTime -lt (Get-Date).AddDays(-14) } |
    Remove-Item -Force -ErrorAction SilentlyContinue
try { [void][SkyCoopVoices.Win]::SetProcessDPIAware() } catch {}
[System.Windows.Forms.Application]::EnableVisualStyles()

$ui = @{
    proc = $null; kind = ''; events = $null; stopFile = $null; evPos = 0; view = $null; finished = $null; step = ''; stepAt = Get-Date
    exitCode = 2; busy = $false; shotN = 0; rates = $null; bytes = -1.0; moved = Get-Date; lastTotal = 0.0; warns = @(); ready = $false; tick = 0
}

# Layout numbers are for 100% display scaling; S() scales them to this screen (fonts, in points, scale by themselves).
$g = [System.Drawing.Graphics]::FromHwnd([IntPtr]::Zero)
$Scale = $g.DpiX / 96.0
$g.Dispose()
function S([double]$V) { return [int][Math]::Round($V * $Scale) }
function Pt([double]$X, [double]$Y) { return New-Object System.Drawing.Point((S $X), (S $Y)) }
function Sz([double]$W, [double]$H) { return New-Object System.Drawing.Size((S $W), (S $H)) }

$font = New-Object System.Drawing.Font('Segoe UI', 10)
$small = New-Object System.Drawing.Font('Segoe UI', 9)
$bold = New-Object System.Drawing.Font('Segoe UI Semibold', 10)
$headFont = New-Object System.Drawing.Font('Segoe UI Semibold', 13)
$glyphFont = New-Object System.Drawing.Font('Segoe UI Symbol', 12)
$smallGlyph = New-Object System.Drawing.Font('Segoe UI Symbol', 10)
$bigGlyph = New-Object System.Drawing.Font('Segoe UI Symbol', 24)
$green = [System.Drawing.Color]::FromArgb(24, 128, 56)
$orange = [System.Drawing.Color]::FromArgb(196, 98, 0)
$red = [System.Drawing.Color]::FromArgb(180, 30, 30)
$blue = [System.Drawing.Color]::FromArgb(0, 95, 184)
$grey = [System.Drawing.Color]::FromArgb(150, 150, 150)
$dim = [System.Drawing.Color]::DimGray
$Glyph = @{ done = [string][char]0x2714; current = [string][char]0x25B6; person = [string][char]0x25CF; wait = [string][char]0x25CB; failed = [string][char]0x2716 }
$GlyphColor = @{ done = $green; current = $blue; person = $orange; wait = $grey; failed = $red }

$form = New-Object System.Windows.Forms.Form
$form.Text = $Title
$form.AutoScaleMode = [System.Windows.Forms.AutoScaleMode]::None
$form.ClientSize = Sz 760 510
$form.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::FixedSingle
$form.MaximizeBox = $false
$form.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterScreen
$form.Font = $font
$form.BackColor = [System.Drawing.Color]::FromArgb(250, 250, 248)
foreach ($exe in (Join-Path $Root 'MO2\mods\Skyrim Together Reborn\SkyrimTogetherReborn\SkyrimTogether.exe'), (Join-Path $Root 'MO2\Stock Game\SkyrimSE.exe')) {
    try { if (Test-Path -LiteralPath $exe) { $form.Icon = [System.Drawing.Icon]::ExtractAssociatedIcon($exe); break } } catch {}
}

function Add-Label($Parent, [double]$X, [double]$Y, [double]$W, [double]$H, [string]$Text = '', $Font = $font, $Color = $null) {
    $l = New-Object System.Windows.Forms.Label
    $l.Location = Pt $X $Y
    $l.Size = Sz $W $H
    $l.Text = $Text
    $l.Font = $Font
    $l.AutoEllipsis = $true
    $l.UseMnemonic = $false
    if ($Color) { $l.ForeColor = $Color }
    $Parent.Controls.Add($l)
    return $l
}
function Add-Button($Parent, [double]$X, [double]$Y, [double]$W, [double]$H, [string]$Text) {
    $b = New-Object System.Windows.Forms.Button
    $b.Location = Pt $X $Y
    $b.Size = Sz $W $H
    $b.Text = $Text
    $b.FlatStyle = [System.Windows.Forms.FlatStyle]::System
    $Parent.Controls.Add($b)
    return $b
}
function New-Card {
    $p = New-Object System.Windows.Forms.Panel
    $p.Location = Pt 232 84
    $p.Size = Sz 508 406
    $p.BackColor = [System.Drawing.Color]::White
    $p.BorderStyle = [System.Windows.Forms.BorderStyle]::FixedSingle
    $p.Visible = $false
    $form.Controls.Add($p)
    return $p
}

[void](Add-Label $form 20 10 720 38 $Title (New-Object System.Drawing.Font('Segoe UI Semibold', 17)))
[void](Add-Label $form 22 50 720 22 'Talk to the NPCs with your own microphone, and hear them answer' $small $dim)

$Steps = @(
    @{ id = 'pc'; name = 'This PC' }, @{ id = 'ollama'; name = 'Ollama' }, @{ id = 'sound'; name = 'Louder voices' },
    @{ id = 'model'; name = 'Language model' }, @{ id = 'test'; name = 'First answer' }, @{ id = 'mic'; name = 'Your microphone' }
)
$listPanel = New-Object System.Windows.Forms.Panel
$listPanel.Location = Pt 20 84
$listPanel.Size = Sz 196 406
$listPanel.BackColor = [System.Drawing.Color]::White
$listPanel.BorderStyle = [System.Windows.Forms.BorderStyle]::FixedSingle
$form.Controls.Add($listPanel)
[void](Add-Label $listPanel 14 10 170 24 'Steps' $bold)
for ($i = 0; $i -lt $Steps.Count; $i++) {
    $y = 42 + $i * 36
    $Steps[$i].glyph = Add-Label $listPanel 12 $y 26 28 $Glyph.wait $glyphFont $grey
    $Steps[$i].label = Add-Label $listPanel 40 ($y + 3) 150 26 $Steps[$i].name $font $grey
    $Steps[$i].state = 'wait'
}
function Set-StepState([string]$Id, [string]$State) {
    foreach ($s in $Steps) {
        if ($s.id -ne $Id) { continue }
        $s.state = $State
        $s.glyph.Text = $Glyph[$State]; $s.glyph.ForeColor = $GlyphColor[$State]
        if ($State -eq 'wait') { $s.label.ForeColor = $grey } else { $s.label.ForeColor = [System.Drawing.Color]::Black }
        if ($State -eq 'current' -or $State -eq 'person') { $s.label.Font = $bold } else { $s.label.Font = $font }
    }
}

$cards = @{}
# --- what it does, and a look at this PC
$cards.intro = New-Card
[void](Add-Label $cards.intro 20 14 468 28 'What you get' $headFont)
[void](Add-Label $cards.intro 20 44 468 56 ('You can start a talk with nearly every NPC and simply speak: they answer out loud, and both of you hear it, whoever hosts. ' +
    'Everything runs on this PC: it costs nothing, and what you say is not sent to anybody.') $small)
[void](Add-Label $cards.intro 20 104 468 22 'What it does' $bold)
$iWhat = Add-Label $cards.intro 20 126 468 70 '' $small
[void](Add-Label $cards.intro 20 198 468 22 'This PC (it needs an NVIDIA graphics card with 16 GB of memory)' $bold)
$iRows = @()
for ($i = 0; $i -lt 4; $i++) { $iRows += , @((Add-Label $cards.intro 20 (221 + 24 * $i) 22 22 '' $smallGlyph), (Add-Label $cards.intro 44 (222 + 24 * $i) 444 22 '' $small)) }
$iStart = Add-Button $cards.intro 20 348 220 42 $Title
$iStart.Font = $bold
$iClose = Add-Button $cards.intro 252 348 120 42 'Not now'

# --- working
$cards.work = New-Card
$wHead = Add-Label $cards.work 20 18 468 30 'Starting ...' $headFont
$wText = Add-Label $cards.work 20 54 468 62 '' $font
$wBar = New-Object System.Windows.Forms.ProgressBar
$wBar.Location = Pt 20 124
$wBar.Size = Sz 468 16
$wBar.Maximum = 1000
$wBar.MarqueeAnimationSpeed = 30
$wBar.Style = [System.Windows.Forms.ProgressBarStyle]::Marquee
$cards.work.Controls.Add($wBar)
$wDetail = Add-Label $cards.work 20 148 468 42 '' $small $dim
$wWarn = Add-Label $cards.work 20 200 468 84 '' $small $orange
[void](Add-Label $cards.work 20 312 468 76 ("You can use the PC meanwhile, only don't start Skyrim yet.`r`n" +
    'You can close this window at any time. Nothing is lost: open it again from the Skyrim Co-op window and it goes on where it stopped.') $small $dim)

# --- the person has to do something, or it failed
$cards.stop = New-Card
$sGlyph = Add-Label $cards.stop 16 12 46 50 '' $bigGlyph
$sHead = Add-Label $cards.stop 64 22 426 32 '' $headFont
$sText = Add-Label $cards.stop 20 74 468 118 '' $font
$sItemsHead = Add-Label $cards.stop 20 196 468 22 'These use the most of it now:' $small $dim
$sItems = Add-Label $cards.stop 20 218 468 76 '' $font
$sDetail = Add-Label $cards.stop 20 300 468 38 '' $small $dim
$sMain = Add-Button $cards.stop 20 348 140 42 'Try again'
$sLink = Add-Button $cards.stop 170 348 186 42 ''
$sClose = Add-Button $cards.stop 366 348 122 42 'Close'

# --- done
$cards.done = New-Card
[void](Add-Label $cards.done 16 12 46 50 $Glyph.done $bigGlyph $green)
$dHead = Add-Label $cards.done 64 22 426 32 '' $headFont $green
$dText = Add-Label $cards.done 20 70 468 24 '' $font
[void](Add-Label $cards.done 20 102 468 22 'One last thing: your microphone' $bold)
[void](Add-Label $cards.done 20 124 468 56 ("NPCs hear the microphone that is Windows' default. Open the sound settings and look under Input: the right microphone should be " +
    'picked, and its bar should move when you speak.') $small)
$dMic = Add-Button $cards.done 20 182 220 34 'Open sound settings'
[void](Add-Label $cards.done 20 232 468 22 'Done: click Play' $bold)
[void](Add-Label $cards.done 20 254 468 38 ('Click Play in the Skyrim Co-op window. In the game, talk to an NPC and pick "I want to speak with you", or cast the Mantella ' +
    'spell on them. Then just speak.') $small)
$dWarn = Add-Label $cards.done 20 294 468 50 '' (New-Object System.Drawing.Font('Segoe UI', 8.5)) $orange
$dClose = Add-Button $cards.done 20 348 140 42 'Close'

# ------------------------------------------------------------------ views
function Write-WindowError($Err) {
    try { [IO.File]::AppendAllText((Join-Path $RunDir 'window-errors.log'), ("{0:s} {1} (line {2})`r`n" -f (Get-Date), $Err.Exception.Message, $Err.InvocationInfo.ScriptLineNumber), $Utf8) } catch {}
}
function Save-Shot([string]$Tag) {
    if (-not $ShotDir -or -not $form.Visible) { return }
    try {
        New-Item -ItemType Directory -Force -Path $ShotDir | Out-Null
        $ui.shotN++
        $bmp = New-Object System.Drawing.Bitmap($form.Width, $form.Height)
        $form.DrawToBitmap($bmp, (New-Object System.Drawing.Rectangle(0, 0, $form.Width, $form.Height)))
        $bmp.Save((Join-Path $ShotDir ('{0:D2}-{1}.png' -f $ui.shotN, $Tag)), [System.Drawing.Imaging.ImageFormat]::Png)
        $bmp.Dispose()
        $st = [ordered]@{ n = $ui.shotN; tag = $Tag; view = $ui.view; step = $ui.step; kind = ''; code = $null; head = $wHead.Text; text = $wText.Text; detail = $wDetail.Text
                          items = $sItems.Text; bar = $wBar.Value; start = $iStart.Enabled; warn = $wWarn.Text; steps = [ordered]@{}; rows = @($iRows | ForEach-Object { $_[1].Text }) }
        foreach ($s in $Steps) { $st.steps[$s.id] = $s.state }
        if ($ui.finished) { $st.kind = $ui.finished.kind; $st.code = $ui.finished.code }
        if ($ui.view -eq 'stop') { $st.head = $sHead.Text; $st.text = $sText.Text; $st.detail = $sDetail.Text }
        $tmp = Join-Path $ShotDir 'state.tmp'
        [IO.File]::WriteAllText($tmp, (ConvertTo-Json -InputObject $st -Depth 4), $Utf8)
        Move-Item -LiteralPath $tmp -Destination (Join-Path $ShotDir 'state.json') -Force
    } catch { Write-WindowError $_ }
}
function Show-View([string]$Name) {
    foreach ($k in $cards.Keys) { $cards[$k].Visible = ($k -eq $Name) }
    $changed = $ui.view -ne $Name
    $ui.view = $Name
    if ($changed) { $form.Refresh() }
}
function Open-Page([string]$Url) {
    if ($env:SKYCOOP_NO_BROWSER) { [IO.File]::AppendAllText((Join-Path $RunDir 'opened.txt'), "$Url`r`n", $Utf8); return }   # testing only
    try { Start-Process $Url } catch { [void][System.Windows.Forms.MessageBox]::Show($form, "Could not open $Url", $Title) }
}
# The box of the step list shows what a run came to: every step before this one is done
function Show-What([string[]]$Missing, [bool]$Own = $false) {
    $l = @()
    if ($Missing -contains 'ollama') { $l += 'installs Ollama, the free program that runs the voices (about 2 GB)' } else { $l += 'uses the Ollama that is already on this PC' }
    if ($Missing -contains 'model') { $l += "downloads the voices' language model (6.6 GB)" } else { $l += "uses the language model that is already here: no big download" }
    if ($Own) { $l += $OwnMantella } else { $l += "sets up Mantella, the mod behind the voices, for Windows' default microphone" }
    $iWhat.Text = ($l | ForEach-Object { [string][char]0x2022 + ' ' + $_ }) -join "`r`n"
}
function Show-Intro($Items) {
    for ($i = 0; $i -lt $iRows.Count; $i++) {
        $gl = $iRows[$i][0]; $tx = $iRows[$i][1]
        $gl.Visible = $tx.Visible = $i -lt @($Items).Count   # an empty one would cover the long text above it
        $gl.Text = ''; $tx.Text = ''
        if ($i -ge @($Items).Count) { continue }
        $it = @($Items)[$i]
        $gl.Text = @{ ok = $Glyph.done; bad = $Glyph.failed; warn = $Glyph.person; look = $Glyph.wait }[[string]$it.state]
        $gl.ForeColor = @{ ok = $green; bad = $red; warn = $orange; look = $grey }[[string]$it.state]
        $tx.Text = [string]$it.text
        $tx.Size = Sz 444 22
        if ($it.state -eq 'warn') { $tx.Size = Sz 444 (22 * [Math]::Min(3, $iRows.Count + 1 - $i) - 2) }   # the only long one, and always the last
    }
    $iStart.Enabled = $ui.ready
    Show-View 'intro'
}

function Show-Progress([double]$Done, [double]$Total) {
    if ($Total -le 0) { return }
    $now = Get-Date
    if (-not $ui.rates -or $Total -ne $ui.lastTotal -or $Done -lt $ui.bytes) { $ui.rates = New-Object System.Collections.Generic.List[object]; $ui.bytes = -1.0; $ui.lastTotal = $Total }
    if ($Done -gt $ui.bytes) { $ui.bytes = $Done; $ui.moved = $now }
    $ui.rates.Add(@($now, $Done))
    while ($ui.rates.Count -gt 2 -and ($now - $ui.rates[0][0]).TotalSeconds -gt 15) { $ui.rates.RemoveAt(0) }
    $wBar.Style = [System.Windows.Forms.ProgressBarStyle]::Continuous
    $wBar.Value = [int][Math]::Max([double]0, [Math]::Min([double]1000, 1000.0 * $Done / $Total))
    if ($Done -ge $Total) {
        $wBar.Style = [System.Windows.Forms.ProgressBarStyle]::Marquee
        $wDetail.Text = 'Everything is here. Putting it in place (up to a few minutes) ...'
        return
    }
    $t = '{0:N1} of {1:N1} GB' -f ($Done / 1e9), ($Total / 1e9)
    $secs = ($now - $ui.rates[0][0]).TotalSeconds
    $rate = 0.0; if ($secs -ge 2) { $rate = ($Done - $ui.rates[0][1]) / $secs }
    if ($rate -gt 50000) {
        $left = ($Total - $Done) / $rate / 60
        $t += ', {0:N1} MB per second' -f ($rate / 1e6)
        if ($left -lt 1) { $t += ', less than a minute left' } elseif ($left -lt 90) { $t += ', about {0:N0} min left' -f [Math]::Ceiling($left) } else { $t += ', about {0:N1} hours left' -f ($left / 60) }
    }
    $wDetail.Text = $t
}

function Show-Warnings { $wWarn.Text = $ui.warns -join "`r`n"; $dWarn.Text = $ui.warns -join ' ' }

function Show-Finish($E) {
    if ($ui.finished) { return }
    $ui.finished = $E
    $code = [int]$E.code
    if ($code -eq 0) {
        $ui.exitCode = 0
        foreach ($s in $Steps) { if ($s.id -ne 'mic') { Set-StepState $s.id 'done' } }
        Set-StepState 'mic' 'person'
        $dHead.Text = [string]$E.head
        $dText.Text = [string]$E.text
        Show-View 'done'
        return
    }
    $state = 'person'; if ($code -eq 1) { $state = 'failed' }
    $at = $ui.step; if (-not $at) { $at = 'pc' }
    Set-StepState $at $state
    $sGlyph.Text = $Glyph[$state]; $sGlyph.ForeColor = $GlyphColor[$state]
    $sHead.Text = [string]$E.head
    $sText.Text = ([string]$E.text) -replace "`r?`n", "`r`n"
    $items = @($E.items | Where-Object { $_ })
    $sItemsHead.Visible = $items.Count -gt 0
    $sItems.Text = ($items | ForEach-Object { [string][char]0x2022 + ' ' + $_ }) -join "`r`n"
    $sDetail.Text = ''; if ($E.detail) { $sDetail.Text = 'Details: ' + [string]$E.detail }
    $sMain.Visible = @('card-small', 'card-none') -notcontains [string]$E.kind
    if ($ui.kind -eq 'check') { $sMain.Text = 'Check again' } else { $sMain.Text = 'Try again' }
    $sLink.Visible = [bool]$E.link
    if ($E.link) { $sLink.Text = [string]$E.link.label; $sLink.Tag = [string]$E.link.url }
    Show-View 'stop'
}

function Invoke-Event($E) {
    switch ([string]$E.t) {
        'check' { if ($ui.kind -eq 'check') { $ui.items = $E.items; Show-What @($E.missing) ([bool]$E.mantella) } }
        'step' {
            $ui.step = [string]$E.id
            Set-StepState $ui.step ([string]$E.state)
            if ([string]$E.state -ne 'current') { return }
            $idx = 0; foreach ($s in $Steps) { $idx++; if ($s.id -eq $ui.step) { $wHead.Text = 'Step {0} of {1}: {2}' -f $idx, $Steps.Count, $s.name } }
            $wText.Text = [string]$E.text
            $wDetail.Text = ''
            $wBar.Style = [System.Windows.Forms.ProgressBarStyle]::Marquee
            $ui.stepAt = Get-Date; $ui.rates = $null
        }
        'progress' { Show-Progress ([double]$E.done) ([double]$E.total) }
        'warn' { if ($ui.warns -notcontains [string]$E.text) { $ui.warns += [string]$E.text }; Show-Warnings }
        'finish' {
            if ($ui.kind -eq 'check' -and [int]$E.code -eq 0) { $ui.ready = $true; Set-StepState 'pc' 'done'; $ui.finished = $E; Show-Intro $ui.items }
            else { Show-Finish $E }
            try { $form.Activate() } catch {}   # flashes the taskbar button when another window has the focus
        }
    }
}

# Slow without news: say how long it has been, or that the line is down
function Show-Waiting {
    if ($ui.view -ne 'work') { return }
    $now = Get-Date
    if ($ui.rates) {
        if ($ui.bytes -lt $ui.lastTotal -and ($now - $ui.moved).TotalSeconds -gt 40) { $wDetail.Text = '{0:N1} of {1:N1} GB. Waiting for the internet: it goes on by itself.' -f ($ui.bytes / 1e9), ($ui.lastTotal / 1e9) }
        return
    }
    $min = [Math]::Floor(($now - $ui.stepAt).TotalMinutes)
    if ($min -eq 1) { $wDetail.Text = 'One minute so far. It is still working.' } elseif ($min -gt 1) { $wDetail.Text = "$min minutes so far. It is still working." }
}

# ------------------------------------------------------------------ the hidden run
function Start-Work([string]$Kind) {   # check: only look at this PC; run: do it
    $ui.kind = $Kind; $ui.finished = $null; $ui.step = ''; $ui.evPos = 0; $ui.rates = $null; $ui.exitCode = 2
    if ($Kind -eq 'check') {
        $ui.ready = $false; $ui.items = @()
        foreach ($s in $Steps) { Set-StepState $s.id 'wait' }
        Set-StepState 'pc' 'current'
        Show-What @('ollama', 'model')
        Show-Intro @(@{ state = 'look'; text = 'Looking at your graphics card and disk ...' })
    } else {
        $ui.warns = @(); Show-Warnings
        foreach ($s in $Steps) { Set-StepState $s.id 'wait' }
        $wHead.Text = 'Starting ...'; $wText.Text = ''; $wDetail.Text = ''
        $wBar.Style = [System.Windows.Forms.ProgressBarStyle]::Marquee
        $ui.stepAt = Get-Date
        Show-View 'work'
    }
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
    $ui.events = Join-Path $RunDir "events-$stamp.jsonl"
    $ui.stopFile = Join-Path $RunDir "stop-$stamp"
    [IO.File]::WriteAllText($ui.events, '', $Utf8)
    $how = '-Unattended'; if ($Kind -eq 'check') { $how = '-CheckOnly' }
    $si = New-Object System.Diagnostics.ProcessStartInfo($PsExe, "-NoLogo -NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" $how -EventFile `"$($ui.events)`" -StopFile `"$($ui.stopFile)`"")
    $si.UseShellExecute = $false
    $si.CreateNoWindow = $true
    $si.WorkingDirectory = $Root
    if ($si.EnvironmentVariables.ContainsKey('PSModulePath')) { $si.EnvironmentVariables.Remove('PSModulePath') }   # a PowerShell 7 parent's breaks 5.1's modules
    $si.EnvironmentVariables['SKYCOOP_WINDOW_PID'] = [string]$PID   # it stops by itself if this window is gone
    $ui.proc = [System.Diagnostics.Process]::Start($si)
}
function Read-Events {
    <# Whole JSON lines that were added to the event file since the last call. #>
    $out = New-Object System.Collections.Generic.List[object]
    try {
        $fs = New-Object IO.FileStream($ui.events, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]'ReadWrite, Delete')
        try {
            if ($fs.Length -le $ui.evPos) { return , $out }
            [void]$fs.Seek($ui.evPos, [IO.SeekOrigin]::Begin)
            $buf = New-Object byte[] ([int]($fs.Length - $ui.evPos))
            $n = $fs.Read($buf, 0, $buf.Length)
        } finally { $fs.Dispose() }
    } catch { return , $out }
    if ($n -le 0) { return , $out }
    $last = [Array]::LastIndexOf($buf, [byte]10, $n - 1)
    if ($last -lt 0) { return , $out }
    $ui.evPos += $last + 1
    foreach ($l in $Utf8.GetString($buf, 0, $last).Split("`n")) { if ($l.Trim()) { try { $out.Add(($l | ConvertFrom-Json)) } catch {} } }
    return , $out
}
function Test-Working { return $ui.proc -and -not $ui.proc.HasExited -and -not $ui.finished }

$iStart.Add_Click({ if ($ui.ready) { Start-Work 'run'; Save-Shot 'started' } })
$iClose.Add_Click({ $form.Close() })
$sMain.Add_Click({ Start-Work $ui.kind })
$sLink.Add_Click({ Open-Page ([string]$sLink.Tag) })
$sClose.Add_Click({ $form.Close() })
$dMic.Add_Click({ Open-Page 'ms-settings:sound' })
$dClose.Add_Click({ $form.Close() })
$form.Add_FormClosing({ param($s, $ev)
    if ($ui.kind -ne 'run' -or -not (Test-Working)) { return }
    if ($ev.CloseReason -ne [System.Windows.Forms.CloseReason]::UserClosing -and $ev.CloseReason -ne [System.Windows.Forms.CloseReason]::None) { return }   # Windows shuts down
    $what = 'Nothing is lost: open it again from the Skyrim Co-op window and it goes on where it stopped.'
    if ($ui.step -eq 'ollama') { $what = 'If Ollama is being installed right now, that finishes by itself. The rest goes on when you open this window again from the Skyrim Co-op window.' }
    elseif ($ui.step -eq 'model') { $what += "`r`n`r`nIf you restart the PC before that, the download may have to start from the beginning." }
    $r = [System.Windows.Forms.MessageBox]::Show($form, "Close this window and stop for now?`r`n`r`n$what", $Title, [System.Windows.Forms.MessageBoxButtons]::YesNo, [System.Windows.Forms.MessageBoxIcon]::Question)
    if ($r -ne [System.Windows.Forms.DialogResult]::Yes) { $ev.Cancel = $true }
})

$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 250
$timer.Add_Tick({
    if ($ui.busy) { return }
    $ui.busy = $true
    try {
        if (-not $ui.proc -or $ui.finished) { return }
        $gone = $ui.proc.HasExited   # asked before the last events are read
        $before = "$($ui.view)/$($ui.step)"
        foreach ($e in (Read-Events)) { try { Invoke-Event $e } catch { Write-WindowError $_ } }
        if ($gone -and -not $ui.finished) {
            Show-Finish ([pscustomobject]@{ code = 1; kind = 'unexpected'; head = 'Something went wrong'; items = @(); link = $null; detail = "it ended with code $($ui.proc.ExitCode)"
                text = 'Nothing is lost: click Try again. If it happens again, click Send logs in the Skyrim Co-op window, so the reason can be found.' })
        }
        $ui.tick++
        if (($ui.tick % 8) -eq 0) { Show-Waiting }
        if ($ShotDir -and ($ui.finished -or $before -ne "$($ui.view)/$($ui.step)" -or ($ui.tick % 8) -eq 0)) { Save-Shot "$($ui.view)-$($ui.step)" }
    } catch {
        Write-WindowError $_
    } finally { $ui.busy = $false }
})

# ------------------------------------------------------------------ pictures of every view, with made-up values
if ($Snapshot) {
    $form.StartPosition = [System.Windows.Forms.FormStartPosition]::Manual
    $form.Location = New-Object System.Drawing.Point(-4000, -4000)
    $form.ShowInTaskbar = $false
    $form.Show()
    function Show-Sample([string]$Kind, [string]$Tag, [object[]]$Events) {
        $ui.kind = $Kind; $ui.finished = $null; $ui.step = ''; $ui.ready = $false; $ui.warns = @(); $ui.rates = $null; Show-Warnings
        foreach ($s in $Steps) { Set-StepState $s.id 'wait' }
        foreach ($e in $Events) { Invoke-Event ([pscustomobject]$e) }
        if ($Kind -eq 'run' -and -not $ui.finished) { Show-View 'work' }
        $until = (Get-Date).AddSeconds(1.5)   # the bar moves slowly to its place
        do { [System.Windows.Forms.Application]::DoEvents(); Start-Sleep -Milliseconds 30 } while ((Get-Date) -lt $until -and $ui.view -eq 'work')
        Save-Shot $Tag
    }
    $card = @{ state = 'ok'; text = 'Graphics card: NVIDIA GeForce RTX 5070 Ti, 16 GB' }
    $disk = @{ state = 'ok'; text = 'Free disk space: 212 GB on C: (about 15 GB needed)' }
    $net = 'Ollama on this PC also answers other devices in your network (the Windows setting OLLAMA_HOST). The voices don''t need that. If you didn''t set it on purpose, delete OLLAMA_HOST in Windows'' environment variables.'
    $can = @{ t = 'finish'; code = 0; kind = 'can' }
    $before = @('pc', 'ollama', 'sound') | ForEach-Object { @{ t = 'step'; id = $_; state = 'done' } }
    Show-Intro @(@{ state = 'look'; text = 'Looking at your graphics card and disk ...' }); Show-What @('ollama', 'model'); Save-Shot 'intro-looking'
    Show-Sample 'check' 'intro' @(@{ t = 'check'; items = @($card, $disk); missing = @('ollama', 'model') }, $can)
    Show-Sample 'check' 'intro-mantella' @(@{ t = 'check'; items = @($card, $disk); missing = @('ollama', 'model'); mantella = $true }, $can)
    Show-Sample 'check' 'intro-network' @(@{ t = 'check'; items = @($card, $disk, @{ state = 'warn'; text = $net }); missing = @('model') }, $can)
    Show-Sample 'run' 'work-model' ($before + @(@{ t = 'warn'; text = $net }, @{ t = 'step'; id = 'model'; state = 'current'; text = 'Getting the language model that thinks up what the NPCs say (6.6 GB).' },
        @{ t = 'progress'; done = 2.7e9; total = 6.6e9 }))
    Show-Sample 'run' 'done' ($before + @(@{ t = 'warn'; text = $net }, @{ t = 'finish'; code = 0; kind = 'ready'; head = 'The AI voices work on this PC'; text = 'The test answer took 0.3 seconds, all of it on your graphics card.' }))
    $page = @{ label = 'Open ollama.com'; url = '' }
    $ask = "Check your internet connection and click Try again. If that doesn't help, click Open ollama.com, download Ollama for Windows and run it. Then click Try again."
    Show-Sample 'run' 'stop-link' @(@{ t = 'step'; id = 'pc'; state = 'done' }, @{ t = 'step'; id = 'ollama'; state = 'current'; text = '' },
        @{ t = 'finish'; code = 2; kind = 'ollama-failed'; head = 'Ollama could not be installed'; text = $ask; link = $page; detail = 'winget said (-1978335212): Failed when searching source; results will not be included: winget' })
    Show-Sample 'check' 'stop-disk' @(, @{ t = 'finish'; code = 2; kind = 'disk'; head = 'Not enough free space on C:'; link = @{ label = 'Open storage settings'; url = '' }
        text = 'The AI voices need about 15 GB of free space on C:, and there are 9 GB now. Make some room, then click Check again.' })
    $form.Close()
    return
}

# ------------------------------------------------------------------ run
$form.Add_Shown({
    try { [IO.File]::WriteAllText($HwndFile, [string]$form.Handle.ToInt64()) } catch {}
    $form.TopMost = $true; $form.TopMost = $false; $form.Activate()   # in front, without staying on top
    Start-Work 'check'
    $timer.Start()
})
[void]$form.ShowDialog()
$timer.Stop()
if ($ui.proc -and -not $ui.proc.HasExited) { try { [IO.File]::WriteAllText($ui.stopFile, '') } catch {} }   # it stops by itself, an installer first finishes
try { Remove-Item -LiteralPath $HwndFile -Force -ErrorAction SilentlyContinue } catch {}
exit $ui.exitCode
