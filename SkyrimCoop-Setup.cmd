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
# It finds the kit folder (or asks for one in a small window), downloads the host's latest release from GitHub,
# checks the host's signature, puts the updater and the setup window in place, and opens the setup window
# (tools\friend-setup-window.ps1), which runs tools\update.ps1 underneath and shows every step.
# A release from before the setup window: tools\update.ps1 runs in this console instead, as it used to.
# Keep this file ASCII-only: cmd.exe reads the same file.
$ErrorActionPreference = 'Stop'
$Repo = 'jfrancislandau/Skyrim-Co-op'
$Branch = 'main'
$PubKey = '<RSAKeyValue><Modulus>rU8gVd15HUIVkyVQZEddSfk1IwZlPS6ZznO43L7i9QjeFgX0O4bSVcCEaCT0g2rIniWC9O/K5rYVhRPIhqf9gfxHEq6auHdmULmpCdvN0gYQQ5ntRbRSF9h9IiifDTVTqU76vqaI9fF3uKlnNOCxwbCGpW+ejZt+yV2TUTVqqpn3evlcshSYnyWBMOYa3AAdDS9Ck0+vP44ewDbvHRPhm0cLFxuCzctqNewlu5SVIk12ggABLijUZYqwW2ndqvzTP7gzCm/w07YPmv/6KOdmJCIgd3SJ52fPWPnEvvp2+BhTkjWj5kAakW3JTrAEst5gJpioHyZaR/8H7ySwB7PW/CXBeM3An9t5JRiOguOoXaOmGEzW1EzzU1t4k5X22UfEQ1bHnLchhY0U3OAGqGvE9cqEBE3beWiUQ0wzNjutqwny1Has8sf1f71yrM6aI4y2LLyGih4mE4KGIG5Q5AyiPm7l8YgqqTln296BZ0s2Mu6s+5TvbZM5SBjv8cXuGAe5</Modulus><Exponent>AQAB</Exponent></RSAKeyValue>'
$DefaultDir = 'C:\Games\SkyrimCoop'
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

function Test-Kit([string]$Dir) { return $Dir -and (Test-Path -LiteralPath (Join-Path $Dir 'kit\kit-info.json')) }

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
        Write-Host "Where should it go? Press Enter for $Default, or type another folder."
        Write-Host 'Already have the co-op kit in another folder? Type that folder to update it.'
        Write-Host 'Keep it out of OneDrive, Desktop, Documents and Program Files, and keep the path short.' -ForegroundColor DarkGray
        $ans = Read-Host 'Folder'
        if ($ans.Trim()) { return $ans.Trim().Trim('"') }
        return $Default
    }
    try { Add-Type -Name Dpi -Namespace SkyCoopSetupBoot -MemberDefinition '[DllImport("user32.dll")] public static extern bool SetProcessDPIAware();'; [void][SkyCoopSetupBoot.Dpi]::SetProcessDPIAware() } catch {}
    [System.Windows.Forms.Application]::EnableVisualStyles()
    $g = [System.Drawing.Graphics]::FromHwnd([IntPtr]::Zero); $k = $g.DpiX / 96.0; $g.Dispose()
    $f = New-Object System.Windows.Forms.Form
    $f.Text = $Title
    $f.AutoScaleMode = [System.Windows.Forms.AutoScaleMode]::None
    $f.ClientSize = New-Object System.Drawing.Size([int](560 * $k), [int](250 * $k))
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
    $t.Text = ('It needs about 80 GB free. Keep it out of OneDrive, the Desktop, Documents and Program Files, ' +
               'and keep the path short. Already have the co-op kit in another folder? Choose that folder to update it.')
    $t.Font = New-Object System.Drawing.Font('Segoe UI', 9)
    $t.ForeColor = [System.Drawing.Color]::DimGray
    $box = Add-C (New-Object System.Windows.Forms.TextBox) 20 124 410 28
    $box.Text = $Default
    $browse = Add-C (New-Object System.Windows.Forms.Button) 440 122 100 32
    $browse.Text = 'Browse ...'
    $browse.FlatStyle = [System.Windows.Forms.FlatStyle]::System
    $browse.Add_Click({
        $d = New-Object System.Windows.Forms.FolderBrowserDialog
        $d.Description = 'Folder for Skyrim Co-op (or your existing co-op kit folder)'
        if (Test-Path -LiteralPath $box.Text) { $d.SelectedPath = $box.Text }
        if ($d.ShowDialog($f) -eq [System.Windows.Forms.DialogResult]::OK) { $box.Text = $d.SelectedPath }
    })
    $ok = Add-C (New-Object System.Windows.Forms.Button) 290 190 130 40
    $ok.Text = 'Install here'
    $ok.FlatStyle = [System.Windows.Forms.FlatStyle]::System
    $ok.DialogResult = [System.Windows.Forms.DialogResult]::OK
    $cancel = Add-C (New-Object System.Windows.Forms.Button) 430 190 110 40
    $cancel.Text = 'Cancel'
    $cancel.FlatStyle = [System.Windows.Forms.FlatStyle]::System
    $cancel.DialogResult = [System.Windows.Forms.DialogResult]::Cancel
    $f.AcceptButton = $ok
    $f.CancelButton = $cancel
    $f.Add_Shown({ $f.TopMost = $true; $f.TopMost = $false; $f.Activate(); $box.Focus() })
    $r = $f.ShowDialog()
    $dir = $box.Text.Trim().Trim('"')
    $f.Dispose()
    if ($r -ne [System.Windows.Forms.DialogResult]::OK) { return '' }
    if (-not $dir) { return $Default }
    return $dir
}

