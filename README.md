# Skyrim co-op for two

A complete modded Skyrim for two players: more than 100 mods, played together
through Skyrim Together, and NPCs you can talk to if you like. Both of you
install it from this page, each on your own PC. One small setup file does the
work, tells you when it needs you, and checks at the end that nothing differs.

The mods themselves can't be in the package, because Nexus Mods and many authors
don't allow passing them on. So the setup gets every file from its official
page, and you click once for each file from Nexus.

Two names are used here and in the windows:
- **The makers** put this setup together and publish its updates.
- **The player who hosts** is the one of you two whose PC runs the game server
  while you play. Either of you can.

## What you need
- A PC with 64-bit **Windows 10 or 11**.
- **Skyrim Special Edition** on **Steam**, installed, in **English** (Steam >
  right-click Skyrim > Properties > Language). The normal game is enough, without
  the paid Anniversary upgrade.
- A free **Nexus Mods** account (nexusmods.com).
- For talking to NPCs yourself, and only for that: an NVIDIA graphics card with
  16 GB of memory. For the game there is no fixed minimum.

| It costs | How much |
|---|---|
| Money | Nothing, if you own Skyrim. Nexus Premium makes the download faster, but you don't need it. |
| Space where you install | About 82 GB while it installs, about 76 GB afterwards. |
| Space where Steam is | About 8.6 GB more, which you can free again at the end. If you install on the same drive, that makes about 91 GB there. |
| Space where your Downloads folder is | About 15 GB, if that is another drive. |
| Downloads | 106 files from Nexus, about 20 GB, one click each. About 8.6 GB from Steam. About 0.5 GB more comes by itself. |
| Time | About 2 to 4 hours of downloading with a free account, mostly waiting. Then about 10 minutes of installing, longer on a slow PC. |

An ad blocker on nexusmods.com halves the speed. You can stop at any time: it
goes on where it stopped.

**You already play Skyrim with your own mods?** The setup makes its own copy of
the game and leaves yours alone. But it needs Steam's Skyrim 1.7.104. If yours is
older, it asks you to update it in Steam, and then your own mods may need an
update too.

## Install
### 1. Get the setup file
1. In the file list at the top of this page, click **`SkyrimCoop-Setup.cmd`**,
   then the download button (*Download raw file*). Do you have this file from an
   earlier visit? Download it again: the one here may be newer.
2. Double-click it. The browser or Windows may warn you, because no company has
   signed it. If you got it from this page, choose **Keep**, and
   **More info > Run anyway**.

The setup and its updates are programs that run with your rights on your PC. What
they get from the makers is checked against the makers' signature, so nobody can
change it on the way. But you do have to trust the makers. You can read all of it
on this page.

**Windows blocks it, and there is no "Run anyway"?** Then *Smart App Control* is
probably on. To see it: Windows Security > App & browser control. It stops
downloaded files of this kind, and Windows has no way to allow just one. It could
also stop the game later, because most mods are programs Windows doesn't know.
- **You can leave it on** and use another PC for this. If you are not sure, do that.
- **You can turn it off yourself** in the same place. Think about it first: it is
  then off for every program on this PC, not only for this one. Windows can usually
  turn it on again later, but some PCs have to be reset for that.
- The setup never turns it off, or any other protection. Nobody who helps you
  should ask you to do it in a hurry.

On a PC from work or school, a rule may stop the scripts that this setup is made
of. Then the setup file says so, and nothing is installed. Use a PC of your own.

### 2. Choose the folder
A small window asks **Where should Skyrim Co-op go?** Keep `C:\Games\SkyrimCoop`,
or pick another short folder (**Browse ...**). Not in OneDrive, on the Desktop, in
Documents or in Program Files. Below the folder it says how much space is free on
that drive. If that is orange, it is too little: choose another drive, or make room
first. Then click **Install here**.

Don't pick Skyrim's own folder in Steam either. The setup makes a copy of the game, so
it needs a folder outside it. For that one the window says "This folder belongs to
Skyrim", and **Install here** stays grey.

If you pick a whole drive, or a folder with other things in it, the setup makes a folder
`SkyrimCoop` there and uses only that one. The window says so. Your own files stay as
they are.

You can still change the folder until you click **Start** on the next page: click
**Stop for now** there, close the window and start `SkyrimCoop-Setup.cmd` again. It
asks once more. You can delete the install folder you didn't take. After **Start** it stays
with your folder and doesn't ask again.

