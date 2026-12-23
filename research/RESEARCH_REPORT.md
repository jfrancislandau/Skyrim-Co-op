# Co-op Modded Skyrim: Research Report

*For both players. Compiled 2026-11-25. The machine-readable version of every decision below is `research/manifest.json`. It passes `python -I tools/skymod.py check-manifest` with 0 errors at both `--tier recommended` and `--tier experimental`.*

## At a glance

| | Decision |
|---|---|
| Multiplayer | **Skyrim Together Reborn (STR) 1.8.4**, official build, the "sse1.6.1170" file |
| Game version on both PCs | **SkyrimSE.exe 1.6.1170.0** in an MO2 "Stock Game" folder, using the **hybrid layout**: the 1.6.1170 exe and Shaders BSA, with all other game data from the 1.7.104 Steam install |
| Script extender | SKSE64 **2.2.8** for 1.6.1170. Address Library **All in One v13** |
| Mod manager / sync | Mod Organizer 2.5.2 portable. A private **Wabbajack** list gives the friend a byte-identical copy |
| Host and party leader | **Player 1** (RTX 4090 / i9-13900K): runs the server and leads the party for the whole playthrough |
| Size | Co-op core plus recommended mods ≈ **25 GB**. Everything including the experimental tier ≈ **39 GB** (budget 65 GB) |
| Mods in the manifest | 166 entries: 47 core, 61 recommended, 34 optional, 24 experimental. 50 more are listed as excluded, each with a reason |

Wishlist outcome: **15 delivered** (9 of them with co-op caveats), **3 delivered with heavy caveats or experimental** (LLM NPCs, pets, dragon flying), **1 single-player only** (The Forgotten City) and **1 not possible in co-op** (two players on one horse). Details are in section 4.

---

## 1. The multiplayer foundation

