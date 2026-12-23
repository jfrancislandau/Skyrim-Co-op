<# : batch portion
@echo off
title Skyrim co-op setup
set "SKYCOOP_SETUP=%~f0"
set "PSModulePath="
setlocal EnableDelayedExpansion
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -Command "Invoke-Expression ([IO.File]::ReadAllText($env:SKYCOOP_SETUP))" & exit /b !errorlevel!
#>
# Source of SkyrimCoop-Setup.cmd, the one-click installer the second player runs (make-friend-kit.ps1 builds
# it: a cmd header plus this file, with the repo and the host's public signing key filled in).
# It goes on in the folder where the setup was started already (or asks for one in a small window), downloads the makers' latest
# release from GitHub, checks its signature, puts the updater and the setup window in place, and opens the setup window
# (tools\friend-setup-window.ps1), which runs tools\update.ps1 underneath and shows every step.
# A release from before the setup window: tools\update.ps1 runs in this console instead, as it used to.
# Keep this file ASCII-only: cmd.exe reads the same file.
$ErrorActionPreference = 'Stop'
$Repo = 'jfrancislandau/Skyrim-Co-op'
$Branch = 'main'
$PubKey = '<RSAKeyValue><Modulus>rU8gVd15HUIVkyVQZEddSfk1IwZlPS6ZznO43L7i9QjeFgX0O4bSVcCEaCT0g2rIniWC9O/K5rYVhRPIhqf9gfxHEq6auHdmULmpCdvN0gYQQ5ntRbRSF9h9IiifDTVTqU76vqaI9fF3uKlnNOCxwbCGpW+ejZt+yV2TUTVqqpn3evlcshSYnyWBMOYa3AAdDS9Ck0+vP44ewDbvHRPhm0cLFxuCzctqNewlu5SVIk12ggABLijUZYqwW2ndqvzTP7gzCm/w07YPmv/6KOdmJCIgd3SJ52fPWPnEvvp2+BhTkjWj5kAakW3JTrAEst5gJpioHyZaR/8H7ySwB7PW/CXBeM3An9t5JRiOguOoXaOmGEzW1EzzU1t4k5X22UfEQ1bHnLchhY0U3OAGqGvE9cqEBE3beWiUQ0wzNjutqwny1Has8sf1f71yrM6aI4y2LLyGih4mE4KGIG5Q5AyiPm7l8YgqqTln296BZ0s2Mu6s+5TvbZM5SBjv8cXuGAe5</Modulus><Exponent>AQAB</Exponent></RSAKeyValue>'
$DefaultDir = 'C:\Games\SkyrimCoop'
$RegKey = 'HKCU:\Software\SkyrimCoop'   # tools\update.ps1 notes the folder there
$NeedGB = 82   # room for everything, as the folder question says it
$Title = 'Skyrim Co-op setup'
$PsExe = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
$Forms = $false
try { Add-Type -AssemblyName System.Windows.Forms, System.Drawing; $Forms = $true } catch {}

function Stop-Setup([string]$Text) {
    Write-Host ''
    Write-Host $Text -ForegroundColor Red
    $shown = $false
    if ($Forms) {
        try { [void][System.Windows.Forms.MessageBox]::Show($Text, $Title, 'OK', 'Error'); $shown = $true } catch {}
    }
    if (-not $shown) { [void](Read-Host 'Press Enter to close this window') }
    exit 1
}

function Test-Kit([string]$Dir) {
    # The key is what this setup puts there first (step 2), so a folder where it was cut off there is a kit too. Not when there is
    # an MO2 already: that is the person's own, and update.ps1 stopped an older setup file there.
    if (-not $Dir) { return $false }
    if (Test-Path -LiteralPath (Join-Path $Dir 'kit\kit-info.json')) { return $true }
    return (Test-Path -LiteralPath (Join-Path $Dir 'kit\update-pubkey.xml')) -and -not (Test-Path -LiteralPath (Join-Path $Dir 'MO2'))
}

function Test-Started([string]$Dir) {
    <# Is there more in this kit folder than the kit itself: Start was clicked on the first page, or something is installed?
       Until then the person can still choose another folder. friend.py other_folder_possible says the same. #>
    if (-not (Test-Kit $Dir)) { return $false }
    if (Test-Path -LiteralPath (Join-Path $Dir 'MO2')) { return $true }
    try { $s = [IO.File]::ReadAllText((Join-Path $Dir '.work\update-state.json')) | ConvertFrom-Json } catch { return $false }
    return [bool]($s.started -or $s.verified_release)
}

