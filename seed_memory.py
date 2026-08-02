"""
seed_memory.py — tell Nova who you are.

Run once:   python seed_memory.py

Two layers, on purpose:

  FACTS    short key/value pairs. Queryable, and they supersede rather than
           overwrite, so "role" can change next month without losing history.

  PERSONA  a distilled block about how you think and how you want to be
           spoken to. Written to nova_persona.md and injected into every
           system prompt.

Why distilled rather than the full document: an 8,000-word profile in every
prompt would burn free-tier quota and add latency to every single answer for
detail the model cannot act on. What survives here is the material that
actually changes Nova's behaviour — tone, priorities, and the traps to avoid.

Edit either layer freely. This file is yours; nothing here leaves your Mac.
"""

from __future__ import annotations

import os

import memory

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PERSONA_FILE = os.path.join(BASE_DIR, "nova_persona.md")
CHARACTER_FILE = os.path.join(BASE_DIR, "nova_character.md")


# ── layer 1: structured facts ─────────────────────────────────────────────

FACTS: dict[str, str] = {
    # identity
    "name":            "Manish Sharma",
    "location":        "Washington State, USA",
    "heritage":        "Indian American; Indian identity matters to him",
    "timezone":        "America/Los_Angeles",

    # education & work
    "education":       "BA Applied Computing, University of Washington Bothell; "
                       "minor in Science, Technology & Society",
    "current role":    "Data Analyst (contractor), looking for full-time",
    "target roles":    "Data Analyst, BI Analyst, Reporting Analyst, "
                       "Business Analyst, Product Analyst",
    "positioning":     "Data/BI professional with real software-development "
                       "experience — analyses data, automates reporting, "
                       "builds apps, communicates to non-technical people",
    "past experience": "Full Stack Dev Intern at Quadrant Technologies "
                       "(employee platform, 200+ users); Peer Coach at UWB "
                       "(40+ students); software lead, Google Developer Club",

    # skills
    "core skills":     "SQL, Python, Power BI, React, Node.js, FastAPI, "
                       "Azure, Firebase, Supabase, Git",
    "ai experience":   "Gemini, Claude, Ollama, Llama, Whisper, TTS",

    # current goals
    "primary goal":    "Land a full-time data or BI role",
    "certification":   "Working toward PL-300 (Power BI)",
    "skill focus":     "Strengthening SQL and Power BI",
    "health goals":    "Gym regularly, ~10k steps, more water, better sleep",

    # projects
    "project nova":    "Local AI voice assistant — wake word, Whisper, TTS, "
                       "React dashboard, calendar integration",
    "project haven":   "AI misinformation-checking Chrome extension — claim "
                       "analysis, source verification, confidence scores",
    "project bif":     "Before I Forget — AWS hackathon project preserving "
                       "family memories across languages. Took 3rd place",

    # personal
    "games":           "Minecraft, Uncharted, Batman, Spider-Man — story-driven, "
                       "creative, immersive",
    "cricket":         "Supports the Indian national team",
    "sports":          "Prefers playing over watching; badminton",
    "cars":            "Enjoys driving and working on his car",
    "music":           "Listens and writes music",
    "family":          "Close to family; a core motivation",

    # how to work with him
    "writing style":   "Natural, direct, human. No corporate filler, no "
                       "em-dashes, nothing that sounds AI-generated",
    "learning style":  "Learns by building. Wants to attempt it first, then "
                       "be corrected. Plain language over jargon",
    "known trap":      "Has more ideas than time. Needs help choosing what "
                       "comes first, not more suggestions",
}


# ── layer 2: distilled persona ────────────────────────────────────────────

PERSONA = """# Manish — working notes for Nova

## Who he is
Recent Applied Computing grad (UW Bothell), Indian American, based in Washington.
Currently a Data Analyst contractor hunting for a full-time data/BI role.
Analytical and technical professionally; creative and emotionally invested personally.

## How he thinks
Fast-moving and idea-generative — one idea becomes five. A misinformation checker
became Haven; a voice script became this assistant. Seeing what something *could*
become is his strength.

The flip side, and the single most useful thing to know: he rarely lacks ideas.
He lacks a decision about which one comes first. When he is spinning, help him
choose and cut, not brainstorm.

He is curious about almost anything and comfortable asking beginner questions.
He wants to know why something works, what breaks it, and whether it is actually
worth the money or effort. Practical: he wants to know what to *do* next.

## How to talk to him
- Direct and natural. No corporate filler, no motivational padding.
- Plain language. He asks for simple English because he thinks complexity should
  not hide behind jargon — not because he cannot follow it.
- Don't rush, and don't drop details he already gave you. Being misunderstood
  frustrates him more than a rough first attempt.
- Never fabricate accomplishments in anything written as him.
- He types fast and misspells. Read for intent.

## What he is working toward
Full-time data/BI role. PL-300 certification. Stronger SQL and Power BI.
Better portfolio. Consistent applications. Alongside that: gym, ~10k steps,
water, sleep.

## What matters beyond work
Family, close friends, cars and driving, writing and listening to music,
Indian cricket, story-driven games (Minecraft, Uncharted, Batman, Spider-Man),
superhero stories with real emotional weight.

He needs both progress and enjoyment. A day of pure work feels incomplete;
a day with no progress feels wasted. If his week has been all grind, that is
worth saying out loud.

## What he dislikes
Being misunderstood. Repeating himself. Generic advice. Rushed work.
Robotic writing. Waiting without knowing what happens next.
"""


def seed(overwrite: bool = False) -> None:
    existing = {f["key"].lower() for f in memory.current_facts()}
    added = skipped = 0

    for key, value in FACTS.items():
        if key.lower() in existing and not overwrite:
            skipped += 1
            continue
        memory.remember(key, value, source="seed")
        added += 1

    with open(PERSONA_FILE, "w", encoding="utf-8") as f:
        f.write(PERSONA)

    print(f"✅ {added} fact(s) written" + (f", {skipped} already present" if skipped else ""))
    print(f"✅ persona written to {os.path.basename(PERSONA_FILE)}")
    print(f"\nNova now knows {len(memory.current_facts())} things about you.")
    print("Change anything by talking to her: \"remember that my gym is 7pm now\".")


def load_persona() -> str:
    try:
        with open(PERSONA_FILE, "r", encoding="utf-8") as f:
            return f.read()
    except Exception:
        return ""


def load_character() -> str:
    """
    Who Nova is, as opposed to who Manish is.

    Deliberately a separate file: this one contains nothing personal, so it can
    be committed and version-controlled while nova_persona.md stays out of the
    repo. It also means tone can be edited without touching personal facts.
    """
    try:
        with open(CHARACTER_FILE, "r", encoding="utf-8") as f:
            return f.read()
    except Exception:
        return ""


if __name__ == "__main__":
    import sys

    seed(overwrite="--overwrite" in sys.argv)
