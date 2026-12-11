# Mantella: AI NPC conversations in co-op

Mantella lets you talk to NPCs by voice and they answer with generated
dialogue and generated voices. In this setup **the host's PC does all the
work**: the language model runs on the host's RTX 4090 through Ollama, and
Mantella.exe makes the voices there. The friend's PC runs no AI. It receives
each voiced line from the host, so **both players hear the same NPC say the
same thing**, with subtitles and lip sync.

## How it works

```
 HOST PC (4090)                                              FRIEND PC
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
  Troubleshooting) and copies it to the friend's PC about 0.1 s after Mantella
  writes it. The game starts a line 0.5 s or more after the file appears, so
  the host's game plays the louder file, and the friend's game finds the same
  audio at that path.

## Every session

**Host:**
1. Ollama is running (tray icon; it starts with Windows).
2. `pwsh -File tools\start-server.ps1`, as usual. Besides the Skyrim Together
   server, it now opens a second window, the voice relay
   (`python -I tools\mantella_mirror.py host`). The relay prints your
   addresses, loads the model onto the GPU, keeps it warm, and logs every line
   it sends. Leave it open. **Ctrl+C** in it stops it and frees the VRAM. If
   that window closes at once, the relay is already running, or port 10579 is taken.
3. Start the game from MO2 as usual. Mantella.exe starts by itself with the game.

**Friend** (one extra window), before connecting in game: click **AI voice relay**
in the Skyrim Co-op launcher (the first time it asks for the host's address), or
run in the kit folder:
```powershell
python -I tools\mantella_mirror.py join 10.147.x.x --save
```
Use the host's address (the one you connect to in Skyrim Together) and type
the Skyrim Together server password when asked. `--save` remembers both, so
later sessions are just `python -I tools\mantella_mirror.py join`. Leave the
window open. It shows `got ...` for every line. The first run renames the
friend's own `Mantella.exe` to `Mantella.exe.mohidden` on purpose: only the
host runs the backend. That file is outside the co-op fingerprint.

## Talking to NPCs

- **Only the party leader (the host) starts Mantella conversations.** Cast the
  Mantella spell on an NPC, or pick *"I want to speak with you"* in vanilla
  dialogue. Speak into your mic. The NPC answers out loud for both of you.
- The friend talks to the host over Discord, and the host relays. Mantella
  listens only to the host's microphone.
- The mic is **always on** during a conversation (no push-to-talk, by choice).
  The NPC hears everything the host says, chat with the friend included, and
  answers it. That is why some replies seem off-topic. To talk privately, end
  the conversation first.
- It only syncs for NPCs **your client owns** (normally the case when the
  leader enters an area first, which is already a house rule). If the friend
  hears nothing for one NPC, leave the cell and come back with the leader first.
- Turned off on purpose: actions that hand items over (`Inventory`) or move
  NPCs around (`MoveTo`, `Follow`, `TravelTo`...). They desync in co-op. Still on:
  Attack, Barter, Flee, Stand Down, End Conversation.

## Settings (host)

`python -I tools\mantella_mirror.py setup-host` wrote these values into
`Documents\My Games\Mantella\config.ini`. Re-run it any time to put them back.
`python -I tools\mantella_mirror.py check` checks everything.

| Setting | Value | Why |
|---|---|---|
| LLM service | `http://127.0.0.1:11434/v1` (Ollama) | runs on the 4090, no API key, no cost |
| Model | `mantella-qwen3.5-9b` | `qwen3.5:9b` with an 8K context: 5.4 GB VRAM. With Ollama's default 256K context it took 14.6 GB |
| `llm_params` | `reasoning_effort: none` | with "thinking" on, it took 48 s and returned nothing. Off: first word in 0.1 s |
| **Fast Response Mode** | **off** | **must stay off.** It plays the first line from Mantella.exe instead of in game, so the friend never hears it |
| Lip sync | Lazy | no lip file for the first sentence of each reply (saves ~0.3 s). Set *Enabled* for lip sync on every line |
| TTS / STT | Piper / Moonshine (CPU) | leaves the GPU to the game and the model |

The Mantella web UI is at http://localhost:4999/ui while the game runs. You
can change anything except Fast Response Mode. A bigger model gives better
lore (it once called Maramal "the steward"). Ollama already has `qwen3:14b`
(about 10 GB), which still fits next to the game's ~7 GB. Measure it first.

## Networking

The mirror uses **TCP 10579**, next to Skyrim Together's 10578.
- **ZeroTier:** nothing to forward. The first time `host` runs, Windows
  Firewall asks about Python. Allow it on the same network type you allowed
  the Skyrim Together server on.
- **Port forward:** also forward **TCP 10579** to the host PC.

The connection is authenticated with the Skyrim Together server password. It
is never sent over the network: both sides prove they know it with HMAC.
(`--save` keeps it in `.work\mantella_mirror.json` on the friend's PC.) The
friend's side only accepts the four slot files, and only writes them inside
Mantella's voice folder.

## Troubleshooting

- **Friend sees the subtitle but hears silence or the previous line:** the
  friend's `join` window isn't connected (it retries on its own every few
  seconds), or the firewall or port forward blocks 10579.
- **Host: the NPC's lips move but there is no voice:** save, then load that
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
  full scale, so the limiter decides how far this can go. The friend gets the
  same louder file. The relay window logs `louder ...` for each line.
  `host --voice-target 0` turns it off, and
  `python -I tools\mantella_mirror.py boost <in.wav> <out.wav>` shows what it
  does to one file. A relay that was already running keeps the old code:
  **Play** in the host launcher restarts a relay older than
  `mantella_mirror.py`. If voices are still hard to hear, turn Music and
  Effects down in Settings > Audio.
- **The first reply takes 15-30 s:** that is Ollama's first run after loading
  the model. The relay now sends one throwaway reply right after it loads the
  model (and again if Ollama dropped it), so start the relay before the game.
- **No NPC reply at all:** look at the Mantella.exe window on the host, and
  run `python -I tools\mantella_mirror.py check`. Ollama must be running.
- **The host's `host` window says "Mantella.exe is hidden":** the host must
  never run `join`. Rename `Mantella.exe.mohidden` back to `Mantella.exe` in
  `MO2\mods\Mantella\SKSE\Plugins\MantellaSoftware`.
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
