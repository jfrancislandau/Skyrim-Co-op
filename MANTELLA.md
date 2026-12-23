# Mantella: AI NPC conversations in co-op

Mantella lets you talk to NPCs by voice and they answer with generated
dialogue and generated voices. A PC with the voices set up runs its own: the
language model on its graphics card through Ollama, and Mantella.exe, which makes
the voices. The usual host's PC (RTX 4090) is set up. Player 2's can be too: see
[Setting up the voices on player 2's PC](#setting-up-the-voices-on-player-2s-pc).

**Both players hear every NPC say the same thing**, with subtitles and lip sync,
whoever is talking to it: the voice relay copies each new line to the other PC. A
PC without the setup runs no AI and only receives. Who hosts the Skyrim Together
server doesn't matter for this.

## How it works

```
 PC OF THE PLAYER WHO TALKS                                  THE OTHER PC
 ───────────────────────────────────────────                 ─────────────────────────────
 Skyrim ──HTTP──> Mantella.exe ──> Ollama (local model)
   ^                  │ Piper voice + FaceFX lip
   │                  v
   │      MantellaVoice00\<slot>.wav/.lip ──mantella_mirror.py──TCP 10579──> same files
   │                                                                           │
   └─ NPC.Say(line) ─> Skyrim Together: "NPC X plays <slot>.wav" + subtitle ─> plays them
```

- Mantella writes every line into one of two voice "slots" (two fixed file
  names, used alternately) in `MO2\mods\Mantella\Sound\Voice\Mantella.esp\MantellaVoice00`.
- Skyrim Together syncs NPC speech by sending only the **file path** and the
  subtitle text. The partner's game plays that path from its own disk.
- `tools\mantella_mirror.py` makes each new line louder in place (see
  Troubleshooting) and copies it to the other PC about 0.1 s after Mantella
  writes it. The game starts a line 0.5 s or more after the file appears, so
  the game plays the louder file, and the other player's game finds the same
  audio at that path.

## Every session

Nothing extra to do: **Play** in the Skyrim Co-op window starts all of it, on both PCs.
- Ollama, if this PC has the voices set up. Mantella.exe starts with the game.
- The voice relay (`tools\mantella_mirror.py`), in its own window: `host` on the PC that
  runs the server, where it waits on TCP 10579, and `join` on the other PC, where it
  connects with the address and password from the invite. Either can start first; it
  keeps trying. Leave the window open: it shows a line for every voice file it sends or
  gets. **AI voices** in the Skyrim Co-op window starts it again if you closed it.
- On a PC without the setup, `Mantella.exe` is renamed to `Mantella.exe.mohidden` on
  purpose. Play checks this every time, because an update that reinstalls Mantella
  brings the file back. It is outside the co-op fingerprint.

By hand, in the project folder:
```powershell
python -I tools\mantella_mirror.py host                          # the PC with the server
python -I tools\mantella_mirror.py join 203.0.113.7 --save       # the other PC: the host's address; asks for the server password
python -I tools\mantella_mirror.py join                          # later sessions: the saved address
```
**Ctrl+C** in the window stops it and frees the graphics memory. If the `host` window
closes at once, the relay is already running, or port 10579 is taken.

## Setting up the voices on player 2's PC

It needs a 16 GB graphics card and a one-time setup, which `CLAUDE.md` in player 2's
folder walks their Claude through ("Hosting from this PC"): Ollama, then
```powershell
python -I tools\mantella_mirror.py setup-host --pull    # downloads the model, writes Mantella's config.ini
python -I tools\mantella_mirror.py check --reply        # must end with "all good" and "100% on the GPU"
```
From then on that player can talk to NPCs too, whoever hosts. Both PCs need this version
of the relay: with an older one on either side, only the lines from the PC that hosts are shared.

## Talking to NPCs

- **Each player whose PC has the voices set up can start conversations.** Cast the
  Mantella spell on an NPC, or pick *"I want to speak with you"* in vanilla
  dialogue. Speak into your mic. The NPC answers out loud for both of you.
- **Take turns.** While an NPC is answering you, lines from the other player's
  conversation are left out on your PC, because both use the same two voice files.
- A player without the setup asks the other one over Discord. Mantella
  listens only to the microphone of the PC it runs on, and each PC's NPCs remember
  only the conversations held there.
- The mic is **always on** during a conversation (no push-to-talk, by choice).
  The NPC hears everything you say, chat with the other player included. It
  stays silent when the words are clearly about your world, see
  [What an NPC answers](#what-an-npc-answers). To talk privately, end the
  conversation first.
- It only syncs for NPCs **your client owns**: normally the player who enters an
  area first. If the other player hears nothing for one NPC, both leave, and the
  one who wants to talk goes back in first.
- Turned off on purpose: actions that hand items over (`Inventory`) or move
  NPCs around (`MoveTo`, `Follow`, `TravelTo`...). They desync in co-op. Still on:
  Attack, Barter, Flee, Stand Down, End Conversation.

## What an NPC answers

- **One or two short sentences**, about five seconds. Before December 2026 it was about
  16 seconds, and 4 in 10 sentences were never heard, because you talked on.
- **Nothing, when you talk to the other player about your world:** games, screens,
  Discord, phones, work. The NPC also forgets those words, so they don't turn up later.
  Talk that could be from Skyrim ("my wife is calling me for dinner") still gets an answer.
- **A word or two** ("Go on.") to an "uh" or half a sentence.
- **No attack over an insult.** An NPC attacks only when you hit it or plainly threaten its
  life. One guard who attacks turns the whole town on you.
- NPCs know the nine holds, the war and where the Greybeards live, and say so when they
  don't know something. They still get small things wrong, such as who is related to whom.
- Before the dragon comes, people in **Helgen** don't know about it. Mantella's own life
  stories had them mourn the dead on your first morning.
- Leaving works by walking away or with "goodbye". Any sentence with "bye" in it ends the
  conversation, also one meant for the other player.

## Settings (a PC with the voices set up)

`python -I tools\mantella_mirror.py setup-host` wrote these values into
`Documents\My Games\Mantella\config.ini`. Re-run it any time to put them back.
When an update changes one of them, **Play** brings it to this PC. A setting you changed
yourself stays.
`python -I tools\mantella_mirror.py check` checks everything.

**To undo the last update of the settings:** close the game and Mantella. In
`Documents\My Games\Mantella`, copy `config.ini.before-update` over `config.ini` and delete
`data\Skyrim\character_overrides\coop_helgen.json`. The next **Play** leaves it that way and gives
the model the memory size that this file asks for (8K before December 2026). If a later update changes
a prompt, that prompt comes back. `setup-host` brings all of the project's values back.
`config.ini.before-coop` is the file from before the first `setup-host`, if there was one.

| Setting | Value | Why |
|---|---|---|
| LLM service | `http://127.0.0.1:11434/v1` (Ollama) | runs on this PC's graphics card, no API key, no cost |
| Model | `mantella-qwen3.5-9b` | `qwen3.5:9b` with a 16K context: 6.1 GB VRAM (8K: 5.8 GB). With 8K, two people with long life stories lose their memories. With Ollama's default 256K context it took 14.6 GB |
| `llm_params` | `reasoning_effort: none` | with "thinking" on, it took 48 s and returned nothing. Off: first word in 0.1 s |
| | `temperature: 0.4`, `presence_penalty: 0.5` | the model's own values (1 and 1.5) make it wander off and invent more |
| | `stop` | ends the answer when its first note says that the words were not for the NPC |
| Prompts | the project's own | what an NPC is told: see the comments at `PROMPT_SINGLE` in `tools\mantella_mirror.py` |
| Max sentences per reply | 8, and 10 in a group | only a limit for runaways: the prompt keeps answers short. Mantella also counts the hidden note, which repeats your words, so with 4 an NPC said nothing after you spoke three sentences in one go |
| Speech indicators | empty | with Mantella's default, an NPC who quotes you says only the quoted words |
| Character file | `coop_helgen.json` | Helgen's people before the dragon, in `Documents\My Games\Mantella\data\Skyrim\character_overrides` |
| **Fast Response Mode** | **off** | **must stay off.** It plays the first line from Mantella.exe instead of in game, so the other player never hears it |
| Lip sync | Enabled | a lip file for every line. *Lazy* saves 0.2 to 0.3 s, but makes none for the first sentence, which is half of a short answer |
| TTS / STT | Piper / Moonshine (CPU) | leaves the GPU to the game and the model |

The Mantella web UI is at http://localhost:4999/ui while the game runs. You
can change anything except Fast Response Mode. Don't write a `%` into a prompt there: Mantella
saves it in a way that stops it from starting again. `qwen3:14b` was measured on 2026-12-23
and is not better: 88% of answers without a fault against 90 to 93%, with about twice
the graphics memory, and it repeats itself more.

Mantella.exe also gets two small fixes from the project (in `modlist\patches\mantella\coop_mantella`).
Mantella's window says `Co-op fix on: answers` and `Co-op fix on: chatter` when it starts.
- `chatter.py`: words that an NPC ignored are left out of the talk and of its memories. What
  happened in the game meanwhile, such as a fight or nightfall, still reaches the NPC with your
  next words. Only what is said aloud counts for the longest answer, and the model is asked again
  when it gives its note but no answer.
- `answers.py`: when a line can't be made, the conversation ends with a message. Before, no NPC
  spoke until Mantella was started again.

### Trying out a change

In the host's project, `tools\npc_playtest.py` plays 24 typed conversations with NPCs (a guard, a merchant, a
jarl, a child, two people at once, chatter, threats, a fight...) and scores every answer by
the same rules, so two settings can be compared:
```powershell
python -I tools\npc_playtest.py run mine --quick                    # about a minute; asks the model directly, without Mantella
python -I tools\npc_playtest.py run before --quick --settings old   # the settings until 2026-12-23
python -I tools\npc_playtest.py score before mine
python -I tools\npc_playtest.py show mine --faults
python -I tools\npc_playtest.py ears                                # which words does an NPC take as meant for it?
python -I tools\npc_playtest.py run other --quick --only fresh      # conversations that no prompt was tuned on
python -I tools\npc_playtest.py run more --quick --only talkers       # players who say several sentences in one go
```
The rules only find faults: no answer, chatter answered, an attack for no reason, out of role, too
long. An NPC that ignores chatter and says "Aye." to everything else gets 65%. So read the talks too (`show`).

Without `--quick` it starts private copies of Mantella.exe (own port, settings and memories;
your own are not touched, no sound, no microphone) and stops them when Skyrim starts. For honest
answer times add `--copies 1 --lips`. It says which of the project's fixes Mantella.exe runs with, and
stops if one is missing (`--no-fixes` runs it without them). `--settings FILE.json` tries other settings, and
`log --day 2026-12-22` counts what went wrong in a real session, without showing what was said.

## Networking

The mirror uses **TCP 10579**, next to Skyrim Together's 10578.
- **ZeroTier:** nothing to forward. The first time `host` runs, Windows
  Firewall asks about Python. Allow it on the same network type you allowed
  the Skyrim Together server on.
- **Port forward:** **TCP 10579** goes to the PC that hosts. **Start hosting** opens it.

The connection is authenticated with the Skyrim Together server password. It
is never sent over the network: both sides prove they know it with HMAC.
(**Join friend** and `--save` keep it in `.work\mantella_mirror.json` on the PC
that joins.) Each side only accepts the four slot files, and only writes them
inside Mantella's voice folder.

## Troubleshooting

- **The other player sees the subtitle but hears silence or the previous line:** the
  relays aren't connected (see the **AI voices** line in the Skyrim Co-op window; they retry every
  few seconds), or the firewall or port forward blocks 10579.
