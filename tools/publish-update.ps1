# Publish the current setup to your friend through GitHub (host only).
#
#   pwsh -File tools\publish-update.ps1 -Init -Repo <owner>/<repo>     # once: the empty GitHub repo to publish to
#   pwsh -File tools\publish-update.ps1 -Notes "Added X, fixed Y"      # every time you change something
#   pwsh -File tools\publish-update.ps1 -NoPush                        # build and commit, but don't upload yet
#   pwsh -File tools\publish-update.ps1 -CheckOnly                     # only run the guards below: may I publish now?
#                                                                      # (and ask Nexus whether every file still exists)
#
# It builds and signs the release (make-friend-kit.ps1: skymod check, fingerprint, secret scan, signature),
# mirrors it into Release\ (a separate git working copy whose only contents are the release), commits it and
# pushes. Her launcher's Update button (or Update.cmd) then installs it. Nothing is published when nothing
# changed. Commits use <owner>@users.noreply.github.com, so your email and full name stay private.
#
# Guards: a release copies this folder and the live MO2 as they are at that moment, so it is built only from a
# quiet, committed state:
#  - one publish at a time: .work\publish.lock stays open while this runs (Windows frees it if the run dies);
#  - no Mod Organizer or Skyrim Together of this install may run (they rewrite the profile and write into mods);
#  - the profile files MO2 rewrites (Coop modlist.txt, plugins.txt, loadorder.txt) are put back from git when the
#    only difference is that rewrite (its header, "*DLC:"/"*Creation Club:" lines, line endings); any other
#    difference stops the publish and shows the diff;
#  - no uncommitted or untracked change in a file the release ships ($shipped below), so a half-done edit from
#    another conversation never ships. Checked again after the build, in case one started meanwhile;
#  - the mods this project builds itself must be there, and be the builds of this version (generated_mods.py).
param([string]$Repo, [string]$Branch = "main", [switch]$Init, [string]$Notes, [switch]$NoPush, [switch]$CheckOnly)
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$rel = Join-Path $root "Release"
$cfgFile = Join-Path $root "friend\update-source.json"
$kit = Join-Path $root ".work\friend_kit\SkyrimCoop"
$utf8 = New-Object System.Text.UTF8Encoding $false
function Invoke-Git { & git -C $rel @args; if ($LASTEXITCODE -ne 0) { throw "git $($args -join ' ') failed" } }

# Sources of what the release ships: make-friend-kit.ps1's copy lists (keep in step with them), plus the scripts
# that build, scan and sign it. Paths are git pathspecs relative to this folder.
$shipped = @(
    "tools/friend.py", "tools/skymod.py", "tools/downloads_lock.py", "tools/mantella_mirror.py", "tools/update.ps1",
    "tools/launcher.ps1", "tools/voices-setup.ps1", "tools/server_sync.py", "tools/upnp.ps1", "tools/friend-*.ps1", "tools/Update.cmd", "tools/Launcher.cmd", "tools/skylib", "tools/setup.ps1",
    "modlist/manifest.json", "modlist/install.json", "modlist/downloads.lock.json", "modlist/patches",
    "modlist/root_files.json", "modlist/bodyslide-output.sha1", "modlist/*.sha256", "research/RESEARCH_REPORT.md",
    "FRIEND_CLAUDE.md", "FRIEND_SETUP.md", "COOP_GUIDE.md", "DOWNLOADS.md", "MANTELLA.md",
    "MO2/ModOrganizer.ini", "MO2/profiles/Coop", "friend",
    "tools/make-friend-kit.ps1", "tools/publish-update.ps1", "tools/scan-secrets.ps1", "tools/sign-release.ps1", "tools/generated_mods.py", "tools/stock_list_check.py"
)

