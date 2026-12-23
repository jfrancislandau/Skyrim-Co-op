# Skyrim co-op (second player)

This installs the host's modded Skyrim co-op setup on your PC: the same mods,
versions, installer choices, load order and generated files. A check at the end
proves the two PCs match, which Skyrim Together needs. Updates from the host
arrive the same way, with one click.

## What you need
- Windows 10 or 11.
- Steam with **Skyrim Special Edition** owned and installed.
- A free **Nexus Mods** account (nexusmods.com), signed in in your browser.
- About **80 GB free** on the drive you install to (a private copy of the game,
  the mod downloads and the installed mods).

## Install (or update an older kit)
1. Get **`SkyrimCoop-Setup.cmd`**: the host sends it to you, or open it in the
   file list above and click the download button (*Download raw file*).
2. Double-click it. If Windows or your browser warns about it, choose
   **Keep** or **More info > Run anyway**. It comes from the host, and every file it
   installs is checked against the host's signature.
3. A small window asks where to install. Keep `C:\Games\SkyrimCoop` and click
   **Install here** (or **Browse...**). Keep it out of OneDrive, the Desktop,
   Documents and Program Files.
   **Already have the co-op kit** from an earlier zip? If it is in
   `C:\Games\SkyrimCoop` it is found by itself. Otherwise pick that folder, or
   put `SkyrimCoop-Setup.cmd` into it before you double-click.
4. The **Skyrim Co-op setup** window opens. The list on the left shows each
   step as it gets done. It does everything it can by itself and says
   **Your turn** when it needs you:
   - Python, 7-Zip or Visual C++ missing: click **Yes, install it**, then
     approve the Windows prompt.
   - Two lines for Steam's console: click **Open Steam console**, then
     **Copy line 1**, paste it into the console (Ctrl+V) and press Enter; the
     same with **Copy line 2**. The window notices by itself when Steam has
     finished downloading.
   - The mod files from Nexus: the window lists them all with their sizes.
     It opens 4 download pages at a time: on each one click **Slow download**
     (or *Fast download* with Premium). If Nexus offers its app or Vortex,
     pick the plain browser download. Leave the files in your Downloads
     folder: the window picks each one up, ticks it off and opens the next
     page (**Open next pages** opens more at once). About 19 GB in total; on
     a free account this takes a few hours, so let it run.

   **Show details** shows everything it is doing.
5. It ends with **All done**. Click **Open Skyrim Co-op**; a **Skyrim Co-op**
   shortcut is on your desktop too.

You can close the window (or click **Stop for now**) at any time. Nothing is
lost: double-click `SkyrimCoop-Setup.cmd` again (or click **Update**) and it
continues where it stopped.

## Play
Open **Skyrim Co-op** on your desktop:

| Button | What it does |
|---|---|
| **Play** | Starts Skyrim Together through Mod Organizer. Never start Skyrim from Steam. |
| **Update** | Gets the host's latest changes, installs them and checks your PC again. |
| **Host this session** | Your PC runs the server, and you send the other player an invite (see below). |
| **Join friend** | The other player's PC runs the server. Copy the invite they send you, click this, then **OK**. The game starts. |
| **AI voices** | Starts the AI voice relay again if you closed its window. **Play** normally starts it. |
| **Open folder** / **Co-op guide** | The install folder, and how to play together (house rules). |
| **Send logs** | Something went wrong: puts the logs in a zip, passwords taken out, ready to paste in Discord. |

Both players have the same window, so either of you can host. Pick it once with
**Host this session** or **Join friend**; after that **Play** does the same again.

The window shows whether your PC is up to date, who hosts, and whether the AI
voices are connected.

While you play, the window waits as an icon by the clock: the Skyrim Together
dragon with a dot. Green: all good. Orange: the AI voices aren't connected,
or an update came out while you play (update after the session). Red: the server
on your PC stopped.
Hover over it for details, click it to open the window, right-click it for a
menu (**Exit launcher** quits). When Skyrim closes, the window comes back. If
the icon hides behind the **^** arrow, drag it onto the taskbar once.

### Hosting from your PC
Your PC can run everything, the AI-voiced NPCs included. The AI voices need a
graphics card with 16 GB of memory and a one-time setup. Click **Update** first,
then open Claude Code in this folder and paste:

> Set up this PC to host our Skyrim co-op, including the AI voices. Follow
> "Hosting from this PC" in CLAUDE.md, and tell me when I need to do something.

With that setup you can talk to the NPCs yourself, with your microphone, whoever
hosts. Without it you can still host, and you hear the NPCs the other player talks
to. To host:
1. Click **Host this session**, then **Start hosting**. If the Windows firewall
   asks (up to twice), click **Allow**.
2. Click **Copy invite** and paste it to the other player in Discord. Send it to
   nobody else: it holds your address and the server password.
3. Click **Play** and load your save. The game joins your own server by itself,
   about 15 seconds after the save has loaded.
4. When you are both done, click **Stop hosting**.

The window says what to do if your router doesn't let players in. The co-op
guide has the rest, under **Who should host**. To play on the other player's
server again, click **Join friend**.

You may lower graphics: the screen resolution, the quality settings, and the
Community Shaders menu in game (End key). Updates keep your graphics settings.
Don't add, remove, sort or update mods yourself: co-op needs both PCs identical.

## If something goes wrong
- Anything (a crash, can't connect, an update that fails): click **Send logs to
  host** in the Skyrim Co-op window. It saves a zip of the logs on your Desktop,
  passwords taken out, and copies it: press Ctrl+V in your Discord chat with the host.
- The window says **FAILED**: do what it says and click **Update** again. If it
  fails again, send the host the newest file in `.work\update-logs`.
- **This PC does not match the host**: send the host the newest file in
  `.work\update-logs` and `my-fingerprint.json` from the install folder.
- **SIGNATURE CHECK FAILED**: the download was not made by the host. Nothing was
  changed. Tell the host.
- No desktop shortcut? Double-click `Launcher.cmd` in the install folder.
  `Update.cmd` there does the same as the Update button.

## With Claude
You can also open the install folder in Claude Code (the desktop app's Code
tab) and say **"Update the Skyrim co-op kit."** `CLAUDE.md` tells Claude
what to do. It still needs you for the Steam console and the Nexus downloads.

## What it changes on your PC
Only the install folder, a **Skyrim Co-op** desktop shortcut, the
`HKCU\Software\SkyrimCoop` registry entry that remembers the folder, and the
Python, 7-Zip and Visual C++ installs it asks you about. Your Steam copy of
Skyrim is never modified: the game runs from a private copy inside the folder.
To uninstall, delete the folder and the shortcut.
