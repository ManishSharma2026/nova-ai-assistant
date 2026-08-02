from TTS.api import TTS
from voice_input import (
    calibrate_noise,
    record_and_listen,
    listen_for_wake_word
)

import sounddevice as sd
import numpy as np

try:
    import wake_word

    FAST_WAKE = wake_word.is_available()
except Exception as wake_import_error:
    print(f"⚠️ Fast wake word not loaded: {wake_import_error}")
    FAST_WAKE = False

# Reasoning + tools + memory. Replaces v1's direct Ollama call and the
# hard-coded command router.
try:
    from brain import Brain

    BRAIN_AVAILABLE = True
except Exception as brain_import_error:
    print(f"⚠️ Brain not loaded: {brain_import_error}")
    BRAIN_AVAILABLE = False

NOVA_BRAIN = None
import requests
import json
import re
import os
import webbrowser
import subprocess
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

try:
    from calendar_service import (
        list_events_for_day,
        format_events_for_speech,
        write_agenda_file,
        parse_event_request,
        create_calendar_event,
    )

    CALENDAR_ENABLED = True
except Exception as calendar_import_error:
    print(f"⚠️ Calendar service not loaded: {calendar_import_error}")
    CALENDAR_ENABLED = False


# =========================
# Nova Configuration
# =========================

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

DASHBOARD_URL = "http://localhost:5173"
DASHBOARD_PUBLIC_DIR = os.path.join(BASE_DIR, "nova-dashboard", "public")
DASHBOARD_STATUS_FILE = os.path.join(DASHBOARD_PUBLIC_DIR, "nova-status.json")
DASHBOARD_AGENDA_FILE = os.path.join(DASHBOARD_PUBLIC_DIR, "nova-agenda.json")

LOCAL_TIMEZONE = ZoneInfo(os.getenv("NOVA_TIMEZONE", "America/Los_Angeles"))

OLLAMA_URL = "http://localhost:11434/api/generate"
OLLAMA_MODEL = "llama3"

# Several ways to call him, because you will not say it the same way twice.
# "hey cass" first: longer phrases must be stripped before the bare name, or
# "hey" gets left behind at the front of your actual question.
#
# Deliberately NOT in this list: cash, class, cast, cats. They are near-homo-
# phones of "cass", so adding them would trigger him every time you mention
# money or a lecture — the exact failure that makes people stop using this.
WAKE_WORDS = [
    "hey cass", "hey cas", "hey kass", "okay cass", "ok cass",
    "cassian", "cass", "cas", "kass",
]

ASSISTANT_NAME = "Cass"
MAX_RESPONSE_CHARS = 420

THEMES = ["gold", "blue", "magenta", "emerald"]


def load_saved_theme() -> str:
    try:
        if os.path.exists(DASHBOARD_STATUS_FILE) and os.path.getsize(DASHBOARD_STATUS_FILE) > 0:
            with open(DASHBOARD_STATUS_FILE, "r", encoding="utf-8") as file:
                saved = json.load(file)
                theme = saved.get("theme", "gold")

                if theme in THEMES:
                    return theme
    except Exception:
        pass

    return "gold"


# Live in-memory mirror of nova-status.json.
# Must exist before ensure_dashboard_files() or update_dashboard_status() run.
dashboard_state = {
    "online": False,
    "mode": "offline",
    "status": "Dashboard ready",
    "heard": "",
    "response": "",
    "theme": load_saved_theme(),
    "updatedAt": "",
}


# =========================
# Dashboard Bridge
# =========================


def sync_calendar_agenda(day_text: str = "today") -> list:
    """
    Pull events for the given day and write them to nova-agenda.json
    so the dashboard can render them. Returns the event list.
    """
    if not CALENDAR_ENABLED:
        return []

    events = list_events_for_day(day_text)
    write_agenda_file(events, DASHBOARD_AGENDA_FILE)

    return events