### What Skyrim Together Reborn is
STR ([Nexus 69993](https://www.nexusmods.com/skyrimspecialedition/mods/69993), [GitHub](https://github.com/tiltedphoques/TiltedEvolution)) is the open-source co-op mod for 2 to 8 players. It lets you play the normal Skyrim campaign together. Version 1.8.4 came out on 22 Oct 2026, and the team released four versions between September and October 2026. Steam only supplies the game licence: STR has its own server and connects by IP address, with no Steam invites.

### Hosting and joining
1. **The host (player 1)** runs `SkyrimTogetherServer.exe` from the same STR 1.8.4 package. Edit `SkyrimTogetherReborn\config\STServer.ini` only while the server is stopped:
   - `sPassword=<secret>`, `bAnnounceServer=false`
   - `bEnableModCheck=true`, then copy the Coop profile's `loadorder.txt` into a `Data` folder next to the server exe. The console should print "ModPolicy is active", and anyone whose plugin list differs is refused.
   - `bAllowSKSE=true`, `bAllowMO2=true`, `bPremiumMode=true` (60 ticks per second), `bSyncPlayerCalendar=true` (Azurite's seasons follow the date), `bEnableItemDrops=false` (it has caused crashes), `bEnableMiscQuestSync=false` (experimental).
   - For MorphSync: install the STRPM relay resource into `Data/SkyrimTogetherReborn/resources/strpm-chat-relay/`. The server log must show `[STRPM] Chat relay v4 loaded`.
2. **Network.** STR uses port **10578, TCP and UDP**. Pick one way for the friend to reach it:
   - **ZeroTier** (recommended, no router changes): both of you join the same ZeroTier network, and the friend connects to the host's ZeroTier IP. The STR wiki has a ZeroTier guide. Radmin VPN or Hamachi also work.
   - **Port forwarding**: forward TCP and UDP 10578 to the host PC, and the friend connects to the host's public IP:10578.
   - A rented server (G-Portal, Pingperfect and similar). This adds no local load, but player 1 has the stronger PC anyway.
3. **In game**, launch the "Skyrim Together Reborn" executable *through MO2*, never through Steam (Steam must still be running). Finish the start scenario, then press **F2 or Right-Ctrl** and choose Connect. The host enters `127.0.0.1`; the friend enters the ZeroTier or public IP and the password. Run Skyrim windowed or borderless, otherwise the STR UI may not appear.
4. **Party.** F2 > Player Manager > Launch Party. The **same leader (player 1) for the whole playthrough**. The leader talks to quest NPCs, loots quest items and enters locations first. F3 is the quest debugger.

### What syncs (STR 1.8.4)
| Synced | Partly synced | Not synced |
|---|---|---|
| Player movement and animations, NPCs (position, AI, combat, death, leveled NPCs), main and side quests (through the leader), combat, projectiles, summons, vanilla spells and slow-time, inventory and equipment, werewolf and Vampire Lord, mounting, world time (server-owned), weather (decided by the leader), death and respawn | Containers (chests sync; dropped items do not unless `bEnableItemDrops`; vanilla player-home chests stay private on purpose), magic from mods ("only sync by accident"), XP (combat skills only), appearance (vanilla only; body morphs through MorphSync), followers and pets (AI runs on the owning client), misc quests (experimental) | Player markers on the map or compass (our Co-op Friend Compass adds them for nearby players, see section 4, wish 10), catching up on quest steps that happened before a player joined (our Co-op Quest View shows the leader's quests instead, same section), two players on one horse, voice chat (use Discord), LLM-generated voices, RaceMenu sculpt, overlays, RGB hair colour and height, facial expressions, time skipping (sleep and wait are blocked) |

### Limits to keep in mind
- STR officially supports no mods beyond itself, SKSE and Address Library. Everything else is at your own risk. That is why this list leans on mods that already ship in **Elden Rim Together** (the only maintained STR Wabbajack list, which also runs on 1.6.1170) and on reports from the STR Mod-Compatibility tracker.
- Both players must load **identical** plugins, scripts, DLLs, skeleton, behavior files and generated patches. Textures, graphics presets and INIs may differ.
- There is no save reloading in co-op: disconnect first. The custom death system respawns you nearby.
- NPC AI runs on whichever client "owns" the NPC. Normally that is the leader, but ownership moves to the other player when the leader leaves the cell. Stay together.

---

## 2. Game version: 1.6.1170 (hybrid layout) and how to set it up

### Why 1.6.1170 rather than the installed 1.7.104
STR works on both versions. The deciding factor is the SKSE plugin ecosystem. Three months after Bethesda's 1.7.99/1.7.104 update, RaceMenu still has only a beta on 1.7.104, and many combat and animation DLLs have no proper build. On 1.6.1170, every wish on the list has stable, widely used builds. Elden Rim Together and Lexy's LOTD guide both target 1.6.1170.

### The USSEP conflict and how we resolved it
The research and the two audits disagreed on one point. The current Unofficial Patch, **USSEP 4.3.9c, needs 1.7.99+ master files**, and USSEP is a hard requirement of Open World Loot, WACCF, World Encounter Hostility Fix and others. There were two valid options:

- **(a) True 1.6.1170 masters + the archived USSEP 4.3.8a.** Elden Rim Together does this. 4.3.8a is still downloadable from Nexus's archived tab, but the USSEP team does not support it, and Wabbajack downloading archived files is unconfirmed.
- **(b) Hybrid layout + current USSEP 4.3.9c (chosen).** The 1.6.1170 `SkyrimSE.exe` and `Skyrim - Shaders.bsa` from Valve's own depots, with all other data from the 1.7.104 Steam install. This is byte-for-byte the "Best of Both Worlds" patcher's layout, and it is what Lexy's 1.6.1170 guide runs, together with WACCF, Heavy Armory, Immersive Armors, ZIA, OWL and The Forgotten City.

**Why (b):** player 1's Stock Game was already built this way by `tools/setup-stock-game.ps1` (verified: exe 1.6.1170.0, Skyrim.esm 249,752,131 bytes, Update.esm 19,121,864 bytes). It uses the supported USSEP, and every file is a main file Wabbajack can download. **Both PCs must use the same method.** If you ever switch to (a), switch together and swap USSEP to 4.3.8a.

### Setup steps (each player)
1. Let Steam finish installing 1.7.104. Launch it once from Steam to the main menu, then quit. Set Steam > Properties > Updates to "Only update this game when I launch it".
2. Open the Steam console (`Win+R` → `steam://open/console`) and run:
   - `download_depot 489830 489832 8042843504692938467` (contains `Skyrim - Shaders.bsa` 1.6.1170)
   - `download_depot 489830 489833 1914580699073641964` (`SkyrimSE.exe` 1.6.1170)
3. Run `pwsh -File tools\setup-stock-game.ps1` (hybrid is the default mode). It copies the Steam game into `MO2\Stock Game`, puts the 1.6.1170 exe and Shaders BSA on top, checks file sizes and points MO2 at the folder. The Steam install itself is never touched.
4. Rename `%LOCALAPPDATA%\Skyrim Special Edition\ContentCatalog.txt` (a left-over 1.7.x catalog can crash 1.6.1170).
5. SKSE **2.2.8** (Nexus 30379, *Old files*, "Steam 2.2.8"): put `skse64_1_6_1170.dll` and `skse64_loader.exe` into `Stock Game`, and install the Scripts folder as the MO2 mod "SKSE64 Scripts". *The instance currently has 2.2.6; it works, but replace it with 2.2.8 on both PCs and do one STR connect test.*
6. Address Library **All in One v13** (Nexus 32444 main file). It includes `versionlib-1-6-1170-0.bin`, which corrects the foundation research's advice to avoid v13. The v11 file installed now also works, but it is archived on Nexus.
7. STR 1.8.4 **sse1.6.1170** build (already installed as an MO2 mod with its MO2 executable).
8. Never press Play in Steam and never "Verify integrity of game files". Keep the depot downloads as a backup.

### Keeping the two PCs identical
- Player 1 builds and tests everything, then compiles a **private Wabbajack list**. The friend installs it with "Install from disk", and Wabbajack downloads each mod from Nexus with the friend's own account.
- **Generated outputs are built once on player 1's PC and shipped**, never rebuilt by the friend: Pandora Output, BodySlide Output, the Bashed Patch, Synthesis Output, the conflict-resolution ESP and the STR behavior configs. After any plugin change, rebuild in this order: Bashed Patch → Synthesis → Pandora and BodySlide (if their inputs changed) → recompile Wabbajack → copy the new `loadorder.txt` to the server. Distant LOD is the exception: xLODGen/TexGen/DynDOLOD Output are plugin-free and per player, never shipped, and regenerated on the host whenever convenient (`tools/lodgen.py`, [LOD_DECISION.md](LOD_DECISION.md)).
- *Update 2026-11-26:* the Bashed Patch and the Synthesis run were replaced by the generated **Loot Patches** mod (`tools/loot_patches.py`: Leveled List Resolver, then the OWL patcher, both headless and byte-reproducible). The friend kit replaced Wabbajack. See CHANGE_PROCESS.md.
- Before each session, both run `python -I tools/skymod.py fingerprint`. The 12-character codes must match. `bEnableModCheck` only compares plugin names and order, not file contents, so the fingerprint is the real check.
- Per-player differences (texture resolution, Community Shaders settings, BethINI preset, framerate cap) go in per-player MO2 mods or profile INIs, outside the shared files.

---

## 3. Version pins: where the newest file is the wrong one

| Mod | Use | Do NOT use |
|---|---|---|
| SKSE64 | 2.2.8 (Old files) | 2.3.1 |
| PapyrusUtil | 4.6 | 4.8 |
| JContainers | 4.3.3 (Old files) | 4.3.2 / 4.3.4 |
| MCM Helper | 1.6.2 (Old files) | 1.6.3 |
| Papyrus Tweaks NG | 4.1.1 (Old files) | 4.2.1 |
| Better Third Person Selection | 0.8.9 (Old files) | 0.9.0 |
| Fuz Ro D'oh | 2.5 (Old files) | 2.6 |
| LeveledList Crash Fix | 2.0.0 | 2.0.1 |
| Bug Fixes SSE / Scrambled Bugs / Actor Limit Fix | "1.6.629.0 and later" files | "1.7.99 and later" files |
| Engine Fixes | 7.0.20 + Preloader v7 | 7.0.21 beta |
| Skyrim Souls RE / Ultimate Dragons / CPR AE | the dedicated 1.6.1170 file | the 1.7.104 file |
| OAR / TDM / TrueHUD / Precision / Paired Anim. Impr. / Anim. Queue Fix | 3.2.0 / 2.2.7 / 1.1.9 / 2.0.4 / 1.0.2 / 1.0.1 | the Aug–Sep 2026 "1.7.99+" rebuilds, until `skse64.log` shows they load on 1.6.1170 |
| moreHUD | 5.4.9.0 (checked on 1.6.1170 on 2026-12-04; fixes BTPS icons) | 5.2.2.0 and older |
| SkyPatcher | 7.1.3 AE | 8.x until checked |

---

## 4. The wishlist, one by one

### 1. Multiplayer co-op: Skyrim Together Reborn ✅ delivered
STR 1.8.4 official, sse1.6.1170 build, with STRPM 0.10.1 (the messaging layer for add-ons). *Alternatives:* the Skyrim Together Plus fork adds proximity voice and party saves, but it is less tested and makes players invisible with SSE Engine Fixes, which Community Shaders needs. SkyMP is an MMO-style server, not campaign co-op. **Co-op:** works. Optional: Skyrim Together Tweaks, only if F2 is unreliable.

### 2. LLM voice models for NPCs ⚠️ delivered with heavy caveats (experimental)
**Mantella 0.14** (it states support "up to .1170"). Both PCs install it so the plugins match, but **only player 1 runs the backend**. Turn off the actions that move or recruit NPCs. For low latency, use an OpenRouter model sorted by latency, Lazy lip sync and Fast Response Mode. Local Piper TTS and Moonshine STT run on the CPU, which leaves the 4090 for the game.
**Limitation:** STR only sends a sound *filename* and subtitle text, so the friend never hears the generated voice. They hear it over Discord, or a Discord stream of the game audio. Mantella's page also reports crashes with Fuz Ro D'oh, which Alternate Perspective requires, so test Mantella in the Solo profile first. *Alternatives:* SkyrimNet 1.3.1 and CHIM 3.5.1 are richer, but they drive nearby NPCs on each client independently, so they are **Solo profile only**. Never install two LLM frameworks in one profile. Cost: Mantella's default model is free but rate-limited; paid models cost roughly cents per hour.

### 3. Magic packs, lots of options ✅ delivered with caveats
**Apocalypse 10.3.0** (175 spells, core), **Odin 3.2.0** (125 spells plus vanilla-spell fixes) and **Elemental Destruction Magic Redux 1.2.0** (earth, water and wind schools), each with its Ordinator patch. **Mickeys Healling Spells** (enabled on 2026-12-04) lets you heal each other. Optional and still off: Triumvirate, Thunderchild, Wintersun, Andromeda. Experimental: Phenderix Magic Evolved. Summermyst was removed (section 9). These packs mostly use vanilla spell types (projectiles, runes, cloaks, summons), which STR syncs.
**House rules:** never cast Apocalypse's *Prepare for Adventure* (its items leak into the partner's inventory) or *Ocato's Recital* (its buffs are shared with the whole cell). Treat Rift Bolt, Entomb and Grace of Water as untested. No Triumvirate shapeshifts. Both PCs must have every magic and shout mod, because STR 1.8.4 fixed a crash caused by shout mods only one player had.
*Rejected:* Mysticism (excludes Odin), Magic Together – Revisited (overwrites Odin's healing edits), Natura (duplicates EDM), and Arcanum, Forgotten Magic Redone and Sacrosanct (heavy per-client scripts; Solo only).

### 4. Inventory lag fix and other lag fixes ✅ delivered with caveats
**Inventory Lag Fix 1.2.0**: the author measured inventory opening at 1,159 items going from 4.1 s to 0.28 s. It is client-side, writes nothing to the save and has an INI kill switch, but it is 6 days old, so test it Solo first. Inventory Refresh Fix is optional. Other lag and stability fixes: SSE Engine Fixes 7, SSE Display Tweaks, Papyrus Tweaks 4.1.1, Animation Queue Fix, Actor Limit Fix, and **Skyrim Souls RE** (keeps the world running while one of you is in the map, journal or barter menus; it needs Engine Fixes `MemoryManager = true`, which you must test under STR first).
*Caveats:* network lag comes from STR's netcode and no client mod fixes it. Use a wired connection for the host, `bPremiumMode=true` and ZeroTier or port forwarding. S.L.A.C.K. (faster save and load) is on STR's "may not load well" list, so it is Solo only.

### 5. Pets you can train and interact with ⚠️ delivered with caveats (experimental)
**Fury – Animal Taming** (tame animals, feed them, train them, they level up) plus its Ordinator patch. STR runs pet and follower AI on the owning client and has open follower bugs. Rule: **only the party leader owns 1–2 pets**, and tells them to wait before connecting or reloading. Try it in a throwaway save first. Fabulous Familiars (each player summons their own animal) is also experimental: it hard-requires SPID, randomizes NPC familiars per client, and must load after Odin. *Alternative:* A Dog's Life (dog-focused); use it instead of Fury, never both.

### 6. Graphics improvements ✅ delivered
**Community Shaders 1.9.1** on both PCs: one lighting stack, per-player settings, lighter than ENB on the friend's mid-range card. Plus Skylighting, Wetness and Upscaling (DLSS/FSR/XeSS for the friend, DLAA on the 4090, frame generation off), with SSGI as a 4090-only option. Textures: **Skyrim 202X Downscale** (2K shared; player 1 may swap in 4K, a 6 GB-VRAM friend 1K), SMIM, Assorted Mesh Fixes, **Majestic Mountains**, **Cathedral Landscapes** (grass and landscape), **Water for ENB** (Community Shaders variant). LOD: xLODGen terrain plus **DynDOLOD 3**, generated once on the host. Optional: Happy Little Trees, NGIO grass cache, PGPatcher.
*Caveat:* Community Shaders officially supports 1.6.1170 only "for now", so pin 1.9.1 for the whole campaign. *Rejected:* ENB (it would rule out True Light, and one player on ENB with the other on Community Shaders cannot share lighting plugins), NAT.CS III (needs a weather ESP that was deleted from Nexus), the full Skyrim 202X (24 GB).

### 7. Ordinator ✅ delivered with caveats
**Ordinator 9.35.0** plus the Apocalypse, Odin and EDM Redux Ordinator patches, plus **"No Time Slow Ordinator"** (made for STR: otherwise one player's slow-time perk slows both of you). A small **Co-op Conflict Resolution.esp**, built once in SSEEdit on the host, forwards the 9.35.0 values over older patches. Scrambled Bugs runs at default settings, and the stale 2021 Ordinator–Scrambled Bugs patch is excluded.
**House rules (STR #71):** don't stack summon perks (Dwarven Cannon with Rat King or Necromancer crashes the partner). Bone Warriors can duplicate. Avoid Simulacrum. False Light does nothing for the non-host, and Wild Shrines and workbench upgrades don't sync.

### 8. Immersive Citizens AI overhaul ✅ delivered with caveats
**Immersive Citizens 0.4.0.2** (the "AE" file, which needs the Fishing CC item). There is no STR report either way. It is plugin data (AI packages), so it works if both PCs match. Its AI runs on the client that owns the NPC, which is the leader as long as you stay together. Test a cell hand-off in Whiterun before committing. Don't add town overhauls without an Immersive Citizens patch (Open Cities is flagged by STR).

### 9. Better movement overhauls ✅ delivered with caveats
**True Directional Movement 2.2.7** (360° movement, target lock, headtracking; STR ships official sync configs for it) + TrueHUD + **TK Dodge RE/NG** (STR has a config for it) + the Leviathan Animations II sprint clip (enabled on 2026-12-04). All behaviors come from **Pandora** (the one engine), generated once and shared. SmoothCam is experimental, because STR's FAQ says it "may fail to load saves", although Elden Rim Together ships it.

### 10. See each other on the map ✅ delivered with caveats (two-player test pending)
Official STR 1.8.4 has no player markers on the map or compass, and no third-party mod adds them for the official build. So we generate our own, **Co-op Friend Compass** (`tools/friend_compass.py`, 2026-12-22): STR puts each nearby player into your game as a temporary actor and lets scripts ask which actors those are (`SkyrimTogetherUtils.IsRemotePlayer`); a script keeps one quest marker per friend at that actor. *Limits:* STR removes the actor beyond about two map cells and when the player changes cell through a door, so from there on the marker shows where they were last seen, for ten minutes; scripts can't see who is in the party, so it marks every connected player (auto-join keeps everyone in one party). The quest has no stages, so STR never syncs it. **Also:** STR's party-synced blue custom waypoints (drop one on yourself; use the exterior world map until STR's waypoint crash fix ships), **F4** (a green glow on players visible through walls), Player Manager "teleport to player", and the party tab showing where members are. Add-ons: **A Quality World Map** (clearer map; resave its plugin to form 44 once) and **Compass Navigation Overhaul** with Infinity UI (shows the waypoint's name and distance on the compass; enabled on 2026-12-04). *Rejected:* Custom Markers Mini Map (it disables the vanilla waypoint STR syncs) and GPS Tracker (marked incompatible by STR).

**Quests on the other player's screen** (2026-12-23). *Why the journals differ* (STR 1.8.4 source, `QuestService` on both sides and `PartyService`): a quest step is sent once, at the moment it happens, to whoever is in the party then. The list each player hands over on joining is stored on the server and never passed on, so nothing catches up. The server drops quests of type None and Miscellaneous unless `bEnableMiscQuestSync` is on: 220 of the 396 quests with objectives in `Skyrim.esm`. In a three-hour session on 2026-12-22 the only quest step that could be synced was one hidden helper quest. *Delivered:* **Co-op Quest View** (`tools/quest_view.py` and `modlist/patches/str-quest-view`), a read-only list of the leader's open quests and objectives in STR's overlay, sent through STR Plugin Messaging API. *Rejected:* setting the missed stages in the other game (every stage also moves people, gives items and starts scenes; out of order that can break the quest in either save), and `bEnableMiscQuestSync` (experimental, and it would push hundreds of background and encounter quests into the other game).

### 11. Realistic lighting ✅ delivered with caveats
**True Light 3.6.5** (real lights on every candle and brazier, inverse-square falloff) + Light Placer 5.1.0 + **Luma Utility** + **ATLM** (neutral interior ambience, HDR) + CS Light + **Window Shadows Ultimate** (with XEMI Utility and BOS) + Azurite weathers. Optional: Embers XD, ISL Helper, Shadow Scene Node Crash Fix. Light levels affect NPC stealth detection, so keep lighting identical on both PCs.
*Caveat:* Luma Utility and XEMI Utility do not state 1.6.1170 support. **Load-test them first.** If Luma fails, fall back to CS Light + Light Placer alone. *Rejected:* Lux (incompatible with this stack), Effects 11.

### 12. BethINI ✅ delivered
**BethINI Pie 4.17** as an MO2 executable on each PC: Reset → preset (4090: High or Ultra; friend: Medium or High) → Recommended Tweaks → Borderless Windowed. Keep Tree LOD Distance above 0: our DynDOLOD tree LOD is the billboard kind the game draws within that distance (0 is only for DynDOLOD's Ultra trees). **These must match:** `uGridsToLoad=5` and `iMinGrassSize=60`. Display Tweaks owns the framerate cap and Havok; don't set Havok FPS in BethINI.

### 13. Engine bug fixes (Bug Fixes SSE) ✅ delivered
**Bug Fixes SSE v10** (1.6.629+ file), **SSE Engine Fixes 7.0.20** (endorsed by the STR FAQ), **powerofthree's Tweaks**, Scrambled Bugs, USSEP 4.3.9c, Crash Logger SSE (the only crash logger). Only the two free-camera fixes overlap between Display Tweaks and Engine Fixes; turn them off in Display Tweaks. Engine Fixes TOML settings, with EF7 key names: `RegularQuicksaves = true`, `SaveGameMaxSize = true`.

### 14. More items ✅ delivered
**WACCF 2.11.4** (with the Rare Curios patch), **Heavy Armory 6.4.2** (about 150 weapons; choose Lite or Full mode identically at character creation), **Immersive Armors through IARR** (the version without the MCM and scripted distribution, which makes it co-op safe), **Armor Variants Expansion** (STR-tested), **Zim's Immersive Artifacts**. Optional: Immersive Weapons, Skyrim Weapons Expansion (both STR-tested).

### 15. Modded loot tables ✅ delivered
**Open World Loot 2.8** (ships in Elden Rim Together) + OWL 2.x Patches + the OWL AVE patch + a **Wrye Bash Bashed Patch** (leveled lists only; never import True Light's light or cell records; no Timescale tweak) + the **OWL Synthesis Patcher** output. All generated once on the host. **Rich Skyrim Merchants** (2x) was enabled on 2026-12-04. Lock Related Loot was removed because it overlaps Open World Loot (section 9). *Rejected:* Morrowloot Ultimate, RoleRim (random breakage rolls differently on each client), Synthesis RPG Loot. Avoid loot added at runtime or at random (SPID chance rules): STR #195 shows it desyncs.

### 16. Tandem riding ❌ not possible
STR breaks the second rider's camera and animation. Issue #545 was closed "not planned", and a pull request to block double mounting was closed unmerged. Ride Sharing / RSE only seat NPCs. *Closest:* each of you rides your own horse, with TDM's 360° mounted movement (synced by STR) and the Saving on Steed load fix.

### 17. Flying on dragons ⚠️ delivered with caveats (experimental)
Vanilla Dragonborn **Bend Will** dragon riding exists, and STR syncs dragons as creatures. Player dragon riding under STR is undocumented, though. Test it first with the leader riding. Then add **Intuitive Dragon Ride Control 8.2.1** (proper steering and combat; no TDM target-lock patch needed with TDM 2.2.7) and Ride Dragon Shouts. Free flight (Dragon Aspect Flight) is Solo only.

### 18. Pretty combat animations ✅ delivered with caveats
**BFCO** attack framework (+ Universal Support DLL, + DMK for directional power attacks), **SCAR** (NPCs use combos; STR has a config), **Elden Rim moveset collection** (OAR), **Precision** (real weapon hitboxes; hitstop and impulse off), **Simple Timed Block**, **Killmove Fixes** (no killmoves on players, which would fight STR's death system), on OAR 3.2.0 + AMR + Payload Interpreter + BDI. Optional: Elden Counter (with the dTry DLL update and BFCO fix), Project Gap Close + Combat Pathing Revolution, Ultimate Dragons (STR has a dragon config), Precision Creatures.
*Caveat:* STR syncs only the graph variables it has configs for. BFCO has none, so we add a small local **"STR Behavior Configs"** mod listing BFCO's variables, using STR's documented mechanism. If the partner still sees wrong attack clips, swap BFCO for the ADXP MCO framework, which has an official STR config. AnimSync Together is the experimental fallback.

### 19. The Forgotten City 🎮 single-player only
The author designed it for solo play. Its time-loop reset rolls NPCs and quests back on one client, while STR only syncs quest progress forward. So it lives in the **Solo MO2 profile** (same list + `ForgottenCity.esp` + Music Fixer + Decree music fix + the Azurite patch, launched without STR). Each of you plays it on a solo character. Solo characters cannot later move into co-op.

### 20. RaceMenu and character creation ✅ delivered with caveats
**RaceMenu 0.4.20.0** (built for 1.6.1170), **XPMSSE** (Character Creation = None, so no ESP), **CBBE** and **HIMBO** (no nudity by default), BodySlide output built once with zeroed sliders and morphs on, **MorphSync Together 0.4.2** via STRPM (your partner sees your RaceMenu *body* sliders), Expressive Facegen Morphs, KS Hairdos (non-physics), Eyes of Beauty, Hvergelmir's Brows, Fair Skin / SkySight skins (resolution per player), Face Discoloration Fix, and **Alternate Perspective** as the start, with Fuz Ro D'oh 2.5 and JContainers.
*Caveats:* face sculpt, overlays and tattoos, custom RGB hair colour and height do **not** reach the partner. Use vanilla face sliders and preset hair colours, and edit appearance while disconnected. Experimental: OBody NG, 3BA + CBPC. Pandorable's NPCs was removed on 2026-12-04 over STR FaceGen issues (tracker #111), which STR has since fixed (PR #764, in 1.8.4). *Rejected:* RaceMenu Together (claims full sculpt sync but is 9 days old; it may replace MorphSync later, never alongside it), High Poly Head (hosted off Nexus), physics hair (crashes with several players nearby).

---

## 5. Compatibility rules (summary of manifest `rules`)
1. Identical hybrid Stock Game, SKSE 2.2.8, Address Library v13 and STR 1.8.4 build on both PCs and the server. Update STR, STRPM and MorphSync together.
2. The 4 free CC items and `_ResourcePack.esl` stay **enabled** on both PCs (USSEP needs them). **Never switch Survival Mode on.**
3. Server: `bEnableModCheck=true` with the host's `loadorder.txt`; player 1 hosts and leads; the friend stays in the leader's cell.
4. Everything with a plugin, script, DLL, skeleton or behavior file is installed only through Wabbajack. Compare fingerprints before each session.
5. Generated outputs are built once on the host, in the regeneration order from section 2.
6. Pandora is the only behavior engine. XPMSSE has no ESP. Use Auto Skeleton Patch, not the Pandora XPMSE patch.
7. Follow the version pins in section 3. New or unverified DLLs are load-tested in the Solo profile and checked in `skse64.log` first.
8. Exactly one of each: crash logger, ConsoleUtil, weather mod, lighting stack, loot overhaul, perk overhaul, vanilla-spell overhaul, attack framework, dodge system, alternate start, appearance-sync add-on, LLM framework per profile, pet mod.
9. The Bashed Patch must never import True Light/ATLM/WSU light or cell records, and gets no Timescale tweak.
10. Load-order tail: … → Immersive Citizens → Alternate Perspective → STR plugins → Co-op Conflict Resolution → Bashed Patch → Synthesis. No DynDOLOD.esp/Occlusion.esp: distant LOD is plugin-free. Perk mods load above Ordinator.
11. Magic house rules (section 4, wishes 3 and 7). SPID, KID and BOS get no chance-based configs.
12. INIs may differ, except `uGridsToLoad=5`, `iMinGrassSize=60` and the Display Tweaks borderless and Havok settings.
13. Create and edit characters offline. Finish the start before connecting. Wait about 2 minutes on a new game for the spell-tome scripts. Disconnect before loading a save.
14. Solo-only mods go in the Solo profile. Add mods in batches: research → manifest → `check-manifest` → `build` → `check` → solo test → co-op test → fingerprint.

## 6. Deliberately excluded (50 entries in `manifest.excluded`)
The main groups:
- **Conflicts with the chosen stack:** Trainwreck (Community Shaders lists it as incompatible), Lux and Effects 11 (lighting), ENB, Terrain Helper with Cathedral Landscapes, ConsoleUtilSSE NG (Extended chosen), the TDM 2.2.6 target-lock patch, Nemesis/FNIS.
- **Competing overhauls:** Morrowloot, RoleRim, Synthesis RPG Loot, Mysticism, Magic Together – Revisited, Natura, Adamant and Vokrii, Attack MCO|DXP (alternative to BFCO), TK Dodge AE/Redux/TUDM, Parry for All, DCA, Live Another Life, A Dog's Life (alternative to Fury), RaceMenu Together (alternative to MorphSync).
- **Stale patches that would undo newer records:** the Ordinator–Scrambled Bugs patch (2021), the Summermyst–WACCF patches, old Apocalypse script and Ocato add-ons, the EDM patches for the original EDM.
- **Co-op hazards:** S.L.A.C.K., SmoothCam (kept as experimental only), Custom Markers Mini Map, GPS Tracker, the Unofficial Skyrim Modder's Patch (memory leak under STR), physics hair, Immersive Horses, Dragon Aspect Flight, RSE/Ride Sharing, SkyrimNet and CHIM (Solo only), Floating Subtitles, conversation-camera mods.
- **Unavailable or over budget:** NAT.CS III, full Skyrim 202X, High Poly Head (off Nexus), the Skyrim Together Plus fork.

## 7. Disk and hardware
- Co-op core plus recommended: **≈ 24.6 GB** installed. Adding all optional mods: ≈ 29 GB. Everything including experimental (Mantella about 7 GB): **≈ 39 GB**. Budget: 65 GB. Wabbajack downloads add roughly 25–40 GB, and the Stock Game about 16 GB.
- **The friend's PC needs about 90 GB free** (Stock Game + mods + downloads), and its VRAM decides the texture tier. Friend tier: 202X 2K or 1K, SkySight PERFORMANCE skins, SSGI off, DLSS/FSR Quality, no local LLM.
- Plugin budget: about 31 full plugins at the recommended tier, far below the 254 limit.

## 8. Open questions and things to verify
1. **Luma Utility 2.1.0.0, XEMI Utility 1.7.0.0, ISL Helper, Saving on Steed, SKSE Menu Framework, IDRC, AMR 1.5.3 and Payload Interpreter 1.1.0** do not state 1.6.1170 support. Check `skse64.log` on first launch. The lighting stack depends on Luma.
2. **SKSE 2.2.8 with STR 1.8.4**: STR's 1.6.1170 build names 2.2.6. Do one connect test.
3. **MorphSync 0.4.2 with STRPM 0.10.1**: the author hasn't stated they work together. Test with two clients and look for "MST STRPM transport READY".
4. **Engine Fixes MemoryManager=true under STR** (needed by Skyrim Souls RE) is untested. Revert to false if unstable.
5. **Community Shaders Upscaling under STR**: the CS FAQ mentions STR issues. Test in a real session.
6. **BFCO remote sync** with the hand-written STR behavior config is an untested community technique.
7. **Immersive Citizens across an NPC ownership hand-off**: test in Whiterun.
8. **Player dragon riding** under STR: test vanilla Bend Will first.
9. **Mantella with Fuz Ro D'oh**: crash reports exist; test Solo first.
10. **The friend's hardware** (GPU VRAM, free disk) is unknown; confirm before compiling Wabbajack.
11. **Plugin file names** marked `names_verified: false` in the manifest (shown as `<confirm: …>`) need replacing with the real names after the first install. Nexus IDs are all confirmed by the researchers or audits. Entries for generated or local outputs have `null` IDs.
12. Whether Wabbajack can rebuild the hybrid Stock Game on the friend's PC. The safe assumption is that the friend runs `setup-stock-game.ps1` manually first.

## 9. Review of the switched-off mods (2026-12-04)

Every `enabled: false` entry in `modlist/install.json` was reviewed, except the retired EDM Ordinator patch and the Solo-only Forgotten City entries. Each one was checked against its manifest verdict, the STR Mod-Compatibility tracker, Nexus, and the records it would override in the enabled plugins.

The bar for turning a mod on: low risk for co-op and real value. Anything that changes behaviors, NPC combat AI, pets or dragon riding waits for a two-player session, because BFCO remote sync (open question 6) is still unconfirmed. Gameplay-design mods (new perks, stones, faiths, shouts) are the players' choice, so they stay off until both players ask for them. Each kept-off entry now carries its reason in an `off_reason` field in `install.json`. Removed entries moved to `manifest.excluded`.

| Mod | Decision | Why |
|---|---|---|
| moreHUD SE (5.4.9.0) | **Enabled** | HUD info only, light plugin. 5.4.8 and 5.4.9 fix its icons under Better Third Person Selection, which this list uses. Replaces the old 5.2.2.0 pin. |
| Infinity UI | **Enabled** | The framework Compass Navigation Overhaul needs. No plugin. |
| Compass Navigation Overhaul | **Enabled** | Puts the party-synced STR waypoint on the compass with name and distance, and does the same for Co-op Friend Compass's markers (wish 10). No plugin, so it can be dropped at any time. |
| Mickeys Healing Spells for Skyrim Together | **Enabled** | Made for STR to heal each other. Tracker #129 confirms area healing no longer reaches allies under current STR. Only touches 9 Restoration tome lists, which the resolver merges. |
| Rich Skyrim Merchants (2x) | **Enabled** | Two players selling to the same merchants. Only the 13 VendorGold lists change, with no Open World Loot overlap. Tracker #224: fine with the same multiplier. |
| World Encounter Hostility Fix (Performance) | **Enabled** | Mantella's install guide lists it as the fix for NPCs turning hostile at the Mantella spell. Five USSEP-based scripts, no plugin. |
| Leviathan Animations II - Sprint | **Enabled** | Replaces the vanilla sprint clip in place. Behavior graphs, Pandora output and STR sync variables are unchanged. |
| Lock Related Loot | **Removed** | 30 of its 65 container edits overlap Open World Loot, the one loot overhaul. It also adds a per-client loot script. |
| Summermyst | **Removed** | Has no current WACCF patch (the old ones are excluded as stale). Its scripted enchantments only sync "by accident". |
| Pandorable's NPCs | **Removed** | Tracker #111 reports FaceGen loading inconsistently under STR. It would also need an EasyNPC merge pipeline and 2.5 GB per PC. |
| Project ja-Kha'jay (Khajiit NPC overhaul) | **Enabled** (2026-12-10, player 2's PR #4) | Tracker #111's "potato faces" came from STR forcing `bUseFaceGenPreprocessedHeads=0`. TiltedEvolution PR #764 (merged 2025-02-11) removed that, and STR 1.8.4 has it, so NPCs use their shipped FaceGen again. Keep that ini setting at its default (1). This also lifts the FaceGen reason for removing Pandorable's NPCs; its other costs remain. |
| Native EditorID Fix | Kept off | Nothing enabled needs it. |
| Inventory Refresh Fix | Kept off | Inventory Lag Fix already covers the wish; the author calls this a work in progress. |
| Inventory Interface Information Injector | Kept off | Has no icon rules for the modded packs here, and it adds a plugin. |
| Skyrim Together Tweaks | Kept off | Only needed if F2 stops opening the STR menu reliably. |
| SkyPatcher | Kept off | No enabled mod ships SkyPatcher configs. |
| SKSE Menu Framework / ImGui Icons | Kept off | Tracker #230 (open) reports a launch error on 1.6.1170. Only experimental mods need it. |
| Happy Little Trees | Kept off | Separate change: the plugin-free LOD tooling now exists, but HLT adds two plugins both PCs need, plus the HLT DynDOLOD add-on and a LOD rerun. |
| NGIO grass cache | Kept off | Separate change: its DLL must match on both PCs, and the 2 GB cache needs a long unattended precache run (it could stay host-only, like the LOD outputs). |
| Screen Space GI | Kept off | 4090-only, but the kit ships every enabled mod to the friend's laptop. |
| ISL Helper | Kept off | Needs SKSE Menu Framework, and 1.6.1170 support is unverified. |
| Shadow Scene Node Crash Fix | Kept off | Reactive fix, and the host has no crash logs. |
| Embers XD | Kept off | Visual only and 670 MB. The recipe holds the outdated 3.2.8, and its fire records would need checking against True Light. |
| Mfg Fix / Mfg Fix NG | Kept off | No enabled mod calls MfgConsoleFunc, and STR does not sync facial expressions. |
| OBody NG | Kept off | Needs SKSE Menu Framework. NPC presets would differ per client. |
| CBPC / CBBE 3BA | Kept off | Body physics is per client. Needs a BodySlide rebuild on both PCs. |
| Precision Creatures | Kept off | Creature behavior change. Waits for the two-player BFCO test. |
| Elden Counter (+ dTry DLL, BFCO fix) | Kept off | Combat behavior framework. Waits for the two-player BFCO test. |
| Combat Pathing Revolution / Project Gap Close | Kept off | NPC combat AI changes. Waits for the two-player combat test. |
| Ultimate Dragons | Kept off | Plugin, scripts, DLLs and dragon behaviors, on top of dragons being the hardest thing for STR to sync. |
| SmoothCam | Kept off | The STR FAQ says it "may fail to load saves"; tracker #10 labels it Incompatible. |
| AnimSync Together | Kept off | Beta fallback, only if the partner sees wrong attack clips. |
| Dynamic Animation Casting | Kept off | Spells fire from animation events on each client, so a remote cast can fire twice. |
| Intuitive Dragon Ride Control / Ride Dragon Shouts | Kept off | Needs the vanilla Bend Will test with both players first (open question 8). |
| Triumvirate / Thunderchild / Phenderix Magic Evolved | Kept off | Gameplay choices with no STR report. PME overlaps Apocalypse and Odin. |
| Wintersun / Andromeda | Kept off | Gameplay choices. Tracker #161: prayer effects reach both players. Tracker #103: the Lover stone gives a black screen. |
| Fury (+ Ordinator patch) / Fabulous Familiars | Kept off | STR follower bugs are open. Needs a two-player pet test. |
| Immersive Weapons / Skyrim Weapons Expansion | Kept off | Heavy Armory already covers new weapons. SWE's 2K BSA was never downloaded. |
| Alternate Perspective Reborn | Kept off | Only changes the start hub, and both characters are past it. |

## 10. Sources (main)
- STR: [GitHub releases](https://github.com/tiltedphoques/TiltedEvolution/releases), [README-ANIMATION-MODS](https://github.com/tiltedphoques/TiltedEvolution/blob/dev/README-ANIMATION-MODS.md), [wiki FAQ](https://wiki.tiltedphoques.com/tilted-online/general-information/faq), [features](https://wiki.tiltedphoques.com/tilted-online/general-information/features.md), [server configuration](https://wiki.tiltedphoques.com/tilted-online/guides/server-guide/server-configuration.md), [Mod-Compatibility tracker](https://github.com/tiltedphoques/Mod-Compatibility) (issues 1, 3, 7, 10, 12, 15, 16, 29, 30, 34, 35, 37, 55, 57, 71, 93, 103, 111, 131, 146, 161, 184, 192, 195, 196, 197, 203, 224, 230, 232), PRs #613, #854, #868, #931, #934, #944, issues #545 and #810.
- Reference lists: [Elden Rim Together](https://github.com/DJLegends1011/Elden-Rim-Together) (STR co-op, 1.6.1170), [Lexy's LOTD guide](https://lexyslotd.com/guide/preinstallation-instructions/) (1.6.1170 with the BoBW layout), the [STEP SkyrimSE guide](https://stepmodifications.org/wiki/SkyrimSE:2.4).
- Graphics: [Community Shaders FAQ](https://modding.wiki/en/skyrim/developers/community-shaders/faq), Nexus pages for every mod listed (URLs in `manifest.json`).
- LLM: [Mantella docs](https://art-from-the-machine.github.io/Mantella/), [SkyrimNet](https://github.com/MinLL/SkyrimNet-GamePlugin).
- The full research, with per-mod sources: `research/raw/foundation.json` and `research/raw/categories_and_audits.json`.
