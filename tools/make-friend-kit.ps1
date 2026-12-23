# Build the release for the second player (host only): .work\friend_kit\SkyrimCoop, signed, plus
# SkyrimCoop-FriendKit.zip (the same tree) and SkyrimCoop-Setup.cmd (the one-click installer).
# publish-update.ps1 runs this and pushes the tree to GitHub, where her updater picks it up.
#
# The tree holds no mod files from Nexus. It holds the recipes, the checksummed download list, the MO2 config
# and profile, the generated outputs built on this PC, the host's edits inside mod folders, the reference data
# friend.py verifies against, the updater/launcher, and two things you can use for any other change:
#   friend\files\<path>          copied to <path> in her kit folder (and deleted there when you delete it here)
#   friend\migrations\NNNN-name.ps1   run once on her PC before the install steps (.after.ps1: after them)
# Every build is secret-scanned (tools\scan-secrets.ps1) and signed (tools\sign-release.ps1).
param([string]$Notes, [switch]$NoZip)
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$mo2 = Join-Path $root "MO2"
$kit = Join-Path $root ".work\friend_kit\SkyrimCoop"
$kd = Join-Path $kit "kit"
$utf8 = New-Object System.Text.UTF8Encoding $false   # no BOM: Python's json and MO2's ini reader need that
if (Test-Path $kit) { Remove-Item $kit -Recurse -Force }
foreach ($d in $kit, $kd, "$kit\modlist", "$kit\research", "$kit\tools\skylib", "$kd\profile") { New-Item -ItemType Directory -Force $d | Out-Null }

python -I (Join-Path $PSScriptRoot "downloads_lock.py") lock
if ($LASTEXITCODE -ne 0) { throw "downloads_lock.py lock failed" }
$check = python -I (Join-Path $PSScriptRoot "skymod.py") check
if ($LASTEXITCODE -ne 0) { $check; throw "skymod check reports errors: fix them before packaging" }
python -I (Join-Path $PSScriptRoot "generated_mods.py")
if ($LASTEXITCODE -ne 0) { throw "a mod that this project builds itself is missing or old (listed above)" }
$check | Select-Object -First 2
python -I (Join-Path $PSScriptRoot "skymod.py") fingerprint --out "$kit\host-fingerprint.json"
if ($LASTEXITCODE -ne 0) { throw "fingerprint failed" }
$fp = (Get-Content "$kit\host-fingerprint.json" -Raw | ConvertFrom-Json).coop_fingerprint

