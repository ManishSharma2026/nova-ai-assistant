"""
screen.py — let Cass see what you are looking at.

Until now he has been blind to your actual screen. "What's this error?"
meant retyping the error. This closes that: he takes a screenshot and reads
it, so you can point at something and ask.

TWO WAYS TO READ IT

  OCR (default)   macOS Vision, on-device, free, instant, private. Gets you
                  the text — which is what an error message, a stack trace
                  or a form actually is.

  VISION MODEL    Sends the image to Gemini. Understands layout, diagrams,
                  what a button looks like, "why does this look wrong". Costs
                  tokens and the image leaves the machine, so it is opt-in
                  per call rather than the default.

PRIVACY
A screenshot is the most sensitive thing in this project — whatever is on
screen, including anything you had open and forgot about. Nothing is
captured unless you ask, images are written to a temp file and deleted
immediately, and OCR never leaves the Mac. Only the vision path transmits,
and it says so before it does.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import time

BASE = os.path.dirname(os.path.abspath(__file__))
OCR_HELPER = os.path.join(BASE, "ocr.swift")
OCR_BIN = os.path.join(BASE, "readscreen")


def capture(window_only: bool = False) -> str | None:
    """
    Screenshot to a temp file. Returns the path, or None.

    -x suppresses the camera sound: a shutter click every time Cass glances
    at the screen gets old within a day.
    """
    fd, path = tempfile.mkstemp(suffix=".png", prefix="cass-screen-")
    os.close(fd)
    args = ["screencapture", "-x"]
    if window_only:
        args += ["-o", "-l",
                 subprocess.run(
                     ["osascript", "-e",
                      'tell application "System Events" to get id of first window '
                      'of (first process whose frontmost is true)'],
                     capture_output=True, text=True).stdout.strip() or "0"]
    args.append(path)
    try:
        r = subprocess.run(args, capture_output=True, timeout=20)
        if r.returncode == 0 and os.path.getsize(path) > 1000:
            return path
    except Exception:
        pass
    try:
        os.unlink(path)
    except OSError:
        pass
    return None


def _ensure_ocr() -> bool:
    """Build the Vision OCR helper on first use."""
    if os.path.exists(OCR_BIN) and os.access(OCR_BIN, os.X_OK):
        return True
    if not os.path.exists(OCR_HELPER):
        return False
    try:
        r = subprocess.run(["swiftc", "-O", OCR_HELPER, "-o", OCR_BIN],
                           capture_output=True, timeout=180)
        return r.returncode == 0
    except Exception:
        return False


def read_text(window_only: bool = False) -> str:
    """Everything readable on screen, via on-device OCR."""
    path = capture(window_only)
    if not path:
        return "Couldn't take a screenshot — check Screen Recording permission."

    try:
        if not _ensure_ocr():
            return ("Screen reading needs the OCR helper. It builds itself on "
                    "first use and needs Xcode command line tools: "
                    "xcode-select --install")
        r = subprocess.run([OCR_BIN, path], capture_output=True,
                           text=True, timeout=30)
        text = (r.stdout or "").strip()
        if not text:
            return "Nothing readable on screen."
        if len(text) > 6000:
            text = text[:6000] + "\n… (truncated)"
        return text
    finally:
        try:
            os.unlink(path)          # never leave screenshots lying around
        except OSError:
            pass


def describe(question: str = "") -> str:
    """
    Ask a vision model about the screen. This TRANSMITS the image.

    Only worth it when the answer is not in the text: layout problems, chart
    reading, "which button do I press". For an error message OCR is faster,
    free, and never leaves the Mac.
    """
    path = capture()
    if not path:
        return "Couldn't take a screenshot."

    try:
        import base64

        from google import genai
        from google.genai import types

        key = os.getenv("GEMINI_API_KEY")
        if not key:
            return "No Gemini key, so I can't look at the screen — but I can "\
                   "read the text off it if that helps."

        img = open(path, "rb").read()
        client = genai.Client(api_key=key)
        prompt = question or ("What is on this screen? Two sentences, plain "
                              "language, no markdown.")
        resp = client.models.generate_content(
            model=os.getenv("NOVA_VISION_MODEL", "gemini-flash-latest"),
            contents=[types.Part.from_bytes(data=img, mime_type="image/png"),
                      prompt],
        )
        return (resp.text or "").strip() or "I couldn't make sense of that."
    except Exception as e:
        return f"Couldn't look at the screen: {e}"
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


if __name__ == "__main__":
    import sys

    if "--describe" in sys.argv:
        print(describe(" ".join(a for a in sys.argv[1:] if not a.startswith("--"))))
    else:
        t = read_text()
        print(t[:2000])