function Test-OtherThings([string]$Dir) {
    <# Does this folder hold anything that isn't the kit's? .work alone is a try of this setup that got no download. #>
    if (-not [IO.Directory]::Exists($Dir) -or (Test-Kit $Dir)) { return $false }
    try { foreach ($x in [IO.Directory]::EnumerateFileSystemEntries($Dir)) { if ([IO.Path]::GetFileName($x) -ne '.work') { return $true } } }
    catch { return $true }   # a folder that Windows doesn't let us read
    return $false
}

function Get-SkyrimTrouble([string]$Dir) {
    <# What to say when this folder is in a folder of Skyrim, or has Steam's Skyrim in it; otherwise ''. The setup copies the game
       into its own folder, and a copy into itself never ends. The first page looks again, at the place that Steam names
       (friend.py game_in_the_way). #>
    for ($d = $Dir; $d; $d = [IO.Path]::GetDirectoryName($d)) {
        if ([IO.File]::Exists([IO.Path]::Combine($d, 'SkyrimSE.exe'))) {
            return "This folder belongs to Skyrim. The setup makes a copy of the game, so please choose a folder outside it, for example $DefaultDir."
        }
    }
    if (-not [IO.Directory]::Exists($Dir)) { return '' }
    foreach ($lib in @($Dir) + [IO.Directory]::GetDirectories($Dir)) {   # an older setup file put the kit among other things
        if ([IO.File]::Exists([IO.Path]::Combine($lib, 'steamapps\common\Skyrim Special Edition\SkyrimSE.exe'))) {
            return "Steam's Skyrim is in this folder, and the setup needs a folder of its own. Please choose another one, for example $DefaultDir."
        }
    }
    return ''
}

