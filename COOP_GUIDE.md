# Skyrim Co-op: how to play

This folder is a complete co-op Skyrim setup for two players, built around
**Skyrim Together Reborn 1.8.4** (STR). Everything in it is set up for game
version **1.6.1170** with 1.7.104 data. Both players need exactly the same mods.
**Update** on both PCs takes care of that, so don't add, remove, sort or update
mods yourself.

Three names used here:
- **The makers** put this setup together and publish its updates.
- **The player who hosts** runs the server on their PC while you play. Either of you can, and you can swap.
- **The party leader** is the player who hosted the first time you two played together. That stays so, whoever hosts later, because the quests follow the leader.

What exists only on the makers' own PC is in [the last chapter](#only-on-the-makers-pc).

## Folder map

| Path | What it is |
|---|---|
| `MO2\` | Mod Organizer 2 (portable). It starts the game. |
| `MO2\Stock Game\` | Your private copy of Skyrim (1.6.1170 exe). Steam updates can't touch it. |
| `Server\` | The Skyrim Together server, on a PC that has hosted. Password in `Server\config\STServer.ini`. |
| `tools\` | The scripts behind the windows. `tools\skymod.py` checks the setup (`check`) and prints the co-op fingerprint (`fingerprint`). |
| `modlist\` | The rules (`manifest.json`), install recipes (`install.json`), download list. |
| `research\RESEARCH_REPORT.md` | The makers' notes: why every mod was picked, and what does or doesn't work in co-op. |

## Every session

Either PC can host: the server runs there, and the other player joins it. Both PCs have the same **Skyrim Co-op** window for this (the shortcut on the desktop).

1. **Start Steam** and leave it running. Do **not** press Play in Steam. The game runs from its own copy, so Steam's *Verify integrity of game files* can't repair it: use that only when the setup asks for it.
2. Open **Skyrim Co-op** and pick who hosts:
   - **The player who hosts** clicks **Host this session**, then **Start hosting**, then **Copy invite**, and sends the invite to the other player in a private message (for example on Discord). It holds the address and the server password, so send it to nobody else. Then click **Play**. The first time, Windows Firewall asks up to twice (the server and Python): click **Allow**.
   - **The player who joins** copies the whole invite and clicks **Join friend**. The invite is filled in: click **OK**. The game starts.

   After that, **Play** alone does the same again on both PCs, and the **Server** line says what it will do. On the PC that hosts it starts whatever isn't running yet: the server, the router port forwards, the AI voices, the game. A running server is left alone; if the mods changed since it started, Play asks before restarting it. The invite stays good until the internet address of the player who hosts changes. Then **Play** says so there, and that player sends a new one. To swap, and to swap back, one clicks **Host this session** and the other **Join friend**.
3. **Leave the black windows open.** On the PC that hosts there are two: the server and the voice relay for the AI voices. On the other PC there is only the voice relay. Closing the server's window throws both of you out. A PC with the AI voices set up also gets Mantella's own window with the game: leave that open too.
4. **Load your save.** About 15 seconds later the game joins the server by itself; the chat says `[Auto-join] Joining ...`. By hand, or while auto-join is paused (see below): press **F2** (or Right Ctrl), choose **Connect**, and enter the address and password from the invite. On the PC that hosts, the address is `127.0.0.1:10578`.
5. **Party**: forms by itself. As soon as you are both online, the party leader's game starts the party and the server puts the other player in. By hand: F2 > Player Manager > Launch Party.
6. When you are both done, the player who hosts clicks **Host this session > Stop hosting**. It also closes the ports in the router. Closing the Skyrim Co-op window alone leaves the server running.

**While Skyrim runs**, the window turns into a status icon by the clock. Its dot is green when all is well, orange when the AI voices aren't connected or an update came out, and red when the server on this PC stopped. Hover over it for details, click it to open the window, or right-click it for a menu. It warns you if the server stops mid-game and when the other player's voice relay connects or drops. Closing the window during a game sends it back to the icon (right-click, **Exit launcher**, quits); when Skyrim closes, the window comes back. If the icon sits behind the **^** arrow, drag it onto the taskbar once.

**Update** gets the makers' latest release. Both of you click it before you play.

To stop playing: **Esc > System > Quit**, then **Main Menu** or **Desktop**. Quit is the 8th entry, after Help. (Installed Content is moved below it by the generated **SkyUI System Menu Order** mod; without it, Quit is the 9th entry, just off the bottom of the list until you scroll.) Going to the Main Menu to load another save counts as loading a save: disconnect first (F2).

What the AI voices are and how to talk to NPCs: see [MANTELLA.md](MANTELLA.md).

### Auto-join and auto-party

A small script in the Skyrim Together menu (both PCs) does the connecting and the party for you:
- **After a save loads**, it joins the server picked in the Skyrim Co-op window. If you joined another one by hand since then, it joins that one.
- **When the connection drops** (the server restarts, a network blip), it reconnects by itself: after 3 seconds, then every 30 seconds until it works. The chat says so once; failed tries stay quiet.
- **Party**: the party leader's game starts the party as soon as someone else is online, also when the other player runs the server. The server's auto-party setting (`bAutoPartyJoin`) then pulls everyone in, including anyone who reconnects later. Only the leader's game starts parties, because quests sync from the leader. (If it hasn't after 45 seconds, the PC running the server does.) If the leader drops out, the server makes the other player leader for the moment. When the leader comes back, the other player's game hands leadership back. Party invites are accepted by themselves.
- **Who the leader is** gets settled once, the first time you two play together: it is the player who hosts then. If you both hosted alone before, look at the invite: if it ends with "Leader: the sender", **Join friend** makes the other game follow. If it doesn't, its sender first played with an older release, and both games may count as leader: see *The party leader changed* [below](#when-something-goes-wrong). So use **Join friend** for that first time; connecting by hand (F2) doesn't settle it.

What pauses it:
- **Disconnect** (F2): auto-join stays off, even after you restart the game, until you next **Connect** by hand or use **Join friend** again. The house rules below already say to disconnect before loading a save, changing your appearance or starting a new game, and this keeps auto-join out of the way for those.
- **Leave Party**: no auto-party for you until you launch or accept a party by hand.
- A **wrong password**, a **mod mismatch** (one of you needs to update) or a **version mismatch**: it stops trying and says why in the chat. Connect by hand once it's fixed.

Quitting with **Esc > Quit** while connected, or a crash, leaves auto-join on, so the next session joins by itself. It keeps the server address and password in Skyrim Together's own browser storage on each PC, like the menu's **Save password** box. The script is `modlist\patches\str-autojoin\coop-autojoin.js`; the setup puts it into the Skyrim Together mod on both PCs.

### Networking

We use **port forwarding through UPnP**: the router of the player who hosts forwards **UDP and TCP 10578** (the server) and **TCP 10579** (the voice relay) to their PC, and the other player connects to that router's public address, which is in the invite. Hosting checks those forwards every time and re-adds any that a router reboot or a new LAN address for that PC dropped (`tools\upnp.ps1`; `-Check` only reports). If it warns that the router did not answer UPnP, turn UPnP back on in the router, or add the three forwards by hand. The invite is made either way: when the router doesn't say its public address, a web service that shows it is asked (`checkip.amazonaws.com` or `api.ipify.org`). A DHCP reservation for that PC in the router stops its address from changing at all.

Fallback if the router can't forward (for example a carrier-grade NAT): **ZeroTier**. Both install ZeroTier One, one of you creates a network at my.zerotier.com, both join it, and the one who made it ticks "Auth" for the other. The invite then uses the ZeroTier address of the player who hosts, for example `10.147.x.x:10578`.

## Who should host

Whoever's internet connection lets the other player in. A phone hotspot doesn't: mobile carriers block incoming connections, so nobody can join a server behind one, while joining someone else's works fine. Both PCs need the same release installed. The party leader stays the same, whoever hosts.

**The AI voices (Mantella)** don't depend on who hosts. Each PC can run its own: it needs an NVIDIA graphics card with 16 GB and a setup that the button **Set up AI voices** does once. (On the makers' PC it is done already.) A player whose PC has them **can talk to NPCs** with their own microphone, and you both hear every answer. A player without them hears the NPCs that the other one talks to. If neither PC has them, NPCs talk as usual. If the game stutters or answers are slow on the PC that hosts, its graphics card is probably full: let the other PC host, or the other player do the talking.

**If it doesn't work:**
- *The router did not open the ports by itself*: turn on UPnP in the router of the player who hosts, then click **Stop hosting** and **Start hosting**. Or forward **UDP 10578** and **TCP 10579** to their PC by hand: the text stays orange, because nothing here can check that, but the invite works.
- *Your address is new*: the internet address of the player who hosts has changed. That player clicks **Copy invite** and sends it, and the other one closes Skyrim and clicks **Join friend**.
- *The invite uses your ZeroTier address*, but the other player isn't on your ZeroTier network: turn on UPnP in the router or turn ZeroTier off, then click **Stop hosting** and **Start hosting**. The invite has another address then, so send it again.
- *Your router has no public address of its own*: their internet provider shares one address between customers, so nobody can connect in there either. Use ZeroTier (above).
- The invite is made but joining times out: the firewall was not allowed. On the PC that hosts, open **Allow an app through Windows Firewall** and tick the server ("Multiplayer Server for Bethesda games") for the network type in use.

## Starting a new game

1. Make your character offline first: RaceMenu, CBBE/HIMBO bodies, KS Hairdos, Eyes of Beauty, Brows. **Body sliders** sync to your partner through MorphSync Together. **Face sculpting, tattoos/overlays and custom RGB hair colors do not sync**, so your partner sees the vanilla-style face. Keep height at default.
2. The start is **Alternate Perspective** (no Helgen cart). Both players start the same way and **finish the start before connecting**. Disconnect (F2) in your current game before you start the new one, so auto-join stays paused during the start.
3. Connect by hand, which turns auto-join back on. The party leader's game forms the party. Keep the **same party leader for the whole playthrough**.

## Spells on mouse buttons and keys

Put a spell, power or shout on a mouse button once. After that, one press puts it in the hand you chose and casts it.

**Put it on a button:** open the magic menu, highlight the spell and press the button. The keys show after the spell's name, for example `Flames  [3 left]`. Each press on the same spell goes one step further:

| Press | The button casts it from |
|---|---|
| First | Your right hand |
| Second | Your left hand |
| Third | Off: the button is free again |

Powers, shouts and two-handed (master) spells have no side: one press puts them on, the next takes them off. Pressing the button on another spell replaces the old one.

**While playing:**

- **Tap:** the spell goes to its hand and is cast as soon as it is charged. Flames, Healing and other spells that keep going give a short burst.
- **Hold:** the same as holding the attack button. Flames keeps burning until you let go, and a fireball waits for you to let go, so you can aim first.
- **Both hands at once:** put one spell on the right and one on the left, and press both buttons.
- A shout gets more words the longer you hold it. If your hands are down, the button raises them first.

**The window at the top right**, just below where the game writes the name of a place you enter, shows every button that has a spell: the button, the spell, and the hand that casts it. A gold frame means the spell is in that hand now, and the whole box turns gold while it is being cast. The window goes away with the rest of the HUD (menus, dialogue, carts, the `tm` command), and when no button has a spell. It never takes the mouse or a key while you play.

**Put the buttons where they sit on your mouse:** open the magic menu and press **Home**, or click the window. Then press the buttons of your mouse one after the other, row by row, starting at the top left. Each one goes into the marked spot and the next spot gets marked, so 12 thumb buttons take 12 presses.

| Key | What it does |
|---|---|
| Arrow keys, or a click | Choose another spot |
| A button that already has a spot | It moves here. The button that was here goes to its old spot |
| Delete | Empties the marked spot, for a gap in the grid |
| Page Up / Page Down | More or fewer columns (1 to 6, 3 at the start) |
| Home, Esc or Tab | Done |

A button without a spell stays in its spot as a pale box, so the grid keeps the shape of your mouse. A button with a spell but no spot is listed below the others. If that makes more rows than fit on the screen, the whole window gets smaller. The places are yours alone and count for all your characters: they are in `Documents\My Games\Skyrim Special Edition\SKSE\SpellHotkeys.ini`, not in the save. Delete that file to start over.

- **Buttons that work:** the side buttons (Mouse 4 to 8), `1` to `0`, `-`, `=`, the number pad (except `*` and Enter) and F13 to F15. Many gaming mice send number keys from their thumb buttons; those work as they are.
- **A button the game already uses** (Settings > Controls) is refused, and a message at the top left says what uses it.
- **The game's own favorites hotkeys** still work on `1` to `8`. If a key has both, the spell you put on it in the magic menu wins. Setting that key again in the favorites menu gives it back to the game.
- Which spell is on which button is saved with your character: each save remembers its own.

This is the generated **Spell Hotkeys** mod. Both PCs should have the same version, so both players click **Update** before they play. The server doesn't notice a difference (it compares only plugin names and order), but the launcher and the co-op fingerprint show it. Each player picks their own buttons.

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

Skyrim Together has no player markers of its own. **Co-op Friend Compass** (made for this setup) adds them: your friends
are on your compass and map as quest arrows, with their name and distance when you look towards them.
- It works by itself once you are connected. You are always in one party (auto-join), so everyone connected is marked.
- **Near you** (up to about 120-170 m outdoors, or in the same interior) the marker follows them.
- **Further away, or behind a door**, Skyrim Together doesn't tell your game where they are. The marker then stays where
  they were last seen, named "(last seen)", so it leads you to the door they took. It goes away after 10 minutes.
- **To switch it off**, open the journal, go to Miscellaneous and untick your friend's name. Tick it to get it back.

Further apart than that, use these:
- **F4**: your partner glows through walls.
- **Custom map markers are shared with the party**: drop one where you are and your partner sees it (use the outdoor map).
- **F2 > Player Manager > Teleport to player.**
- **Compass Navigation Overhaul** shows that shared waypoint on the compass, with its name and distance.

## Seeing which quests you are on

The party leader's open quests, with what to do next, show on the other player's screen (on the left, above the magicka bar):
- **For 15 seconds** after you join, and each time the leader gets a new objective.
- **The whole list** while you have the Skyrim Together menu open (**F2**). Quests with a small diamond are the ones the
  leader has ticked in the journal.
- **All the time**, if you click **Keep on screen** under that list. It then shows the first three.

The leader's own screen doesn't change. If leadership moves to the other player, so does the list.

**Your own journal can still look different, and that's normal.** Skyrim Together passes on a quest step at the moment it
happens, to whoever is in the party right then. It never catches up on what came before, and it leaves out everything
under *Miscellaneous*. So go by the list on the screen, and:
- Start new quests while you are both connected. Then the later steps reach both journals.
- Don't fix a journal with console commands (`setstage`). A step also moves people, opens doors and hands out items, and
  doing that out of order can break the quest in your save.

This is the generated **Co-op Quest View** mod plus a script in Skyrim Together's menu. It only shows text: it never
changes a quest or a save.

## Dead bodies

Skyrim Together shows a body in the same spot to everybody, but the solid part of it, the one your crosshair finds,
falls by itself on every PC. For the player whose game doesn't run that enemy (usually whoever isn't the leader) it could
end up steps away or be missing, so the body could be seen but not looted. **Same Bodies** (made for this setup) puts the
solid part where the body is seen:
- **When:** usually within a few seconds after the body has come to rest, now and then up to a minute. A body that floats
  in a current can be looted once it has stopped.
- **Where to aim:** at the middle of the body. How arms and legs lie can still differ between the two of you.
- **Dragging:** a body that the other player's game runs goes back to where it lies for them.

If you still can't loot a body, note the time and click **Send logs** in the launcher before you start the game again:
`SameBodies.log` shows what happened to that body, and every start of the game empties it.

## What is in it

The makers' wishes, and what became of each.

| Wish | Status |
|---|---|
| Co-op through the repo | Skyrim Together Reborn 1.8.4, own server, mod-check enforced |
| LLM voice NPCs | Mantella with a local model (Ollama, qwen3.5 9B) on each PC that has the voices set up. Each of those players can start conversations. Both hear the same voiced lines and see the subtitles, through `tools\mantella_mirror.py` (one black window per player each session). See [MANTELLA.md](MANTELLA.md). |
| Lots of magic | Apocalypse, Odin, Elemental Destruction Redux, and Mickey's Healing Spells to heal each other (bought from Winterhold mages). Installed but **off**: Triumvirate, Thunderchild, Wintersun, Andromeda; tell the makers if you want one. |
| Inventory lag fix | Inventory Lag Fix + Engine Fixes, Display Tweaks, Papyrus Tweaks, Animation Queue Fix |
| Trainable pets | Fury (installed **off**; leader-owned only, test first) |
| Graphics / realistic lighting | Community Shaders 2.0.3, True Light, Light Placer, Azurite Weathers, Skyrim 202X, SMIM, Majestic Mountains, Cathedral Landscapes, Water for ENB |
| Ordinator | Ordinator 9.35 + patches + the STR "No Time Slow" patch |
| Immersive Citizens | Installed, stay near the leader (NPC AI runs on the leader's PC) |
| Movement | True Directional Movement (has an official STR sync config), TK Dodge, Leviathan sprint animation |
| Pretty combat | BFCO + SCAR + Elden Rim movesets + Precision + Simple Timed Block |
| See each other on map | Co-op Friend Compass: friends near you are on the compass and map, and where you last saw them when they are further away. See [Seeing each other](#seeing-each-other). |
| See what quests we are on | Co-op Quest View: the leader's quests and next steps on the other player's screen. See [Seeing which quests you are on](#seeing-which-quests-you-are-on). |
| BethINI | The graphics settings were written for a 4K screen and an RTX 4090. The setup sets your own resolution. On a weaker PC, lower the quality: see [Per-player settings](#per-player-settings-may-differ-between-you-two). |
| Engine fixes | Bug Fixes SSE, Engine Fixes 7, Scrambled Bugs, po3 Tweaks, USSEP 4.3.9c |
| More items / loot | WACCF, Heavy Armory, Immersive Armors, Armor Variants Expansion, Zim's Artifacts, Open World Loot, Rich Skyrim Merchants (2x merchant gold). The **Loot Patches** mod merges every mod's leveled lists, so the new items actually drop, and routes them through OWL's loot tables |
| Tandem riding | Not possible in STR (breaks the second rider). Each rides their own horse. |
| Dragon flying | Vanilla Bend Will dragon riding. Intuitive Dragon Ride Control is installed **off**: test with the leader riding first |
| Forgotten City | Not in co-op: its time loop can't sync. |
| RaceMenu | RaceMenu + XPMSSE + CBBE/HIMBO + MorphSync Together |

## Per-player settings (may differ between you two)

Anything in the MO2 mod **"Local Settings (per player)"** stays per player and
is ignored by the co-op fingerprint: the shader cache, Display Tweaks frame cap,
and Community Shaders settings (in-game menu: **End** key). Texture resolution
may also differ. Everything else must match.

## When something goes wrong

- **The server refuses your friend (mod check):** both click **Update** first. Still refused? Both click **Send logs** and send the zip to the makers in a private message. It holds the list of mods of each PC, so they can see what differs.
- **A crash:** the newest `crash-*.log` in `Documents\My Games\Skyrim Special Edition\SKSE\` names the culprit.
- **Loading an older save asks to activate "prvti ha waccf - delev.esp":** answer **No**. That plugin is only an input to the Loot Patches; ticking it would make the server refuse you. "No" cancels the load, so load the save from the console instead: press `~`, type `load` and the save's file name without `.ess`, press Enter. Save once; newer saves don't ask.
- **Your character stops responding to keyboard and mouse (the game keeps running, the camera may start circling you):** the Skyrim Together overlay is holding your input while it's hidden. Press **F2** twice (open and close the Skyrim Together menu), and control comes back. If it doesn't: **Esc**, click inside the game window, then the console command `EnablePlayerControls`. What sets it off isn't logged; Alt-Tab, or clicking another window while the menu or chat is open, is the likely cause. Seen on 2026-12-10, a few minutes after connecting, during a fight.
- **All health bars are gone, yours and the enemies' (the compass still shows):** save, quit Skyrim completely and start it again. The game's "cart mode", which hides the HUD during scenes, was left on. It used to happen to everyone after the Helgen attack, when Alduin knocks you out; the setup now fixes that.
- **"Failed to load Skyrim Address Library" from Skyrim Together:** `SkyrimTogether.exe` was started outside Mod Organizer, so it can't see the Address Library mod. Close it and start the game with **Play** in the Skyrim Co-op launcher.
- **The server says it started but your friend can't connect:** the **Router** line in **Host this session** on the PC that hosts says why (see [Who should host](#who-should-host)). On a phone hotspot nobody can connect to you at all.
- **The chat keeps saying `[Auto-join] Can't reach ...`:** either the server isn't running, or it's trying an old address. The player who hosts clicks **Host this session**, which looks the address up again, then **Copy invite**, and sends it. The other one closes Skyrim, then clicks **Join friend**. Without closing it: press F2, **Disconnect**, then **Connect** with the address and password from the new invite. The AI voices connect again only after **Join friend**.
- **The party leader changed:** the leader dropped out for a moment. Their game rejoins on its own, and leadership goes back to them when it does. If the wrong player leads anyway: F2 > Player Manager, and the player who leads now picks **Make leader** on the other one. If both games count as leader (see [Auto-join and auto-party](#auto-join-and-auto-party)), you may need that again the next time you play.

## Only on the makers' PC

None of this comes with a release: the files named here exist only where the releases are made.

- The shortcut there is called **Skyrim Co-op Host**; `pwsh -File tools\make-host-shortcut.ps1` remakes it. The player at that PC is the party leader of the makers' own game.
- **Update** installs nothing there. It checks that the mods still match the published release.
- Without the window: `pwsh -File tools\start-server.ps1` starts the server and the voice relay in their own console windows (leave both open) and restarts a running server so its mod check uses the current load order (`-IfNotRunning` keeps it). Then open `MO2\ModOrganizer.exe`, profile **Coop**, choose **Skyrim Together Reborn** at the top right and press **Run**.
- Pandora, SSEEdit and the loot patchers (`tools\LootPatchers`, `tools\loot_patches.py`) build some of the mods. A release ships what they made.
- **The server refuses a player although both clicked Update:** compare the `my-fingerprint.json` from both **Send logs** zips: `python -I tools\skymod.py compare one.json other.json` lists exactly what differs. `python -I tools\skymod.py fingerprint --out me.json` makes one for this PC.
- The Forgotten City: in Mod Organizer pick the **Solo** profile and run **SKSE (solo test)**, not Skyrim Together. Solo saves stay in that profile and can't go back into co-op.
- **Before adding or removing any mod:** follow `CHANGE_PROCESS.md`.
