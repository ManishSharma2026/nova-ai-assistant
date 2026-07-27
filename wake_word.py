"""
wake_word.py — always-listening wake word for Nova, without the lag.

WHY THIS EXISTS
---------------
v1 ran full Whisper transcription on every 2.6-second audio chunk just to
find out whether you said "Nova". On CPU that is roughly 0.5-2s per chunk,
and Nova was *deaf for the entire duration of each transcription*. That is
the "weird lag": a real window, often over a second wide, where the wake
word simply could not be heard.

openWakeWord scores 80ms frames continuously at ~1% CPU. Nova is never deaf,
and Whisper now only runs on the actual command.

PRE-ROLL
--------
Detection fires at the *end* of the wake word, so saying "Nova what's my day"
in one breath would clip the command. We keep a rolling ~0.7s buffer and hand
it back so the recorder can prepend it. You can talk normally.

MODEL
-----
openWakeWord ships pretrained models; there is no "nova" among them, so the
default here is "hey_jarvis" — which, given what you are building, is fitting.
To get a real "Hey Nova", train a custom model (~1hr, free, Colab notebook in
the openWakeWord repo) and set NOVA_WAKE_MODEL to the .onnx path.

SETUP
-----
    pip install openwakeword
    python -c "import openwakeword.utils as u; u.download_models()"
"""

import os
import queue
import time
from collections import deque

import numpy as np
import sounddevice as sd

SAMPLE_RATE = 16000
FRAME = 1280                    # 80ms @ 16kHz — openWakeWord's native frame
CHANNELS = 1

WAKE_MODEL = os.getenv("NOVA_WAKE_MODEL", "hey_jarvis")
THRESHOLD = float(os.getenv("NOVA_WAKE_THRESHOLD", "0.5"))
REFRACTORY_SECONDS = 1.5        # ignore re-triggers right after a hit
PREROLL_SECONDS = 0.7

_model = None
_available = None


def is_available() -> bool:
    """True if openWakeWord is installed and its models loaded."""
    global _available

    if _available is None:
        try:
            _load_model()
            _available = True
        except Exception as e:
            print(f"⚠️  openWakeWord unavailable ({e}) — falling back to Whisper wake word.")
            _available = False

    return _available


def _load_model():
    global _model

    if _model is not None:
        return _model

    from openwakeword.model import Model
    import openwakeword

    # No-op if already downloaded.
    try:
        openwakeword.utils.download_models()
    except Exception:
        pass

    _model = Model(wakeword_models=[WAKE_MODEL], inference_framework="onnx")
    return _model


def wait_for_wake(threshold: float | None = None, verbose: bool = True):
    """
    Block until the wake word is heard.

    Returns the pre-roll audio (float32, 16kHz) captured just before and
    during the wake word, so the caller can prepend it to the command
    recording. Returns None if openWakeWord is not available.
    """
    if not is_available():
        return None

    model = _load_model()
    thr = THRESHOLD if threshold is None else threshold

    audio_q: queue.Queue = queue.Queue()
    preroll = deque(maxlen=int((PREROLL_SECONDS * SAMPLE_RATE) / FRAME))

    def callback(indata, frames, time_info, status):
        audio_q.put(indata.copy())

    model.reset()
    last_trigger = 0.0

    if verbose:
        print(f"👂 Listening for wake word ({WAKE_MODEL})...")

    with sd.InputStream(
        samplerate=SAMPLE_RATE,
        channels=CHANNELS,
        dtype="int16",
        blocksize=FRAME,
        callback=callback,
    ):
        while True:
            try:
                block = audio_q.get(timeout=1.0)
            except queue.Empty:
                continue

            frame = block.flatten()
            preroll.append(frame)

            try:
                scores = model.predict(frame)
            except Exception as e:
                print(f"⚠️  Wake word predict error: {e}")
                continue

            best = max(scores.values()) if scores else 0.0
            now = time.time()

            if best >= thr and (now - last_trigger) > REFRACTORY_SECONDS:
                last_trigger = now
                model.reset()

                if verbose:
                    print(f"✅ Wake word detected ({best:.2f})")

                if not preroll:
                    return np.array([], dtype=np.float32)

                buffered = np.concatenate(list(preroll)).astype(np.float32)
                return buffered / 32768.0     # int16 -> float32 [-1, 1]


if __name__ == "__main__":
    # Quick mic test:  python wake_word.py
    print("Say the wake word. Ctrl-C to stop.\n")
    try:
        while True:
            audio = wait_for_wake()
            if audio is None:
                print("openWakeWord not installed — run: pip install openwakeword")
                break
            print(f"   (pre-roll captured: {len(audio)/SAMPLE_RATE:.2f}s)\n")
    except KeyboardInterrupt:
        print("\nStopped.")