### 3. The first page
The setup window opens with **Before we start: this PC** and **What is coming**. If this
PC has no Python yet, it asks for that first, because it needs Python to look at your PC
(see *Your turn* below).
- Orange: please do this. Blue **i**: good to know. Green tick: fine.
- Click **Start**. If it is grey, do the orange points first, then click
  **Check again**.
- Too little space? Free as much as it says. Or choose a folder on another drive, as
  in step 2.

What it can say about Skyrim:

| It says | You do |
|---|---|
| Steam is still downloading or updating it | In Steam, open Downloads and let it finish. |
| Steam has an update for Skyrim waiting | In Steam, open Downloads, start it and let it finish. |
| Skyrim is open | Close it. |
| It is an older version, or some files are not Steam's own | In Steam, right-click Skyrim > Properties > Installed Files > Verify integrity. |
| Steam has a newer version than this setup needs | You can't change that. Tell the makers. |

### 4. Your turn
The list on the left shows each step. The setup does what it can by itself, and
says **Your turn** when it needs you:

- **Python, 7-Zip or Visual C++ is missing:** click **Yes, install it** and allow
  it when Windows asks. For missing DirectX files, click **Install DirectX files**,
  then **Check again**.
- **"Please install this: the setup can't do it on this PC."** Some PCs lack the part
  of Windows that installs programs (winget), or it fails. Then you install the program
  yourself. The window says how, with a button for each one that is missing:
  **Get Python**, **Get 7-Zip** or **Get Visual C++**. Then click **Check again**. Don't
  take Python from the Microsoft Store: the setup can't use that one.
- **Two lines for Steam:** click **Open Steam console**, then **Copy line 1**.
  Click into Steam's text line, press Ctrl+V and Enter. Do the same with
  **Copy line 2**. Steam gets two older parts of the game, about 8.6 GB. The
  window notices by itself when they are here.
- **Mod files from Nexus:** the next chapter.

**Show details** shows everything it is doing. **Stop for now** stops it. To go on,
click **Continue now**, or double-click `SkyrimCoop-Setup.cmd` again later.

### 5. The mod files from Nexus
Sign in at nexusmods.com. The setup opens the pages, and you click on each one:
1. Click **Slow download** (**Fast download** with Premium). For files over 500 MB
   a pop-up opens: pick **Standard download**.
2. If Nexus offers its app or Vortex, choose the plain browser download.
3. Leave the file in your Downloads folder. The setup picks it up from there, and
   the next page opens as soon as a download has started. Up to 4 pages wait for you.

**Open next pages** opens more, **Open all** opens all of them, and
**Reopen pages** brings back pages you closed.

| Status in the list | What it means |
|---|---|
| Waiting, Page open, Downloading, Here | All fine. |
| Downloaded | The file is fine, but can't be taken yet: the drive is full, or another program has it open. The orange text says which. Don't download it again. |
| Another version, Not complete, Damaged | Double-click it in the list and download it again from the page that opens. |
| Not on Nexus | Tell the makers. |

- **"Nothing has arrived in ..."**, although you did download files? Your browser
  saves them somewhere else. Make it save to the folder that is named there, and
  get what you have with **I already have the files**.
- **The drive is full?** Make room. It goes on by itself.
- **A page shows no download?** Five files are marked as adult on Nexus (the body
  mods CBBE and HIMBO, and Fair Skin Complexion). Allow adult content in your
  Nexus settings (Content blocking) and open the page again.

**I already have the files** is for your own downloads, for example from another
PC: pick the folder or USB stick. Folders inside it are searched too. What fits is
copied, and your files stay where they are. Please don't pass mod files on to other
people: their authors don't allow it.

### 6. Done
Then it installs everything. A window called BodySlide may open and close by
itself. At **All done**, click **Open Skyrim Co-op**. From now on, use the
**Skyrim Co-op** shortcut on your desktop.

## The first time you play
Do this together, in this order, when both of you have installed it. Decide first which
of you hosts. That player also leads the party from then on, and the quests follow the
leader. You can swap who hosts later: the leader stays the same.

1. **Both of you:** start Steam and leave it running. Never start this game with Play in
   Steam. Open **Skyrim Co-op**.
