# Skyrim co-op kit: runbook for Claude

You are setting up or updating the **second player's PC** for a modded Skyrim
Special Edition co-op game (Skyrim Together Reborn 1.8.4). The host built and
tested the setup. Your job is to reproduce it on this PC **exactly**, not to
design or improve it.

**Done means:** the updater ends with `All done: this PC matches the makers' release`
(exit code 0). That is `python -I tools/friend.py verify` printing
`RESULT: IDENTICAL to the makers' release`. Skyrim Together only works when both PCs load
byte-identical plugins, scripts, DLLs and behavior files, so "close enough"
fails in game.

**The person can do all of it without you.** `SkyrimCoop-Setup.cmd` and **Update** show every
step in a window, with a button for each thing the person has to do (**Open Steam console**,
**Open next pages**, **I already have the files**), and **Set up AI voices** in the Skyrim Co-op
window sets up the voices. `README.md` explains them. If a window is open, let it work and help
with what it asks for. In the windows and in `README.md`, "the makers" are who this file calls
the host; whoever runs the server is "the player who hosts".

## How to work

Run the updater from this folder (the one holding this file), in PowerShell:

```powershell
.\Update.cmd -NoPause -Unattended
```

It downloads the host's latest release from GitHub and checks the host's
signature on it. It updates itself and the kit files and runs the host's
one-time changes (`kit\migrations`). Then it runs every stage below in order
and finishes with `verify`. Each step is idempotent: run it again after any
failure, reboot or step the person did. The exit code says what happened:

| Exit | Meaning | What you do |
|---|---|---|
| 0 | identical to the host | the hand-off (step 6) |
| 2 | waiting for the person | read the `YOUR TURN` lines: Steam console (step 2), Nexus downloads (step 4), or a prerequisite only the person can fix (step 1). Help with it, then run it again. |
| 1 | failed | read the `FAILED` line, which starts with the reason, and the output above it (full log: newest file in `.work\update-logs`). Fix what it names (see "When verify says DIFFERENT"), then run it again. |
| 3 | only with `-Check`: a newer release is available | |

- `-Unattended` never waits for the keyboard. It then answers **yes** to
  installing Python, 7-Zip and Visual C++ with winget, so tell the person
  first: they approve the Windows (UAC) prompts.
