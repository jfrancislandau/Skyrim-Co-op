"""No 5 second pauses in what NPCs say, and no reply that never comes. Written for Mantella 0.14.

Mantella talks to Piper, the program that makes the voices, through three pipes and a sound file. Three things went wrong:
- It never read Piper's log. After 14 to 17 spoken lines that pipe was full, and Piper stood still in the middle of a
  line until Mantella gave up after 5 seconds and restarted it. Now a thread reads the log and drops it.
- It put all that Piper prints, 3 entries per line, in a queue that it only reads when the voice changes, 100 entries a
  second and for 5 seconds at most. After about 130 lines in one voice the next voice came 5 seconds late, with a restart.
  Now only the one message it looks for there goes in.
- It renamed the sound file as soon as there was sound in it. If Piper hadn't closed the file yet, Windows refused, and
  the line was lost. If it was the last one of a reply, the NPC never answered again. Now each line waits until its file is
  closed. If Piper keeps it open for 5 seconds, Piper is restarted and says the line again.
"""
import contextlib
import logging
import os
import threading
import time

from src.tts import piper

LOADED = "Model loaded"   # what Mantella waits for after it asks for another voice
WAIT = 5   # seconds, as long as Mantella itself waits for Piper


def drop(pipe) -> None:
    with contextlib.suppress(OSError, ValueError):
        while os.read(pipe.fileno(), 65536):
            pass


def enqueue_output(out, queue, stop_flag) -> None:
    for line in iter(out.readline, ""):
        if LOADED in line:
            queue.put(line)
        if stop_flag():
            break
    out.close()


def allowed(change, *files) -> bool:
    """Do it as soon as Windows allows it, which is when no program has the file open. False if that takes too long."""
    end = time.monotonic() + WAIT
    while True:
        try:
            change(*files)
            return True
        except FileNotFoundError:
            return True
        except PermissionError:
            if time.monotonic() > end:
                return False
            time.sleep(0.01)


def apply() -> None:
    # An update that renamed one of these: change nothing
    run, speak, _ = piper.Piper._run_piper, piper.Piper.tts_synthesize, piper.enqueue_output
    _ = piper.Piper._restart_piper, piper.Piper.change_voice, piper.TTSServiceFailure

    def run_piper(self):
        run(self)
        if self.process.stderr:
            threading.Thread(target=drop, args=(self.process.stderr,), daemon=True).start()

    def tts_synthesize(self, line, file, *options):
        for _ in range(2):
            if allowed(os.remove, file):   # what is left of an earlier line would pass for this one
                speak(self, line, file, *options)
                if allowed(os.rename, file, file):
                    return
            logging.getLogger("Mantella").warning(f'The sound file stayed open for "{line.strip()}". Restarting Piper...')
            self._restart_piper()
            self.change_voice(self._last_voice)
        raise piper.TTSServiceFailure(f"another program keeps {file} open")   # Mantella ends the talk with this message

    piper.Piper._run_piper = run_piper
    piper.Piper.tts_synthesize = tts_synthesize
    piper.enqueue_output = enqueue_output