2. **The player who hosts:** click **Host this session**, then **Start hosting**. If the
   Windows firewall asks (up to twice), click **Allow**. Click **Copy invite** and send it
   to the other player in a private message. Then click **Play**.
3. **The other player:** wait for that invite. Copy all of it, click **Join friend**, then
   **OK**. The game starts.

Did you click **Play** first, and it asks **Who hosts this time?** Only one of you clicks
**This PC hosts**. The other one clicks **My friend hosts**, and needs the invite for that.
Has each of you already played alone, hosting on your own PC? Do steps 1 to 3 now, and look at
the invite. If it ends with "Leader: the sender", the one who sends it leads. If it doesn't, that
player first played with an older release, and now both games may count as leader. Does the wrong
player lead then? That player presses **F2**, opens **Player Manager** and picks **Make leader**
on the other one. You may need that again the next time you play.

Then, on both PCs:

4. Black windows open. On the PC that hosts there are two: the server and the AI voices.
   On the other PC there is one, for the AI voices. Leave them open: without the server's
   window you are both thrown out. If one covers the game, click the game.
5. On the main menu a message says "This appears to be a new install". Press the
   **End** key.
6. At the top left it says "Compiling Shaders", with a bar. Wait until it is
   finished: about 2 minutes on a fast PC, longer on others. Don't press Esc, or the
   game stutters. This comes back only after some updates, for example of your
   graphics driver.
7. **Load** is grey the first time. Click **New**. Each of you makes a character and gets
   through the start alone. The game connects by itself after about 15 seconds: press **F2**
   and click **Disconnect** until you are both ready. Then press F2 and click **Connect**. The
   address and the password are in the invite; on the PC that hosts, the address is
   `127.0.0.1:10578`.

The button **Co-op guide** has more: house rules that prevent crashes, seeing each other on
the map, and what does not work for two.

## Play together
You both need this setup, with the same updates. Both PCs have the same window.

**The player who hosts:**
1. Click **Host this session**, then **Start hosting**. If the Windows firewall
   asks (up to twice), click **Allow**.
2. Click **Copy invite** and send it to the other player in a private message. It
   holds your internet address and the server's password, so give it to nobody else.
   If your address changes one day, **Play** says so: then send a new invite.
3. Click **Play** and load your save. The game joins by itself after about 15
   seconds. Leave both black windows open, the server and the AI voices.
4. When you are both done: **Host this session**, then **Stop hosting**.

**The other player:** copy the invite, click **Join friend**, then **OK**. The game
starts. Load your save, and it joins by itself.

Next time, **Play** does the same again on both PCs. To swap, one clicks **Host
this session** and the other **Join friend**.

**The other player can't get in?** The window of the player who hosts says why:
- The router didn't open the ports: turn on UPnP in the router, or forward UDP
  10578 and TCP 10579 to that PC by hand. The text stays orange then, because the setup
  can't check that, but the invite works. Or let the other one host.
- The internet provider or a phone hotspot lets nobody in: let the other one host,
  or use ZeroTier (**Co-op guide**, *Networking*).
- It worked before, and now the game says "Can't reach ... yet"? The player who hosts may
  have a new internet address, also in the middle of a game. That player clicks **Host this
  session**, which looks the address up again, then **Copy invite**, and sends it. The other
  one closes Skyrim, copies the invite and clicks **Join friend**.

Host only for somebody you trust: while you host, your PC can be reached from the
internet, and the password is what protects it. **Stop hosting** closes that again. Ports
that you forwarded by hand stay open in the router, but then nothing answers there.

### The buttons

| Button | What it does |
|---|---|
| **Play** | Starts the game, and first the server if this PC hosts. |
| **Update** | Gets the makers' latest changes, installs them and checks your PC again. |
| **Host this session** | The server on this PC, and the invite. |
| **Join friend** | Joins the server of the other player, with their invite. |
| **AI voices** | Opens the black window of the AI voices again if you closed it. The server's black window comes back with **Host this session** > **Start hosting**. |
| **Open folder**, **Co-op guide** | The install folder, and how to play together. |
| **Send logs** | Packs what is needed to find a problem. |
| **Set up AI voices** | Only there while the voices are not set up (below). |

While you play, the window is an icon by the clock. Green: all good. Orange: the
AI voices are not connected, or an update is out. Red: the server on this PC
stopped. Click it to open the window. Is it hidden behind the **^** arrow? Drag it
onto the taskbar once.