def ensure_dashboard_files():
    os.makedirs(DASHBOARD_PUBLIC_DIR, exist_ok=True)

    default_agenda = {
        "agenda": [
            {
                "time": "--",
                "title": "Calendar waiting for sync",
                "badge": "",
                "active": True
            }
        ]
    }

    default_status = {
        "online": False,
        "mode": "offline",
        "status": "Dashboard ready",
        "heard": "",
        "response": "",
        "theme": dashboard_state.get("theme", "gold"),
        "updatedAt": datetime.now(LOCAL_TIMEZONE).isoformat(timespec="seconds")
    }

    def write_json_if_missing_or_bad(path, data):
        needs_write = False

        if not os.path.exists(path):
            needs_write = True
        else:
            try:
                if os.path.getsize(path) == 0:
                    needs_write = True
                else:
                    with open(path, "r", encoding="utf-8") as file:
                        json.load(file)
            except Exception:
                needs_write = True

        if needs_write:
            temp_file = path + ".tmp"

            with open(temp_file, "w", encoding="utf-8") as file:
                json.dump(data, file, indent=2)

            os.replace(temp_file, path)

    write_json_if_missing_or_bad(DASHBOARD_AGENDA_FILE, default_agenda)
    write_json_if_missing_or_bad(DASHBOARD_STATUS_FILE, default_status)
    


def update_dashboard_status(
    mode=None,
    status=None,
    heard=None,
    response=None,
    online=None,
    theme=None
):
    global dashboard_state

    os.makedirs(DASHBOARD_PUBLIC_DIR, exist_ok=True)

    if mode is not None:
        dashboard_state["mode"] = mode

    if status is not None:
        dashboard_state["status"] = status

    if heard is not None:
        dashboard_state["heard"] = heard

    if response is not None:
        dashboard_state["response"] = response

    if online is not None:
        dashboard_state["online"] = online

    if theme is not None:
        dashboard_state["theme"] = theme

    dashboard_state["updatedAt"] = datetime.now(LOCAL_TIMEZONE).isoformat(timespec="seconds")

    temp_file = DASHBOARD_STATUS_FILE + ".tmp"

    with open(temp_file, "w", encoding="utf-8") as file:
        json.dump(dashboard_state, file, indent=2)

    os.replace(temp_file, DASHBOARD_STATUS_FILE)


def get_dashboard_snapshot() -> dict:
    now = datetime.now(LOCAL_TIMEZONE)

    snapshot = {
        "time": now.strftime("%I:%M %p").lstrip("0"),
        "date": now.strftime("%A, %B %d").replace(" 0", " "),
        "online": dashboard_state.get("online", False),
        "mode": dashboard_state.get("mode", "standby"),
        "status": dashboard_state.get("status", "Ready"),
        "heard": dashboard_state.get("heard", "Waiting for input."),
        "response": dashboard_state.get("response", "Standing by."),
        "theme": dashboard_state.get("theme", "gold"),
        "updatedAt": dashboard_state.get("updatedAt", ""),
    }

    try:
        if os.path.exists(DASHBOARD_STATUS_FILE):
            with open(DASHBOARD_STATUS_FILE, "r", encoding="utf-8") as file:
                saved_state = json.load(file)
                snapshot.update(saved_state)
    except Exception:
        pass

    return snapshot


def open_dashboard():
    webbrowser.open(DASHBOARD_URL)





# =========================
# Voice Model
# =========================

# Coqui is now only the fallback — voice.py prefers Kokoro. Loading it lazily
# saves ~250MB of RAM and several seconds of startup when Kokoro is present.
tts = None
DEFAULT_SPEAKER = None

if os.getenv("NOVA_LOAD_COQUI", "0") == "1":
    try:
        tts = TTS(model_name="tts_models/en/vctk/vits")
        DEFAULT_SPEAKER = tts.speakers[0]
    except Exception as e:
        print(f"⚠️ Coqui not loaded: {e}")


# =========================
# Text Cleanup
# =========================

def clean_text_for_speech(text: str) -> str:
    if not text:
        return ""

    replacements = {
        "AI": "A I",
        "API": "A P I",
        "SQL": "sequel",
        "GPU": "G P U",
        "CPU": "C P U",
        "UI": "U I",
        "UX": "U X",
        "JSON": "jay son",
        "HTTP": "H T T P",
        "URL": "U R L",
        "VS Code": "V S Code",
        "GitHub": "Git Hub",
        "JavaScript": "Java Script",
        "TypeScript": "Type Script",
        "Ollama": "Oh llama",
        "LLaMA": "llama",
    }

    for old, new in replacements.items():
        text = text.replace(old, new)

    text = text.replace("+", " plus ")
    text = text.replace("*", " times ")
    text = text.replace("/", " divided by ")

    text = re.sub(r"[^\w\s.,!?'\-]", "", text)
    text = re.sub(r"\s+", " ", text).strip()

    return text


