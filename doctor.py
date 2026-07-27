"""
doctor.py — check every part of Nova before you rely on her.

Run this first:   python doctor.py

Each check is independent and tells you the exact fix. Nothing here needs a
microphone to be plugged in or a calendar to be authorised — it reports what
is missing rather than crashing.
"""

from __future__ import annotations

import importlib
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
PASS, FAIL, WARN = "\033[92m PASS \033[0m", "\033[91m FAIL \033[0m", "\033[93m WARN \033[0m"

results: list[tuple[str, str, str]] = []


def check(label: str, ok: bool, detail: str = "", fix: str = "", warn_only=False):
    tag = PASS if ok else (WARN if warn_only else FAIL)
    results.append((tag, label, detail if ok else (fix or detail)))
    print(f"[{tag}] {label}" + (f"  — {detail}" if detail else ""))
    if not ok and fix:
        print(f"         fix: {fix}")


def has(mod: str) -> bool:
    try:
        importlib.import_module(mod)
        return True
    except Exception:
        return False


print("\n" + "=" * 62)
print("  NOVA — SYSTEM CHECK")
print("=" * 62 + "\n")

# ── 1. python ─────────────────────────────────────────────────────────────
v = sys.version_info
check("Python 3.10+", v >= (3, 10), f"{v.major}.{v.minor}.{v.micro}",
      "Nova targets Python 3.10 or newer")

# ── 2. packages ───────────────────────────────────────────────────────────
print("\n-- packages --")
check("google-genai (Gemini brain)", has("google.genai"),
      fix="pip install google-genai")
check("openwakeword (fast wake word)", has("openwakeword"), warn_only=True,
      fix="pip install openwakeword  — without it Nova falls back to the slow loop")
# Voice is optional. Running Nova headless (server, phone, Dell) or text-only
# is a perfectly valid setup, so a missing mic stack is not a blocker unless
# you asked for it:  python doctor.py --voice
WANT_VOICE = "--voice" in sys.argv
check("whisper (speech to text)", has("whisper"), warn_only=not WANT_VOICE,
      fix="pip install openai-whisper   (only needed for ./run.sh voice)")
check("TTS (Coqui voice)", has("TTS"), warn_only=not WANT_VOICE,
      fix="pip install TTS   (only needed for ./run.sh voice)")
check("sounddevice", has("sounddevice"), warn_only=not WANT_VOICE,
      fix="pip install sounddevice   (only needed for ./run.sh voice)")
check("google-api-python-client (calendar)", has("googleapiclient"),
      fix="pip install google-api-python-client google-auth-oauthlib")

# ── 3. api key ────────────────────────────────────────────────────────────
print("\n-- gemini --")
key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
check("GEMINI_API_KEY is set", bool(key),
      f"...{key[-4:]}" if key else "",
      "export GEMINI_API_KEY=your_key   (get one at aistudio.google.com/apikey)")

if key and has("google.genai"):
    # The only check that proves the brain actually works end to end.
    try:
        from providers.gemini import GeminiProvider
        from providers import Msg, ToolSpec

        p = GeminiProvider()
        r = p.generate(
            [Msg(role="user", text="Reply with exactly: ONLINE")],
            system="You are a test harness. Obey exactly.",
        )
        check("live Gemini call", bool(r.text), f"model said: {r.text[:40]!r}",
              "check the key is valid and you have quota left")

        r2 = p.generate(
            [Msg(role="user", text="What time is it? Use your tool.")],
            system="You are Nova. Always use tools rather than guessing.",
            tools=[ToolSpec("get_datetime", "Get the current local date and time.")],
        )
        check("tool calling works", r2.wants_tools,
              f"requested: {[c.name for c in r2.calls]}" if r2.wants_tools else "",
              "model answered without calling the tool — try NOVA_GEMINI_MODEL=gemini-2.5-flash",
              warn_only=True)
    except Exception as e:
        check("live Gemini call", False, "", f"{type(e).__name__}: {e}")

# ── 4. audio ──────────────────────────────────────────────────────────────
print("\n-- audio --")
if has("sounddevice"):
    try:
        import sounddevice as sd

        ins = [d for d in sd.query_devices() if d["max_input_channels"] > 0]
        check("microphone found", bool(ins),
              ins[0]["name"] if ins else "", "plug in a mic / grant mic permission")
        outs = [d for d in sd.query_devices() if d["max_output_channels"] > 0]
        check("speaker found", bool(outs), outs[0]["name"] if outs else "")
    except Exception as e:
        check("audio devices", False, "", str(e))

if has("openwakeword"):
    try:
        import wake_word

        check("wake word model", wake_word.is_available(),
              f"model: {wake_word.WAKE_MODEL}",
              "python -c \"import openwakeword.utils as u; u.download_models()\"")
    except Exception as e:
        check("wake word model", False, "", str(e))

# ── 5. calendar ───────────────────────────────────────────────────────────
print("\n-- calendar --")
cred = os.path.join(BASE, "credentials.json")
tok = os.path.join(BASE, "token.json")
check("credentials.json", os.path.exists(cred), "",
      "Google Cloud > APIs > Credentials > OAuth client (Desktop) > download here",
      warn_only=True)
check("authorised (token.json)", os.path.exists(tok), "",
      "runs the browser consent flow on first calendar use", warn_only=True)

# ── 6. storage ────────────────────────────────────────────────────────────
print("\n-- storage --")
try:
    import memory

    memory.profile_text()
    facts = memory.current_facts()
    check("memory readable/writable", True,
          f"{len(facts)} fact(s), {len(memory.pending())} pending")
    if not facts:
        print("         tip: run  python seed_memory.py  to tell Nova about yourself")
except Exception as e:
    check("memory", False, "", str(e))

try:
    import nova_tools

    check("tools registered", len(nova_tools.REGISTRY) > 0,
          f"{len(nova_tools.REGISTRY)} tools")
except Exception as e:
    check("tools", False, "", str(e))

check(".gitignore protects secrets",
      all(s in open(os.path.join(BASE, ".gitignore")).read()
          for s in ("credentials.json", "token.json"))
      if os.path.exists(os.path.join(BASE, ".gitignore")) else False,
      fix="add credentials.json and token.json to .gitignore")

# ── summary ───────────────────────────────────────────────────────────────
fails = [r for r in results if r[0] == FAIL]
warns = [r for r in results if r[0] == WARN]

print("\n" + "=" * 62)
if not fails:
    print(f"  READY — {len(results) - len(warns)} passed"
          + (f", {len(warns)} optional missing" if warns else ""))
    print("\n  next:  python3 brain.py            talk to Nova (text)")
    if warns:
        print("\n  optional:")
        if not has("whisper") or not has("TTS"):
            print("    pip install openai-whisper TTS sounddevice   then ./run.sh voice")
        if not os.path.exists(cred):
            print("    download credentials.json                   then python3 google_auth.py")
else:
    print(f"  {len(fails)} BLOCKING ISSUE(S):")
    for _, label, fix in fails:
        print(f"    - {label}\n      {fix}")
print("=" * 62 + "\n")

sys.exit(1 if fails else 0)
