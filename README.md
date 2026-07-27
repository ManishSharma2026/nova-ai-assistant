# Nova AI Assistant

Nova is a local, voice-controlled AI assistant built in Python. It can listen for a wake word, understand spoken commands, think using a local AI model, and respond out loud with a natural voice.

Nova is designed to become a personal desktop assistant that can help with coding, productivity, school tasks, job tracking, app control, and daily planning.

---

## Features

- Wake word support using **"Nova"**
- Voice input using **Whisper** for speech-to-text
- Local AI responses using **Ollama** with LLaMA3
- Voice output using **Coqui TTS**
- Smart recording that listens until the user stops speaking
- Room noise calibration for better speech detection
- Real-time streamed AI responses
- Sentence-by-sentence speaking for more natural replies
- Ability to open websites like GitHub, YouTube, Google, Gmail, LinkedIn, and Canvas
- Ability to open Mac apps like Chrome, VS Code, Spotify, Notes, Terminal, and Safari
- Modular design with separate voice input and Nova logic files

---

## Tech Stack

- Python
- Whisper
- Ollama
- LLaMA3
- Coqui TTS
- sounddevice
- scipy
- numpy
- ffmpeg

---

## How It Works

1. Nova listens in the background for the wake word **"Nova"**.
2. When the wake word is detected, Nova records the user's command.
3. Whisper converts the spoken command into text.
4. Nova checks if the command is a local action, such as opening an app or website.
5. If it is not a local command, Nova sends the request to Ollama.
6. Ollama generates a response using the local LLaMA3 model.
7. Nova speaks the response out loud using Coqui TTS.

---

## Latest Updates

### Voice Input Improvements

- Replaced fixed 5-second recording with smart recording that stops after the user finishes speaking.
- Added room noise calibration to improve speech detection.
- Improved Whisper transcription settings for clearer output.
- Added cleanup for common transcription mistakes and filler results.

### Wake Word System

- Added wake word detection using **"Nova"**.
- Nova can now stay idle until called.
- Supports full commands like:

```text
Nova open YouTube
```

Nova can also respond when called first:

```text
Nova
```

Then Nova will ask what you need.

### Speaking Improvements

- Added cleaner text formatting before speech output.
- Improved pronunciation for technical words like AI, API, SQL, GPU, CPU, GitHub, JavaScript, and Ollama.
- Added sentence-based speaking so Nova sounds more natural.
- Reduced long responses so Nova does not ramble.

### Command Improvements

Nova can currently open:

- GitHub
- YouTube
- Google
- Gmail
- LinkedIn
- Canvas
- Chrome
- VS Code
- Spotify
- Notes
- Terminal
- Safari

---

## Setup

Install the required packages:

```bash
pip install -r requirements.txt
```

Make sure Ollama is installed and running.

Start LLaMA3 with:

```bash
ollama run llama3
```

Then run Nova:

```bash
python nova.py
```

---

## Project Structure

```text
nova-assistant/
│
├── nova.py
├── voice_input.py
├── requirements.txt
├── README.md
└── .gitignore
```

---

## Current Status

Nova currently works as a local voice assistant with wake word detection, speech-to-text, local AI responses, text-to-speech, and basic desktop command handling.

It can listen for its name, understand a spoken command, complete simple local actions, and respond out loud using a local AI model.

---

## Planned Upgrades

Future improvements may include:

- Connecting Nova to Canvas tasks
- Adding calendar and reminder support
- Adding Excel or CSV goal tracking
- Tracking job application progress
- Improving real-time conversation flow
- Adding long-term memory for personal preferences and tasks
- Creating a cleaner desktop or web dashboard for Nova
- Adding better voice customization
- Supporting more advanced local automation

---

## Goal

The goal of Nova is to build a personal local AI assistant that feels fast, useful, and natural. Instead of being only a chatbot, Nova is being developed into a real productivity assistant that can listen, speak, help with daily tasks, and eventually connect with personal workflows.