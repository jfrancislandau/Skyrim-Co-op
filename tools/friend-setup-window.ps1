<#
Skyrim Co-op setup window: installs or updates the co-op kit and shows it as a checklist instead of a console.
tools\update.ps1 still does all the work: this window runs it hidden with -EventFile/-AnswerFile, draws what it
reports, and sends back the person's answers (install prompts, the Steam step, the Nexus download pages). A new PC
sees one page first: how this PC looks and what is coming.

  friend-setup-window.ps1 -Mode Install -StagedRelease <dir>   first install: SkyrimCoop-Setup.cmd already
                                                               downloaded the release and checked its signature
  friend-setup-window.ps1 -Mode Update                         fetch the host's latest release and install it
  -From <zip|folder|url>, -DownloadsDir <folder>, -Force       passed on to update.ps1

One window per kit folder: starting it again brings the open one to the front (and starts nothing).
Exit code: update.ps1's (0 = identical to the makers' release, 1 = failed, 2 = waiting for the person or stopped).
Run files: .work\setup-window\ (events-*.jsonl, answers-*.jsonl); update.ps1's log: .work\update-logs\.

Testing: -ShotDir <dir> (or env SKYCOOP_SHOT_DIR) saves a picture of the window (NN-<view>.png) and state.json
each time its view changes. Env SKYCOOP_NO_BROWSER=1 opens no web or Steam pages (here and in update.ps1), and
SKYCOOP_DOWNLOADS_DIR is update.ps1's -DownloadsDir: friend.py adopt MOVES files out of the real Downloads.
SKYCOOP_PICK_FOLDER is the folder that "I already have the files" takes, without its dialog.
Keep this file Windows PowerShell 5.1 compatible and ASCII-only, like update.ps1.
#>
param(
    [ValidateSet('Install', 'Update')][string]$Mode = 'Update',
    [string]$StagedRelease,
    [string]$From,
    [string]$DownloadsDir,
    [switch]$Force,
    [string]$ShotDir
)
$ErrorActionPreference = 'Stop'
if (-not $ShotDir -and $env:SKYCOOP_SHOT_DIR) { $ShotDir = $env:SKYCOOP_SHOT_DIR }   # testing only
$Root = Split-Path -Parent $PSScriptRoot
$Work = Join-Path $Root '.work'
$RunDir = Join-Path $Work 'setup-window'
$UpdatePs1 = Join-Path $Root 'tools\update.ps1'
$PsExe = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
$Utf8 = New-Object System.Text.UTF8Encoding $false

