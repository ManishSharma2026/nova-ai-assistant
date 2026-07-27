import os
import time
import queue
import tempfile
from collections import deque

import numpy as np
import sounddevice as sd
from scipy.io.wavfile import write
import whisper


SAMPLE_RATE = 16000
CHANNELS = 1

# English-only model is faster than normal "base".
WHISPER_MODEL_NAME = "base.en"
model = whisper.load_model(WHISPER_MODEL_NAME)

_audio_queue = queue.Queue()


def _rms(audio_chunk: np.ndarray) -> float:
    """Calculate the volume level of an audio chunk."""
    if audio_chunk.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(audio_chunk.astype(np.float32)))))


def _normalize_audio(audio: np.ndarray) -> np.ndarray:
    """Normalize audio safely so Whisper hears speech more clearly."""
    audio = audio.astype(np.float32)

    max_val = np.max(np.abs(audio)) if audio.size else 0
    if max_val > 0:
        audio = audio / max_val * 0.9

    return audio


def _save_temp_wav(audio: np.ndarray) -> str:
    """Save numpy audio to a temporary WAV file and return the file path."""
    audio = _normalize_audio(audio)
    int_audio = np.int16(audio * 32767)

    temp_file = tempfile.NamedTemporaryFile(delete=False, suffix=".wav")
    temp_path = temp_file.name
    temp_file.close()

    write(temp_path, SAMPLE_RATE, int_audio)
    return temp_path


def calibrate_noise(seconds: float = 1.2) -> float:
    """
    Listen briefly to room noise so Nova can decide what silence sounds like.
    Stay quiet during this step.
    """
    print("🎚️ Calibrating room noise... stay quiet for a second.")

    audio = sd.rec(
        int(seconds * SAMPLE_RATE),
        samplerate=SAMPLE_RATE,
        channels=CHANNELS,
        dtype="float32"
    )
    sd.wait()

    noise_level = _rms(audio)
    print(f"✅ Noise floor: {noise_level:.5f}")
    return noise_level


def get_speech_threshold(noise_floor: float, mode: str = "command") -> float:
    """
    Create a safe speech threshold based on room noise.

    Wake mode should be quick.
    Command mode should be more patient and sensitive.
    """
    if mode == "wake":
        threshold = max(noise_floor * 2.5, 0.010)
        threshold = min(threshold, 0.055)
    else:
        threshold = max(noise_floor * 1.8, 0.007)
        threshold = min(threshold, 0.045)

    return threshold


def record_until_silence(
    max_seconds: float = 25.0,
    min_seconds: float = 1.0,
    silence_seconds: float = 2.4,
    noise_floor: float | None = None,
    start_message: str = "🎤 Listening... speak now",
    show_logs: bool = True,
    mode: str = "command",
    preroll: np.ndarray | None = None
) -> np.ndarray:
    """
    Records until the user stops speaking.

    command mode:
    - waits longer during pauses
    - better for full sentences

    wake mode:
    - faster
    - only meant to catch the wake word
    """
    if noise_floor is None:
        noise_floor = calibrate_noise(0.8)

    speech_threshold = get_speech_threshold(noise_floor, mode)

    block_duration = 0.12
    block_size = int(SAMPLE_RATE * block_duration)

    pre_speech_chunks = deque(maxlen=5)
    recorded_chunks = []

    speaking_started = False
    silence_start = None
    start_time = time.time()

    if show_logs and start_message:
        print(start_message)

    def callback(indata, frames, callback_time, status):
        if status and show_logs:
            print(status)
        _audio_queue.put(indata.copy())

    # Clear old queue data.
    while not _audio_queue.empty():
        try:
            _audio_queue.get_nowait()
        except queue.Empty:
            break

    with sd.InputStream(
        samplerate=SAMPLE_RATE,
        channels=CHANNELS,
        dtype="float32",
        blocksize=block_size,
        callback=callback
    ):
        while True:
            elapsed = time.time() - start_time

            if elapsed >= max_seconds:
                break

            try:
                chunk = _audio_queue.get(timeout=0.5)
            except queue.Empty:
                continue

            level = _rms(chunk)
            is_speech = level > speech_threshold

            # Before speech starts, keep a tiny rolling buffer so the first word is not cut.
            if not speaking_started:
                pre_speech_chunks.append(chunk)

                if is_speech:
                    speaking_started = True
                    recorded_chunks.extend(list(pre_speech_chunks))
                    silence_start = None

                # If user never starts speaking after Nova wakes, stop waiting.
                if mode == "command" and elapsed > 8:
                    break

                # For wake mode, no speech means no need to keep recording.
                continue

            # After speech starts, record everything until silence lasts long enough.
            recorded_chunks.append(chunk)

            if is_speech:
                silence_start = None
            else:
                if elapsed >= min_seconds:
                    if silence_start is None:
                        silence_start = time.time()
                    elif time.time() - silence_start >= silence_seconds:
                        break

    has_preroll = preroll is not None and preroll.size > 0

    if not speaking_started or not recorded_chunks:
        # The whole utterance may already live in the pre-roll
        # (e.g. "Nova what's my day" spoken in one breath).
        if has_preroll:
            return preroll.astype(np.float32)
        return np.array([], dtype=np.float32)

    audio = np.concatenate(recorded_chunks, axis=0).flatten()

    if has_preroll:
        audio = np.concatenate([preroll.astype(np.float32), audio])

    if len(audio) < int(SAMPLE_RATE * 0.3):
        return np.array([], dtype=np.float32)

    return audio