function Assert-NoGameRunning {
    # Only this install's: a process whose path can't be read counts too, to be safe
    $p = @(Get-Process -Name ModOrganizer, SkyrimTogether -ErrorAction SilentlyContinue | Where-Object {
        $path = $null; try { $path = $_.Path } catch { }
        -not $path -or $path.StartsWith("$root\", [StringComparison]::OrdinalIgnoreCase)
    })
    if ($p) {
        $list = ($p | ForEach-Object { "$($_.ProcessName).exe (pid $($_.Id))" }) -join ", "
        throw "close Mod Organizer and the game first ($list is running): they rewrite the profile and write into mods while a release is copied"
    }
}

function Get-ProfileLines([string]$path, [string]$name) {
    # What MO2 rewrites without meaning anything: comment/header lines, blank lines, line endings, and in
    # modlist.txt the "*DLC: x" / "*Creation Club: x" lines it adds for the base game's own content
    $lines = @([IO.File]::ReadAllText($path) -split "\r?\n" | Where-Object { $_.Trim() -and -not $_.StartsWith("#") })
    if ($name -eq "modlist.txt") { $lines = @($lines | Where-Object { $_ -notmatch '^\*(DLC|Creation Club): ' }) }
    return ($lines -join "`n")
}

$script:wouldRestore = @()
function Restore-ProfileRewrite([switch]$DryRun) {
    $tmp = Join-Path $root ".work\publish-check"
    if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force }
    foreach ($name in "modlist.txt", "plugins.txt", "loadorder.txt") {
        $relPath = "MO2/profiles/Coop/$name"
        $live = Join-Path $root $relPath
        if (-not (Test-Path $live)) { throw "$relPath is missing" }
        # git's own copy, with the line endings a checkout gives it
        & git -C $root checkout-index "--prefix=$($tmp.Replace('\', '/'))/" -- $relPath
        if ($LASTEXITCODE -ne 0) { throw "reading $relPath from git failed" }
        $want = Join-Path $tmp $relPath
        if ([Linq.Enumerable]::SequenceEqual([IO.File]::ReadAllBytes($want), [IO.File]::ReadAllBytes($live))) { continue }
        $same = (Get-ProfileLines $want $name) -ceq (Get-ProfileLines $live $name)
        if (-not $same) {
            & git -C $root --no-pager diff --no-color -- $relPath
            throw "$relPath differs from git by more than Mod Organizer's own rewrite (diff above): commit the change if it is wanted, or put the file back, then publish again"
        }
        if ($DryRun) { $script:wouldRestore += $relPath; "would put back $relPath (only Mod Organizer's rewrite: header, DLC/Creation Club lines, line endings)"; continue }
        Copy-Item $want $live -Force
        "put back $relPath from git (it differed only by Mod Organizer's rewrite: header, DLC/Creation Club lines, line endings)"
    }
    Remove-Item $tmp -Recurse -Force
}

function Assert-ShippedCommitted([string]$when) {
    $skip = @($script:wouldRestore | ForEach-Object { ":(exclude)$_" })   # -CheckOnly: files the real run puts back
    $dirty = @(& git -C $root status --porcelain=v1 -uall -- @shipped @skip)
    if ($LASTEXITCODE -ne 0) { throw "git status failed" }
    if ($dirty) {
        $dirty | ForEach-Object { "   $_" }
        throw "files the release ships have uncommitted changes $when (listed above; ?? = not in git yet): commit them, or wait until the conversation editing them is done, then publish again"
    }
}