Add-Type -AssemblyName System.Windows.Forms, System.Drawing
try {
    Add-Type -Name Win -Namespace SkyCoopSetup -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
[DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);
[DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
[DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
'@
} catch {}

# ------------------------------------------------------------------ one window per kit folder
function Get-FolderKey([string]$Path) {
    # the same key update.ps1 (its lock) and the setup use
    $sha = [Security.Cryptography.SHA256]::Create()
    try { return ([BitConverter]::ToString($sha.ComputeHash($Utf8.GetBytes($Path.TrimEnd('\').ToLowerInvariant())))).Replace('-', '').Substring(0, 16).ToLowerInvariant() }
    finally { $sha.Dispose() }
}
New-Item -ItemType Directory -Force -Path $RunDir | Out-Null
$HwndFile = Join-Path $RunDir 'window.hwnd'
$Mutex = New-Object System.Threading.Mutex($false, ('Local\SkyrimCoopSetupWindow_' + (Get-FolderKey $Root)))
$owned = $false
try { $owned = $Mutex.WaitOne(0) } catch { $owned = $true }   # abandoned by a window that crashed: ours now
if (-not $owned) {
    try {
        $h = [IntPtr][long]([IO.File]::ReadAllText($HwndFile).Trim())
        if ([SkyCoopSetup.Win]::IsIconic($h)) { [void][SkyCoopSetup.Win]::ShowWindow($h, 9) }
        [void][SkyCoopSetup.Win]::SetForegroundWindow($h)
    } catch {}
    exit 0
}
Get-ChildItem -LiteralPath $RunDir -Filter '*.jsonl' -File -ErrorAction SilentlyContinue |
    Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-14) } | Remove-Item -Force -ErrorAction SilentlyContinue
try { [void][SkyCoopSetup.Win]::SetProcessDPIAware() } catch {}
[System.Windows.Forms.Application]::EnableVisualStyles()

$ui = @{
    proc = $null; legacy = $false; events = $null; answers = $null; evPos = 0; staged = $StagedRelease
    askId = $null; view = $null; finished = $null; exitCode = $null; current = $null; lastLine = ''
    logBuf = (New-Object System.Text.StringBuilder); logOpen = $false; busy = $false; shotN = 0; dl = @{}; release = $null
    loading = 0; copying = $false; shotTag = $null; folder = ''
}

# ------------------------------------------------------------------ layout helpers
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
$bigGlyph = New-Object System.Drawing.Font('Segoe UI Symbol', 24)
$mono = New-Object System.Drawing.Font('Consolas', 9.5)
$green = [System.Drawing.Color]::FromArgb(24, 128, 56)
$orange = [System.Drawing.Color]::FromArgb(196, 98, 0)
$red = [System.Drawing.Color]::FromArgb(180, 30, 30)
$blue = [System.Drawing.Color]::FromArgb(0, 95, 184)
$grey = [System.Drawing.Color]::FromArgb(150, 150, 150)
$dim = [System.Drawing.Color]::DimGray
$Glyph = @{ done = [string][char]0x2714; current = [string][char]0x25B6; person = [string][char]0x25CF; wait = [string][char]0x25CB; failed = [string][char]0x2716 }
$GlyphColor = @{ done = $green; current = $blue; person = $orange; wait = $grey; failed = $red }

function Add-Label($Parent, [double]$X, [double]$Y, [double]$W, [double]$H, [string]$Text = '', $Font = $font, $Color = $null) {
    $l = New-Object System.Windows.Forms.Label
    $l.Location = Pt $X $Y
    $l.Size = Sz $W $H
    $l.Text = $Text
    $l.Font = $Font
    $l.AutoEllipsis = $true
    $l.UseMnemonic = $false   # mod names and paths may hold &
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
    $p.Location = Pt 272 84
    $p.Size = Sz 508 400
    $p.BackColor = [System.Drawing.Color]::White
    $p.BorderStyle = [System.Windows.Forms.BorderStyle]::FixedSingle
    $p.Visible = $false
    $form.Controls.Add($p)
    return $p
}

function Format-Size([double]$Bytes) {   # as in update.ps1
    if ($Bytes -ge 1e9) { return '{0:N2} GB' -f ($Bytes / 1e9) }
    if ($Bytes -ge 1e6) { return '{0:N1} MB' -f ($Bytes / 1e6) }
    return '{0:N0} KB' -f [Math]::Max([double]1, $Bytes / 1e3)
}

function Format-Release([string]$Id) {
    # 20261203-2215-593dfc240f68 -> Dec 3, 2026 10:15 PM
    if ($Id -match '^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})') {
        try { return ([datetime]::new([int]$Matches[1], [int]$Matches[2], [int]$Matches[3], [int]$Matches[4], [int]$Matches[5], 0)).ToString('MMM d, yyyy h:mm tt', [Globalization.CultureInfo]::InvariantCulture) } catch {}
    }
    if ($Id) { return $Id }
    return 'unknown'
}

function Open-Page([string]$Url) {
    if ($env:SKYCOOP_NO_BROWSER) { Add-Log "(testing, SKYCOOP_NO_BROWSER: not opening $Url)"; Flush-Log; return }   # testing only
    try { Start-Process $Url } catch { [void][System.Windows.Forms.MessageBox]::Show($form, "Could not open $Url`n$($_.Exception.Message)", $form.Text) }
}

# ------------------------------------------------------------------ window
$TitleText = 'Skyrim Co-op setup'
if ($Mode -eq 'Update') { $TitleText = 'Skyrim Co-op update' }
$form = New-Object System.Windows.Forms.Form
$form.Text = $TitleText
$form.AutoScaleMode = [System.Windows.Forms.AutoScaleMode]::None
$form.ClientSize = Sz 800 522
$form.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::FixedSingle
$form.MaximizeBox = $false
$form.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterScreen
$form.Font = $font
$form.BackColor = [System.Drawing.Color]::FromArgb(250, 250, 248)
# The Skyrim Together dragon (the launcher and shortcut use it too); the Skyrim icon until that mod is installed
foreach ($exe in (Join-Path $Root 'MO2\mods\Skyrim Together Reborn\SkyrimTogetherReborn\SkyrimTogether.exe'), (Join-Path $Root 'MO2\Stock Game\SkyrimSE.exe')) {
    try { if (Test-Path -LiteralPath $exe) { $form.Icon = [System.Drawing.Icon]::ExtractAssociatedIcon($exe); break } } catch {}
}

[void](Add-Label $form 20 10 760 38 $TitleText (New-Object System.Drawing.Font('Segoe UI Semibold', 17)))
$sub = Add-Label $form 22 50 760 22 "Folder: $Root" $small $dim

# The checklist
$Stages = @(
    @{ id = 'release';   name = 'The latest release';        work = "Getting the latest release and checking the makers' signature on it." },
    @{ id = 'prereqs';   name = 'Python, 7-Zip, Visual C++'; work = 'Checking the programs this setup needs (Python, 7-Zip, Visual C++) and the free disk space.' },
    @{ id = 'depots';    name = 'Steam game files';          work = 'Checking the 1.6.1170 game files from Steam.' },
    @{ id = 'mo2';       name = 'Mod Organizer';             work = 'Installing Mod Organizer 2.5.2, the program that runs the mods.' },
    @{ id = 'stock';     name = 'Stock Game';                work = 'Copying the game into a private folder (about 16 GB). Your Steam copy is not changed.' },
    @{ id = 'downloads'; name = 'Mod downloads';             work = 'Getting the mod files.' },
    @{ id = 'install';   name = 'Install the mods';          work = 'Installing every mod exactly as the makers have it. This takes a while: leave it running.' },
    @{ id = 'bodyslide'; name = 'BodySlide';                 work = "Building the body meshes with the makers' presets (a minute or two)." },
    @{ id = 'verify';    name = 'Check against the release'; work = "Checking that this PC matches the makers' release, file by file." },
    @{ id = 'shortcut';  name = 'Desktop shortcut';          work = 'Making the Skyrim Co-op shortcut on the desktop.' }
)
$listPanel = New-Object System.Windows.Forms.Panel
$listPanel.Location = Pt 20 84
$listPanel.Size = Sz 236 400
$listPanel.BackColor = [System.Drawing.Color]::White
$listPanel.BorderStyle = [System.Windows.Forms.BorderStyle]::FixedSingle
$form.Controls.Add($listPanel)
[void](Add-Label $listPanel 14 10 200 24 'Steps' $bold)
for ($i = 0; $i -lt $Stages.Count; $i++) {
    $y = 42 + $i * 34
    $Stages[$i].glyph = Add-Label $listPanel 12 $y 26 28 $Glyph.wait $glyphFont $grey
    $Stages[$i].label = Add-Label $listPanel 40 ($y + 3) 190 26 $Stages[$i].name $font $grey
    $Stages[$i].state = 'wait'
}

function Get-StageIndex([string]$Id) {
    for ($i = 0; $i -lt $Stages.Count; $i++) { if ($Stages[$i].id -eq $Id) { return $i } }
    return -1
}

function Show-StageState($St) {
    $St.glyph.Text = $Glyph[$St.state]
    $St.glyph.ForeColor = $GlyphColor[$St.state]
    if ($St.state -eq 'wait') { $St.label.ForeColor = $grey } else { $St.label.ForeColor = [System.Drawing.Color]::Black }
    if ($St.state -eq 'current' -or $St.state -eq 'person') { $St.label.Font = $bold } else { $St.label.Font = $font }
}

function Set-StageState([string]$Id, [string]$State) {
    $idx = Get-StageIndex $Id
    if ($idx -lt 0) { return }
    if ($State -eq 'current') {
        # whatever came before is done (a step with nothing to do reports nothing but "done")
        for ($j = 0; $j -lt $idx; $j++) {
            if ($Stages[$j].state -ne 'done' -and $Stages[$j].state -ne 'failed') { $Stages[$j].state = 'done'; Show-StageState $Stages[$j] }
        }
        $ui.current = $Id
        $wHead.Text = 'Step {0} of {1}: {2}' -f ($idx + 1), $Stages.Count, $Stages[$idx].name
        $wText.Text = $Stages[$idx].work
    }
    $Stages[$idx].state = $State
    Show-StageState $Stages[$idx]
}

function Set-CurrentStage([string]$State) {
    # the step that is running becomes "needs you" (person), "failed", or back to "current"
    $idx = Get-StageIndex $ui.current
    if ($idx -ge 0 -and $Stages[$idx].state -ne 'done') { $Stages[$idx].state = $State; Show-StageState $Stages[$idx] }
}

# Cards: one shows at a time
$cards = @{}

# --- working
$cards.work = New-Card
$wHead = Add-Label $cards.work 20 18 468 30 'Starting ...' $headFont
$wText = Add-Label $cards.work 20 54 468 46 '' $font
$wBar = New-Object System.Windows.Forms.ProgressBar
$wBar.Location = Pt 20 108
$wBar.Size = Sz 468 14
$wBar.Style = [System.Windows.Forms.ProgressBarStyle]::Marquee
$wBar.MarqueeAnimationSpeed = 30
$cards.work.Controls.Add($wBar)
$wDetail = Add-Label $cards.work 20 132 468 40 '' $small $dim
$wNews = Add-Label $cards.work 20 226 468 156 '' $small

# --- a yes/no question (installing Python, 7-Zip, Visual C++)
$cards.confirm = New-Card
[void](Add-Label $cards.confirm 20 18 468 30 'Your turn' $headFont $orange)
$cText = Add-Label $cards.confirm 20 60 468 52 '' (New-Object System.Drawing.Font('Segoe UI', 11))
$cDetail = Add-Label $cards.confirm 20 114 468 44 '' $small $dim
$cYes = Add-Button $cards.confirm 20 176 160 40 'Yes, install it'
$cNo = Add-Button $cards.confirm 196 176 120 40 'Not now'

# --- the first page on a new PC: how it looks, and what is coming. It takes the place of the steps too
$cards.pc = New-Card
$cards.pc.Location = Pt 20 84
$cards.pc.Size = Sz 760 400
[void](Add-Label $cards.pc 20 12 440 30 'Before we start: this PC' $headFont)
$kList = New-Object System.Windows.Forms.Panel
$kList.Location = Pt 20 46
$kList.Size = Sz 440 290
$kList.AutoScroll = $true
$cards.pc.Controls.Add($kList)
[void](Add-Label $cards.pc 484 12 256 30 'What is coming' $headFont)
$kComing = Add-Label $cards.pc 484 48 256 288 '' $small
$kStart = Add-Button $cards.pc 20 346 150 40 'Start'
$kCheck = Add-Button $cards.pc 182 346 130 40 'Check again'
$kStop = Add-Button $cards.pc 324 346 130 40 'Stop for now'
$kHint = Add-Label $cards.pc 484 346 256 40 '' $small $orange

# --- something only the person can do (Steam missing, Skyrim not installed, disk space)
$cards.person = New-Card
[void](Add-Label $cards.person 20 18 468 30 'Your turn' $headFont $orange)
$pText = Add-Label $cards.person 20 58 468 24 '' $font
$pItems = Add-Label $cards.person 20 88 468 116 '' $small
$pLink1 = Add-Button $cards.person 20 214 220 34 ''
$pLink2 = Add-Button $cards.person 252 214 220 34 ''
[void](Add-Label $cards.person 20 290 468 40 'When that is done, click "Check again".' $small $dim)
$pCheck = Add-Button $cards.person 20 336 190 40 'Check again'
$pStop = Add-Button $cards.person 222 336 150 40 'Stop for now'

# --- Steam console (depots)
$cards.steam = New-Card
[void](Add-Label $cards.steam 20 18 468 30 'Your turn: two lines for Steam' $headFont $orange)
[void](Add-Label $cards.steam 20 52 468 54 ('This setup runs the 1.6.1170 game, which Steam only hands out through its console. ' +
    'Steam must be running and signed in to the account that owns Skyrim Special Edition.') $small)
[void](Add-Label $cards.steam 20 114 270 24 "1. Open Steam's console:" $font)
$sOpen = Add-Button $cards.steam 300 108 188 32 'Open Steam console'
$sRows = New-Object System.Windows.Forms.Panel
$sRows.Location = Pt 20 146
$sRows.Size = Sz 468 146
$cards.steam.Controls.Add($sRows)
$sNote = Add-Label $cards.steam 20 294 468 40 '' $small $dim
$sCheck = Add-Button $cards.steam 20 340 150 38 'Check now'
$sStop = Add-Button $cards.steam 182 340 150 38 'Stop for now'

# --- Nexus downloads
$cards.downloads = New-Card
[void](Add-Label $cards.downloads 20 10 468 30 'Your turn: mod files from Nexus' $headFont $orange)
[void](Add-Label $cards.downloads 20 40 468 64 ('Sign in at nexusmods.com (a free account works). On each page this opens, click "Slow download" ' +
    '("Fast" with Premium); over 500 MB, pick "Standard download" in the pop-up. Choose the plain browser download, not the ' +
    'Nexus app or Vortex. Leave the files in Downloads: they are picked up here by themselves.') $small)
$dList = New-Object System.Windows.Forms.ListView
$dList.Location = Pt 20 108
$dList.Size = Sz 468 162
$dList.View = [System.Windows.Forms.View]::Details
$dList.FullRowSelect = $true
$dList.HideSelection = $false
$dList.ShowItemToolTips = $true   # the page address
$dList.HeaderStyle = [System.Windows.Forms.ColumnHeaderStyle]::Nonclickable
$dList.Font = $small
[void]$dList.Columns.Add('Mod', (S 262))
[void]$dList.Columns.Add('Size', (S 74), [System.Windows.Forms.HorizontalAlignment]::Right)
[void]$dList.Columns.Add('Status', (S 106))
$cards.downloads.Controls.Add($dList)
$dNote = Add-Label $cards.downloads 20 174 468 96 '' $small $orange   # between the list and the bar, only when there is news
$dNote.Visible = $false
$dBar = New-Object System.Windows.Forms.ProgressBar
$dBar.Location = Pt 20 276
$dBar.Size = Sz 468 12
$dBar.Maximum = 1000
$cards.downloads.Controls.Add($dBar)
$dCount = Add-Label $cards.downloads 20 291 468 20 '' $small
$dMore = Add-Button $cards.downloads 20 316 128 34 'Open next pages'
$dAll = Add-Button $cards.downloads 154 316 96 34 'Open all'
$dReopen = Add-Button $cards.downloads 256 316 116 34 'Reopen pages'
$dStop = Add-Button $cards.downloads 378 316 110 34 'Stop for now'
$dOwn = Add-Button $cards.downloads 20 356 180 34 'I already have the files'
$dOwnText = Add-Label $cards.downloads 210 356 278 34 "For your own files: the mods' authors don't allow passing them on." $small $dim

# --- the end
$cards.finish = New-Card
$fGlyph = Add-Label $cards.finish 16 14 48 52 '' $bigGlyph
$fHead = Add-Label $cards.finish 66 22 422 36 '' (New-Object System.Drawing.Font('Segoe UI Semibold', 15))
$fText = Add-Label $cards.finish 20 76 468 110 '' $font
$fExtra = Add-Label $cards.finish 20 192 468 96 '' $small $dim
$fMain = Add-Button $cards.finish 20 336 180 40 ''
$fSecond = Add-Button $cards.finish 208 336 150 40 ''
$fClose = Add-Button $cards.finish 366 336 122 40 'Close'

# Status line, details (the log) folded away
$status = Add-Label $form 20 494 640 22 '' $small $dim
$details = New-Object System.Windows.Forms.Button   # a button that looks like a link
$details.Location = Pt 650 490
$details.Size = Sz 130 28
$details.Text = 'Show details'
$details.TextAlign = [System.Drawing.ContentAlignment]::MiddleRight
$details.Font = New-Object System.Drawing.Font('Segoe UI', 9, [System.Drawing.FontStyle]::Underline)
$details.ForeColor = $blue
$details.FlatStyle = [System.Windows.Forms.FlatStyle]::Flat
$details.FlatAppearance.BorderSize = 0
$details.FlatAppearance.MouseOverBackColor = $form.BackColor
$details.FlatAppearance.MouseDownBackColor = $form.BackColor
$details.Cursor = [System.Windows.Forms.Cursors]::Hand
$form.Controls.Add($details)
$log = New-Object System.Windows.Forms.TextBox
$log.Location = Pt 20 524
$log.Size = Sz 760 200
$log.Multiline = $true
$log.ReadOnly = $true
$log.WordWrap = $false
$log.ScrollBars = [System.Windows.Forms.ScrollBars]::Both
$log.BackColor = [System.Drawing.Color]::White
$log.Font = $mono
$log.Visible = $false
$form.Controls.Add($log)

# ------------------------------------------------------------------ test pictures
function Save-Shot([string]$Tag) {
    if (-not $ShotDir -or -not $form.Visible) { return }
    try {
        New-Item -ItemType Directory -Force -Path $ShotDir | Out-Null
        $ui.shotN++
        $bmp = New-Object System.Drawing.Bitmap($form.Width, $form.Height)
        $form.DrawToBitmap($bmp, (New-Object System.Drawing.Rectangle(0, 0, $form.Width, $form.Height)))
        $bmp.Save((Join-Path $ShotDir ('{0:D2}-{1}.png' -f $ui.shotN, $Tag)), [System.Drawing.Imaging.ImageFormat]::Png)
        $bmp.Dispose()
        $st = [ordered]@{ n = $ui.shotN; tag = $Tag; view = $ui.view; status = $status.Text; heading = $wHead.Text
                          stages = [ordered]@{}; dl_done = @($ui.dl.Values | Where-Object { $_.state -eq 'done' }).Count; dl_total = $ui.dl.Count
                          finish = $null; finish_text = $fText.Text }
        foreach ($s in $Stages) { $st.stages[$s.id] = $s.state }
        if ($ui.finished) { $st.finish = $ui.finished.code }
        [IO.File]::WriteAllText((Join-Path $ShotDir 'state.json'), (ConvertTo-Json -InputObject $st -Depth 4), $Utf8)
    } catch { Write-WindowError $_ }
}

function Write-WindowError($Err) {
    # the window's own errors: in the details pane and in .work\setup-window\window-errors.log
    $msg = '{0:s} {1} (line {2})' -f (Get-Date), $Err.Exception.Message, $Err.InvocationInfo.ScriptLineNumber
    try { Add-Log "(window error: $msg)" } catch {}
    try { [IO.File]::AppendAllText((Join-Path $RunDir 'window-errors.log'), $msg + "`r`n", $Utf8) } catch {}
}

function Show-View([string]$Name) {
    foreach ($k in $cards.Keys) { $cards[$k].Visible = ($k -eq $Name) }
    $listPanel.Visible = ($Name -ne 'pc')
    $changed = $ui.view -ne $Name
    $ui.view = $Name
    if ($changed) { $form.Refresh(); Save-Shot $Name }
}

# ------------------------------------------------------------------ the log
function Add-Log([string]$Text) {
    [void]$ui.logBuf.Append($Text).Append("`r`n")
    $t = $Text.Trim()
    if ($t -and -not $t.StartsWith('==')) { $ui.lastLine = $t }
}

function Flush-Log {
    if ($ui.logBuf.Length -eq 0) { return }
    if ($log.TextLength -gt 3000000) { $log.Text = $log.Text.Substring($log.TextLength - 1000000) }
    $log.AppendText($ui.logBuf.ToString())
    [void]$ui.logBuf.Clear()
    if ($ui.view -eq 'work') { $wDetail.Text = $ui.lastLine; $status.Text = $ui.lastLine }
}

$details.Add_Click({
    $ui.logOpen = -not $ui.logOpen
    $log.Visible = $ui.logOpen
    if ($ui.logOpen) { $form.ClientSize = Sz 800 740; $details.Text = 'Hide details'; $log.SelectionStart = $log.TextLength; $log.ScrollToCaret() }
    else { $form.ClientSize = Sz 800 522; $details.Text = 'Show details' }
    Save-Shot 'details'
})

# ------------------------------------------------------------------ talking to update.ps1
function Read-Events {
    <# Whole JSON lines update.ps1 added to the event file since the last call. #>
    $out = New-Object System.Collections.Generic.List[object]
    if (-not $ui.events -or -not (Test-Path -LiteralPath $ui.events)) { return , $out }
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
    foreach ($l in $Utf8.GetString($buf, 0, $last).Split("`n")) {
        if ($l.Trim()) { try { $out.Add(($l | ConvertFrom-Json)) } catch {} }
    }
    return , $out
}

function Send-Answer([string]$Answer, [hashtable]$Extra) {
    if (-not $ui.askId -or -not $ui.answers) { return }
    $o = @{ id = $ui.askId; answer = $Answer }
    if ($Extra) { foreach ($k in $Extra.Keys) { $o[$k] = $Extra[$k] } }
    Add-Log "[you] $Answer $(if ($Extra) { ($Extra.Values -join ' ') })"
    for ($i = 0; $i -lt 40; $i++) {
        try { [IO.File]::AppendAllText($ui.answers, (ConvertTo-Json -InputObject $o -Compress) + "`n", $Utf8); break } catch { Start-Sleep -Milliseconds 50 }
    }
}

function Q([string]$Path) { return '"' + $Path.TrimEnd('\') + '"' }

function Reset-View {
    foreach ($s in $Stages) { $s.state = 'wait'; Show-StageState $s }
    $ui.finished = $null; $ui.askId = $null; $ui.current = $null; $ui.exitCode = $null; $ui.dl = @{}
    $wHead.Text = 'Starting ...'; $wText.Text = ''; $wDetail.Text = ''
    Show-View 'work'
}

function Start-Updater {
    Reset-View
    if (-not (Test-Path -LiteralPath $UpdatePs1)) {
        Show-Finish ([pscustomobject]@{ code = 1; text = "tools\update.ps1 is missing from $Root. Run SkyrimCoop-Setup.cmd again."; log = $null })
        return
    }
    $a = @()
    if ($ui.staged) { $a += @('-StagedRelease', (Q $ui.staged)) }
    if ($From) { $a += @('-From', (Q $From)) }
    if ($DownloadsDir) { $a += @('-DownloadsDir', (Q $DownloadsDir)) }
    if ($Force) { $a += '-Force' }
    $ui.staged = $null   # "Try again" fetches the host's latest release
    # An updater from before this window has no -EventFile: let it run in its own console, as before.
    $ui.legacy = -not (Select-String -LiteralPath $UpdatePs1 -Pattern 'AnswerFile' -SimpleMatch -Quiet)
    if ($ui.legacy) {
        $wHead.Text = 'Updating in the other window'
        $wText.Text = 'Follow what it says there. This window shows the result when it finishes.'
        $ui.proc = Start-Process -FilePath $PsExe -PassThru -ArgumentList (@('-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Q $UpdatePs1)) + $a)
        return
    }
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $ui.events = Join-Path $RunDir "events-$stamp.jsonl"
    $ui.answers = Join-Path $RunDir "answers-$stamp.jsonl"
    $ui.evPos = 0
    [IO.File]::WriteAllText($ui.events, '', $Utf8)
    [IO.File]::WriteAllText($ui.answers, '', $Utf8)
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $PsExe
    $psi.Arguments = ((@('-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Q $UpdatePs1), '-NoPause',
                         '-EventFile', (Q $ui.events), '-AnswerFile', (Q $ui.answers)) + $a) -join ' ')
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true   # no console at all: everything shows here
    $psi.WorkingDirectory = $Root
    # A PowerShell 7 parent's module path breaks Windows PowerShell's modules (as in Update.cmd)
    if ($psi.EnvironmentVariables.ContainsKey('PSModulePath')) { $psi.EnvironmentVariables.Remove('PSModulePath') }
    $psi.EnvironmentVariables['SKYCOOP_WINDOW_PID'] = [string]$PID   # update.ps1 stops if this window is gone
    $psi.EnvironmentVariables['SKYCOOP_WINDOW_LEVEL'] = '2'          # this window knows the question "pc"
    $ui.proc = [System.Diagnostics.Process]::Start($psi)
}

function Stop-Updater {
    if ($ui.proc -and -not $ui.proc.HasExited) {
        # the whole tree: update.ps1, a newer updater it handed over to, friend.py, 7-Zip, winget
        try { & "$env:WINDIR\System32\taskkill.exe" /PID $ui.proc.Id /T /F 2>&1 | Out-Null } catch {}
    }
}

# ------------------------------------------------------------------ events
function Show-Ask($E) {
    $ui.askId = [string]$E.id
    Set-CurrentStage 'person'
    switch ([string]$E.kind) {
        'pc' {
            Show-PcChecks $E
            $status.Text = 'Your turn: have a look, then click Start'
            if (-not $E.can_start) { $status.Text = 'Your turn: the orange points' }
            if ($ui.view -eq 'pc') { $ui.shotTag = 'pc' }
            Show-View 'pc'
        }
        'confirm' {
            $cText.Text = [string]$E.text
            $cDetail.Text = [string]$E.detail
            $cYes.Enabled = $true; $cNo.Enabled = $true
            $status.Text = 'Your turn: ' + [string]$E.text
            Show-View 'confirm'
        }
        'person' {
            $pText.Text = [string]$E.text
            $pItems.Text = (@($E.items) | ForEach-Object { [string][char]0x2022 + ' ' + $_ }) -join "`r`n"
            $links = @($E.links | Where-Object { $_ })
            foreach ($p in @(@($pLink1, 0), @($pLink2, 1))) {
                $b = $p[0]; $k = $p[1]
                if ($k -lt $links.Count) { $b.Text = [string]$links[$k].label; $b.Tag = [string]$links[$k].url; $b.Visible = $true } else { $b.Visible = $false }
            }
            $pCheck.Enabled = $true; $pStop.Enabled = $true
            $status.Text = 'Your turn: ' + (@($E.items) -join '; ')
            Show-View 'person'
        }
        'steam' {
            $sRows.Controls.Clear()
            $lines = @($E.lines)
            for ($i = 0; $i -lt $lines.Count; $i++) {
                $y = $i * 70
                [void](Add-Label $sRows 0 $y 468 22 ("{0}. Paste line {1} there (Ctrl+V), press Enter, wait for 'Depot download complete':" -f ($i + 2), ($i + 1)) $small)
                $tb = New-Object System.Windows.Forms.TextBox
                $tb.Location = Pt 0 ($y + 26)
                $tb.Size = Sz 340 26
                $tb.ReadOnly = $true
                $tb.Font = $mono
                $tb.Text = [string]$lines[$i]
                $sRows.Controls.Add($tb)
                $b = Add-Button $sRows 348 ($y + 23) 120 32 ('Copy line {0}' -f ($i + 1))
                $b.Tag = [string]$lines[$i]
                $b.Add_Click({ param($s, $ev)
                    try { [System.Windows.Forms.Clipboard]::SetText([string]$s.Tag); $s.Text = 'Copied' } catch { $s.Text = 'Copy failed' }
                })
            }
            $sNote.Text = 'When both downloads are complete, this window notices by itself (it checks every 30 seconds).'
            $sCheck.Enabled = $true; $sStop.Enabled = $true
            $status.Text = 'Your turn: two lines for Steam'
            Show-View 'steam'
        }
        'downloads' {
            $dList.BeginUpdate()
            $dList.Items.Clear()
            $ui.dl = @{}
            foreach ($x in @($E.items)) {
                $name = [string]$x.mod; if (-not $name) { $name = [string]$x.archive }
                $it = New-Object System.Windows.Forms.ListViewItem($name)
                [void]$it.SubItems.Add((Format-Size ([double]$x.size)))
                [void]$it.SubItems.Add('Waiting')
                $it.UseItemStyleForSubItems = $false
                $it.SubItems[2].ForeColor = $grey
                $it.Tag = [string]$x.archive
                $it.ToolTipText = [string]$x.url
                [void]$dList.Items.Add($it)
                $ui.dl[[string]$x.archive] = @{ item = $it; size = [double]$x.size; state = 'waiting'; info = '' }
            }
            $dList.EndUpdate()
            $ui.loading = 0
            $ui.folder = [string]$E.folder
            Set-Copying $false
            $dOwn.Visible = [bool]$E.own_files; $dOwnText.Visible = [bool]$E.own_files   # an older updater doesn't know it
            Show-DownloadNote '' $orange
            Update-DownloadCount
            Show-View 'downloads'
        }
    }
    try { $form.Activate() } catch {}   # flashes the taskbar button when another window has the focus
}

function Show-PcChecks($E) {
    <# One row for each check, the ones to do first. #>
    $kList.SuspendLayout()
    $kList.Controls.Clear()
    $kList.AutoScrollPosition = New-Object System.Drawing.Point(0, 0)
    $y = 0
    foreach ($state in 'todo', 'info', 'ok') {
        foreach ($c in @($E.checks | Where-Object { $_.state -eq $state })) {
            $mark = $Glyph.person; $color = $orange
            if ($state -eq 'ok') { $mark = $Glyph.done; $color = $green } elseif ($state -eq 'info') { $mark = 'i'; $color = $blue }
            [void](Add-Label $kList 0 $y 24 22 $mark $bold $color)
            $text = [string]$c.name + ': ' + [string]$c.text
            if ($state -ne 'ok') {
                [void](Add-Label $kList 26 $y 386 20 ([string]$c.name) $bold)
                $y += 20
                $text = [string]$c.text
            }
            $h = (Measure-Text $text $small 386) + 2
            [void](Add-Label $kList 26 $y 386 $h $text $small)
            $y += $h
            if ($c.link) {
                $b = Add-Button $kList 26 ($y + 2) 190 30 ([string]$c.link.label)
                $b.Tag = [string]$c.link.url
                $b.Add_Click({ param($s, $ev) Open-Page ([string]$s.Tag) })
                $y += 34
            }
            $y += 7
        }
    }
    $kList.ResumeLayout()
    $kComing.Text = @($E.lines) -join "`r`n`r`n"
    $kStart.Enabled = [bool]$E.can_start; $kCheck.Enabled = $true; $kStop.Enabled = $true
    if ($E.can_start) { $kHint.Text = '' } else { $kHint.Text = 'Please do the orange points first, then click "Check again".' }
}

function Measure-Text([string]$Text, $Font, [double]$Width) {
    <# How high this text gets in a label of that width, in layout numbers. #>
    $flags = [System.Windows.Forms.TextFormatFlags]'WordBreak, NoPrefix'
    $size = [System.Windows.Forms.TextRenderer]::MeasureText($Text, $Font, (Sz ($Width - 6) 4000), $flags)
    return [Math]::Ceiling($size.Height / $Scale) + 1
}

function Show-DownloadNote([string]$Text, $Color) {
    <# News about the downloads, between the list and the bar: the list makes room for it. #>
    if ($dNote.Text -eq $Text -and $dNote.ForeColor -eq $Color) { return }
    $dNote.Text = $Text
    $dNote.ForeColor = $Color
    $dNote.Visible = [bool]$Text
    $h = 0
    if ($Text) { $h = [Math]::Min(96, (Measure-Text $Text $small 468)) }   # longer: cut, the rest shows under the mouse
    $gap = 0; if ($h) { $gap = 4 }
    $dList.Size = Sz 468 (162 - $h - $gap)
    $dNote.Location = Pt 20 (270 - $h)
    $dNote.Size = Sz 468 $h
}

function Set-Copying([bool]$On) {
    $ui.copying = $On
    foreach ($b in $dMore, $dAll, $dReopen, $dOwn) { $b.Enabled = -not $On }
    $dStop.Enabled = $true
}

function Update-DownloadCount {
    $n = $ui.dl.Count
    if ($n -eq 0) { return }
    $done = @($ui.dl.Values | Where-Object { $_.state -eq 'done' })
    $open = @($ui.dl.Values | Where-Object { $_.state -eq 'opened' -and 'loading', 'held', 'gone' -notcontains $_.info }).Count
    $total = [double]($ui.dl.Values | ForEach-Object { $_.size } | Measure-Object -Sum).Sum
    $have = [double]($done | ForEach-Object { $_.size } | Measure-Object -Sum).Sum
    # [double] on both sides: with a plain 1 first, PowerShell picks Math.Max(int, int) and 20 GB overflows it
    $dBar.Value = [int][Math]::Min([double]1000, [Math]::Round(1000.0 * $have / [Math]::Max([double]1, $total)))
    $dCount.Text = '{0} of {1} files here ({2} of {3}); {4} page(s) open, {5} downloading' -f $done.Count, $n, (Format-Size $have), (Format-Size $total), $open, $ui.loading
    $status.Text = 'Your turn: Nexus downloads. {0} of {1} files here.' -f $done.Count, $n
    if ($ui.folder) { $status.Text += " They are picked up from $($ui.folder)" }
}

function Set-Download($E) {
    $d = $ui.dl[[string]$E.archive]
    if (-not $d -or $d.state -eq 'done') { return }
    $d.state = [string]$E.state
    if ($d.state -eq 'done') { $d.info = '' }
    Show-DownloadState $d
    if ($d.state -eq 'done') { $dList.Items.Remove($d.item); [void]$dList.Items.Add($d.item) }   # arrived files go to the bottom: open pages stay in view
    Update-DownloadCount
    if ($d.state -eq 'done') { $ui.shotTag = 'download-arrived' }
}

function Show-DownloadState($D) {
    $k = $D.state; if ($D.info) { $k = $D.info }
    $t = switch ($k) {
        'opened' { 'Page open', $blue }
        'loading' { 'Downloading', $blue }
        'held' { 'Downloaded', $blue }   # and not taken yet: the note says why
        'version' { 'Another version', $orange }
        'incomplete' { 'Not complete', $orange }
        'damaged' { 'Damaged', $orange }
        'gone' { 'Not on Nexus', $red }
        'done' { ('Here ' + $Glyph.done), $green }
        default { 'Waiting', $grey }
    }
    $sub2 = $D.item.SubItems[2]
    if ($sub2.Text -ne $t[0]) { $sub2.Text = $t[0]; $sub2.ForeColor = $t[1] }
}

function Set-DownloadInfo($E) {
    <# What the browser is doing with each file, and what the person should know. #>
    $now = @{}
    foreach ($x in @($E.items)) { if ($x) { $now[[string]$x.archive] = [string]$x.state } }
    foreach ($k in $ui.dl.Keys) {
        $d = $ui.dl[$k]
        if ($d.state -eq 'done' -or $d.info -eq [string]$now[$k]) { continue }
        $d.info = [string]$now[$k]
        Show-DownloadState $d
    }
    $ui.loading = [int]$E.loading
    Update-DownloadCount
    $notes = @($E.notes | Where-Object { $_ })
    foreach ($n in $notes) { if ($dNote.Text.IndexOf([string]$n) -lt 0) { Add-Log "(note) $n" } }
    if (-not $ui.copying) { Show-DownloadNote ($notes -join "`r`n") $orange }
    $ui.shotTag = 'download-news'
}

function Set-OwnFiles($E) {
    <# The person's own files are being copied; the updater looks at nothing else meanwhile. #>
    if ([string]$E.state -eq 'end') { Set-Copying $false; Show-DownloadNote ([string]$E.text) $orange }
    else { Set-Copying $true; Show-DownloadNote ([string]$E.text) $blue }
    $ui.shotTag = 'own-files'
}

function Show-Finish($E) {
    if ($ui.finished) { return }
    $ui.finished = $E
    $code = [int]$E.code
    $ui.exitCode = $code
    $ui.askId = $null
    $text = [string]$E.text
    $ui.logFile = [string]$E.log
    $fMain.Visible = $true; $fSecond.Visible = $true
    if ($code -eq 0) {
        foreach ($s in $Stages) { if ($s.state -ne 'done') { $s.state = 'done'; Show-StageState $s } }
        $fGlyph.Text = $Glyph.done; $fGlyph.ForeColor = $green
        $fHead.Text = 'All done'; $fHead.ForeColor = $green
        if (-not $text) { $text = "This PC matches the makers' release." }
        $fExtra.Text = 'Play from the Skyrim Co-op shortcut on your desktop. One of you clicks Host this session there and sends the other the invite.'
        if ($Mode -eq 'Install') { $fMain.Text = 'Open Skyrim Co-op'; $fMain.Tag = 'launcher' } else { $fMain.Visible = $false }
        $fSecond.Visible = $false
    } elseif ($code -eq 2) {
        Set-CurrentStage 'person'
        $fGlyph.Text = $Glyph.person; $fGlyph.ForeColor = $orange
        $fHead.Text = 'Paused: waiting for you'; $fHead.ForeColor = $orange
        if (-not $text) { $text = 'Stopped before the end.' }
        $how = 'click Update in Skyrim Co-op later'
        if ($Mode -eq 'Install') { $how = 'start SkyrimCoop-Setup.cmd again later' }   # no Skyrim Co-op yet: its shortcut comes at the end
        $fExtra.Text = "Nothing is lost. Click Continue now, or ${how}: it continues where it stopped."
        $fMain.Text = 'Continue now'; $fMain.Tag = 'again'
        $fSecond.Text = 'Open log'; $fSecond.Tag = 'log'
    } else {
        Set-CurrentStage 'failed'
        $fGlyph.Text = $Glyph.failed; $fGlyph.ForeColor = $red
        $fHead.Text = 'Something went wrong'; $fHead.ForeColor = $red
        if (-not $text) { $text = 'The update failed.' }
        $fExtra.Text = ('Nothing is lost: fix what it says and click Try again, now or later. ' +
                        'If it fails again, click Open log and send that file to the makers.')
        $fMain.Text = 'Try again'; $fMain.Tag = 'again'
        $fSecond.Text = 'Open log'; $fSecond.Tag = 'log'
    }
    $fText.Text = $text
    $status.Text = $text
    Show-View 'finish'
    try { $form.Activate() } catch {}
}

function Invoke-Event($E) {
    switch ([string]$E.t) {
        'log' { Add-Log ([string]$E.text) }
        'stage' {
            Set-StageState ([string]$E.id) ([string]$E.state)
            if ($ui.view -ne 'work' -and $ui.view -ne 'finish') { $ui.askId = $null; Show-View 'work' }   # a question was answered
            if ([string]$E.state -eq 'current') { $status.Text = [string]$E.text; $wDetail.Text = '' }
        }
        'release' {
            $ui.release = $E
            $sub.Text = 'Folder: {0}     Release: {1}' -f $Root, (Format-Release ([string]$E.latest))
            if ($E.notes -and [string]$E.latest -ne [string]$E.installed) { $wNews.Text = "What's new:`r`n" + [string]$E.notes }
        }
        'ask' { Flush-Log; Show-Ask $E }
        'note' { if ([string]$E.id -eq $ui.askId) { $sNote.Text = [string]$E.text; Add-Log ([string]$E.text); $ui.shotNote = $true } }
        'dl' { if ([string]$E.id -eq $ui.askId) { Set-Download $E } }
        'dlinfo' { if ([string]$E.id -eq $ui.askId) { Set-DownloadInfo $E } }
        'dlcopy' { if ([string]$E.id -eq $ui.askId) { Set-OwnFiles $E } }
        'finish' { Flush-Log; Show-Finish $E }
    }
}

# ------------------------------------------------------------------ buttons
$kStart.Add_Click({ foreach ($b in $kStart, $kCheck, $kStop) { $b.Enabled = $false }; Send-Answer 'start'; Set-CurrentStage 'current'; $status.Text = 'Starting ...'; Show-View 'work' })
$kCheck.Add_Click({ foreach ($b in $kStart, $kCheck, $kStop) { $b.Enabled = $false }; Send-Answer 'check'; $status.Text = 'Checking again ...' })
$kStop.Add_Click({ foreach ($b in $kStart, $kCheck, $kStop) { $b.Enabled = $false }; Send-Answer 'stop' })
$cYes.Add_Click({ $cYes.Enabled = $false; $cNo.Enabled = $false; Send-Answer 'yes'; Set-CurrentStage 'current'; $status.Text = 'Installing ...'; Show-View 'work' })
$cNo.Add_Click({ $cYes.Enabled = $false; $cNo.Enabled = $false; Send-Answer 'no' })
$pCheck.Add_Click({ Send-Answer 'check'; $status.Text = 'Checking again ...' })
$pStop.Add_Click({ $pCheck.Enabled = $false; $pStop.Enabled = $false; Send-Answer 'stop' })
foreach ($b in $pLink1, $pLink2) { $b.Add_Click({ param($s, $ev) Open-Page ([string]$s.Tag) }) }
$sOpen.Add_Click({ Open-Page 'steam://open/console' })
$sCheck.Add_Click({ Send-Answer 'check'; $sNote.Text = 'Checking the Steam files ...' })
$sStop.Add_Click({ $sCheck.Enabled = $false; $sStop.Enabled = $false; Send-Answer 'stop' })
$dMore.Add_Click({ Send-Answer 'more' })
$dAll.Add_Click({ Send-Answer 'all' })
$dReopen.Add_Click({ Send-Answer 'reopen' })
$dStop.Add_Click({ foreach ($b in $dMore, $dAll, $dReopen, $dOwn, $dStop) { $b.Enabled = $false }; Send-Answer 'stop' })
$dOwn.Add_Click({
    $path = $env:SKYCOOP_PICK_FOLDER   # testing only
    if (-not $path) {
        $f = New-Object System.Windows.Forms.FolderBrowserDialog
        $f.Description = 'Pick the folder or USB stick with your files. Folders inside it are searched too. Everything is copied: your files stay where they are.'
        $f.ShowNewFolderButton = $false
        if ($f.ShowDialog($form) -eq [System.Windows.Forms.DialogResult]::OK) { $path = $f.SelectedPath }
        $f.Dispose()
    }
    if (-not $path -or $ui.view -ne 'downloads') { return }   # all files may have arrived behind the dialog
    Set-Copying $true
    Show-DownloadNote "Looking through $path ..." $blue
    Send-Answer 'folder' @{ path = $path }
})
$dList.Add_DoubleClick({
    $it = @($dList.SelectedItems)[0]
    if ($it -and $ui.dl[[string]$it.Tag].state -ne 'done') { Send-Answer 'open' @{ archive = [string]$it.Tag } }
})
$fClose.Add_Click({ $form.Close() })
foreach ($b in $fMain, $fSecond) {
    $b.Add_Click({ param($s, $ev)
        switch ([string]$s.Tag) {
            'again' { Start-Updater }
            'log' {
                $f = $ui.logFile
                if (-not $f -or -not (Test-Path -LiteralPath $f)) {
                    $f = Get-ChildItem -LiteralPath (Join-Path $Work 'update-logs') -Filter '*.log' -File -ErrorAction SilentlyContinue |
                        Sort-Object LastWriteTime -Descending | Select-Object -First 1 -ExpandProperty FullName
                }
                if ($f) { Start-Process -FilePath 'notepad.exe' -ArgumentList (Q $f) }
                else { [void][System.Windows.Forms.MessageBox]::Show($form, 'There is no log yet.', $form.Text) }
            }
            'launcher' {
                $l = Join-Path $Root 'tools\launcher.ps1'
                if (Test-Path -LiteralPath $l) {
                    # no console window, but the launcher's own window must show: Start-Process -WindowStyle Hidden
                    # would hide the first window the new process shows, which is the launcher's form
                    $si = New-Object System.Diagnostics.ProcessStartInfo($PsExe, ('-NoLogo -NoProfile -ExecutionPolicy Bypass -File ' + (Q $l)))
                    $si.UseShellExecute = $false
                    $si.CreateNoWindow = $true
                    $si.WorkingDirectory = $Root
                    if ($si.EnvironmentVariables.ContainsKey('PSModulePath')) { $si.EnvironmentVariables.Remove('PSModulePath') }
                    [void][System.Diagnostics.Process]::Start($si)
                }
                $form.Close()
            }
        }
    })
}

$form.Add_FormClosing({ param($s, $ev)
    if ($ui.proc -and -not $ui.proc.HasExited -and -not $ui.finished) {
        $waiting = @('pc', 'confirm', 'person', 'steam', 'downloads') -contains $ui.view
        if (-not $waiting -and -not $ui.legacy) {
            $what = 'it'; $idx = Get-StageIndex $ui.current; if ($idx -ge 0) { $what = $Stages[$idx].name }
            $r = [System.Windows.Forms.MessageBox]::Show($form, "Setup is still working ($what). Stop it now?`r`n`r`nNothing is lost: open it again later and it continues where it stopped.",
                $form.Text, [System.Windows.Forms.MessageBoxButtons]::YesNo, [System.Windows.Forms.MessageBoxIcon]::Question)
            if ($r -ne [System.Windows.Forms.DialogResult]::Yes) { $ev.Cancel = $true; return }
        }
        if (-not $ui.legacy) { Stop-Updater }
        $ui.exitCode = 2
    }
})

# ------------------------------------------------------------------ run
$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 250
$timer.Add_Tick({
    if ($ui.busy) { return }
    $ui.busy = $true
    try {
        if (-not $ui.proc -or $ui.finished) { return }
        if ($ui.legacy) {
            if ($ui.proc.HasExited) {
                $c = $ui.proc.ExitCode
                $t = 'The update stopped with an error (see its window or the log).'
                if ($c -eq 0) { $t = "This PC matches the makers' release." } elseif ($c -eq 2) { $t = 'The update is waiting for you (see what it said in its window).' }
                Show-Finish ([pscustomobject]@{ code = $c; text = $t; log = $null })
            }
            return
        }
        foreach ($e in (Read-Events)) { try { Invoke-Event $e } catch { Write-WindowError $_ } }
        Flush-Log
        if ($ui.shotTag) { $tag = $ui.shotTag; $ui.shotTag = $null; Save-Shot $tag }
        if ($ui.shotNote) { $ui.shotNote = $false; Save-Shot 'note' }
        if (-not $ui.finished -and $ui.proc.HasExited) {
            foreach ($e in (Read-Events)) { try { Invoke-Event $e } catch { Write-WindowError $_ } }
            Flush-Log
            if (-not $ui.finished) {
                Show-Finish ([pscustomobject]@{ code = 1; log = $null
                    text = "The updater stopped without finishing (exit code $($ui.proc.ExitCode)). Click Open log to see where." })
            }
        }
    } catch {
        Write-WindowError $_
    } finally { $ui.busy = $false }
})

$form.Add_Shown({
    try { [IO.File]::WriteAllText($HwndFile, [string]$form.Handle.ToInt64()) } catch {}
    $form.TopMost = $true; $form.TopMost = $false; $form.Activate()   # in front, without staying on top
    Start-Updater
    $timer.Start()
})
[void]$form.ShowDialog()
$timer.Stop()
Stop-Updater
try { Remove-Item -LiteralPath $HwndFile -Force -ErrorAction SilentlyContinue } catch {}
$code = $ui.exitCode
if ($null -eq $code) { $code = 2 }
exit $code
