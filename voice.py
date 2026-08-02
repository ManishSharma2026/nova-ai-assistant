"""
voice.py — Nova's speaking voice.

Replaces Coqui VITS with Kokoro-82M:

  · ~5x faster than real time on Apple Silicon CPU, no GPU needed
  · Apache 2.0 (Coqui's CPML is non-commercial only)
  · 82M params vs Coqui's several hundred — less RAM held permanently

VOICE BLENDING
Kokoro ships each voice as a tensor. Averaging two tensors gives a voice
between them, which is how you get something closer to JARVIS than any
single stock voice: a British male base with a second voice mixed in to
shift the timbre.

    NOVA_VOICE="bm_george"                 single
    NOVA_VOICE="bm_george+bm_lewis"        even blend
    NOVA_VOICE="bm_george:0.7+am_michael:0.3"   weighted

British male voices are the obvious starting point: bm_george, bm_lewis.

FALLBACK
If Kokoro is not installed, this falls back to the existing Coqui setup and
then to macOS `say`, so Nova always has a voice even on a fresh machine.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys

SAMPLE_RATE = 24000            # Kokoro's native rate
# American lead with British edges — sharper and less formal than the
# full-British blends, which tip into stuffy over a long day.
VOICE_SPEC = os.getenv("NOVA_VOICE", "am_michael:0.6+bm_george:0.4")

# 1.0 sounds hurried. A measured assistant speaks a little under normal pace —
# this is most of the difference between "phone assistant" and "considered".
SPEED = float(os.getenv("NOVA_VOICE_SPEED", "1.0"))
LANG = os.getenv("NOVA_VOICE_LANG", "b")   # 'a' American, 'b' British

# Seconds of silence after each mark. TTS given a whole paragraph runs the
# sentences together; synthesising per clause and inserting real gaps is what
# makes delivery sound deliberate rather than flat.
PAUSE = {
    ".": 0.30, "?": 0.34, "!": 0.32,
    ",": 0.13, ";": 0.20, ":": 0.20,
    "—": 0.18, "…": 0.36,
}
PAUSE_SCALE = float(os.getenv("NOVA_VOICE_PAUSE", "1.0"))

_pipeline = None
_voice = None
_backend = None

# ── cache ─────────────────────────────────────────────────────────────────
# An assistant repeats itself constantly: "Opened Chrome", "Added that task",
# "I could not reach the calendar". Synthesising those every time is wasted
# latency locally and wasted credits on a paid API. Cache by text+voice and
# most of a day's speech costs nothing after the first use.
CACHE_DIR = os.getenv("NOVA_VOICE_CACHE",
                      os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   ".voice_cache"))
CACHE_MAX = int(os.getenv("NOVA_VOICE_CACHE_MAX", "400"))


def _cache_path(text: str) -> str:
    import hashlib

    key = f"{_backend}|{VOICE_SPEC}|{SPEED}|{PAUSE_SCALE}|{text}"
    h = hashlib.sha1(key.encode()).hexdigest()[:20]
    return os.path.join(CACHE_DIR, f"{h}.wav")


def _cache_get(text: str):
    p = _cache_path(text)
    if not os.path.exists(p):
        return None
    try:
        import soundfile as sf

        data, _ = sf.read(p, dtype="float32")
        return data
    except Exception:
        return None


def _cache_put(text: str, audio, rate: int = SAMPLE_RATE) -> None:
    try:
        import soundfile as sf

        os.makedirs(CACHE_DIR, exist_ok=True)
        sf.write(_cache_path(text), audio, rate)

        files = sorted(
            (os.path.join(CACHE_DIR, f) for f in os.listdir(CACHE_DIR)
             if f.endswith(".wav")),
            key=os.path.getatime)
        for old in files[:-CACHE_MAX]:          # evict least recently used
            os.remove(old)
    except Exception:
        pass


# ── blending ──────────────────────────────────────────────────────────────

def _parse_spec(spec: str) -> list[tuple[str, float]]:
    """'bm_george:0.7+am_michael:0.3' -> [('bm_george',0.7), ('am_michael',0.3)]"""
    parts = []
    for chunk in spec.split("+"):
        chunk = chunk.strip()
        if not chunk:
            continue
        if ":" in chunk:
            name, w = chunk.rsplit(":", 1)
            try:
                parts.append((name.strip(), float(w)))
            except ValueError:
                parts.append((chunk, 1.0))
        else:
            parts.append((chunk, 1.0))

    total = sum(w for _, w in parts) or 1.0
    return [(n, w / total) for n, w in parts]      # normalise


def _build_voice(pipeline, spec: str):
    """
    Returns either a blended tensor or a plain voice name.

    NOTE: Kokoro's loader method name has moved between releases, so this
    tries the known ones rather than assuming. If none work we fall back to
    the first voice name, which always works — a slightly different timbre
    beats no speech.
    """
    parts = _parse_spec(spec)
    if len(parts) == 1:
        return parts[0][0]

    try:
        import torch

        loader = None
        for attr in ("load_single_voice", "load_voice"):
            if hasattr(pipeline, attr):
                loader = getattr(pipeline, attr)
                break
        if loader is None:
            print(f"⚠️  Kokoro voice loader not found — using {parts[0][0]} alone")
            return parts[0][0]

        stacked = None
        for name, weight in parts:
            t = loader(name)
            t = t * weight
            stacked = t if stacked is None else stacked + t

        print(f"🎙️  blended voice: {' + '.join(f'{n}×{w:.2f}' for n, w in parts)}")
        return stacked
    except Exception as e:
        print(f"⚠️  voice blend failed ({e}) — using {parts[0][0]}")
        return parts[0][0]


# ── backends ──────────────────────────────────────────────────────────────

def _init_elevenlabs() -> bool:
    """
    Best quality available, and it is not close. Free tier is 10k characters
    a month — roughly three Nova replies a day — so the cache above is doing
    real work here, not just saving latency.

        export ELEVENLABS_API_KEY=...
        export NOVA_EL_VOICE=...        voice id from the ElevenLabs library
    """
    global _backend
    if not os.getenv("ELEVENLABS_API_KEY"):
        return False
    try:
        import requests  # noqa: F401

        _backend = "elevenlabs"
        return True
    except Exception:
        return False


def _speak_elevenlabs(text: str):
    """Returns float32 audio at 24kHz, or None."""
    import io

    import numpy as np
    import requests
    import soundfile as sf

    voice_id = os.getenv("NOVA_EL_VOICE", "onwK4e9ZLuTAKqWW03F9")   # Daniel, British
    r = requests.post(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}",
        headers={"xi-api-key": os.getenv("ELEVENLABS_API_KEY", ""),
                 "Content-Type": "application/json"},
        json={
            "text": text,
            "model_id": os.getenv("NOVA_EL_MODEL", "eleven_turbo_v2_5"),
            "voice_settings": {
                "stability": float(os.getenv("NOVA_EL_STABILITY", "0.45")),
                "similarity_boost": 0.75,
                "style": float(os.getenv("NOVA_EL_STYLE", "0.15")),
                "use_speaker_boost": True,
            },
            "output_format": "mp3_44100_128",
        },
        timeout=30,
    )
    if r.status_code == 401:
        raise RuntimeError("ElevenLabs rejected the API key")
    if r.status_code == 429:
        raise RuntimeError("ElevenLabs quota exhausted for this month")
    r.raise_for_status()

    audio, rate = sf.read(io.BytesIO(r.content), dtype="float32")
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    if rate != SAMPLE_RATE:
        idx = np.linspace(0, len(audio) - 1, int(len(audio) * SAMPLE_RATE / rate))
        audio = np.interp(idx, np.arange(len(audio)), audio).astype("float32")
    return audio


def _init_kokoro() -> bool:
    global _pipeline, _voice, _backend
    try:
        from kokoro import KPipeline

        _pipeline = KPipeline(lang_code=LANG)
        _voice = _build_voice(_pipeline, VOICE_SPEC)
        _backend = "kokoro"
        return True
    except Exception as e:
        print(f"⚠️  Kokoro unavailable ({e})")
        return False


def _init_coqui() -> bool:
    global _pipeline, _voice, _backend
    try:
        from TTS.api import TTS

        _pipeline = TTS(model_name="tts_models/en/vctk/vits")
        try:
            _voice = _pipeline.speakers[0]
        except Exception:
            _voice = None
        _backend = "coqui"
        return True
    except Exception:
        return False


def init() -> str:
    global _backend
    if _backend:
        return _backend
    if _init_kokoro():
        return _backend
    if _init_coqui():
        print("🎙️  falling back to Coqui")
        return _backend
    _backend = "say" if sys.platform == "darwin" else "none"
    print(f"🎙️  falling back to {_backend}")
    return _backend


# ── speaking ──────────────────────────────────────────────────────────────

REPLACE = {
    "AI": "A.I.", "API": "A.P.I.", "SQL": "sequel", "UI": "U.I.", "UX": "U.X.",
    "JSON": "jason", "URL": "U.R.L.", "CPU": "C.P.U.", "GPU": "G.P.U.",
    "PL-300": "P.L. three hundred", "BI": "B.I.",
}


def clean(text: str) -> str:
    if not text:
        return ""
    for a, b in REPLACE.items():
        text = re.sub(rf"\b{re.escape(a)}\b", b, text)
    text = re.sub(r"https?://\S+", "link", text)
    text = re.sub(r"[*_`#]", "", text)          # markdown that would be read aloud
    return re.sub(r"\s+", " ", text).strip()


def segment(text: str) -> list[tuple[str, float]]:
    """
    Split into clauses, each paired with the pause that should follow it.

    Splitting on sentence ends alone is not enough — a long sentence with
    commas still comes out as one breathless run. Clauses are the unit that
    matches how someone actually speaks.
    """
    parts: list[tuple[str, float]] = []
    buf = ""
    for i, ch in enumerate(text):
        buf += ch
        if ch not in PAUSE:
            continue

        nxt = text[i + 1] if i + 1 < len(text) else ""

        # Never break inside a time, a decimal, or an abbreviation:
        #   9:41   3.5   A.M.   U.K.
        if ch == ":" and buf[:-1][-1:].isdigit() and nxt.isdigit():
            continue
        if ch == "." and nxt.isdigit():
            continue
        if ch == "." and re.search(r"\b[A-Z]\.$|\d\.$", buf):
            continue

        chunk = buf.strip()
        if chunk:
            parts.append((chunk, PAUSE[ch] * PAUSE_SCALE))
        buf = ""

    tail = buf.strip()
    if tail:
        parts.append((tail, 0.0))

    # Fold very short clauses into a neighbour — "Yes." alone gets a jarring
    # gap after it. Merge backwards where possible, forwards when it is the
    # first clause and so has nothing behind it.
    merged: list[tuple[str, float]] = []
    for chunk, gap in parts:
        if merged and len(chunk) < 14 and len(merged[-1][0]) < 44:
            prev, _ = merged.pop()
            merged.append((prev + " " + chunk, gap))
        else:
            merged.append((chunk, gap))

    if len(merged) > 1 and len(merged[0][0]) < 14:
        head, _ = merged.pop(0)
        nxt_chunk, nxt_gap = merged.pop(0)
        merged.insert(0, (head + " " + nxt_chunk, nxt_gap))

    return merged


def _peaking(audio, f0: float, gain_db: float, q: float):
    """RBJ peaking EQ biquad — boost or cut a band without touching the rest."""
    import numpy as np
    from scipy.signal import lfilter

    A = 10 ** (gain_db / 40)
    w0 = 2 * np.pi * f0 / SAMPLE_RATE
    alpha = np.sin(w0) / (2 * q)
    cw = np.cos(w0)
    b = [1 + alpha * A, -2 * cw, 1 - alpha * A]
    a = [1 + alpha / A, -2 * cw, 1 - alpha / A]
    return lfilter(b, a, audio).astype("float32")


def _compress(audio, thresh_db=-20.0, ratio=3.0, attack=0.005, release=0.10):
    """
    Gentle compression. Evens out the loud and quiet parts so the voice sits
    at a consistent level — a large part of why broadcast speech sounds
    'close' and produced rather than distant and uneven.
    """
    import numpy as np

    eps = 1e-9
    env = np.zeros_like(audio)
    a_att = np.exp(-1.0 / (SAMPLE_RATE * attack))
    a_rel = np.exp(-1.0 / (SAMPLE_RATE * release))

    prev = 0.0
    absx = np.abs(audio)
    for i in range(len(audio)):          # envelope follower
        x = absx[i]
        coef = a_att if x > prev else a_rel
        prev = coef * prev + (1 - coef) * x
        env[i] = prev

    env_db = 20 * np.log10(env + eps)
    over = np.maximum(0.0, env_db - thresh_db)
    gain_db = -over * (1 - 1 / ratio)
    return (audio * (10 ** (gain_db / 20))).astype("float32")


def _shape(audio):
    """
    The processing chain. This matters as much as the model — a broadcast
    voice sounds produced because of EQ and compression, not because the
    speaker has better vocal cords.

      high-pass    remove rumble the voice does not use
      presence     +3dB around 3kHz: clarity and intelligibility
      warmth       +2dB around 200Hz: body, so it is not thin
      de-ess       tame the harsh sibilance TTS tends to produce
      compress     even out level so it sits close and steady
      double       a faintly detuned copy — the 'system voice' quality
      room         one delayed reflection, suggesting speakers in a space
      fade         onset and decay, because nothing real starts instantly
    """
    import numpy as np

    n = len(audio)
    if n < 800:
        return audio

    audio = np.asarray(audio, dtype="float32")

    have_scipy = True
    try:
        from scipy.signal import butter, sosfilt

        # nothing useful in a voice below ~85Hz, and it muddies everything
        audio = sosfilt(butter(2, 85, "hp", fs=SAMPLE_RATE, output="sos"),
                        audio).astype("float32")
        if os.getenv("NOVA_V_COMPRESS", "1") == "1":
            audio = _compress(audio)
    except Exception:
        have_scipy = False

    # Faint doubled copy — one voice sounds like a person, two slightly
    # offset sound like a system. The delay is MODULATED: a fixed delay
    # creates comb filtering with peaks at regular intervals, one of which
    # landed on 7.2kHz and cancelled out the de-esser entirely.
    dbl = float(os.getenv("NOVA_V_DOUBLE", "0.18"))
    if dbl > 0:
        base = SAMPLE_RATE * 0.011
        idx = np.arange(n)
        wobble = np.sin(2 * np.pi * 0.7 * idx / SAMPLE_RATE) * SAMPLE_RATE * 0.0012
        src = np.clip(idx - base - wobble, 0, n - 1)
        audio = audio + np.interp(src, idx, audio).astype("float32") * dbl

    wet = float(os.getenv("NOVA_VOICE_ROOM", "0.14"))
    if wet > 0:
        # prime-ish spacing so the reflections do not reinforce each other
        for delay_ms, level in ((43, wet), (79, wet * 0.55), (127, wet * 0.28)):
            delay = int(SAMPLE_RATE * delay_ms / 1000)
            if delay < n:
                echo = np.zeros_like(audio)
                echo[delay:] = audio[:-delay] * level
                audio = audio + echo

    # EQ LAST, so it shapes what actually comes out rather than being undone
    # by the comb filtering the delays introduce.
    if have_scipy:
        try:
            audio = _peaking(audio, 3000, float(os.getenv("NOVA_V_PRESENCE", "3.0")), 0.9)
            audio = _peaking(audio, 200,  float(os.getenv("NOVA_V_WARMTH", "2.0")), 0.8)
            audio = _peaking(audio, 7200, -float(os.getenv("NOVA_V_DEESS", "4.0")), 1.8)
        except Exception:
            pass

    fade = int(SAMPLE_RATE * 0.012)
    if fade * 2 < n:
        audio[:fade] *= np.linspace(0, 1, fade)
        audio[-fade:] *= np.linspace(1, 0, fade)

    peak = float(np.max(np.abs(audio)) or 1.0)
    if peak > 0.001:
        audio = audio / peak * 0.94        # normalise, leave headroom
    return audio.astype("float32")


def _synth_kokoro(text: str):
    """
    Build the shaped waveform without playing it.

    Split out from speak() so the browser can have the same voice: the server
    renders exactly these samples to WAV instead of pushing them at the Mac's
    speakers. One code path, so the phone never sounds different to the laptop.
    """
    import random

    import numpy as np

    segs = segment(text)
    pieces = []
    for i, (chunk, gap) in enumerate(segs):
        # Humans slow down approaching a full stop and speed up
        # slightly mid-phrase. Identical speed on every clause is a
        # large part of what reads as robotic.
        ends_sentence = chunk.rstrip().endswith((".", "?", "!"))
        spd = SPEED * (0.97 if ends_sentence else 1.0)
        if i == 0:
            spd *= 1.01                      # openings run a touch quicker
        # Jitter tightened from ±1.5% to ±0.7%. The wider setting was audible
        # as the pace wandering between replies rather than reading as natural
        # variation — the effect it was meant to create.
        spd *= random.uniform(0.993, 1.007)

        for _, _, audio in _pipeline(chunk, voice=_voice, speed=spd):
            pieces.append(np.asarray(audio, dtype=np.float32))

        if gap > 0:
            jitter = gap * random.uniform(0.82, 1.22)
            pieces.append(np.zeros(int(SAMPLE_RATE * jitter), dtype=np.float32))

    if not pieces:
        return None
    return _shape(np.concatenate(pieces))


def _to_wav_bytes(audio, rate: int = SAMPLE_RATE) -> bytes:
    """float32 samples in [-1,1] -> 16-bit mono WAV, using only the stdlib."""
    import io
    import wave

    import numpy as np

    pcm = (np.clip(np.asarray(audio, dtype="float32"), -1.0, 1.0) * 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


def render_wav(text: str) -> bytes | None:
    """
    Return spoken `text` as WAV bytes, or None if no real TTS backend exists.

    Returning None rather than silence matters: it lets the browser fall back
    to its own speech synthesis instead of playing nothing and looking broken.
    """
    text = clean(text)
    if not text:
        return None

    # init() BEFORE any cache lookup — _cache_path hashes the backend name, so
    # checking first would hash an empty backend and miss every single time.
    if init() != "kokoro":
        return None                      # Coqui/`say` have no byte path here

    cached = _cache_get(text)            # float32 array, not bytes
    if cached is not None:
        return _to_wav_bytes(cached)

    try:
        out = _synth_kokoro(text)
        if out is None:
            return None
        _cache_put(text, out)            # nothing populated this before now
        return _to_wav_bytes(out)
    except Exception as e:
        print(f"⚠️  render_wav failed: {e}")
        return None


def speak(text: str, blocking: bool = True) -> bool:
    text = clean(text)
    if not text:
        return False

    backend = init()

    if backend == "kokoro":
        try:
            import sounddevice as sd

            out = _synth_kokoro(text)
            if out is None:
                return False

            sd.play(out, samplerate=SAMPLE_RATE)
            if blocking:
                sd.wait()
            return True
        except Exception as e:
            print(f"⚠️  Kokoro speak failed: {e}")

    if backend == "coqui":
        try:
            import numpy as np
            import sounddevice as sd

            audio = (_pipeline.tts(text=text, speaker=_voice) if _voice
                     else _pipeline.tts(text=text))
            rate = getattr(_pipeline.synthesizer, "output_sample_rate", 22050)
            sd.play(np.array(audio, dtype=np.float32), samplerate=rate)
            if blocking:
                sd.wait()
            return True
        except Exception as e:
            print(f"⚠️  Coqui speak failed: {e}")

    if sys.platform == "darwin":
        try:
            subprocess.run(["say", "-v", os.getenv("NOVA_SAY_VOICE", "Daniel"), text],
                           check=False)
            return True
        except Exception:
            pass
    return False


# Kokoro v1 stock voices. First letter: a=American, b=British.
# Second: f=female, m=male.
VOICES = {
    "british male":   ["bm_george", "bm_lewis", "bm_daniel", "bm_fable"],
    "british female": ["bf_emma", "bf_isabella", "bf_alice", "bf_lily"],
    "american male":  ["am_michael", "am_liam", "am_puck", "am_adam",
                       "am_echo", "am_eric", "am_fenrir", "am_onyx"],
    "american female": ["af_heart", "af_nova", "af_bella", "af_nicole",
                        "af_sarah", "af_sky", "af_aoede", "af_kore",
                        "af_alloy", "af_jessica", "af_river"],
}


def list_voices() -> list[str]:
    return [v for group in VOICES.values() for v in group]


# Curated blends worth actually comparing. Weighted so one voice leads and
# the other only shifts the timbre — even 50/50 blends tend to smear.
PRESETS: dict[str, tuple[str, str]] = {
    "jarvis":  ("bm_george+bm_lewis",
                "heavy British, formal — the current default"),
    "butler":  ("bm_daniel:0.7+bm_george:0.3",
                "British but lighter and less gravelly"),
    "fable":   ("bm_fable:0.75+bm_lewis:0.25",
                "lightest British male, younger"),
    "atlantic": ("am_michael:0.6+bm_george:0.4",
                 "American lead with British edges — neutral, sharp"),
    "warm":    ("am_liam:0.7+am_michael:0.3",
                "American, light and warm, least formal"),
    "nova":    ("af_nova:0.6+af_heart:0.4",
                "female, light and clear"),
}


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Test Nova's voice")
    ap.add_argument("text", nargs="*", default=["Cass online. All systems nominal."])
    ap.add_argument("--voice", help="e.g. bm_george+bm_lewis or bm_george:0.7+am_michael:0.3")
    ap.add_argument("--speed", type=float, help="0.85 slow and measured, 1.0 normal")
    ap.add_argument("--pause", type=float, help="pause multiplier, try 1.4 for more space")
    ap.add_argument("--room", type=float, help="reverb 0 to 0.3")
    ap.add_argument("--preset", help="jarvis | butler | fable | atlantic | warm | nova")
    ap.add_argument("--compare", action="store_true",
                    help="speak the same line through every preset")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--segments", action="store_true", help="show the clause split only")
    a = ap.parse_args()

    if a.list:
        print("PRESETS — use with --preset\n")
        for name, (spec, why) in PRESETS.items():
            print(f"   {name:<10} {spec:<34} {why}")
        print("\nALL VOICES — combine with + and weight with :\n")
        for group, names in VOICES.items():
            print(f"   {group:<17} {', '.join(names)}")
        raise SystemExit

    if a.compare:
        line = " ".join(a.text)
        print(f'Comparing {len(PRESETS)} presets on:\n  "{line}"\n')
        for name, (spec, why) in PRESETS.items():
            globals()["VOICE_SPEC"] = spec
            os.environ["NOVA_VOICE"] = spec
            # force a rebuild of the blended voice for each preset
            globals()["_voice"] = None
            globals()["_backend"] = None
            globals()["_pipeline"] = None
            print(f"  ▶ {name:<10} {spec}")
            print(f"    {why}")
            speak(line)
            import time as _t

            _t.sleep(0.5)
        print("\nPick one, then set it in .env:")
        print('   export NOVA_VOICE="<the spec above>"')
        raise SystemExit

    if a.preset:
        if a.preset not in PRESETS:
            print(f"Unknown preset. Options: {', '.join(PRESETS)}")
            raise SystemExit(1)
        VOICE_SPEC = PRESETS[a.preset][0]
        os.environ["NOVA_VOICE"] = VOICE_SPEC

    if a.voice:
        VOICE_SPEC = a.voice
        os.environ["NOVA_VOICE"] = a.voice
    if a.speed:
        SPEED = a.speed
    if a.pause:
        PAUSE_SCALE = a.pause
    if a.room is not None:
        os.environ["NOVA_VOICE_ROOM"] = str(a.room)

    said = " ".join(a.text)

    if a.segments:
        print("clause split and pauses:")
        for chunk, gap in segment(clean(said)):
            print(f"   {gap:>4.2f}s  {chunk}")
        raise SystemExit

    print(f"backend: {init()}")
    print(f"voice  : {VOICE_SPEC}   speed {SPEED}   pause x{PAUSE_SCALE}")
    print(f"saying : {said}")
    speak(said)
