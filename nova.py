from TTS.api import TTS
from voice_input import record_audio, listen
import sounddevice as sd
import numpy as np
import requests
import re


# 🔥 Better voice model (more natural)
tts = TTS(model_name="tts_models/en/vctk/vits")

# 🔊 Clean text (fix symbols)
def clean_text(text):
    text = text.replace("+", " plus ")
    text = text.replace("-", " minus ")
    text = text.replace("*", " times ")
    text = text.replace("/", " divided by ")
    text = re.sub(r"[^\w\s.,!?]", "", text)
    return text

# 🔊 Shorten + improve responses
def format_response(text):
    text = text.strip()

    if len(text) > 200:
        text = text[:200]

    return text

# 🔊 Nova speaks
def speak(text):
    text = clean_text(text)
    text = format_response(text)

    print(f"Nova: {text}")

    # Add slight pause feeling
    text = text.replace(".", ". ")
    text = text.replace(",", ", ")

    audio = tts.tts(text, speaker=tts.speakers[0])
    sd.play(np.array(audio), samplerate=22050)
    sd.wait()

# 🧠 Nova thinks (using Ollama)
def think(prompt):
    system_prompt = """
    You are Nova, a personal AI assistant.

    Speak in short, natural sentences.
    Be calm, clear, and confident.
    Avoid long explanations unless asked.
    """

    full_prompt = system_prompt + "\nUser: " + prompt

    response = requests.post(
        "http://localhost:11434/api/generate",
        json={
            "model": "llama3",
            "prompt": full_prompt,
            "stream": False
        }
    )

    return response.json()["response"]

# 🔁 Main loop
def run_nova():
    speak("Nova online. Ready.")

    while True:
        record_audio()
        user_input = listen()

        if user_input.lower() in ["exit", "quit"]:
            speak("Shutting down.")
            break

        response = think(user_input)
        speak(response)

# ▶️ Start
if __name__ == "__main__":
    run_nova()