- **The NPC's lips move but there is no voice:** save, then load that
  save. Mantella's own Q&A says new voice files sometimes don't register on
  the first launch.
- **AI NPC voices are quiet next to the other game sound:** on 2026-12-10 in
  the Resting Pilgrim, Mantella's lines reached the speakers at a fifth to a
  third of the inn's other sound. The files are not the cause: Piper writes
  them at about -18 LUFS, and vanilla voice files are about -20. The game
  plays them as positional speech outside the dialogue menu. It probably also
  plays them 12 dB quieter whenever other speech overlaps (the engine's
  `fNonHighlightSpeechAtten`, default 12; not tested in game yet). Since
  2026-12-10 the host relay makes every new line louder before the game plays
  it: -12 LUFS behind a limiter, about +5 LU. Piper's lines already peak at
  full scale, so the limiter decides how far this can go. The other PC gets the
  same louder file. The relay window logs `louder ...` for each line.
  `host --voice-target 0` turns it off, and
  `python -I tools\mantella_mirror.py boost <in.wav> <out.wav>` shows what it
  does to one file. A relay that was already running keeps the old code:
  **Play** restarts a relay older than
  `mantella_mirror.py`. If voices are still hard to hear, turn Music and
  Effects down in Settings > Audio.
- **The first reply takes 15-30 s:** that is Ollama's first run after loading
  the model. The relay now sends one throwaway reply right after it loads the
  model (and again if Ollama dropped it), so start the relay before the game.