## Talk to NPCs: the AI voices
You don't need this to play, to host, or to hear the NPCs the other player talks to.
Set it up only if you want to talk to NPCs yourself, with your microphone. It needs an
NVIDIA graphics card with 16 GB of memory and about 15 GB of free space. It costs
nothing, and what you say stays on your PC.

1. Install the mods first, and close Skyrim.
2. In the Skyrim Co-op window, click **Set up AI voices**. A window looks at your PC.
   If it can't run the voices, it says why, and nothing is installed. If it can, click
   **Set up AI voices** there too.
3. Wait. It installs the free program Ollama (about 2 GB), downloads the language model
   (6.6 GB) and tries it out. If Ollama opens a window, just close it. You can use the PC
   meanwhile, but don't start Skyrim. If you close the window, it goes on next time. Try
   not to restart the PC during the big download: it may have to start over.
4. If it stops, it says what to do. Do that, then click **Try again** or **Check again**.
   Until it has worked, nothing changes in your co-op game.
5. At **The AI voices work on this PC**, click **Open sound settings** and look under
   Input: the right microphone should be picked, and its bar should move when you speak.
6. Click **Play**. Mantella, the program for the voices, opens a window of its own with the
   game: leave that open too. In the game, talk to an NPC and pick *I want to speak with
   you*, or cast the Mantella spell on them. Then just speak.

**You already use Mantella in your normal Skyrim?** Both use the same settings. This setup
replaces them as soon as the language model is here, and the window says so before you
start. Your old ones are kept as `config.ini.before-coop` in `Documents\My Games\Mantella`.

"Only your friend can talk to NPCs" means that the other PC has the voices and yours
doesn't. "AI voices: not set up on either PC yet" means that one of you has to set them
up first.

## Updates
The Skyrim Co-op window says when there is an update. Click **Update**, both of you,
before you play: with different versions the game may refuse to connect. Updates keep
your characters and your graphics settings. If you stop one halfway, click **Update**
again later: it goes on where it stopped.

You may change the graphics: the screen resolution, the quality settings, and in the
game the Community Shaders menu (End key). Don't add, remove, sort or update mods
yourself: the two PCs would no longer match.

## If something goes wrong
- **The setup or an update stops:** do what the window says, then click **Try again** or
  **Continue now**. Nothing is lost.
- **"There is a Mod Organizer of your own in ...":** your `SkyrimCoop-Setup.cmd` is an
  older one. Nothing was installed, and your Mod Organizer is as it was. Download the file
  again from this page and start that one: it makes a folder of its own.
- **A crash, or anything in the game:** click **Send logs**. It saves a zip on your
  Desktop and copies it, so you can paste it with Ctrl+V. Passwords are taken out. Your
  Windows user name can still be in it, so send it only in a private message.
- **"This PC does not match the makers' release":** click **Update** once more. If it
  stays, the makers need the newest file in `.work\update-logs` and
  `my-fingerprint.json`, both in the install folder.
- **"SIGNATURE CHECK FAILED":** the download doesn't come from the makers. Nothing was
  changed. Tell them.
- **The game closes right at the start, after you played your normal Skyrim:** in the folder
  `%LOCALAPPDATA%\Skyrim Special Edition`, give `ContentCatalog.txt` another name. The
  normal game writes that file, and this one can crash with it.
- **No shortcut on the desktop:** double-click `Launcher.cmd` in the install folder.
  `Update.cmd` there does the same as **Update**.
- **The shortcut does nothing, after you moved the install folder:** see *Move it to
  another folder*, step 3.

**How to tell the makers:** if they have opened it, use **Issues** at the top of this
page. Everybody can read that, so write what the window said, but put no logs and no
invite there.

You don't need Claude for any of this. If you use Claude Code anyway, open the install
folder in it and say "Update the Skyrim co-op kit": `CLAUDE.md` tells it what to do.

## What it changes on your PC
Nearly everything is in the install folder: its own copy of the game, the mods, their
downloads, your co-op characters (`MO2\profiles\Coop\saves`) and the logs. Skyrim's
game files in Steam, Windows' protection and your antivirus are not changed.

As far as we know, this is everything outside that folder:

| What | Where |
|---|---|
| Shortcut | **Skyrim Co-op** on the desktop. |
| Your downloads | The setup moves the mod files it needs from your Downloads folder into the install folder. Everything else stays there. |
| Programs, only if they were missing, and it asks first | Python, 7-Zip, Visual C++ and Microsoft's DirectX files. |
| Two older parts of the game | `steamapps\content\app_489830` in the Steam folder, about 8.6 GB. |
| One Skyrim file gets another name | `ContentCatalog.txt` in `%LOCALAPPDATA%\Skyrim Special Edition`, because this game can crash with it. It stays there as `ContentCatalog.txt.1_7_backup`, and your normal Skyrim can write a new one. |
| Settings and logs of the game | `Documents\My Games\Skyrim Special Edition`. Your normal Skyrim uses this folder too. |
| Small entries in the registry | `SkyrimCoop` (your install folder), `TiltedPhoques` (Skyrim Together: where the game is) and `Mod Organizer Team`, all in `HKEY_CURRENT_USER\Software`. Windows also remembers that the icon by the clock may show. |
| Windows firewall | What you allow there: the server ("Multiplayer Server for Bethesda games") and Python. |
| Your router, only while you host | UDP and TCP 10578 and TCP 10579 lead to your PC. **Stop hosting** closes them. If the router doesn't tell your internet address, which the invite needs, `checkip.amazonaws.com` or `api.ipify.org` is asked for it. |
| **Send logs**, only when you click it | A zip on the desktop. |
| **Set up AI voices**, only when you do that | Ollama, which then starts with Windows. Its model in the folder `.ollama` in your user folder, 6.6 GB. numpy, a small addition to Python. `Documents\My Games\Mantella`: settings, and what the NPCs remember. If you used Mantella before, your old settings are there as `config.ini.before-coop`. |

## Move it to another folder
1. Close Skyrim. If this PC hosts: **Host this session**, then **Stop hosting**. Then
   close both windows, Host this session and Skyrim Co-op: while one is open, Windows
   can't move the folder.
2. Move the whole install folder. Don't copy it: as long as the old one is there, the
   shortcut stays with it. For the new place, the same rules apply as in step 2 of
   *Install*.
3. Double-click the `SkyrimCoop-Setup.cmd` that is in the folder, and wait for **All
   done** before you play. It checks everything, and gets the latest update if there is one.

Then the **Skyrim Co-op** shortcut leads to the new place. If you had deleted it, it stays
deleted: use `Launcher.cmd` in the folder. If you set up the AI voices, they follow when you
click **Play**. On the PC that hosts, the Windows firewall may ask again: click **Allow**.

## Remove it again
1. If this PC hosts: **Host this session**, then **Stop hosting**. Click **Open folder**
   to see which one the install folder is. Then close both windows, Host this session and
   Skyrim Co-op: while one is open, Windows can't delete the folder.
2. To keep your co-op characters, copy `MO2\profiles\Coop\saves` somewhere first.
3. Delete the install folder and the **Skyrim Co-op** shortcut.
4. In the Steam folder, delete `steamapps\content\app_489830` (8.6 GB). You can do that
   as soon as the setup has said **All done**: only a new installation needs it.
5. If you set up the AI voices, did you have Ollama before that?
   - **Yes:** keep it, your own models are in it. Remove only the model of the co-op: press
     the Windows key, type `cmd` and press Enter. Type `ollama rm mantella-qwen3.5-9b` and
     press Enter. If you don't use `qwen3.5:9b` yourself, type `ollama rm qwen3.5:9b` too:
     that frees the 6.6 GB.
   - **No:** Windows Settings > Apps: remove Ollama. Then delete the folder `.ollama` in
     your user folder if it is still there.
6. Windows Settings > Apps: remove Python, 7-Zip and Visual C++ only if you know that
   nothing else uses them.
7. Windows Security > Firewall & network protection > Allow an app through firewall:
   remove "Multiplayer Server for Bethesda games" and Python.

What is left is tiny and does no harm: the registry entries, and the two folders under
`Documents\My Games`:
- `Skyrim Special Edition`: keep it if you play the normal Skyrim.
- `Mantella`: delete it only if you never used Mantella outside the co-op. If you did, it
  holds your own settings and what your NPCs remember. Is there a `config.ini.before-coop`
  in it? Those are your settings from before: delete `config.ini`, and give that file the
  name `config.ini`. Then delete `coop_helgen.json` in `data\Skyrim\character_overrides`.