# Only the tools the friend runs: host-only scripts and the 1.3 GB of third-party tools stay here
# (server_sync.py and upnp.ps1 are for hosting from her PC: friend-host.ps1 runs them)
foreach ($f in "friend.py", "skymod.py", "downloads_lock.py", "mantella_mirror.py", "update.ps1", "launcher.ps1", "voices-setup.ps1", "server_sync.py", "upnp.ps1") { Copy-Item "$root\tools\$f" "$kit\tools\" }
# Friend-side PowerShell helpers (setup window, log collector, ...): every tools\friend-*.ps1 ships, so a new one
# needs no edit here. Keep them Windows PowerShell 5.1 compatible and ASCII-only, like update.ps1.
Get-ChildItem "$root\tools" -Filter "friend-*.ps1" -File | ForEach-Object { Copy-Item $_.FullName "$kit\tools\" }
foreach ($f in "Update.cmd", "Launcher.cmd") { Copy-Item "$root\tools\$f" $kit }
Copy-Item "$root\tools\skylib\*.py" "$kit\tools\skylib\"
foreach ($f in "manifest.json", "install.json", "downloads.lock.json") { Copy-Item "$root\modlist\$f" "$kit\modlist\" }
# files that install.json "patches" copy into mods (e.g. the Skyrim Together auto-join script)
if (Test-Path "$root\modlist\patches") { Copy-Item "$root\modlist\patches" "$kit\modlist\" -Recurse }
Copy-Item "$root\research\RESEARCH_REPORT.md" "$kit\research\"
Copy-Item "$root\FRIEND_CLAUDE.md" "$kit\CLAUDE.md"
Copy-Item "$root\FRIEND_SETUP.md" "$kit\README.md"
foreach ($f in "COOP_GUIDE.md", "DOWNLOADS.md", "MANTELLA.md") { Copy-Item "$root\$f" $kit }

# MO2 config with this PC's paths turned into placeholders, plus the profile (no saves)
$iniText = [IO.File]::ReadAllText("$mo2\ModOrganizer.ini")
$iniText = $iniText.Replace($mo2.Replace("\", "/"), "__MO2_FWD__").Replace($mo2.Replace("\", "\\"), "__MO2_BS__")
if ($iniText -match [regex]::Escape($env:USERNAME)) { Write-Warning "ModOrganizer.ini still has a path outside MO2: check the template" }
[IO.File]::WriteAllText("$kd\ModOrganizer.template.ini", $iniText, $utf8)
Get-ChildItem "$mo2\profiles\Coop" -File | Copy-Item -Destination "$kd\profile\"

# Generated outputs (identical for both players). Pandora's PreviousOutput.txt is its own bookkeeping, full of
# this PC's paths and unused on hers (she never runs Pandora), so it stays here. So do *.test files: switches for
# testing a mod of ours alone (Co-op Quest View), which would change what both players see.
$inst = Get-Content "$root\modlist\install.json" -Raw | ConvertFrom-Json
foreach ($e in $inst.mods | Where-Object { $_.generated -and -not $_.regenerate -and -not $_.local }) {   # regenerate = rebuilt on the friend PC instead; local = per player (distant LOD), never shipped
    $src = Join-Path $mo2 "mods\$($e.mo2_name)"
    if ((Test-Path $src) -and (Get-ChildItem $src -Recurse -File | Where-Object Name -ne "meta.ini")) {
        robocopy $src "$kd\generated\$($e.mo2_name)" /E /XF PreviousOutput.txt *.test /NFL /NDL /NJH /NJS /NP | Out-Null
        if ($LASTEXITCODE -ge 8) { throw "copying $($e.mo2_name) failed" }
    }
}
# Host edits made inside mod folders after skymod installed them (config tweaks from the recipe notes,
# behavior files Pandora patched in place): anything newer than the mod's install stamp. Folders a recipe lists
# under "runtime" are written while playing (Mantella's voice lines), so they are not host edits and stay here.
$overrides = @()
$runtimeSkipped = @()
foreach ($e in $inst.mods | Where-Object { $_.mo2_name -and -not $_.generated }) {
    $d = Join-Path $mo2 "mods\$($e.mo2_name)"
    $stamp = Join-Path $d ".skymod-stamp"
    if (-not (Test-Path $stamp)) { continue }
    $t = (Get-Item $stamp).LastWriteTimeUtc.AddSeconds(1)
    $runtime = @($e.runtime | Where-Object { $_ } | ForEach-Object { $_.Replace('\', '/').TrimEnd('/').ToLowerInvariant() + '/' })
    Get-ChildItem $d -Recurse -File | Where-Object {
        $_.LastWriteTimeUtc -gt $t -and $_.Name -notin "meta.ini", ".skymod-stamp" -and $_.Extension -ne ".log"
    } | ForEach-Object {
        $rel = $_.FullName.Substring($d.Length + 1)
        $low = $rel.Replace('\', '/').ToLowerInvariant()
        if ($runtime | Where-Object { $low.StartsWith($_) }) { $runtimeSkipped += "$($e.mo2_name)/$($rel.Replace('\', '/'))"; return }
        $dest = Join-Path $kd "overrides\$($e.mo2_name)\$rel"
        New-Item -ItemType Directory -Force (Split-Path $dest) | Out-Null
        Copy-Item $_.FullName $dest
        $overrides += "$($e.mo2_name)/$($rel.Replace('\', '/'))"
    }
}
if ($overrides) { "host edits shipped as overrides:"; $overrides | ForEach-Object { "   $_" } }
if ($runtimeSkipped) { "left out, written while playing (recipe ""runtime""): $($runtimeSkipped.Count) file(s), e.g. $($runtimeSkipped[0])" }
$genMB = if (Test-Path "$kd\generated") { (Get-ChildItem "$kd\generated" -Recurse -File | Measure-Object Length -Sum).Sum / 1MB } else { 0 }
if ($genMB -gt 200) { Write-Warning ("generated outputs are {0:N0} MB: too big to send easily; host the large visual-only ones elsewhere" -f $genMB) }

# One-time changes and extra files for her PC (see the header and CHANGE_PROCESS.md)
$mig = Join-Path $root "friend\migrations"
if (Test-Path $mig) {
    $m = @(Get-ChildItem $mig -Filter *.ps1 -File)
    if ($m) { New-Item -ItemType Directory -Force "$kd\migrations" | Out-Null; $m | Copy-Item -Destination "$kd\migrations\"; "one-time changes: $($m.Name -join ', ')" }
}
$extra = Join-Path $root "friend\files"
if (Test-Path $extra) {
    $forbidden = "^(mo2/(mods|profiles|downloads|overwrite)/|mo2/modorganizer\.ini$|\.work/|release\.(json|sig)$|\.git)"
    foreach ($f in Get-ChildItem $extra -Recurse -File) {
        $rel = $f.FullName.Substring($extra.Length + 1).Replace("\", "/")
        if ($rel.ToLower() -match $forbidden) { throw "friend\files\$rel is a place the kit manages itself: use overrides (mod folders), the profile, or a migration instead" }
        $dest = Join-Path $kit $rel
        if (Test-Path $dest) { throw "friend\files\$rel would replace a kit file of the same name" }
        New-Item -ItemType Directory -Force (Split-Path $dest) | Out-Null
        Copy-Item $f.FullName $dest
        "extra file for her PC: $rel"
    }
}

# Reference data friend.py checks against: the exact Stock Game file list (minus runtime noise)
$stock = Join-Path $mo2 "Stock Game"
$files = [ordered]@{}
Get-ChildItem $stock -Recurse -File | Sort-Object FullName | ForEach-Object {
    $rel = $_.FullName.Substring($stock.Length + 1).Replace("\", "/")
    $n = $_.Name.ToLower()
    $strRuntime = $rel.ToLower() -match "^data/skyrimtogetherreborn/(cache|logs)/"  # same as friend.py stock_noise
    $shot = $rel -match '^screenshot\d+\.(png|bmp|tga|jpg)$'
    if (-not ($strRuntime -or $shot -or $n.EndsWith(".log") -or $n -in "imgui.ini", "steam_appid.txt", "stock-game-hashes.txt", "controlmap_custom.txt")) { $files[$rel] = $_.Length }
}
$rootFiles = @()
$rf = Join-Path $root "modlist\root_files.json"
if (Test-Path $rf) { $rootFiles = @((Get-Content $rf -Raw | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $_.Value } | Sort-Object -Unique) }
$info = [ordered]@{
    kit_id           = "{0}-{1}" -f (Get-Date -Format "yyyyMMdd-HHmm"), $fp
    host_fingerprint = $fp
    built            = (Get-Date).ToString("s")
    notes            = $Notes
    overrides        = @($overrides)
    bodyslide_sha1   = ((Get-Content "$root\modlist\bodyslide-output.sha1" -ErrorAction SilentlyContinue) -split " ")[1]
    root_files       = @($rootFiles)
    stock_game_files = $files
}
[IO.File]::WriteAllText("$kd\kit-info.json", ($info | ConvertTo-Json -Depth 4), $utf8)
python -I (Join-Path $PSScriptRoot "stock_list_check.py") "$kd\kit-info.json"
if ($LASTEXITCODE -ne 0) { throw "nobody new could finish the setup with this release (see above)" }

# Updater plumbing: where her PC fetches releases, the key it checks them with, and the one-click installer
& (Join-Path $PSScriptRoot "sign-release.ps1") -PublicKeyOut "$kd\update-pubkey.xml"
$srcCfg = Join-Path $root "friend\update-source.json"
$setupOut = $null
if (Test-Path $srcCfg) {
    Copy-Item $srcCfg "$kd\update-source.json"
    $cfg = Get-Content $srcCfg -Raw | ConvertFrom-Json
    $branch = if ($cfg.branch) { $cfg.branch } else { "main" }
    $body = [IO.File]::ReadAllText("$root\tools\setup.ps1")
    if ($body -match "[^\x00-\x7F]") { throw "tools\setup.ps1 must be ASCII-only (cmd.exe reads it too)" }
    $body = $body.Replace("__REPO__", $cfg.github).Replace("__BRANCH__", $branch).Replace("__PUBKEY__", ([IO.File]::ReadAllText("$kd\update-pubkey.xml")).Trim())
    # cmd.exe runs the lines up to exit /b (a label line, then a batch); PowerShell reads <# ... #> as a comment
    # and runs the rest of the same file.
    # PSModulePath is cleared so a PowerShell 7 parent cannot break Windows PowerShell's modules; the exit code
    # comes back through delayed expansion on the same line (the file may be replaced while it runs).
    $header = @(
        '<# : batch portion',
        '@echo off',
        'title Skyrim co-op setup',
        'set "SKYCOOP_SETUP=%~f0"',
        'set "PSModulePath="',
        'setlocal EnableDelayedExpansion',
        'powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -Command "Invoke-Expression ([IO.File]::ReadAllText($env:SKYCOOP_SETUP))" & exit /b !errorlevel!',
        '#>'
    ) -join "`r`n"
    $setupOut = Join-Path $kit "SkyrimCoop-Setup.cmd"
    [IO.File]::WriteAllText($setupOut, (($header + "`r`n" + $body) -replace "(?<!`r)`n", "`r`n"), [Text.Encoding]::ASCII)
} else {
    Write-Warning "no friend\update-source.json yet: run  pwsh -File tools\publish-update.ps1 -Init -Repo <owner>/<repo>  (no SkyrimCoop-Setup.cmd this time)"
}
[IO.File]::WriteAllText("$kit\.gitattributes", "* -text`r`n", $utf8)   # git must keep every byte as signed

& (Join-Path $PSScriptRoot "scan-secrets.ps1") -Dir $kit
if ($LASTEXITCODE -ne 0) { throw "the secret scan found private data in the release (listed above): remove it, then build again" }
& (Join-Path $PSScriptRoot "sign-release.ps1") -Dir $kit

if ($setupOut) { Copy-Item $setupOut (Join-Path $root "SkyrimCoop-Setup.cmd") -Force; "one-click installer: $(Join-Path $root 'SkyrimCoop-Setup.cmd')" }
if (-not $NoZip) {
    $zip = Join-Path $root "SkyrimCoop-FriendKit.zip"
    if (Test-Path $zip) { Remove-Item $zip }
    & "C:\Program Files\7-Zip\7z.exe" a -tzip $zip $kit -bso0 | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "zip failed" }
    "{0}  {1:N1} MB  kit {2}" -f $zip, ((Get-Item $zip).Length / 1MB), $info.kit_id
}
"release {0} built in {1}" -f $info.kit_id, $kit