def clean_transcript(text: str) -> str:
    """
    Clean common Whisper weirdness.
    """
    if not text:
        return ""

    text = text.strip()
    lowered = text.lower().strip()

    junk_phrases = [
        "thank you for watching",
        "thanks for watching",
        "subscribe",
        "like and subscribe",
        "you",
        ".",
        "...",
    ]

    if lowered in junk_phrases:
        return ""

    return text


def transcribe_audio(audio: np.ndarray, show_logs: bool = True) -> str:
    """
    Transcribe recorded audio with Whisper.
    show_logs=False is used for background wake-word listening.
    """
    if audio is None or audio.size == 0:
        return ""

    temp_path = _save_temp_wav(audio)

    try:
        if show_logs:
            print("🧠 Transcribing...")

        result = model.transcribe(
            temp_path,
            language="en",
            fp16=False,
            temperature=0,
            condition_on_previous_text=False,
            no_speech_threshold=0.55,
            logprob_threshold=-1.0,
            compression_ratio_threshold=2.4
        )

        text = result.get("text", "").strip()
        text = clean_transcript(text)

        if show_logs:
            print(f"🗣️ You said: {text}")

        return text

    finally:
        try:
            os.remove(temp_path)
        except OSError:
            pass


def record_and_listen(
    noise_floor: float | None = None,
    max_seconds: float = 35.0,
    start_message: str = "🎤 Listening... speak now",
    preroll: np.ndarray | None = None
) -> str:
    """
    Full record + transcribe pipeline for real user commands.

    This is patient enough to avoid cutting you off,
    but not so slow that Nova feels frozen.
    """
    audio = record_until_silence(
        max_seconds=max_seconds,
        min_seconds=1.0,
        silence_seconds=2.4,
        noise_floor=noise_floor,
        start_message=start_message,
        show_logs=True,
        mode="command",
        preroll=preroll
    )

    return transcribe_audio(audio, show_logs=True)


def listen_for_wake_word(
    wake_words: list[str],
    noise_floor: float | None = None,
    chunk_seconds: float = 2.6
) -> str:
    """
    Quietly listens for the wake word.

    This does not spam the terminal with background transcription.
    """
    print("👂 Say 'Nova' to wake me.")

    while True:
        audio = record_until_silence(
            max_seconds=chunk_seconds,
            min_seconds=0.35,
            silence_seconds=0.60,
            noise_floor=noise_floor,
            start_message="",
            show_logs=False,
            mode="wake"
        )

        if audio is None or audio.size == 0:
            continue

        text = transcribe_audio(audio, show_logs=False)

        if not text:
            continue

        lowered = text.lower()

        for word in wake_words:
            if word.lower() in lowered:
                return text