# One publish at a time. The lock file stays open (others may read who holds it) until this script ends.
$lockFile = Join-Path $root ".work\publish.lock"
New-Item -ItemType Directory -Force (Split-Path $lockFile) | Out-Null
try { $lock = [IO.FileStream]::new($lockFile, "OpenOrCreate", "ReadWrite", "Read") }
catch {
    $who = ""
    try { $s = [IO.FileStream]::new($lockFile, "Open", "Read", "ReadWrite"); $who = [IO.StreamReader]::new($s).ReadToEnd().Trim(); $s.Dispose() } catch { }
    throw "another publish is running ($who): wait for it to finish, then run this again"
}
try {
$stamp = [Text.Encoding]::UTF8.GetBytes("pid $PID, started $(Get-Date -Format s)")
$lock.SetLength(0); $lock.Write($stamp, 0, $stamp.Length); $lock.Flush()

if ($Init) {
    if ($Repo -notmatch '^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$') { throw "-Repo must look like owner/repo" }
    New-Item -ItemType Directory -Force (Split-Path $cfgFile), $rel | Out-Null
    [IO.File]::WriteAllText($cfgFile, (@{ github = $Repo; branch = $Branch } | ConvertTo-Json), $utf8)
    if (-not (Test-Path "$rel\.git")) { Invoke-Git init -q; Invoke-Git symbolic-ref HEAD "refs/heads/$Branch" }
    & git -C $rel remote remove origin 2>$null
    Invoke-Git remote add origin "https://github.com/$Repo.git"
    $owner = $Repo.Split("/")[0]
    Invoke-Git config user.name $owner
    Invoke-Git config user.email "$owner@users.noreply.github.com"
    Invoke-Git config core.autocrlf false
    # Push with the GitHub CLI's login (gh auth login) when there is one, and only in this repo: a login saved for
    # another account (e.g. a work account in Git Credential Manager) must not be used, and git's own settings
    # elsewhere stay as they are. The empty helper first resets the list, as gh auth setup-git does.
    $gh = (Get-Command gh -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
    if (-not $gh -and (Test-Path "$env:ProgramFiles\GitHub CLI\gh.exe")) { $gh = "$env:ProgramFiles\GitHub CLI\gh.exe" }
    & git -C $rel config --unset-all credential.https://github.com.helper 2>$null
    if ($gh) {
        Invoke-Git config --add credential.https://github.com.helper ''   # PowerShell 7 passes '' as an empty argument
        Invoke-Git config --add credential.https://github.com.helper ("!'{0}' auth git-credential" -f $gh.Replace('\', '/'))
        $h = @(& git -C $rel config --local --get-all credential.https://github.com.helper)
        if ($h.Count -ne 2 -or $h[0] -ne '') { throw "could not set the GitHub CLI as this repo's git login (run this with pwsh, PowerShell 7)" }
        "pushes use the GitHub CLI login ($gh)"
    }
    & (Join-Path $PSScriptRoot "sign-release.ps1")   # creates the signing key the first time
    "publishing to https://github.com/$Repo (branch $Branch). Next: pwsh -File tools\publish-update.ps1 -Notes `"first release`""
    return
}
if (-not (Test-Path $cfgFile) -or -not (Test-Path "$rel\.git")) { throw "run once first: pwsh -File tools\publish-update.ps1 -Init -Repo <owner>/<repo>" }
$cfg = Get-Content $cfgFile -Raw | ConvertFrom-Json

Assert-NoGameRunning
Restore-ProfileRewrite -DryRun:$CheckOnly
Assert-ShippedCommitted "in this folder"
python -I (Join-Path $PSScriptRoot "generated_mods.py")
if ($LASTEXITCODE -ne 0) { throw "a mod that this project builds itself is missing or old (listed above): run its builder, then publish again" }
function Show-NexusCheck {
    # Can a new player still get every file? Only a warning: a page that is gone doesn't change what this release is
    $lines = @(python -I (Join-Path $PSScriptRoot "nexus_check.py") --brief 2>&1 | ForEach-Object { "$_" })
    if ($LASTEXITCODE -eq 0) { "Nexus: $($lines -join '; ')"; return }
    if ($LASTEXITCODE -eq 1) { Write-Warning "some mod files need a look (python -I tools\nexus_check.py says more):" }
    else { Write-Warning "the mod files on Nexus could not be checked. That doesn't stop a publish:" }
    $lines | Select-Object -Last 20 | ForEach-Object { Write-Warning "  $_" }
}
if ($CheckOnly) { Show-NexusCheck }
if ($CheckOnly) { "ready to publish: no other publish, no Mod Organizer or game running, every shipped file committed"; return }

& (Join-Path $PSScriptRoot "make-friend-kit.ps1") -Notes $Notes
if ($LASTEXITCODE -and $LASTEXITCODE -ne 0) { throw "building the release failed" }
# The build rewrites the download lock and DOWNLOADS.md, and other conversations keep working meanwhile
Assert-NoGameRunning
Assert-ShippedCommitted "after the build (changed while it ran, or rewritten by it)"

# Nothing to publish when only the build stamp differs from the last release
$new = (Get-Content "$kit\release.json" -Raw | ConvertFrom-Json).files
$oldFile = Join-Path $rel "release.json"
if (Test-Path $oldFile) {
    $old = (Get-Content $oldFile -Raw | ConvertFrom-Json).files
    $a = @($new.PSObject.Properties | Where-Object Name -ne "kit/kit-info.json" | ForEach-Object { "$($_.Name)=$($_.Value)" })
    $b = @($old.PSObject.Properties | Where-Object Name -ne "kit/kit-info.json" | ForEach-Object { "$($_.Name)=$($_.Value)" })
    $infoNew = Get-Content "$kit\kit\kit-info.json" -Raw | ConvertFrom-Json
    $infoOld = Get-Content "$rel\kit\kit-info.json" -Raw | ConvertFrom-Json
    $same = (-not (Compare-Object $a $b)) -and $infoNew.host_fingerprint -eq $infoOld.host_fingerprint -and
        (($infoNew.stock_game_files | ConvertTo-Json -Compress) -eq ($infoOld.stock_game_files | ConvertTo-Json -Compress)) -and
        $infoNew.bodyslide_sha1 -eq $infoOld.bodyslide_sha1 -and -not $Notes
    if ($same) { "Nothing changed since release $($infoOld.kit_id): nothing to publish."; return }
}

robocopy $kit $rel /MIR /XD .git /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "copying the release into $rel failed" }
$id = (Get-Content "$kit\kit\kit-info.json" -Raw | ConvertFrom-Json).kit_id
Invoke-Git add -A
$msg = "Release $id"; if ($Notes) { $msg += ": $Notes" }
Invoke-Git commit -q -m $msg
Invoke-Git log --oneline -1
if ($NoPush) { "committed in $rel; not pushed (-NoPush). Push later with:  git -C Release push -u origin $($cfg.branch)"; return }
"uploading to https://github.com/$($cfg.github) (a GitHub sign-in window may open the first time) ..."
& git -C $rel push -u origin $cfg.branch
if ($LASTEXITCODE -ne 0) { throw "git push failed: check that https://github.com/$($cfg.github) exists, is empty or ours, and that you are signed in" }
"published release $id. Her Skyrim Co-op launcher offers it the next time she opens it (GitHub may take a few minutes to serve it)."
} finally { $lock.Dispose() }