- **No NPC reply at all:** look at the Mantella.exe window on the PC of the
  player who talks, and run `python -I tools\mantella_mirror.py check`. Ollama must be running.
- **"Failed to connect to localhost port 4999" in the game:** Mantella.exe isn't running
  on this PC. If the voices are set up here, close the game and click **Play** again: it
  brings back a `Mantella.exe` that was set aside (by hand:
  `python -I tools\mantella_mirror.py backend`). If they aren't set up here, only the
  other player can start conversations.
- **Answers are slow on one PC:** run `python -I tools\mantella_mirror.py check --reply`
  there while the game runs. It must say `100% on the GPU`. Less means the graphics
  memory is full: lower the texture settings, or let the other PC host. **Send logs**
  includes how long each answer took.
- **Crash when a conversation starts:** Mantella's page has crash reports
  with Fuz Ro D'oh, which Alternate Perspective needs. Try a conversation in
  the Solo profile first.

## What has been tested

- **Tested on the host without the game:** Mantella.exe in integrated mode,
  driven by a script that sends exactly the game's HTTP requests (an
  11-line conversation with Lydia, two player inputs). Replies started in 0.7
  to 1.3 s. Every `.wav` and `.lip` arrived on the "friend" side byte for byte
  before the game would have played it.
- **Tested in game on the host (2026-12-10):** "I want to speak with you" on
  Matlara started a conversation. Every line played in game: a recording of the
  speakers matched Mantella's `.wav` files, and the host heard her. Mantella
  writes its voice files straight into `MO2\mods\Mantella` (config.ini's
  `skyrim_mod_folder`), not `overwrite`.
- **Voice loudness step, tested without the game (2026-12-10):** 16 Mantella
  lines went from a median of -18.1 to -13.2 LUFS (+3.1 to +6.5 LU on ffmpeg's
  EBU R128 meter). The highest true peak was -0.4 dBTP, where Piper's own
  files reach +0.3. The slowest line took 88 ms. A local host and join test
  showed the friend gets the same louder file. A line the game already holds
  open stays as written on the host, and the friend still gets the louder
  copy. Not heard in game yet.
- **Not tested yet, in a real two-player session:**
  1. that Skyrim Together's dialogue sync fires for Mantella's lines (it
     hooks the same `Actor::SpeakSound` that `Say()` uses, so it should);
  2. that the subtitle text Mantella injects reaches Skyrim Together's
     subtitle sync;
  3. that the friend hears the lines the host hears.