- `-DownloadsDir <folder>`: where finished Nexus downloads are picked up from
  (default: the person's Downloads folder).
- `.\Update.cmd -Check -NoPause -Unattended` only checks for a newer release.
- `-From <zip or folder>` installs a release the host gave the person
  (offline). It is signature-checked like a download. Never use it with
  anything else.
- `-EventFile` / `-AnswerFile` are for the person's setup window
  (`tools\friend-setup-window.ps1`). Don't use them.
- **FAILED: another update is already running for this folder**: the person
  has the setup window (or another update) open. Ask them to let it finish
  or close it, then run it again.
- **BodySlide fails with "Cannot launch program" or access denied?** Your command
  sandbox blocks Mod Organizer's virtual file system. Ask the person to click
  **Update** in the Skyrim Co-op launcher, or to double-click `Update.cmd`. It
  continues from where you stopped.

`python -I tools/friend.py status` shows every stage with a `NEXT:` line
(`--json` for JSON). The steps below describe the stages, for when the updater
stops at one.

At the start, tell the person what they will need to do, so they can stay
nearby:
- own **Skyrim Special Edition** on Steam and have it installed;
- paste two lines into Steam's console (step 2);
- be signed in to **nexusmods.com** (a free account works) in the browser they
  use (step 4);
- approve Windows admin (UAC) prompts for the 7-Zip and Visual C++ installs;
- get the invite from the other player before playing, if that one hosts.

## Steps

### 1. Prerequisites
The updater installs Python, 7-Zip and Visual C++ with winget. By hand:

```
winget install -e --id Python.Python.3.12 --scope user
winget install -e --id 7zip.7zip
winget install -e --id Microsoft.VCRedist.2015+.x64
```

No `winget` on this PC, or it fails? The updater then exits 2 and says what is missing and
where it comes from (`Waiting for the person: install 7-Zip from https://www.7-zip.org/, then
run Update again.`). The person installs it from there, and you run the updater again. (Their
setup window has a button for each page instead.) Python must not come from the Microsoft
Store: the updater doesn't use that one.

After installing Python, a new shell may still resolve `python` to the
Microsoft Store stub, which opens the Store and prints nothing. In that case,
use `py -3.12` or `%LOCALAPPDATA%\Programs\Python\Python312\python.exe`.

Only the person can install Steam, buy or install Skyrim, switch the game
language to English, or free disk space. Ask them. Keep this folder out of
OneDrive, Program Files and Steam's own Skyrim folder, and keep its path short
(`C:\Games\SkyrimCoop` is ideal). If it's in the wrong place, ask the person to
move it **before** building anything. A finished folder can be moved too ("Move it
to another folder" in `README.md`): run the updater once in the new place.

### 2. Steam depots (the person does this)
The setup runs game exe 1.6.1170, which Steam only provides through its console.
`status` prints the exact lines. You can open the console with
`Start-Process "steam://open/console"` and put each line on the clipboard with
`Set-Clipboard`. The person pastes each line, presses Enter, and waits for
"Depot download complete". `status` then verifies the files by SHA-256.

If Steam says the manifest isn't available, the person isn't signed in or
doesn't own the game.

### 3. Mod Organizer and Stock Game
```
python -I tools/friend.py mo2
python -I tools/friend.py stock-game
```
`mo2` downloads MO2 2.5.2 from GitHub and checks it against the host's files.
`stock-game` copies the Steam game (about 16 GB, Steam's copy is left
untouched) into `MO2\Stock Game`, adds the 1.6.1170 depot files, and removes
anything the host's Stock Game doesn't have, such as leftovers from earlier
modding.

### 4. Downloads
```
python -I tools/friend.py fetch-direct        # GitHub files: fully automatic
python -I tools/friend.py downloads --json    # what is still missing, with Nexus links
python -I tools/friend.py adopt               # move finished browser downloads into place
```

Nexus files must come through the person's browser, signed in to their account.
When the person runs the updater themselves, it opens the pages 4 at a time and
picks up each finished file. With `-Unattended` it lists the links and exits 2.
1. Open each `url` from `downloads --json`. It goes straight to the right file.
2. Click **Slow download**, or **Fast download** with Premium.
3. If Nexus offers its app or Vortex, choose the plain browser download.
4. If a pop-up lists required mods, continue to the download. The requirements
   are already in the list.

Files land in the person's Downloads folder under whatever names the browser
picks. `adopt` (and the updater) match them by size and MD5, so names don't
matter. Free accounts download at about 1.5-3 MB/s, so start several downloads
and let them run. Use a single agent for the browser: parallel agents steal
each other's tabs.

**Hard rules for downloads:**
- Get exactly the listed file IDs. Never substitute another version, a
  "newer" file, or a file found by searching. Never use Vortex, the Nexus app,
  Wabbajack or a mod manager download link.
- If a link is dead, the file is hidden or archived, or `adopt` never accepts
  a file you downloaded, stop. Tell the person to ask the host, and include
  the mod name and link.
- Optional mods (`--all`) aren't needed. `status` counts only the needed ones,
  and `adopt` leaves the files of the others where they are.
- Don't handle the person's passwords or API keys. They sign in themselves.

### 5. Install and verify
```
python -I tools/friend.py prune --previous .work\update\previous
python -I tools/friend.py install --previous .work\update\previous
python -I tools/friend.py verify
```
`prune` deletes mods and downloads the host removed from the list.
`--previous` points at the lists from before the last update; the updater keeps
them there. `install` writes the MO2 config and the host's profile (load order
and INIs). It copies the host's pre-built generated files (Pandora output) and
installs every mod with the host's exact installer choices. Then it re-applies
the host's own edits inside mod folders (`kit/overrides`). It reinstalls a mod
whose edit the host dropped. It rebuilds the BodySlide body meshes when they
don't match the host's hash (about 1 GB, too big to ship; the build is
deterministic), and sets this screen's resolution on the first install.
BodySlide briefly opens and closes its own window. That is expected. `verify`
re-checks every download's checksum, compares the Stock Game file by file, runs
the mod checker, and compares the co-op fingerprint with
`host-fingerprint.json`.

Warnings in the `install` and `verify` output mirror the host's own setup.
Examples: "manifest mod X is not installed", "co-op verdict unknown", the
form-43 world map, "synthesis-owl-output installed 0 files". **Ignore
warnings.** What counts is a failed command or the `RESULT:` line.

### 6. Hand-off
Tell the person:
- Play from the **Skyrim Co-op** shortcut on the desktop (or `Launcher.cmd`
  here): **Play** starts Skyrim Together through Mod Organizer. Never press
  Play in Steam. **Update** in the same window installs the host's future
  updates.
- Read `COOP_GUIDE.md` (how to connect, house rules, what doesn't sync).
- Either PC can host, picked in that window. When the other player hosts, they
  send an invite (address and server password), and the person copies all of it and clicks
  **Join friend**. After that **Play** does the same again. The first time, the order
  matters: first the invite, then **Join friend** ("The first time you play" in
  `README.md`). The game joins the
  server by itself after each save load and after a dropped connection, and the
  party leader's game puts them in the party ("Auto-join and auto-party" in
  `COOP_GUIDE.md`). Clicking Disconnect in the game pauses it until they connect by
  hand or use **Join friend** again. Don't handle the invite yourself.
- To host here: **Host this session** ("Hosting from this PC" below).
- AI NPC voices (Mantella, see `MANTELLA.md`): **Play** starts the voice relay; they
  leave its black window open while playing, and on the PC that hosts the server's too. After a setup you do once ("Hosting from this
  PC" below) this PC runs its own Mantella, so this person can talk to NPCs too,
  whoever hosts. Without it, they only hear the other player's conversations.
  Play (every time, because an update can bring the file back) then renames this PC's
  `Mantella.exe` to `Mantella.exe.mohidden` on purpose, and brings it back once the
  voices are set up. That rename and the voice files the relay
  writes are the only expected changes under `MO2\mods`, and both are outside
  the fingerprint.

## Hosting from this PC
This PC can run everything: the Skyrim Together server, its own AI voices (Mantella
and its language model) and the voice relay. The other player only joins. The AI
voices set up here also work when the other player hosts.

If the person asks you to set this up, do **Setup** once, in order, then
**Start a session**. Tell them first what it does: it installs Ollama, downloads
a 6.6 GB model, and opens two ports from the internet to this PC while they
host.

### Setup (once)
**Set up AI voices** in the Skyrim Co-op window does steps 2 to 7 by itself. Ask the person to
click it, or run it without a window:
```powershell
powershell -ExecutionPolicy Bypass -File tools\voices-setup.ps1 -Unattended   # 0: works, 1: failed, 2: the person has to do something
```
`-CheckOnly` only looks at the PC. The log is `.work\mantella-setup.log`. It switches the voices on
only after a good test answer. By hand, step 5 switches them on before the test in step 6; to avoid
that, use `setup-host --pull --untested` there, then `check --ready`.

By hand, in this folder, in PowerShell:

**1. Be up to date.** Run `.\Update.cmd -NoPause -Unattended` until it exits 0.
Both PCs need the same release.

**2. Check the graphics card and disk.**
```powershell
nvidia-smi --query-gpu=name,memory.total,memory.used --format=csv
Get-PSDrive C | Select-Object @{ n = 'FreeGB'; e = { [int]($_.Free / 1GB) } }
```
The model takes about 6 GB of graphics memory and the game about 7 GB, so this
needs a card with **16 GB** (`memory.total` about 16000 MiB). An RTX 5070 Ti has
16 GB; a plain RTX 5070 has 12 GB. With 12 GB, stop and tell the person: it
would stutter. They can still host the server and hear the NPCs the other player
talks to: skip to **Start a session**. Have about 15 GB free on the drive.

**3. Install Ollama** (runs the language model). It installs for this user, with
no admin prompt:
```powershell
winget install -e --id Ollama.Ollama --accept-package-agreements --accept-source-agreements
Start-Process "$env:LOCALAPPDATA\Programs\Ollama\ollama app.exe"
Invoke-RestMethod http://127.0.0.1:11434/api/version
```
The last line must print a version; give it 10-20 seconds after the start. If
Ollama is already installed, skip the first line. If `ollama app.exe` isn't at
that path, start Ollama from the Start menu.
Leave Ollama's settings alone. It must not listen on the network
(`OLLAMA_HOST` stays unset): only this PC uses it.

**4. Add numpy to the Python the launcher uses** (makes the quiet voice lines
louder):
```powershell
$py = (Get-Content .work\update-state.json -Raw | ConvertFrom-Json).python
& $py -m pip install numpy
```
Don't add `--user`: the relay runs with `python -I`, which ignores that folder.

**5. Set up the voices.** This downloads the model (it continues if it is
interrupted: run it again), makes the version with a 16K context, and writes
Mantella's `config.ini`:
```powershell
& $py -I tools\mantella_mirror.py setup-host --pull
```
`config.ini` is one file for the whole PC. If the person already uses Mantella in another
Skyrim (`mantella_mirror.py whose` says `own`), tell them first that its settings are
replaced and that the old ones stay in `Documents\My Games\Mantella` as
`config.ini.before-coop`. Without the model nothing is written.
It must end with `This PC can run the AI voices.` Nothing else has to be
downloaded: the voices (Piper) and the speech recognition (Moonshine) come with
the Mantella mod.

**6. Check it.**
```powershell
& $py -I tools\mantella_mirror.py check --reply
```
It must end with `all good`, with the answer `100% on the GPU`. On the host's
PC an answer takes 0.2 s. If it says less than 100%, something else is using the
graphics memory: close it (browsers, other games, other AI apps) and run it
again.

**7. Microphone.** Mantella listens to Windows' default recording device. Have
the person open Settings > System > Sound and check that the right microphone
is the default and its level moves when they speak.

### Start a session
The person clicks **Host this session** in the launcher, then **Start hosting**.
Or, without the window:
```powershell
powershell -ExecutionPolicy Bypass -File tools\friend-host.ps1 -Start    # exit 0: hosting, and the address works from outside
powershell -ExecutionPolicy Bypass -File tools\friend-host.ps1 -Status   # expect "voices:  relay running; this PC runs its own Mantella"
powershell -ExecutionPolicy Bypass -File tools\friend-host.ps1 -Stop
```
Then, in this order:
1. **Windows Firewall asks up to twice**, for the server ("Multiplayer Server
   for Bethesda games") and for Python (the voice relay). The person clicks
   **Allow** both times, for the network type they use. You can't click it for
   them. If they missed it: Windows Security > Firewall > Allow an app.
2. The person clicks **Copy invite** and sends it to the other player.
3. They click **Play** and load a save. Mantella.exe starts with the game, and the
   game joins this PC's own server by itself.

What `-Start` does: it builds `Server\` from this PC's mods
(`tools\server_sync.py`; the first time it makes a server password), starts the
server, opens UDP+TCP 10578 and TCP 10579 in the router through UPnP
(`tools\upnp.ps1`; when Windows' own UPnP finds no router, it asks the router
directly), starts Ollama if it isn't running, and starts the voice relay
(`mantella_mirror.py host`). `-Stop` stops the server and the relay, then closes
those ports again.

### In the game
- **The player on this PC can talk to the NPCs.** Mantella hears this PC's
  microphone and works with this PC's game; the other player's PC runs its own. They cast the Mantella spell on an
  NPC or pick *"I want to speak with you"*. Both players hear the answer.
- Take turns: while an NPC answers one player, that PC leaves out the lines from the
  other player's conversation.
- The microphone is always on during a conversation. That is the players'
  choice: don't suggest push-to-talk. NPCs stay silent when the players clearly
  talk to each other about their own world (`MANTELLA.md`, "What an NPC answers").
- The other player hears an NPC only if this PC's game controls that NPC. So
  **this player enters an area first** when they want to talk to someone there.
  If the other player hears nothing, both leave and this player goes back in
  first.
- The party leader stays the same whoever hosts, so quests keep syncing from them: the
  player who hosted the first time the two played together. An invite that ends with
  `Leader: the sender` tells the other game to follow, also when both hosted alone before
  that. If both hosted alone and it doesn't end like that (its sender first played with an
  older release), both games may count as leader. If the wrong player leads then, that
  player presses F2, opens **Player Manager** and picks **Make leader** on the other one,
  maybe again the next time.
- NPCs don't remember conversations held on the other PC: Mantella keeps those
  in `Documents\My Games\Mantella` on the PC that ran it.

### If something is wrong
| What | Do |
|---|---|
| `The router did not open the ports` | Turn on UPnP in the router, or forward UDP 10578 and TCP 10579 to this PC. The person does that. With ports forwarded by hand this line stays (nothing here can check them), and the invite works. |
| `Your internet address is new`, or the other player's game says `Can't reach ... yet` | The person clicks **Copy invite** in **Host this session**, which looks the address up again, and sends it. The other player closes Skyrim and clicks **Join friend**. |
| `the invite uses your ZeroTier address`, but the other player isn't on that ZeroTier network | Turn on UPnP in the router or turn ZeroTier off (the person does that). Then **Stop hosting** and **Start hosting**, and send the new invite. |
| `Your router has no public address of its own` | Port forwarding can't work on that connection. Use ZeroTier (`COOP_GUIDE.md`, Networking). |
| The other player can't connect, but the ports are open | The firewall prompt was missed (step 1 above). |
| The other player connects but hears no NPCs | Python isn't allowed in the firewall, or TCP 10579 isn't forwarded. The relay window says when they connect. |
| `-Status` says `Mantella is not set up on this PC` | `setup-host` didn't finish: run steps 5 and 6 again, then stop and start hosting. |
| "Failed to connect to localhost port 4999" in the game | Mantella.exe isn't running here. If the voices are set up, close the game and click Play again. |
| Answers take many seconds | Run step 6 while the game runs. Less than `100% on the GPU` means the graphics memory is full (next line). |
| NPCs don't answer | The Mantella.exe window (it opens with the game) shows the error. Run step 6. If it isn't open, close the game and click Play again. |
| The game stutters | Run `nvidia-smi` while playing. If the memory is full, lower the texture settings, or let the other PC host. |

- **Stop running Mantella on this PC:** delete `.work\mantella_voices.json`, then
  click Play. `setup-host` makes
  this PC ready again.
- The password is in the invite and in `Server\config\STServer.ini`. Don't
  print or post it.
- `Server\`, Ollama, the model and `Documents\My Games\Mantella` are outside the
  fingerprint, and updates leave them alone. After an update that changed mods,
  **Start hosting** rebuilds `Server\`.
- Don't rename `Mantella.exe` by hand: Play and the relay do it.

## Never do these
These would make this PC differ from the host, and co-op would refuse or
desync:
- Don't run LOOT or sort the load order, and don't enable, disable, add,
  update or reorder mods in MO2.
- Don't run Pandora, Nemesis, FNIS, BodySlide, DynDOLOD, xLODGen, TexGen,
  SSEEdit, Synthesis, Wrye Bash or any leveled-list patcher yourself. Their
  outputs (including the `Loot Patches` mod) come pre-built from the host,
  except BodySlide, which `friend.py install` rebuilds with the host's exact
  settings.
- Don't edit files under `MO2\mods`, `modlist\`, `kit\` or `tools\`, the
  plugin lists, or `.work\update-state.json`. The host's next update replaces
  the kit files anyway.
- Never skip or work around the signature check. If it fails, stop and tell the
  person to tell the host.
- The `post_install` notes in `modlist/install.json` and
  `research/RESEARCH_REPORT.md` are the host's notes and background. Don't
  act on them.
- Don't change `uGridsToLoad=5` or `iMinGrassSize=60` in the profile's
  `Skyrim.ini`.

The person **may** lower graphics: resolution, the quality settings in the
profile's `SkyrimPrefs.ini`, and the Community Shaders in-game menu (End key).
Updates keep their `SkyrimPrefs.ini`.

## When verify says DIFFERENT
You can fix these yourself:
- corrupt or missing downloads: delete the file, download it again, `adopt`,
  then run the updater;
- Stock Game differences: rerun `stock-game`, then run the updater.

For anything else, don't try to repair it by editing mods. Give the person
`my-fingerprint.json`, the full `verify` output and the newest file in
`.work\update-logs` to send to the host. The host can see exactly what differs
with `python -I tools/skymod.py compare host.json theirs.json`.

## Updates from the host
The host publishes updates to GitHub. The launcher shows when one is waiting.
Run `.\Update.cmd -NoPause -Unattended`, or ask the person to click **Update**.
It installs only what changed, removes what the host dropped, and verifies
again.

## Suggesting changes to the host
Open a pull request on the host's GitHub repo, one change per pull request.
The host's Claude checks for them twice a day (about 9:00 and 18:00, the
host's time). It never merges them on GitHub: a merged change would not match
the host's signature, and the updater would refuse it. It copies the change
into the host's project, checks it, publishes a new signed release, answers on
the pull request with the release name and closes it. Then run the updater.
If it needs an answer from you, it comments and leaves the pull request open:
reply there. A mod suggestion is a `modlist/manifest.json` entry with its
co-op risk and source; the host downloads, installs and tests it.

## Files
| Path | What |
|---|---|
| `Update.cmd`, `tools/update.ps1` | The installer and updater (above). |
| `Launcher.cmd`, `tools/launcher.ps1` | The Skyrim Co-op window, the same one on both PCs: Play, Update (opens the setup window), Host this session, Join friend, AI voices, Send logs. Who hosts is kept in `.work\session.json`, the other player's address and password in `.work\mantella_mirror.json`. While Skyrim runs it is a tray icon (dot: green fine, orange relay not connected or an update waiting, red the server hosted here stopped) and it comes back when the game closes. Before Play it puts `Mantella.exe` in place or hides it (`mantella_mirror.py backend`), starts the voice relay (`host` or `join`), and writes the server for the game to join (`SkyrimTogetherReborn\UI\coop-session.js`, in Local Settings or `MO2\overwrite`; it holds the password). Before Play and after the game it runs `skymod.py close-helpers` / `tidy-overwrite --close-helpers` (output in `.work\after-game.log`). One launcher at a time; after an update that changed it, it reopens itself. |
| `tools/friend-host.ps1`, `tools/server_sync.py`, `tools/upnp.ps1` | **Host this session**: runs the server on this PC ("Hosting from this PC"). |
| `tools/voices-setup.ps1` | **Set up AI voices**: Ollama, the model, a test answer and the microphone ("Setup (once)" above). |
| `tools/friend.py` | The stages the updater runs. `status` shows them. |
| `tools/skymod.py`, `tools/skylib/` | The host's installer and checker (`friend.py` calls it). |
| `modlist/install.json` | Install recipes: archives, FOMOD choices, order. |
| `modlist/downloads.lock.json` | Every archive with its size, MD5 and source link. |
| `modlist/manifest.json` | The host's rules for the mod list. |
| `kit/` | Host data: MO2 config template, profile, generated outputs, the host's edits to mod files (`overrides`), one-time changes (`migrations`), the Stock Game file list, and the host's public signing key and GitHub source (`update-pubkey.xml`, `update-source.json`). |
| `host-fingerprint.json` | What `verify` must match. |
| `.work/update-logs/` | A log of every updater run. |
| `tools/friend-send-logs.ps1` | The launcher's **Send logs**: a zip on the Desktop with the updater, SKSE crash, Skyrim Together and Mod Organizer logs, how long the AI answers took and a system summary, passwords removed. For a problem you can't fix, run it (`powershell -ExecutionPolicy Bypass -File tools\friend-send-logs.ps1`) and have the person send the zip to the host. |
| `COOP_GUIDE.md` | How to play together. |
| `DOWNLOADS.md` | The download list, readable by people. |
