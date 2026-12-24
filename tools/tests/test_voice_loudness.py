"""Offline test of what makes the AI voices loud enough: the profile's setting and the relay's loudness step (numpy).
Run: python -I tools/tests/test_voice_loudness.py"""
import configparser
import importlib.util
import io
import sys
import wave
from pathlib import Path

import numpy as np

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
FS = 22050


def script():
    spec = importlib.util.spec_from_file_location("mantella_mirror", ROOT / "tools/mantella_mirror.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def line(m, lufs: float, crest_db: float, seconds: float = 4.0) -> bytes:
    """Something like speech: noise in syllables, at this loudness, with single peaks so far above it."""
    rng = np.random.default_rng(7)
    t = np.arange(int(FS * seconds)) / FS
    x = np.convolve(rng.standard_normal(len(t)), np.ones(6) / 6, "same") * (0.25 + np.clip(np.sin(2 * np.pi * 4 * t), 0, 1))
    x *= 10 ** ((lufs - m.loudness(x, FS)) / 20)
    top = 10 ** ((lufs + crest_db) / 20)
    x = np.clip(x, -top, top)
    x[::FS // 3] = top
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(FS)
        w.writeframes(np.round(np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
    return out.getvalue()


def test_setting() -> None:
    """Without it the game plays the person you talk to 12 dB quieter while somebody nearer to the camera speaks."""
    profile = ROOT / "MO2/profiles/Coop"
    values = {}
    for name in ("Skyrim.ini", "SkyrimCustom.ini"):   # the game reads them in this order
        ini = configparser.ConfigParser(strict=False, interpolation=None, allow_no_value=True)
        if (profile / name).exists():
            ini.read_string((profile / name).read_text(encoding="utf-8-sig", errors="replace"))
        if ini.has_option("Audio", "fMaxHighlightRadius"):
            values[name] = float(ini["Audio"]["fMaxHighlightRadius"])
    assert values == {"Skyrim.ini": 600.0}, values


def test_step(m) -> None:
    quiet = line(m, -18.5, 18.2)
    new, before, after = m.boost_voice(quiet)
    assert abs(before + 18.5) < 0.7 and abs(after - m.VOICE_TARGET_LUFS) < 0.3, (before, after)
    with wave.open(io.BytesIO(new)) as w:
        pcm = np.frombuffer(w.readframes(w.getnframes()), "<i2")
        assert w.getframerate() == FS and len(pcm) == int(FS * 4.0)
    assert np.abs(pcm.astype(int)).max() == round(10 ** (m.VOICE_CEILING_DB / 20) * 32767)
    assert m.boost_voice(new) is None, "a line was raised twice"
    assert m.boost_voice(line(m, -16.3, 13)) is None, "a line that is right was changed"
    new, before, after = m.boost_voice(line(m, -11.0, 10.6))   # some lines of the children's voices
    assert abs(before + 11) < 0.7 and abs(after - m.VOICE_TARGET_LUFS) < 0.3, "a line that is too loud is turned down"
    assert m.boost_voice(new) is None
    assert m.boost_voice(b"no sound file") is None


def main() -> int:
    m = script()
    # between the game's own voice files (about -20) and what only made up for the game's 12 dB (-12)
    assert -18 <= m.VOICE_TARGET_LUFS <= -14, m.VOICE_TARGET_LUFS
    test_setting()
    test_step(m)
    print("all passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