def trim_response(text: str, max_chars: int = MAX_RESPONSE_CHARS) -> str:
    if not text:
        return ""

    text = text.strip()

    if len(text) <= max_chars:
        return text

    trimmed = text[:max_chars]

    sentence_end = max(
        trimmed.rfind("."),
        trimmed.rfind("?"),
        trimmed.rfind("!")
    )

    if sentence_end > 80:
        return trimmed[:sentence_end + 1]

    return trimmed + "..."


def split_into_speakable_sentences(text: str) -> list[str]:
    if not text:
        return []

    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    return [
        part.strip()
        for part in parts
        if part.strip() and part.strip() not in [".", "..."]
    ]


def remove_wake_word(text: str) -> str:
    if not text:
        return ""

    cleaned = text.lower().strip()

    filler_words = [
        "hey",
        "hi",
        "hello",
        "okay",
        "ok",
        "yo",
        "please"
    ]

    for filler in filler_words:
        cleaned = re.sub(
            r"\b" + re.escape(filler) + r"\b",
            "",
            cleaned,
            flags=re.IGNORECASE
        )

    for wake in WAKE_WORDS:
        cleaned = re.sub(
            r"\b" + re.escape(wake) + r"\b",
            "",
            cleaned,
            flags=re.IGNORECASE
        )

    cleaned = cleaned.strip(" ,.!?")
    cleaned = re.sub(r"\s+", " ", cleaned)

    return cleaned


# =========================
# Voice Output
# =========================

def speak(text: str):
    if not text:
        return

    text = trim_response(text)

    if not text or text.strip() in [".", "..."]:
        return

    print(f"{ASSISTANT_NAME}: {text}")

    update_dashboard_status(
        mode="speaking",
        status="Voice output active",
        response=text,
        online=True
    )

    # voice.py picks Kokoro, then Coqui, then macOS `say`, and does its own
    # text cleaning — so no clean_text_for_speech() call here.
    try:
        import voice as _voice

        if _voice.speak(text):
            return
    except Exception as e:
        print(f"⚠️ voice module failed: {e}")

    # last-ditch: the original Coqui path, if it was loaded at import
    try:
        cleaned = clean_text_for_speech(text)
        if DEFAULT_SPEAKER:
            audio = tts.tts(text=cleaned, speaker=DEFAULT_SPEAKER)
        else:
            audio = tts.tts(text=cleaned)

        sample_rate = getattr(tts.synthesizer, "output_sample_rate", 22050)
        sd.play(np.array(audio, dtype=np.float32), samplerate=sample_rate)
        sd.wait()
    except Exception as e:
        print(f"⚠️ TTS error: {e}")


def speak_sentences(text: str):
    text = trim_response(text)
    sentences = split_into_speakable_sentences(text)

    for sentence in sentences:
        speak(sentence)


# =========================
# System / App Commands
# =========================

def open_app(app_name: str):
    subprocess.run(["open", "-a", app_name])


def handle_dashboard_question(text: str) -> bool:
    screen = get_dashboard_snapshot()

    if (
        "what time" in text
        or "time is it" in text
        or "current time" in text
        or "tell me the time" in text
    ):
        speak(f"It is {screen['time']}.")
        return True

    if (
        "what day" in text
        or "what date" in text
        or "today's date" in text
        or "what is today" in text
    ):
        speak(f"Today is {screen['date']}.")
        return True

    if (
        "what mode" in text
        or "what state" in text
        or "are you listening" in text
        or "are you online" in text
    ):
        mode = str(screen.get("mode", "standby")).capitalize()
        online = screen.get("online", False)

        if online:
            speak(f"I am online and currently in {mode} mode.")
        else:
            speak("The dashboard shows Nova is offline.")
        return True

    if (
        "read the screen" in text
        or "what is on the screen" in text
        or "what does the dashboard say" in text
        or "dashboard status" in text
        or "read dashboard" in text
    ):
        mode = str(screen.get("mode", "standby")).capitalize()
        status = screen.get("status", "Ready")
        heard = screen.get("heard", "Waiting for input.")
        response = screen.get("response", "Standing by.")
        theme = screen.get("theme", "gold")

        speak(
            f"The dashboard shows Nova is in {mode} mode. "
            f"Status is {status}. "
            f"The current theme is {theme}. "
            f"Last heard: {heard}. "
            f"Last response: {response}."
        )
        return True

    return False