try {
    try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch {}
    $ProgressPreference = 'SilentlyContinue'
    Write-Host ''
    Write-Host 'Skyrim co-op setup' -ForegroundColor White
    Write-Host 'Installs (or updates) the modded Skyrim co-op setup so it matches the host''s PC exactly.'
    Write-Host ''

    # 1. Where: an existing kit folder if there is one, otherwise ask (default C:\Games\SkyrimCoop).
    $cands = @()
    if ($env:SKYCOOP_SETUP) { $cands += (Split-Path -Parent $env:SKYCOOP_SETUP) }
    try { $cands += [string](Get-ItemProperty -Path 'HKCU:\Software\SkyrimCoop' -ErrorAction Stop).InstallDir } catch {}
    $cands += $DefaultDir
    $dir = $cands | Where-Object { Test-Kit $_ } | Select-Object -First 1
    if ($dir) {
        Write-Host "Found your Skyrim co-op folder: $dir" -ForegroundColor Green
        Write-Host 'It will be brought up to date with the host.'
    } else {
        Write-Host 'Choose the folder in the window that opened.'
        $dir = Read-Folder $DefaultDir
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
    Write-Host "Downloading the host's latest release ..."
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
    if (-not $rel) { Stop-Setup 'The download is not a release of this kit (no release.json). Tell the host.' }
    $bytes = [IO.File]::ReadAllBytes((Join-Path $rel 'release.json'))
    $sig = [Convert]::FromBase64String(([IO.File]::ReadAllText((Join-Path $rel 'release.sig'))).Trim())
    $rsa = New-Object System.Security.Cryptography.RSACryptoServiceProvider
    $rsa.PersistKeyInCsp = $false
    $rsa.FromXmlString($PubKey)
    if (-not $rsa.VerifyData($bytes, $sig, [Security.Cryptography.HashAlgorithmName]::SHA256, [Security.Cryptography.RSASignaturePadding]::Pkcs1)) {
        Stop-Setup 'SIGNATURE CHECK FAILED: this download was not signed by the host. Nothing was changed. Tell the host.'
    }
    $files = ([Text.Encoding]::UTF8.GetString($bytes) | ConvertFrom-Json).files
    $copy = @('tools/update.ps1', 'Update.cmd', 'kit/update-pubkey.xml', 'kit/update-source.json')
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
            Stop-Setup "The download is damaged ($f does not match the host's signature). Run this again."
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
