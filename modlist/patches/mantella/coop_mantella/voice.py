"""No 5 second pauses in what NPCs say, and no reply that never comes. Written for Mantella 0.14.

Mantella talks to Piper, the program that makes the voices, through three pipes and a sound file. Three things went wrong:
- It never read Piper's log. After 14 to 17 spoken lines that pipe was full, and Piper stood still in the middle of a
  line until Mantella gave up after 5 seconds and restarted it. Now a thread reads the log and drops it.
- It put all that Piper prints, 3 entries per line, in a queue that it only reads when the voice changes, 100 entries a
  second and for 5 seconds at most. After about 130 lines in one voice the next voice came 5 seconds late, with a restart.
  Now only the one message it looks for there goes in.
- It renamed the sound file as soon as there was sound in it. If Piper hadn't closed the file yet, Windows refused, and
  the line was lost. If it was the last one of a reply, the NPC never answered again. Now each line waits until its file is
  closed. If that takes 2 seconds, or Piper stops before it, Piper is restarted and says the line once more. If that fails
  too, Mantella ends the talk with a message.
"""
import contextlib
import ctypes
import logging
import os
import threading
import time
import wave
from ctypes import wintypes

from src.tts import piper

LOADED = "Model loaded"   # what Mantella waits for after it asks for another voice
WAIT = 2   # seconds. When there is sound in the file, all that Piper still has to do is to close it
DELETE, SHARE_ALL, OPEN_EXISTING = 0x10000, 7, 3
kernel = ctypes.WinDLL("kernel32", use_last_error=True)
kernel.CreateFileW.argtypes = wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE
kernel.CreateFileW.restype = wintypes.HANDLE
kernel.CloseHandle.argtypes = wintypes.HANDLE,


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


def open_to_rename(file) -> None:
    """What Windows does first when a file is renamed: refused while a program has it open. Renaming it to its own name asks the
    same, but the game starts Mantella inside Mod Organizer, which always answers that such a file exists already."""
    handle = kernel.CreateFileW(str(file), DELETE, SHARE_ALL, None, OPEN_EXISTING, 0, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    kernel.CloseHandle(handle)


def whole(file) -> bool:
    """Piper first writes how long the sound is. If it was stopped before the end, there is less in the file."""
    with wave.open(file) as w:
        return len(w.readframes(w.getnframes())) == w.getnframes() * w.getnchannels() * w.getsampwidth()


def apply() -> None:
    # An update that renamed one of these: change nothing
    run, speak, _ = piper.Piper._run_piper, piper.Piper.tts_synthesize, piper.enqueue_output
    _ = piper.Piper._restart_piper, piper.Piper.change_voice, piper.TTSServiceFailure

    def run_piper(self):
        run(self)
        if self.process.stderr:
            threading.Thread(target=drop, args=(self.process.stderr,), daemon=True).start()

    def tts_synthesize(self, line, file, *options):
        voice = None
        for _ in range(2):
            # What is left of an earlier line would pass for this one. Piper can't be the one that has it open: see below
            if not allowed(os.remove, file):
                break
            if self.process.poll() is not None:   # Piper was stopped since the last line
                voice = self._last_voice
                self._restart_piper()
            if voice:
                self.change_voice(voice)
            speak(self, line, file, *options)
            if allowed(open_to_rename, file) and whole(file):
                return
            logging.getLogger("Mantella").warning(f'Piper did not finish the sound file for "{line.strip()}". Restarting Piper...')
            voice, self._last_voice = self._last_voice, ""   # the new Piper has no voice yet: the next line, this or another, loads it
            self._restart_piper()
        raise piper.TTSServiceFailure("Mantella's sound file out.wav stays open in another program")   # it ends the talk with this

    piper.Piper._run_piper = run_piper
    piper.Piper.tts_synthesize = tts_synthesize
    piper.enqueue_output = enqueue_output