def handle_calendar_command(text: str) -> bool:
    calendar_words = [
        "calendar",
        "schedule",
        "agenda",
        "events",
        "what do i have",
        "what's on my calendar",
        "what is on my calendar",
        "what needs to be done",
    ]

    wants_calendar = any(word in text for word in calendar_words)

    create_words = [
        "add",
        "create",
        "schedule",
        "put",
    ]

    wants_create = (
        any(text.startswith(word) for word in create_words)
        and ("calendar" in text or "event" in text or "schedule" in text)
        and (" at " in text or " from " in text)
    )

    if not wants_calendar and not wants_create:
        return False

    if not CALENDAR_ENABLED:
        speak("Calendar is not enabled yet. Check that calendar service is installed.")
        return True

    if wants_create:
        try:
            parsed = parse_event_request(text)

            if not parsed:
                speak("Say it like: schedule study session tomorrow at 5 PM.")
                return True

            created = create_calendar_event(
                parsed["title"],
                parsed["start"],
                parsed["end"],
            )

            sync_calendar_agenda("today")

            start_text = parsed["start"].strftime("%I:%M %p").lstrip("0")
            speak(f"Added {parsed['title']} to your calendar at {start_text}.")
            return True

        except FileNotFoundError:
            speak("Calendar needs setup. Put credentials dot json in the Nova assistant folder.")
            return True

        except Exception as e:
            print(f"⚠️ Calendar create error: {e}")
            speak("I could not add that to your calendar.")
            return True

    if wants_calendar:
        day_text = "tomorrow" if "tomorrow" in text else "today"

        try:
            update_dashboard_status(
                mode="thinking",
                status="Checking calendar",
                response="Checking calendar...",
                online=True
            )

            events = sync_calendar_agenda(day_text)

            response = format_events_for_speech(events, day_text)
            speak(response)
            return True

        except FileNotFoundError:
            speak("Calendar needs setup. Put credentials dot json in the Nova assistant folder.")
            return True

        except Exception as e:
            print(f"⚠️ Calendar read error: {e}")
            speak("I could not read your calendar right now.")
            return True

    return False


def handle_theme_command(text: str) -> bool:
    if "theme" not in text and "color" not in text and "colour" not in text:
        return False

    for theme in THEMES:
        if theme in text:
            update_dashboard_status(theme=theme, online=True)
            speak(f"Theme changed to {theme}.")
            return True

    if "green" in text or "teal" in text:
        update_dashboard_status(theme="emerald", online=True)
        speak("Theme changed to emerald.")
        return True

    if "pink" in text or "purple" in text:
        update_dashboard_status(theme="magenta", online=True)
        speak("Theme changed to magenta.")
        return True

    speak("You can choose gold, blue, magenta, or emerald.")
    return True


def handle_command(user_input: str) -> bool:
    if not user_input:
        return True

    text = user_input.lower().strip()

    if handle_dashboard_question(text):
        return True

    if handle_calendar_command(text):
        return True

    websites = {
        "github": "https://github.com",
        "youtube": "https://youtube.com",
        "google": "https://google.com",
        "gmail": "https://mail.google.com",
        "linkedin": "https://linkedin.com",
        "canvas": "https://canvas.uw.edu",
        "dashboard": DASHBOARD_URL,
        "nova dashboard": DASHBOARD_URL,
    }

    apps = {
        "chrome": "Google Chrome",
        "google chrome": "Google Chrome",
        "vs code": "Visual Studio Code",
        "visual studio code": "Visual Studio Code",
        "code": "Visual Studio Code",
        "spotify": "Spotify",
        "notes": "Notes",
        "terminal": "Terminal",
        "safari": "Safari",
    }

    exit_phrases = [
        "exit",
        "quit",
        "stop",
        "stop nova",
        "shutdown",
        "shut down",
        "turn off",
        "go offline",
    ]

    sleep_phrases = [
        "sleep",
        "go to sleep",
        "stand by",
        "standby",
        "never mind",
        "cancel",
        "wait",
        "not now",
    ]

    if text in exit_phrases:
        speak("Shutting down.")
        update_dashboard_status(
            mode="offline",
            status="Offline",
            response="Nova offline.",
            online=False
        )
        raise KeyboardInterrupt

    if text in sleep_phrases:
        speak("Okay.")
        update_dashboard_status(
            mode="standby",
            status="Waiting for wake word",
            response="Standing by.",
            online=True
        )
        return True

    if handle_theme_command(text):
        return True

    if (
        "open dashboard" in text
        or "show dashboard" in text
        or "open nova dashboard" in text
    ):
        speak("Opening dashboard.")
        open_dashboard()
        return True

    for site, url in websites.items():
        if f"open {site}" in text or f"go to {site}" in text:
            speak(f"Opening {site}.")
            webbrowser.open(url)
            return True

    for app_key, app_name in apps.items():
        if f"open {app_key}" in text or f"launch {app_key}" in text:
            speak(f"Opening {app_key}.")
            try:
                open_app(app_name)
            except Exception:
                speak(f"I could not open {app_key}.")
            return True

    if "what can you do" in text:
        speak(
            "I can answer questions, open apps, open websites, change dashboard colors, "
            "read dashboard status, and check your calendar."
        )
        return True

    return False


