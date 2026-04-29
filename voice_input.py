import whisper
import sounddevice as sd
from scipy.io.wavfile import write

# Load Whisper model
model = whisper.load_model("base")

def record_audio():
    duration = 5
    sample_rate = 16000

    print("🎤 Recording... speak now")

    audio = sd.rec(int(duration * sample_rate), samplerate=sample_rate, channels=1)
    sd.wait()

    write("temp.wav", sample_rate, audio)
    print("✅ Recording complete")


def listen():
    print("🧠 Transcribing...")

    result = model.transcribe("temp.wav")

    text = result["text"]
    print("You said:", text)

    return text