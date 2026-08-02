"""
memory.py — what Nova knows about you.

Two design decisions worth stating, because they are what keep memory
useful past the first month:

1. FACTS SUPERSEDE, THEY DO NOT OVERWRITE.
   "Gym is 6pm" becoming "Gym is 7pm" does not erase the old fact; it marks
   it superseded and records when. Nothing is lost, contradictions are
   visible, and Nova can answer "since when?".

2. WRITES ARE PROPOSED, NOT ASSUMED.
   Anything Nova infers lands in `pending` until you confirm it. Silent
   accumulation is how assistant memory rots — one bad inference becomes
   permanent and quietly poisons every later answer. Things you state
   outright are trusted immediately.

Storage is a single JSON file so you can open it, read it, and fix it by
hand. No database to stand up for v1.
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# Overridable so tests, experiments and anything running Brain.ask() for a
# check can point somewhere disposable. Without this, every test that exercises
# the reasoning loop silently appends fake exchanges to the real file — and
# since these episodes become the fine-tuning corpus, that is training data
# poisoned with strings a model invented for a mock. It has already happened
# once here; the env var is cheaper than remembering not to do it.
#
#     NOVA_MEMORY_FILE=/tmp/scratch.json python3 whatever.py
MEMORY_FILE = os.getenv("NOVA_MEMORY_FILE") or os.path.join(BASE_DIR, "nova_memory.json")

_EMPTY = {"facts": [], "pending": [], "episodes": []}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _load() -> dict:
    if not os.path.exists(MEMORY_FILE):
        return json.loads(json.dumps(_EMPTY))
    try:
        with open(MEMORY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        for k, v in _EMPTY.items():
            data.setdefault(k, list(v))
        return data
    except Exception:
        return json.loads(json.dumps(_EMPTY))


def _save(data: dict) -> None:
    tmp = MEMORY_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, MEMORY_FILE)          # atomic: never a half-written file


# ── reading ───────────────────────────────────────────────────────────────

def current_facts() -> list[dict]:
    """Only facts that have not been superseded."""
    return [f for f in _load()["facts"] if not f.get("superseded_by")]


def recall(key: str) -> str | None:
    key = key.strip().lower()
    for f in current_facts():
        if f["key"].lower() == key:
            return f["value"]
    return None


def profile_text(limit: int = 60) -> str:
    """
    Render memory for the system prompt. Small and always included — this
    alone is most of what makes Nova feel like it knows you, and it costs
    no retrieval step.
    """
    facts = current_facts()[:limit]
    if not facts:
        return "(nothing recorded yet)"
    return "\n".join(f"- {f['key']}: {f['value']}" for f in facts)


def history(key: str) -> list[dict]:
    """Every version of a fact, oldest first — the 'since when?' answer."""
    key = key.strip().lower()
    return [f for f in _load()["facts"] if f["key"].lower() == key]


# ── writing ───────────────────────────────────────────────────────────────

def remember(key: str, value: str, source: str = "user") -> dict:
    """
    Record a fact now, superseding any current one with the same key.
    Use for things the user stated outright.
    """
    data = _load()
    new = {
        "id": uuid.uuid4().hex[:12],
        "key": key.strip(),
        "value": value.strip(),
        "source": source,
        "created": _now(),
        "superseded_by": None,
    }
    for f in data["facts"]:
        if f["key"].lower() == key.strip().lower() and not f.get("superseded_by"):
            f["superseded_by"] = new["id"]
            f["superseded_at"] = _now()

    data["facts"].append(new)
    _save(data)
    return new


def propose(key: str, value: str, reason: str = "") -> dict:
    """
    Queue an inferred change for confirmation. Nothing is written to facts
    until confirm() is called.
    """
    data = _load()
    item = {
        "id": uuid.uuid4().hex[:12],
        "key": key.strip(),
        "value": value.strip(),
        "reason": reason,
        "old": recall(key),
        "created": _now(),
    }
    data["pending"].append(item)
    _save(data)
    return item


def pending() -> list[dict]:
    return _load()["pending"]


def confirm(proposal_id: str) -> dict | None:
    data = _load()
    for i, p in enumerate(data["pending"]):
        if p["id"] == proposal_id:
            data["pending"].pop(i)
            _save(data)
            return remember(p["key"], p["value"], source="confirmed")
    return None


def reject(proposal_id: str) -> bool:
    data = _load()
    for i, p in enumerate(data["pending"]):
        if p["id"] == proposal_id:
            data["pending"].pop(i)
            _save(data)
            return True
    return False


def forget(key: str) -> bool:
    """Supersede without replacement — the fact stops being current."""
    data = _load()
    hit = False
    for f in data["facts"]:
        if f["key"].lower() == key.strip().lower() and not f.get("superseded_by"):
            f["superseded_by"] = "forgotten"
            f["superseded_at"] = _now()
            hit = True
    if hit:
        _save(data)
    return hit


def log_episode(text: str, kind: str = "note", meta: dict | None = None) -> dict:
    """
    Record an exchange.

    `meta` carries provenance — which model answered, whether it had to
    escalate, and what the local model got wrong if it did. That last one is
    the valuable part: an escalation is a labelled example of something the
    local model genuinely could not handle, paired with an answer that
    worked. Recording exchanges without it means the eventual training set
    cannot distinguish an answer the system trusted from one it rejected and
    replaced.
    """
    data = _load()
    ep = {"id": uuid.uuid4().hex[:12], "kind": kind, "text": text, "at": _now()}
    if meta:
        ep.update(meta)
    data["episodes"].append(ep)
    data["episodes"] = data["episodes"][-500:]      # keep it bounded
    _save(data)
    return ep


if __name__ == "__main__":
    print("Current facts:")
    print(profile_text())
    p = pending()
    if p:
        print(f"\n{len(p)} pending confirmation(s):")
        for item in p:
            print(f"  {item['key']}: {item.get('old')} -> {item['value']}")
