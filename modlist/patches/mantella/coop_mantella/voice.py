"""No 5 second pauses in what NPCs say. Written for Mantella 0.14.

Mantella talks to Piper, the program that makes the voices, through three pipes, and it neglected two of them:
- It never read Piper's log. After 14 to 17 spoken lines that pipe was full, and Piper stood still in the middle of a
  line until Mantella gave up after 5 seconds and restarted it. Now a thread reads the log and drops it.
- It put all that Piper prints, 3 entries per line, in a queue that it only reads when the voice changes, 100 entries a
  second and for 5 seconds at most. After about 130 lines in one voice the next voice came 5 seconds late, with a restart.
  Now only the one message it looks for there goes in.
"""
import contextlib
import os
import threading

from src.tts import piper

LOADED = "Model loaded"   # what Mantella waits for after it asks for another voice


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


def apply() -> None:
    run, _ = piper.Piper._run_piper, piper.enqueue_output   # an update that renamed one of them: change nothing

    def run_piper(self):
        run(self)
        if self.process.stderr:
            threading.Thread(target=drop, args=(self.process.stderr,), daemon=True).start()

    piper.Piper._run_piper = run_piper
    piper.enqueue_output = enqueue_output
