# Mantella: AI NPC conversations in co-op

Mantella lets you talk to NPCs by voice and they answer with generated
dialogue and generated voices. A PC with the voices set up runs its own: the
language model on its graphics card through Ollama, and Mantella.exe, which makes
the voices. The makers' PC (RTX 4090) is set up. For any other, see
[Setting up the voices](#setting-up-the-voices).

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
- Ollama, if this PC has the voices set up. Mantella.exe starts with the game, and the
  Skyrim Co-op window closes it after the game, once the NPC's memories are saved.
- The voice relay (`tools\mantella_mirror.py`), in its own black window: `host` on the PC that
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

## Setting up the voices

It needs an NVIDIA graphics card with 16 GB and a one-time setup: the button **Set up AI
voices** in the Skyrim Co-op window does it. By hand it is Ollama, then
```powershell
python -I tools\mantella_mirror.py setup-host --pull    # downloads the model, then writes Mantella's config.ini
python -I tools\mantella_mirror.py check --reply        # must end with "all good" and "100% on the GPU"
```
From then on the player at that PC can talk to NPCs too, whoever hosts. Both PCs need this version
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
- **Conversations work only near the NPC**, and walking away ends them: see
  [How close you must be](#how-close-you-must-be).
- The mic is **on during a conversation** (no push-to-talk, by choice) and off
  otherwise. The NPC hears everything you say, chat with the other player included. It
  stays silent when the words are clearly about your world, see
  [What an NPC answers](#what-an-npc-answers). To talk privately, walk away or end the
  conversation first.
- It only syncs for NPCs **your client owns**: normally the player who enters an
  area first. If the other player hears nothing for one NPC, both leave, and the
  one who wants to talk goes back in first.
- Turned off on purpose: actions that hand items over (`Inventory`) or move
  NPCs around (`MoveTo`, `Follow`, `TravelTo`...). They desync in co-op. Still on:
  Attack, Barter, Flee, Stand Down, End Conversation.

## How close you must be

| | Distance |
|---|---|
| Start a conversation, or add someone to it | within **8 m** |
| Keep talking | up to **12 m**, so a few steps back don't cut it off |
| Out of range for 4 seconds, through a door, or fast travel | it **ends by itself** |

- You see *"You walked away from the conversation."*, then *"Conversation ended."* It ends
  the same way as with Mantella's End spell: the NPC keeps the memory of what was said.
- In a **group**, only those who are too far away leave. The others go on.
- Starting from too far shows *"... is too far away to talk to."*, and nobody else nearby
  answers instead.
- **The mic closes when the conversation ends.** What you say after that reaches no NPC, and
  nothing you said while walking off turns up in the next conversation.
- **It also closes when the game is gone.** If the game closes or crashes, the conversation
  ends within a second, and the NPC still remembers it. If you load a save from before the
  conversation, the mic closes within about a minute, or at once when you talk to somebody.
- After a conversation Mantella writes down what the NPC remembers, which takes some seconds.
  Cast the spell on somebody in that time and you see *"One moment: the last conversation is
  still being saved."* Yours then starts by itself.
- **Take your time to answer.** Each half minute of silence the game tells Mantella again
  what is around you. The NPC still hears what happened meanwhile, not only who walked past.
- To change the distance: in the game's Mod Configuration menu, **Mantella > General >
  Trigger Distance**. That is the start distance in meters, and a conversation lasts until one
  and a half times as far. Mantella's own default of 20 means 8 here, so for 20 m choose 19
  or 21.
- **The other player** hears and reads an NPC's Mantella lines as any other NPC speech, only
  near that NPC. Skyrim Together sends them only to players in the same interior, or within
  about two map cells outdoors. Then the game's own limits apply: subtitles up to about 18 m,
  and the voice fades with distance and is silent at about 42 m. Subtitles outside the
  dialogue menu also need **General Subtitles** on in the game's settings.

How it works: Mantella has no setting for this and never looks at the distance once a
conversation runs. The **Co-op Mantella Range** mod (made for this setup) looks once a
second, and the Mantella spell goes through it first. Mantella.exe also gets a small fix
(`modlist\patches\mantella`): it used to finish waiting for your words before it handled
"end the conversation", and it never closed the mic.
Mantella's window says `Co-op fix on: proximity` when it starts.

Mantella.exe keeps running when the game closes, and the next game would use it again as it
is, without what an update changed. So **Play** closes one that is left over, and so does the
Skyrim Co-op window after the game (`mantella_mirror.py backend`, log in
`.work\after-game.log`). If the NPC's memories are still being saved, Play waits for that, up to
2 minutes, and the window says so. If Mantella never gets done, it is closed all the same, and
the log says that the NPC may not remember that conversation.

## What an NPC answers

- **Two or three short sentences**, six to nine seconds. You can always talk over them.
- **Nothing, when you talk to the other player about your world:** games, screens,
  Discord, phones, work. The NPC also forgets those words, so they don't turn up later.
  Words that fit into Skyrim too often still get an answer: "The house is so cold tonight", and more than half of what
  you two say about the game itself ("Do you have any arrows left?").
- **No answer, although you meant the NPC?** Say it once more, or begin with the NPC's name ("Hulda, ..."). The name always works.
- **A follower** also answers "Wait for me here" and "Let's go to Morthal". Other NPCs take that for talk with your friend.
- **Nothing, or a word or two**, to an "uh" or half a sentence.
- **No attack over an insult.** An NPC attacks only when you hit it or plainly threaten its
  life. One guard who attacks turns the whole town on you.
- NPCs know the nine holds, the war and where the Greybeards live, and say so when they
  don't know something. They also know the people of their own town: who is related to whom, who works where and who drinks too much.
  About people from elsewhere they still get small things wrong.
- Before the dragon comes, people in **Helgen** don't know about it. Mantella's own life
  stories had them mourn the dead on your first morning.
- Leaving works by walking away or with "goodbye". To each other, say "bye": "Okay, bye Sam, see you
  tomorrow" usually doesn't end the NPC's conversation. "Goodbye" and a bare "Bye!" do end it, unless they
  come within a minute after words that the NPC ignored. If the NPC doesn't react to your goodbye, say it
  once more after a few seconds: the second one always ends the conversation.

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

**If you use Mantella in another Skyrim on this PC too:** both use this one `config.ini`. `setup-host`
replaces its settings once the language model is there, and keeps the file from before as
`config.ini.before-coop`. To get yours back, delete `config.ini`, give that file its name, and delete
`data\Skyrim\character_overrides\coop_helgen.json`. Then the co-op's Mantella has your settings too, until
you set up the voices again.

| Setting | Value | Why |
|---|---|---|
| LLM service | `http://127.0.0.1:11434/v1` (Ollama) | runs on this PC's graphics card, no API key, no cost |
| Model | `mantella-qwen3.5-9b` | `qwen3.5:9b` with a 16K context: 6.1 GB VRAM (8K: 5.8 GB). With 8K, two people with long life stories lose their memories. With Ollama's default 256K context it took 14.6 GB |
| `llm_params` | `reasoning_effort: none` | with "thinking" on, it took 48 s and returned nothing. Off: first word in 0.1 s |
| | `temperature: 0.4`, `presence_penalty: 0.5` | the model's own values (1 and 1.5) make it wander off and invent more |
| | `stop` | only matters if you have changed the project's prompt of before 2026-12-23 and so keep it: ends an answer whose first note says that the words were not for the NPC |
| Prompts | the project's own | what an NPC is told: see the comments at `PROMPT_SINGLE` in `tools\mantella_mirror.py` |
| Max sentences per reply | 8, and 10 in a group | only a limit for runaways: the prompt and `spoken.py` keep answers short |
| Speech indicators | empty | with Mantella's default, an NPC who quotes you says only the quoted words |
| Character file | `coop_helgen.json` | Helgen's people before the dragon, in `Documents\My Games\Mantella\data\Skyrim\character_overrides` |
| **Fast Response Mode** | **off** | **must stay off.** It plays the first line from Mantella.exe instead of in game, so the other player never hears it |
| Lip sync | Enabled | a lip file for every line. *Lazy* saves 0.2 to 0.3 s, but makes none for the first sentence, which is half of a short answer |
| TTS / STT | Piper / Moonshine (CPU) | leaves the GPU to the game and the model. The larger Moonshine model (269 MB) downloads by itself at the first **Play** into `.work\hearing`; Mantella uses its small one until then |

The Mantella web UI is at http://localhost:4999/ui while the game runs. You
can change anything except Fast Response Mode. A `%` in a prompt is simply a `%` there (until
December 2026 it stopped Mantella from starting again). `qwen3:14b` was measured on 2026-12-23
and is not better: 88% of answers without a fault against 90 to 93%, with about twice
the graphics memory, and it repeats itself more. The same day `gemma4:e4b`, `bonsai-2:9b`, `ministral-3:8b`,
`granite4.2:8b` and `lfm2.5:8b` were tried with the same prompts, and `mantella-qwen3.5-9b` stayed the best.

Mantella.exe also gets some small fixes from the project (in `modlist\patches\mantella\coop_mantella`), among them:
- `chatter.py`: before each answer the model is asked in one word whom your words are for, which takes 0.1
  to 0.4 seconds. Talk with your friend gets no answer and is left out of the talk and of the NPC's
  memories. In doubt the NPC answers. Your words are always for the NPC when you call the NPC by name or say "my
  friend", and nearly always when you say the same again. What happened in the game meanwhile, such as a fight or nightfall, still
  reaches the NPC with your next words. A prompt of your own that begins every answer with "a note in
  brackets", as the project's did until 2026-12-23, still works the old way.
- `spoken.py`: an NPC who says "Chain Lightning: stand back" is heard to the end. Before, Mantella threw such a sentence away.
  So is a last sentence that trails off ("bad for one's health...").
  An answer to you ends with the sentence that reaches 28 words (34 from several NPCs).
- `answers.py`: when a line can't be made, the conversation ends with a message. Before, no NPC
  spoke until Mantella was started again.
- `goodbye.py`: when there is more in a sentence than "bye", the model is asked first whom it is for. That
  takes about 0.2 seconds, and 2 at most. The word "goodbye" ends the conversation without that question,
  unless you spoke to each other within the last minute. In doubt it ends, and always when you say goodbye
  again, or with the NPC's name next to it ("Good luck, Jon. Bye."). After "Okay, bye Sam. What is there to eat?" the
  NPC answers the question. Other words for the NPC in the same breath as a goodbye to a friend are lost.
- `hearing.py`: NPCs understand you with the larger speech recognition model, which is told the names of the people
  and places around you, and a short pause in the middle of a sentence no longer cuts you off. For that it waits
  0.55 to 1.2 seconds after your last word instead of 0.25, longest when a sentence sounds unfinished: answers come
  about 0.3 seconds later than before. Friends who talk softly in the background don't hold it up. If the model
  gets damaged, the next **Play** repairs it. With Whisper or another language on Mantella's page all of this is off.
- `settings.py`: a `%` in `config.ini` no longer stops Mantella. It also starts again with a file that an
  older version broke.
- `voices.py`: boys and girls have voices of their own, ghosts are clear voices with an echo, and everybody else
  speaks with the voice of their type, or the most similar one. **Play** downloads the voice for children (79 MB,
  into `.work\voices`) once, in the background. Until then they have a makeshift one.
- `names.py`: Piper gets some names, such as Jarl, Ysgramor or Khajiit, in a spelling that sounds the way the
  game's actors say them. The subtitles keep the right one.
- `neighbors.py`: the prompt gets the people of the NPC's town after the life story, with work and family. Mantella's life stories
  leave out many of them, and the NPC then made something up. `neighbors.json` comes from the game's own files, corrected where
  they are wrong, and has no secrets in it. An NPC's memories always come first: without enough room for both, the list
  is cut to the closest thirty people, or stays out.

Mantella's window says `Co-op fix on: ...` for each of them when it starts.

### Trying out a change

Only on the makers' PC, and not in a release: `python -I tools\npc_neighbors.py --show Riverwood` lists what people in a town know about
each other (without `--show` it writes `neighbors.json`), and `tools\npc_playtest.py` plays 24 typed conversations with NPCs (a guard, a merchant, a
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
python -I tools\npc_playtest.py run bye --quick --only goodbyes       # goodbyes to each other and to the NPC
python -I tools\npc_playtest.py run new --quick --only trial          # 21 newer ones to try prompts on; held, last and end: 79 more to judge with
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
- **AI NPC voices are quiet next to the other game sound:** solved on 2026-12-23. While anybody speaks within
  3.6 m of the camera, the game plays everybody farther away 12 dB quieter, except in its own dialogue menu.
  In third person even an NPC 2 m in front of you is farther from the camera than that. The profile's `Skyrim.ini` now
  has `[Audio] fMaxHighlightRadius=600.0` (8.6 m; it was 250). Measured in the Bannered Mare with somebody
  nearer talking: before, the line was 3 dB under the rest of the inn, now it is 8 dB over it. Each PC
  mixes its own sound, so both need the line; the release brings it. If the background talk gets too messy,
  450 is a middle way.
  The host relay also brings each new line to the same loudness before the game plays it: -16 LUFS, behind a limiter,
  about 4 dB over the game's own voice files, because the menu's way of lowering all other sound isn't there for these
  lines. The other PC gets the same file. The relay window logs `louder ...` or `softer ...` for each line. `host --voice-target 0`
  turns it off, and `python -I tools\mantella_mirror.py boost <in.wav> <out.wav>` shows what it does to one file. A
  relay that was already running keeps the old code: **Play** restarts a relay older than `mantella_mirror.py`.
- **The first reply takes 15-30 s:** that is Ollama's first run after loading
  the model. The relay now sends one throwaway reply right after it loads the
  model (and again if Ollama dropped it), so start the relay before the game.
- **The NPC stops for 5 seconds in the middle of a talk**, and Mantella's log says `Synthesis timed
  out ... Restarting Piper` or `Voice model loading timed out`: fixed since 2026-12-23. Mantella didn't read what Piper,
  the voice program, writes: after about 16 lines Piper stood still until Mantella restarted it, and without
  those restarts a voice change after about 130 lines would have hung too. A small fix inside Mantella.exe
  (`modlist\patches\mantella\coop_mantella\voice.py`) reads it. Mantella's window says `Co-op fix on: voice` once it has
  started; `NOT on` means that a Mantella update changed that part. A line that takes over 5 seconds
  because the PC is very busy still gives the first message, but not every 16 lines. The same fix makes
  Mantella wait until Piper has closed a line's sound file. Without that, now and then a line was lost, and if it
  was the last one of a reply, the NPC never answered again. The makers can undo the fix: remove its line from
  the `mantella` recipe's `patches` in `modlist\install.json` and run `python -I tools\skymod.py build`.
- **No NPC reply at all:** look at the Mantella.exe window on the PC of the
  player who talks, and run `python -I tools\mantella_mirror.py check`. Ollama must be running.
- **"The AI voices weren't running. Starting them again, give them half a minute.":** Mantella.exe had crashed. The usual cause is
  the sound card's own software (Nahimic), which now and then takes it down in its first two seconds. The game looks after
  it when you load a save and after each conversation, and starts it again up to three times. If it then says "The AI voices don't start",
  close the game and click **Play** again.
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
  with Fuz Ro D'oh, which Alternate Perspective needs. Click **Send logs** and tell the
  makers.

## What has been tested

"The host" is the makers' PC here, and "the friend" the other one.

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
- **The voice fix, tested without the game (2026-12-23)**, in private copies of the real Mantella.exe:
  the 198 lines of a real session, then a voice change. As it was: a restart every 13 to 16 lines. With the fix: none, and
  the voice change took 0.7 s. With the walk-away fix also on, a typed conversation with two NPCs had no time-outs,
  the right voice for each, and lip files. Sound files that were kept open on purpose: as it was, every one of those
  lines was lost; with the fix, none.
- **Voice loudness step, tested without the game (2026-12-10):** 16 Mantella
  lines went from a median of -18.1 to -13.2 LUFS (+3.1 to +6.5 LU on ffmpeg's
  EBU R128 meter). The highest true peak was -0.4 dBTP, where Piper's own
  files reach +0.3. The slowest line took 88 ms. A local host and join test
  showed the friend gets the same louder file. A line the game already holds
  open stays as written on the host, and the friend still gets the louder
  copy. Not heard in game yet.
- **Conversations only near the NPC (2026-12-23):**
  - Tested without the game: the scripts in a pretend game (start distance, a few
    steps back, walking away, another place, a group, a refused cast with somebody
    else near, a cast while the last conversation is being saved, what happens around
    you while you are silent), and the fix to
    Mantella.exe against stand-ins for its parts.
  - Tested with the real Mantella.exe, on separate copies, with typed words instead
    of the mic: the fix loads, a conversation ends at once also while the NPC is
    talking, a second "end" is ignored, the NPC's memory is saved once, the next
    conversation works, and a game that crashes while the NPC thinks ends the
    conversation with its memory saved.
  - The same with a pretend microphone that plays a recorded sentence (the real one is
    blocked in the test). While the NPC waits for your words: "end" is answered in
    about 3 seconds, memory included, and the mic closes. It also closes when the game
    is gone, and a new conversation starts at once and hears you. The Mantella without
    the fix showed the old faults in the same test.
  - Tested with stand-in programs: closing a leftover Mantella.exe, but not a
    separate copy of it, and not while a game runs.
  - Not tested yet: all of it in the game, with a real microphone.
- **The Mantella spell and the other player** (read in Skyrim Together's source, not
  seen in the game): Skyrim Together repeats a player's spell on the other PC, and
  Mantella's own script would start a conversation there too. If both PCs run the voices,
  a second Mantella would answer. The spell now counts only on the PC of the player who
  casts it. The same goes for Mantella's *End Conversation* and *Remove NPC* spells, which
  could have ended the other player's own conversation.
- **Not tested yet, in a real two-player session:**
  1. that Skyrim Together's dialogue sync fires for Mantella's lines (it
     hooks the same `Actor::SpeakSound` that `Say()` uses, so it should);
  2. that the subtitle text Mantella injects reaches Skyrim Together's
     subtitle sync;
  3. that the friend hears the lines the host hears.
