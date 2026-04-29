# Nova AI Assistant

Nova is a local, voice-controlled AI assistant built in Python that can listen, think, and respond in real time.

 
 Features
   Voice input using Whisper (speech-to-text)
   AI responses using Ollama (local LLM)
   Voice output using Coqui TTS
   Modular design (separate voice + logic components)

##  Tech Stack
- Python
- Whisper
- Ollama (LLaMA3)
- Coqui TTS
- sounddevice
- ffmpeg

##  How It Works
1. Records user voice input
2. Converts speech to text
3. Sends text to local AI model
4. Generates response
5. Converts response back to speech

##  Setup
    bash
pip install -r requirements.txt
python nova.py