function Get-Place([string]$Text) {
    <# Where the setup goes for what was typed or picked. dir: that folder, or '' when it can't be used; say: a sentence about it.
       The kit never shares a folder: an update cleans up in it, and one day the person deletes it as a whole. So on a drive
       itself, and in a folder with other things, it gets a folder of its own. #>
    $no = { param($Why) return @{ dir = ''; say = $Why } }
    $p = $Text.Trim().Trim('"').Trim().Replace('/', '\')
    if ($p -match '^[A-Za-z]:$') { $p += '\' }
    if ($p -notmatch '^[A-Za-z]:\\') { return & $no "Please choose a folder on a drive of this PC, for example $DefaultDir." }
    if ($p.Substring(2) -match '[\[\]<>|?*":]') { return & $no 'Please choose another folder. The setup can''t use one with [ ] : < > | ? * or " in its name.' }
    try {
        if (-not (New-Object System.IO.DriveInfo $p.Substring(0, 1)).IsReady) { return & $no "There is no drive $($p.Substring(0, 1).ToUpperInvariant()) on this PC." }
        $p = [IO.Path]::GetFullPath($p)
        if ($p.Length -gt 3) { $p = $p.TrimEnd('\') }
        $dir = $p
        while ($dir.Length -le 3 -or (Test-OtherThings $dir)) { $dir = [IO.Path]::Combine($dir, 'SkyrimCoop') }
        $why = ''; if (-not (Test-Started $dir)) { $why = Get-SkyrimTrouble $dir }
        if ($why) { return & $no $why }
    } catch { return & $no 'Windows can''t use this folder. Please choose another one.' }
    $say = ''; if ($dir -ne $p) { $say = "It gets a folder of its own there: $dir" }
    return @{ dir = $dir; say = $say }
}

function Get-SpaceText([string]$Path) {
    <# What the folder question says about the drive of this folder (from Get-Place): the text, and whether it is good news. #>
    $gb = { param($d) [Math]::Floor($d.AvailableFreeSpace / 1e9) }
    $name = { param($d) $d.Name.Substring(0, 1) }
    try {
        $drive = New-Object System.IO.DriveInfo $Path.Substring(0, 1)
        $text = "Drive $(& $name $drive) has $(& $gb $drive) GB free."
        if ((& $gb $drive) -ge $NeedGB -or (Test-Started $Path)) { return $text, $true }
        $other = [System.IO.DriveInfo]::GetDrives() | Where-Object { $_.DriveType -eq 'Fixed' -and $_.IsReady -and $_.Name -ne $drive.Name -and (& $gb $_) -ge $NeedGB } |
            Sort-Object AvailableFreeSpace -Descending | Select-Object -First 1
        if ($other) { return "$text That is too little. Drive $(& $name $other) has $(& $gb $other) GB: better choose a folder there.", $false }
        return "$text That is too little: choose another drive, or make room first.", $false
    } catch { return '', $true }   # a drive that says nothing about itself
}

function Get-FolderKey([string]$Path) {
    # the same key the setup window and tools\update.ps1 use for their one-at-a-time locks
    $sha = [Security.Cryptography.SHA256]::Create()
    $bytes = (New-Object System.Text.UTF8Encoding $false).GetBytes($Path.TrimEnd('\').ToLowerInvariant())
    return ([BitConverter]::ToString($sha.ComputeHash($bytes))).Replace('-', '').Substring(0, 16).ToLowerInvariant()
}

function Test-Running([string]$Name) {
    $m = $null
    try { if ([System.Threading.Mutex]::TryOpenExisting($Name, [ref]$m)) { $m.Dispose(); return $true } } catch {}
    return $false
}

function Read-Folder([string]$Default) {
    <# A small window asking where to install. Returns the folder, or '' when the person cancels. #>
    if (-not $Forms) {
        Write-Host "Where should it go? Press Enter for $Default, or type another folder. $((Get-SpaceText $Default)[0])"
        Write-Host 'Already have the co-op kit in another folder? Type that folder to update it.'
        Write-Host 'Keep it out of OneDrive, Desktop, Documents and Program Files, and keep the path short.' -ForegroundColor DarkGray
        while ($true) {
            $ans = Read-Host 'Folder'
            if (-not $ans.Trim()) { $ans = $Default }
            $at = Get-Place $ans
            if ($at.say) { Write-Host $at.say }
            if ($at.dir) { return $at.dir }
        }
    }
    try { Add-Type -Name Dpi -Namespace SkyCoopSetupBoot -MemberDefinition '[DllImport("user32.dll")] public static extern bool SetProcessDPIAware();'; [void][SkyCoopSetupBoot.Dpi]::SetProcessDPIAware() } catch {}
    [System.Windows.Forms.Application]::EnableVisualStyles()
    $g = [System.Drawing.Graphics]::FromHwnd([IntPtr]::Zero); $k = $g.DpiX / 96.0; $g.Dispose()
    $f = New-Object System.Windows.Forms.Form
    $f.Text = $Title
    $f.AutoScaleMode = [System.Windows.Forms.AutoScaleMode]::None
    $f.ClientSize = New-Object System.Drawing.Size([int](560 * $k), [int](296 * $k))
    $f.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::FixedDialog
    $f.MaximizeBox = $false; $f.MinimizeBox = $false
    $f.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterScreen
    $f.Font = New-Object System.Drawing.Font('Segoe UI', 10)
    $f.BackColor = [System.Drawing.Color]::FromArgb(250, 250, 248)
    function Add-C($C, [double]$X, [double]$Y, [double]$W, [double]$H) {
        $C.Location = New-Object System.Drawing.Point([int]($X * $k), [int]($Y * $k))
        $C.Size = New-Object System.Drawing.Size([int]($W * $k), [int]($H * $k))
        $f.Controls.Add($C)
        return $C
    }
    $h = Add-C (New-Object System.Windows.Forms.Label) 20 14 520 30
    $h.Text = 'Where should Skyrim Co-op go?'
    $h.Font = New-Object System.Drawing.Font('Segoe UI Semibold', 14)
    $t = Add-C (New-Object System.Windows.Forms.Label) 20 50 520 64
    $t.Text = ('It needs about 82 GB free (91 GB if Steam is on the same drive). Keep it out of OneDrive, the Desktop, Documents and Program Files, ' +
               'and keep the path short (60 letters at most). Already have the co-op kit in another folder? Choose that folder to update it.')
    $t.Font = New-Object System.Drawing.Font('Segoe UI', 9)
    $t.ForeColor = [System.Drawing.Color]::DimGray
    $box = Add-C (New-Object System.Windows.Forms.TextBox) 20 124 410 28
    $box.Text = $Default
    $space = Add-C (New-Object System.Windows.Forms.Label) 20 158 520 68   # up to four lines
    $space.Font = $t.Font
    $say = {
        $at = Get-Place $box.Text
        $s = '', $false
        if ($at.dir) { $s = Get-SpaceText $at.dir }
        $ok.Enabled = [bool]$at.dir
        $space.Text = ($at.say, $s[0] | Where-Object { $_ }) -join "`r`n"
        $space.ForeColor = [System.Drawing.Color]::DimGray
        if (-not $s[1]) { $space.ForeColor = [System.Drawing.Color]::FromArgb(196, 98, 0) }
    }
    $browse = Add-C (New-Object System.Windows.Forms.Button) 440 122 100 32
    $browse.Text = 'Browse ...'
    $browse.FlatStyle = [System.Windows.Forms.FlatStyle]::System
    $browse.Add_Click({
        $d = New-Object System.Windows.Forms.FolderBrowserDialog
        $d.Description = 'Folder for Skyrim Co-op (or your existing co-op kit folder)'
        if ([IO.Directory]::Exists($box.Text)) { $d.SelectedPath = $box.Text }
        if ($d.ShowDialog($f) -eq [System.Windows.Forms.DialogResult]::OK) { $box.Text = $d.SelectedPath }
    })
    $ok = Add-C (New-Object System.Windows.Forms.Button) 290 236 130 40
    $ok.Text = 'Install here'
    $ok.FlatStyle = [System.Windows.Forms.FlatStyle]::System
    $ok.DialogResult = [System.Windows.Forms.DialogResult]::OK
    $cancel = Add-C (New-Object System.Windows.Forms.Button) 430 236 110 40
    $cancel.Text = 'Cancel'
    $cancel.FlatStyle = [System.Windows.Forms.FlatStyle]::System
    $cancel.DialogResult = [System.Windows.Forms.DialogResult]::Cancel
    & $say
    $box.Add_TextChanged($say)
    $f.AcceptButton = $ok
    $f.CancelButton = $cancel
    $f.Add_Shown({ $f.TopMost = $true; $f.TopMost = $false; $f.Activate(); $box.Focus() })
    $r = $f.ShowDialog()
    $dir = (Get-Place $box.Text).dir
    $f.Dispose()
    if ($r -ne [System.Windows.Forms.DialogResult]::OK) { return '' }
    return $dir
}

try {
    try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch {}
    $ProgressPreference = 'SilentlyContinue'
    Write-Host ''
    Write-Host 'Skyrim co-op setup' -ForegroundColor White
    Write-Host 'Installs (or updates) the modded Skyrim co-op setup, exactly as its makers published it.'
    Write-Host ''

    # This runs as a command, which no rule stops. The windows and the updater are script files: they would not even open.
    # The rule of a company or school wins over -ExecutionPolicy Bypass, here as there. (friend.py check_pc has the same words.)
    $rule = ''
    try { $rule = [string](Get-ExecutionPolicy) } catch {}
    if ('Restricted', 'AllSigned' -contains $rule) {
        Stop-Setup ('A rule of the company or school that looks after this PC stops PowerShell scripts, and this setup is made of them. ' +
                    'Ask them, or use a PC of your own.')
    }

    # 1. Where: the folder where it was started already, otherwise ask. A folder that was only looked at (its first page may
    # have said that there is too little space) is what the question suggests; the default is C:\Games\SkyrimCoop.
    $cands = @()
    if ($env:SKYCOOP_SETUP) { $cands += (Split-Path -Parent $env:SKYCOOP_SETUP) }
    try { $cands += [string](Get-ItemProperty -Path $RegKey -ErrorAction Stop).InstallDir } catch {}
    $cands += $DefaultDir
    $dir = $cands | Where-Object { Test-Started $_ } | Select-Object -First 1
    if ($dir) {
        Write-Host "Found your Skyrim co-op folder: $dir" -ForegroundColor Green
        Write-Host 'It will be brought up to date.'
    } else {
        Write-Host 'Choose the folder in the window that opened.'
        $dir = Read-Folder ($cands | Where-Object { (Test-Kit $_) -or $_ -eq $DefaultDir } | Select-Object -First 1)
        if (-not $dir) { Write-Host 'Cancelled: nothing was changed.'; exit 1 }
    }
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $dir = (Resolve-Path -LiteralPath $dir).ProviderPath
    $winPs1 = Join-Path $dir 'tools\friend-setup-window.ps1'

    # Already open for this folder? Bring that window forward instead of downloading under it.
    $key = Get-FolderKey $dir
    if ((Test-Running "Local\SkyrimCoopSetupWindow_$key") -and (Test-Path -LiteralPath $winPs1)) {
        Write-Host 'The setup window is already open: bringing it to the front.'
        & $PsExe -NoLogo -NoProfile -ExecutionPolicy Bypass -File $winPs1 -Mode Install
        exit 0
    }
    if (Test-Running "Local\SkyrimCoopUpdate_$key") {
        Stop-Setup 'An update is already running for this folder in another window. Let it finish (or close it), then run this again.'
    }

    # 2. The host's latest release, checked against the key built into this file.
    $upd = Join-Path $dir '.work\update'
    $staging = Join-Path $upd 'staging'
    $zip = Join-Path $upd 'release.zip'
    New-Item -ItemType Directory -Force -Path $upd | Out-Null
    $url = "https://codeload.github.com/$Repo/zip/refs/heads/$Branch"
    if ($env:SKYCOOP_SOURCE_URL) { $url = $env:SKYCOOP_SOURCE_URL }   # testing only
    Write-Host ''
    Write-Host 'Downloading the latest release ...'
    for ($try = 1; ; $try++) {
        try { Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing -Headers @{ 'User-Agent' = 'SkyrimCoopSetup' }; break }
        catch { if ($try -ge 3) { Stop-Setup "Could not download $url ($($_.Exception.Message)). Check the internet connection and run this again." }; Start-Sleep -Seconds (3 * $try) }
    }
    if (Test-Path -LiteralPath $staging) { Remove-Item -LiteralPath $staging -Recurse -Force }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::ExtractToDirectory($zip, $staging)
    $rel = $staging
    if (-not (Test-Path -LiteralPath (Join-Path $rel 'release.json'))) {
        $rel = (Get-ChildItem -LiteralPath $staging -Directory | Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'release.json') } | Select-Object -First 1).FullName
    }
    if (-not $rel) { Stop-Setup 'The download is not a release of this kit (no release.json). Tell the makers.' }
    $bytes = [IO.File]::ReadAllBytes((Join-Path $rel 'release.json'))
    $sig = [Convert]::FromBase64String(([IO.File]::ReadAllText((Join-Path $rel 'release.sig'))).Trim())
    $rsa = New-Object System.Security.Cryptography.RSACryptoServiceProvider
    $rsa.PersistKeyInCsp = $false
    $rsa.FromXmlString($PubKey)
    if (-not $rsa.VerifyData($bytes, $sig, [Security.Cryptography.HashAlgorithmName]::SHA256, [Security.Cryptography.RSASignaturePadding]::Pkcs1)) {
        Stop-Setup 'SIGNATURE CHECK FAILED: this download was not signed by the makers. Nothing was changed. Tell the makers.'
    }
    $files = ([Text.Encoding]::UTF8.GetString($bytes) | ConvertFrom-Json).files
    $copy = @('kit/update-pubkey.xml', 'tools/update.ps1', 'Update.cmd', 'kit/update-source.json')   # the key first: see Test-Kit
    $window = 'tools/friend-setup-window.ps1'
    if ($files.$window) { $copy += $window }
    foreach ($f in $copy) {
        $p = Join-Path $rel $f
        $hash = ''
        if (Test-Path -LiteralPath $p) {
            $sha = [Security.Cryptography.SHA256]::Create()
            $hash = ([BitConverter]::ToString($sha.ComputeHash([IO.File]::ReadAllBytes($p)))).Replace('-', '').ToLowerInvariant()
        }
        if ($hash -ne [string]$files.$f) {
            Stop-Setup "The download is damaged ($f does not match the makers' signature). Run this again."
        }
        $dst = Join-Path $dir $f
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dst) | Out-Null
        Copy-Item -LiteralPath $p -Destination $dst -Force
    }

    # 3. The setup window runs tools\update.ps1, which checks every file again and does the whole install.
    if ($files.$window) {
        Write-Host 'Signature OK. Opening the setup window ...' -ForegroundColor Green
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = $PsExe
        $psi.Arguments = '-NoLogo -NoProfile -ExecutionPolicy Bypass -File "{0}" -Mode Install -StagedRelease "{1}"' -f $winPs1, $rel
        $psi.UseShellExecute = $false
        $psi.CreateNoWindow = $true   # a window, not a console
        $psi.WorkingDirectory = $dir
        [void][System.Diagnostics.Process]::Start($psi)
        exit 0
    }
    Write-Host 'Signature OK. Handing over to the updater, which does the rest.' -ForegroundColor Green
    & $PsExe -NoLogo -NoProfile -ExecutionPolicy Bypass -File (Join-Path $dir 'tools\update.ps1') -StagedRelease $rel
    exit $LASTEXITCODE
} catch {
    Stop-Setup "Setup failed: $($_.Exception.Message)"
}