# =========================
# AI Brain
# =========================

def build_prompt(user_prompt: str) -> str:
    system_prompt = f"""
You are {ASSISTANT_NAME}, a personal local voice assistant.

Rules:
- Respond like a calm real assistant, not a chatbot.
- Keep most answers to 1 or 2 short sentences.
- Do not call the user by name.
- Do not say "sir" unless the user specifically asks you to.
- Do not add filler like "fire away", "what's on your mind", or "need some help".
- If the user is just testing you, reply naturally and briefly.
- If the user asks for help, give the next useful step.
- If the user says to wait, acknowledge briefly.
- Avoid long explanations unless the user asks.
- Avoid saying you are an AI language model.

Important:
You are running locally on the user's Mac.
You can help with coding, school, productivity, job applications, calendar planning, and project planning.
"""

    return system_prompt.strip() + f"\n\nUser: {user_prompt}\nNova:"


def think(prompt: str) -> str:
    """
    Route a command through the brain: reason, call tools, speak the answer.
    Falls back to the old Ollama path if the brain could not be loaded.
    """
    global NOVA_BRAIN

    if not BRAIN_AVAILABLE:
        return think_streaming(prompt)

    if NOVA_BRAIN is None:
        NOVA_BRAIN = Brain()

    update_dashboard_status(
        mode="thinking",
        status="Thinking",
        heard=prompt,
        response="Thinking...",
        online=True
    )

    def show_tool(name, args):
        update_dashboard_status(
            mode="thinking",
            status=f"Running {name}",
            online=True
        )

    try:
        answer = NOVA_BRAIN.ask(prompt, on_tool=show_tool)
    except Exception as e:
        print(f"⚠️ Brain error: {e}")
        speak("Something went wrong while thinking.")
        return ""

    speak_sentences(answer)
    return answer


def think_streaming(prompt: str) -> str:
    full_prompt = build_prompt(prompt)

    update_dashboard_status(
        mode="thinking",
        status="AI model running",
        response="Thinking...",
        online=True
    )

    try:
        response = requests.post(
            OLLAMA_URL,
            json={
                "model": OLLAMA_MODEL,
                "prompt": full_prompt,
                "stream": True,
                "options": {
                    "temperature": 0.35,
                    "top_p": 0.85,
                    "num_predict": 65,
                    "num_ctx": 2048
                }
            },
            stream=True,
            timeout=120
        )

        response.raise_for_status()

    except requests.exceptions.ConnectionError:
        speak("I cannot reach Ollama. Make sure Ollama is running.")
        return ""

    except requests.exceptions.Timeout:
        speak("Ollama took too long to respond.")
        return ""

    except Exception as e:
        speak("Something went wrong while thinking.")
        print(f"⚠️ Ollama error: {e}")
        return ""

    full_text = ""
    sentence_buffer = ""

    for line in response.iter_lines():
        if not line:
            continue

        try:
            data = json.loads(line.decode("utf-8"))
        except json.JSONDecodeError:
            continue

        chunk = data.get("response", "")
        done = data.get("done", False)

        if chunk:
            full_text += chunk
            sentence_buffer += chunk

            if re.search(r"[.!?]\s*$", sentence_buffer.strip()):
                sentence = sentence_buffer.strip()
                sentence_buffer = ""

                if sentence and sentence not in [".", "..."]:
                    speak(sentence)

        if done:
            break

    leftover = sentence_buffer.strip()

    if leftover and leftover not in [".", "..."]:
        speak(leftover)

    return full_text.strip()


