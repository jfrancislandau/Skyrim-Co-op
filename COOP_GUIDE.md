# Skyrim Co-op: how to play

This folder is a complete co-op Skyrim setup for two players, built around
**Skyrim Together Reborn 1.8.4** (STR). Everything here was set up for game
version **1.6.1170** with 1.7.104 data, which is the layout Lexy's guide uses.
Both players must end up byte-for-byte identical on anything that has gameplay
effect. [CHANGE_PROCESS.md](CHANGE_PROCESS.md) explains how that is enforced.

## Folder map

| Path | What it is |
|---|---|
| `MO2\` | Mod Organizer 2 (portable). Launch the game from here. |
| `MO2\Stock Game\` | Your private copy of Skyrim (1.6.1170 exe). Steam updates can't touch it. |
| `Server\` | The Skyrim Together server. Host only. Password in `Server\config\STServer.ini`. |
| `Tools\` | Pandora, SSEEdit, the loot patchers (`LootPatchers`, built from source). Host only: the friend kit ships their outputs pre-built. |
| `modlist\` | The rules (`manifest.json`), install recipes (`install.json`), download list. |
| `research\RESEARCH_REPORT.md` | Why every mod was picked, and what does or doesn't work in co-op. |
| `tools\skymod.py` | Checks the setup (`check`) and prints the co-op fingerprint (`fingerprint`). |

## Every session (host = you)

1. **Start Steam** and leave it running. Do **not** press Play in Steam, and never use *Verify integrity of game files*.
2. **Start the server.** Easiest: the **Skyrim Co-op Host** shortcut on your desktop (pin it to the taskbar; `pwsh -File tools\make-host-shortcut.ps1` remakes it). Its **Play** button starts whatever isn't running yet (the server, the Mantella voice relay that sends AI NPC voice lines to your friend, the router port forwards, Ollama), then does step 3 for you. A server that is already running is left alone; if your mods changed since it started, Play asks before restarting it. **Start server** does the same without the game. While Skyrim runs, the launcher window turns into a status icon by the clock: its dot is green when the server and the AI voices are fine, orange when something needs a look and red when the server is down. Hover over it for details, click it to open the window, or right-click it for a menu. It warns you if the server stops mid-game and when your friend's voice relay connects or drops. Closing the window during a game sends it back to the icon (right-click, **Exit launcher**, quits); when Skyrim closes, the window comes back. If the icon sits behind the **^** arrow, drag it onto the taskbar once. By hand instead: `pwsh -File tools\start-server.ps1` restarts a running server so its mod check uses the current load order (`-IfNotRunning` keeps it). Either way the server and the relay open in their own console windows: leave both open. The first time, Windows Firewall asks about each one: allow it on **Private networks**.
3. **Open Mod Organizer**: `MO2\ModOrganizer.exe`. Profile **Coop**. In the executable dropdown at the top right choose **Skyrim Together Reborn** and press **Run**. (The host shortcut's Play does this.)
4. **Load your save.** About 15 seconds later the game joins the server by itself; the chat says `[Auto-join] Joining ...`. The first time on a PC (or while auto-join is paused, see below), join by hand instead: press **F2** (or Right Ctrl), choose **Connect**, enter `127.0.0.1:10578` and the password.
5. **Party**: forms by itself. As soon as your friend is online, your game starts the party (so you lead it) and the server puts your friend in. By hand: F2 > Player Manager > Launch Party.

To stop playing: **Esc > System > Quit**, then **Main Menu** or **Desktop**. Quit is the 8th entry, after Help. (Installed Content is moved below it by the generated **SkyUI System Menu Order** mod; without it, Quit is the 9th entry, just off the bottom of the list until you scroll.) Going to the Main Menu to load another save counts as loading a save: disconnect first (F2).

Your friend does steps 1, 3 and 4, but connects to **your** address (see Networking). Before step 3 they also run `python -I tools\mantella_mirror.py join <your-address>` and leave that window open, so they hear Mantella's AI voices. See [MANTELLA.md](MANTELLA.md).

### Auto-join and auto-party

A small script in the Skyrim Together menu (both PCs) does the connecting and the party for you:
- **After a save loads**, it joins the last server you joined by hand on that PC, with the same password.
- **When the connection drops** (the server restarts, a network blip), it reconnects by itself: after 3 seconds, then every 30 seconds until it works. The chat says so once; failed tries stay quiet.
- **Party**: the usual host's game starts the party as soon as someone else is online, also when the other player runs the server for a session. The server's auto-party setting (`bAutoPartyJoin`) then pulls everyone in, including anyone who reconnects later. Only the usual host starts parties, because quests sync from the **party leader** and the leader should stay the same. (Each PC notes once whether the first server it remembered was its own; if the usual host's game hasn't started a party after 45 seconds, the PC running the server does.) If the leader drops out, the server makes the other player leader for the moment. When the leader comes back, the other player's game hands leadership back. Party invites are accepted by themselves.

What pauses it:
- **Disconnect** (F2): auto-join stays off, even after you restart the game, until you next **Connect** by hand. The house rules below already say to disconnect before loading a save, changing your appearance or starting a new game, and this keeps auto-join out of the way for those.
- **Leave Party**: no auto-party for you until you launch or accept a party by hand.
- A **wrong password**, a **mod mismatch** (one of you needs to update) or a **version mismatch**: it stops trying and says why in the chat. Connect by hand once it's fixed.

Quitting with **Esc > Quit** while connected, or a crash, leaves auto-join on, so the next session joins by itself. It keeps the server address and password in Skyrim Together's own browser storage on each PC, like the menu's **Save password** box. The script is `modlist\patches\str-autojoin\coop-autojoin.js`; `skymod build` puts it into the Skyrim Together mod on both PCs.

### Networking

We use **port forwarding through UPnP**: your router forwards **UDP and TCP 10578** (the server) and **TCP 10579** (the Mantella voice relay) to this PC, and your friend connects to your public IP, `<your public IP>:10578`. `start-server.ps1` checks those three forwards every session and re-adds any that a router reboot or a new LAN address for this PC dropped (`tools\upnp.ps1`; `-Check` only reports). If it warns that the router did not answer UPnP, turn UPnP back on in the router, or add the three forwards by hand. A DHCP reservation for this PC in the router stops the address from changing at all.

Fallback if the router can't forward (for example a carrier-grade NAT): **ZeroTier**. Both install ZeroTier One, the host creates a network at my.zerotier.com, both join it, and the host ticks "Auth" for the friend. The friend then connects to the host's ZeroTier IP, for example `10.147.x.x:10578`.

## When player 2 hosts

Use this when the usual host's connection can't take visitors, for example a phone hotspot: mobile carriers block incoming connections, so nobody can join a server behind one, while joining someone else's works fine. Player 2's PC runs the server for the session and the usual host joins it. Both need the same release installed, and the usual host still leads the party.

**The AI voices (Mantella)** can run on player 2's PC too, so that it hosts everything. It needs a graphics card with 16 GB and a setup player 2's Claude does once: `CLAUDE.md` in player 2's folder, "Hosting from this PC". Then **player 2 is the one who talks to the NPCs**, with their microphone, and enters an area first when they want to talk to someone there. Both players hear the answers. Without that setup, Mantella keeps running on the usual host's PC, and the usual host does the talking. The invite tells the other launcher which of the two it is.

**Player 2** (hosts):
1. Open **Skyrim Co-op** and click **Host this session**.
2. Click **Start hosting**. If the Windows firewall asks (up to twice: the server and Python), click **Allow**.
3. Click **Copy invite** and paste it to the other player in Discord. It holds your address and the server password, so send it to nobody else.
4. Click **Play** in the Skyrim Co-op window and load your save. The first time, join your own server by hand: **F2 > Connect**, address `127.0.0.1:10578`, and the password from the invite. After that the game joins it by itself.
5. When you are both done: **Host this session > Stop hosting**. It also closes the ports in the router. Closing the window alone leaves the server running.

**The usual host** (joins):
1. Copy the invite, open **Skyrim Co-op Host** and click **Join friend**. The invite is filled in for you; click **OK**. It starts the voice relay and the game, and no server (and Ollama, if the voices run on this PC).
2. Load your save. The first time, join by hand: **F2 > Connect** with the address and password it shows. After that the game joins it by itself.

**If it doesn't work:**
- *The router did not open the ports by itself*: turn on UPnP in player 2's router, or forward **UDP 10578** and **TCP 10579** to player 2's PC, then click **Start hosting** again.
- *Your router has no public address of its own*: their internet provider shares one address between customers, so nobody can connect in there either. Use ZeroTier (above); the invite then uses the ZeroTier address by itself.
- The invite is made but joining times out: the firewall was not allowed. On player 2's PC open **Allow an app through Windows Firewall** and tick the server ("Multiplayer Server for Bethesda games") for the network type in use.

**Going back to the usual host:** the usual host clicks **Play** as always. Each game still remembers the last server it joined, so both connect by hand once: the usual host to `127.0.0.1:10578`, player 2 to the usual host's address.

## Starting a new game

1. Make your character offline first: RaceMenu, CBBE/HIMBO bodies, KS Hairdos, Eyes of Beauty, Brows. **Body sliders** sync to your partner through MorphSync Together. **Face sculpting, tattoos/overlays and custom RGB hair colors do not sync**, so your partner sees the vanilla-style face. Keep height at default.
2. The start is **Alternate Perspective** (no Helgen cart). Both players start the same way and **finish the start before connecting**. Disconnect (F2) in your current game before you start the new one, so auto-join stays paused during the start.
3. Connect by hand, which turns auto-join back on. The host's game forms the party. Keep the **same party leader (the host) for the whole playthrough**.

## Spells on mouse buttons and keys

Put a spell, power or shout on a mouse button once, then switch to it without opening a menu.

**Put it on a button:** open the magic menu, highlight the spell and press the button. A message at the top left confirms it. Press the same button on the same spell again to take it off, or on another spell to replace it.

**While playing:**

| Press | What happens |
|---|---|
| Tap | Spell in the right hand |
| Tap again | The same spell in both hands |
| Hold (a third of a second) | Spell in the left hand |
| Any press on a power or shout | Ready on your shout key |

- **Buttons that work:** the side buttons (Mouse 4 to 8), `1` to `0`, `-`, `=`, the number pad (except `*` and Enter) and F13 to F15. Many gaming mice send number keys from their thumb buttons; those work as they are.
- **A button the game already uses** (Settings > Controls) is refused, and the message says what uses it.
- **The game's own favorites hotkeys** still work on `1` to `8`. If a key has both, the spell you put on it in the magic menu wins. Setting that key again in the favorites menu gives it back to the game.
- Buttons are saved with your character: each save remembers its own.

This is the generated **Spell Hotkeys** mod. Both PCs need it (the mod check compares it), but each player picks their own buttons.

## House rules (these prevent desync and crashes)

- The **leader** talks to quest NPCs, picks up quest items, and enters quest areas first.
- **Never double-mount** a horse (two players on one horse permanently breaks the second rider). Each player rides their own.
- **No sleeping/waiting**: STR controls time. Save often, and **disconnect before loading a save** (then connect by hand after the load).
- **Followers and pets**: only the leader owns them, one or two at most, and tell them to wait before you connect. Auto-join connects about 15 seconds after a save loads, so if followers are with you, disconnect before you quit, and auto-join waits for you next time.
- **Magic**: don't cast Apocalypse's *Prepare for Adventure* or *Ocato's Recital*. Don't stack summon perks or use Ordinator's *Simulacrum*. Heal your partner with *Grand Healing* (other vanilla heals don't affect players).
- **Appearance changes**: disconnect, use `showracemenu`, save, reconnect.
- **Survival Mode** (the free Creation Club item) stays **off**.
- If something looks off for one player, press **F3** (quest debug) or leave the area and come back.

## Seeing each other

Skyrim Together has **no player markers on the world map or compass**. Use these instead:
- **F4**: your partner glows through walls.
- **Custom map markers are shared with the party**: drop one where you are and your partner sees it (use the outdoor map).
- **F2 > Player Manager > Teleport to player.**
- **Compass Navigation Overhaul** shows that shared waypoint on the compass, with its name and distance.

## What each wish became

| Wish | Status |
|---|---|
| Co-op through the repo | Skyrim Together Reborn 1.8.4, own server, mod-check enforced |
| LLM voice NPCs | Mantella with a local model (Ollama, qwen3.5 9B) on the host's 4090. The leader starts conversations. The friend hears the same voiced lines and sees the subtitles, through `tools\mantella_mirror.py` (one extra window per player each session). See [MANTELLA.md](MANTELLA.md). |
| Lots of magic | Apocalypse, Odin, Elemental Destruction Redux, and Mickey's Healing Spells to heal each other (bought from Winterhold mages). Installed but **off**: Triumvirate, Thunderchild, Wintersun, Andromeda; ask if you want one. |
| Inventory lag fix | Inventory Lag Fix + Engine Fixes, Display Tweaks, Papyrus Tweaks, Animation Queue Fix |
| Trainable pets | Fury (installed **off**; leader-owned only, test first) |
| Graphics / realistic lighting | Community Shaders 2.0.3, True Light, Light Placer, Azurite Weathers, Skyrim 202X, SMIM, Majestic Mountains, Cathedral Landscapes, Water for ENB |
| Ordinator | Ordinator 9.35 + patches + the STR "No Time Slow" patch |
| Immersive Citizens | Installed, stay near the leader (NPC AI runs on the leader's PC) |
| Movement | True Directional Movement (has an official STR sync config), TK Dodge, Leviathan sprint animation |
| Pretty combat | BFCO + SCAR + Elden Rim movesets + Precision + Simple Timed Block |
| See each other on map | Not possible in STR. Workarounds above. |
| BethINI | Settings written for your 4K/4090; BethINI Pie can fine-tune per player |
| Engine fixes | Bug Fixes SSE, Engine Fixes 7, Scrambled Bugs, po3 Tweaks, USSEP 4.3.9c |
| More items / loot | WACCF, Heavy Armory, Immersive Armors, Armor Variants Expansion, Zim's Artifacts, Open World Loot, Rich Skyrim Merchants (2x merchant gold). The **Loot Patches** mod merges every mod's leveled lists, so the new items actually drop, and routes them through OWL's loot tables (`tools\loot_patches.py`) |
| Tandem riding | Not possible in STR (breaks the second rider). Each rides their own horse. |
| Dragon flying | Vanilla Bend Will dragon riding. Intuitive Dragon Ride Control is installed **off**: test with the leader riding first |
| Forgotten City | Solo only (its time loop can't sync). Host: in Mod Organizer pick the **Solo** profile and run **SKSE (solo test)**, not Skyrim Together. Solo saves stay in that profile and can't go back into co-op. |
| RaceMenu | RaceMenu + XPMSSE + CBBE/HIMBO + MorphSync Together |

## Per-player settings (may differ between you two)

Anything in the MO2 mod **"Local Settings (per player)"** stays per player and
is ignored by the co-op fingerprint: the shader cache, Display Tweaks frame cap,
and Community Shaders settings (in-game menu: **End** key). Texture resolution
may also differ. Everything else must match.

## When something goes wrong

- **The server refuses your friend (mod check):** both run `python -I tools\skymod.py fingerprint --out me.json`, swap files, then run `python -I tools\skymod.py compare me.json friend.json`. It lists exactly what differs.
- **A crash:** the newest `crash-*.log` in `Documents\My Games\Skyrim Special Edition\SKSE\` names the culprit.
- **Loading an older save asks to activate "prvti ha waccf - delev.esp":** answer **No**. That plugin is only an input to the Loot Patches; ticking it would make the server refuse you. "No" cancels the load, so load the save from the console instead: press `~`, type `load` and the save's file name without `.ess`, press Enter. Save once; newer saves don't ask.
- **Your character stops responding to keyboard and mouse (the game keeps running, the camera may start circling you):** the Skyrim Together overlay is holding your input while it's hidden. Press **F2** twice (open and close the Skyrim Together menu), and control comes back. If it doesn't: **Esc**, click inside the game window, then the console command `EnablePlayerControls`. What sets it off isn't logged; Alt-Tab, or clicking another window while the menu or chat is open, is the likely cause. Seen on 2026-12-10, a few minutes after connecting, during a fight.
- **"Failed to load Skyrim Address Library" from Skyrim Together:** `SkyrimTogether.exe` was started outside Mod Organizer, so it can't see the Address Library mod. Close it and start the game with **Play** in the Skyrim Co-op launcher.
- **The server says it started but your friend can't connect:** run `pwsh -File tools\upnp.ps1 -Check` (see Networking). On a phone hotspot nobody can connect to you at all: see [When player 2 hosts](#when-player-2-hosts).
- **The chat keeps saying `[Auto-join] Can't reach ...`:** either the server isn't running, or it's trying an old address (it uses the last server you joined by hand on that PC). Press F2: **Disconnect** stops the tries, and **Connect** to the right address makes that the one it remembers.
- **The party leader changed:** the leader dropped out for a moment. Their game rejoins on its own, and leadership goes back to them when it does. If the host shows as a plain member anyway: F2 > Player Manager, and the current leader picks **Make leader** on the host.
- **Before adding or removing any mod:** follow [CHANGE_PROCESS.md](CHANGE_PROCESS.md).