# =========================
# Nova Main Loop
# =========================

def get_command_after_wake(wake_text: str, noise_floor: float | None) -> str:
    possible_command = remove_wake_word(wake_text)

    if possible_command and len(possible_command.split()) >= 2:
        return possible_command

    print("🎤 Cass is listening...")

    update_dashboard_status(
        mode="listening",
        status="Listening for your command",
        heard=wake_text,
        online=True
    )

    command = record_and_listen(
        noise_floor=noise_floor,
        max_seconds=22.0,
        start_message=""
    )

    return command.strip()


def await_wake(noise_floor: float | None) -> str:
    """
    Block until the wake word is heard, then return the command text.

    Fast path (openWakeWord): scores 80ms frames continuously at ~1% CPU,
    so Nova is never deaf. Whisper runs only on the command itself, and the
    pre-roll buffer means "Nova what's my day" in one breath still works.

    Fallback: the original Whisper-on-every-chunk loop.
    """
    if FAST_WAKE:
        preroll = wake_word.wait_for_wake()

        update_dashboard_status(
            mode="listening",
            status="Wake word heard",
            online=True
        )

        spoken = record_and_listen(
            noise_floor=noise_floor,
            max_seconds=22.0,
            start_message="🎤 Cass is listening...",
            preroll=preroll
        )

        return remove_wake_word(spoken).strip()

    wake_text = listen_for_wake_word(
        wake_words=WAKE_WORDS,
        noise_floor=noise_floor,
        chunk_seconds=2.6
    )

    update_dashboard_status(
        mode="listening",
        status="Wake word heard",
        heard=wake_text,
        online=True
    )

    return get_command_after_wake(wake_text, noise_floor)


def run_nova():
    print("\n==============================")
    print("        NOVA ASSISTANT")
    print("==============================\n")

    ensure_dashboard_files()

    # Warm the local fallback in the background. If the cloud dies mid-session
    # the model is already resident, so falling back costs a second rather
    # than a 30-second cold load at the worst possible moment.
    def _warm_local():
        try:
            import providers.ollama as _ol

            if _ol.is_running():
                _ol.warm()
        except Exception:
            pass

    threading.Thread(target=_warm_local, daemon=True).start()

    try:
        if CALENDAR_ENABLED:
            events = sync_calendar_agenda("today")
            print(f"📅 Calendar synced: {len(events)} event(s)")
    except Exception as e:
        print(f"⚠️ Calendar sync skipped: {e}")

    update_dashboard_status(
        mode="standby",
        status="Starting",
        response="Nova is starting.",
        online=True
    )

    noise_floor = calibrate_noise()

    speak("Cass online.")

    update_dashboard_status(
        mode="standby",
        status="Waiting for wake word",
        response="Standing by.",
        online=True
    )

    while True:
        try:
            update_dashboard_status(
                mode="standby",
                status="Waiting for wake word",
                online=True
            )

            command = await_wake(noise_floor)

            if not command:
                speak("I did not catch that.")
                update_dashboard_status(
                    mode="standby",
                    status="Waiting for wake word",
                    online=True
                )
                continue

            print(f"✅ Command: {command}")

            update_dashboard_status(
                mode="thinking",
                status="Command received",
                heard=command,
                online=True
            )

            if handle_command(command):
                update_dashboard_status(
                    mode="standby",
                    status="Waiting for wake word",
                    online=True
                )
                continue

            think(command)

            update_dashboard_status(
                mode="standby",
                status="Waiting for wake word",
                online=True
            )

            time.sleep(0.15)

        except KeyboardInterrupt:
            update_dashboard_status(
                mode="offline",
                status="Offline",
                response="Nova stopped.",
                online=False
            )
            print("\nNova stopped.")
            break

        except Exception as e:
            print(f"⚠️ Nova error: {e}")
            speak("I ran into an error, but I am still online.")
            update_dashboard_status(
                mode="standby",
                status="Recovered from error",
                online=True
            )


if __name__ == "__main__":
    run_nova()