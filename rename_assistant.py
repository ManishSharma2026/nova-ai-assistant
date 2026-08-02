"""
rename_assistant.py — carry memory across a rename.

    python rename_assistant.py --from Nova --to Cass

Three separate problems, which is why this is not a find-and-replace:

1. Episodes are transcript lines ("Nova: ..."). They become the fine-tuning
   dataset, so leaving the old name in teaches your own model to answer to it.
   These get rewritten.

2. Facts about YOU that merely mention the project are none of our business.
   "project nova" is the actual name of the repo, not the assistant's name, and
   rewriting it would be wrong. Facts are left alone unless the key IS the
   assistant's name.

3. Junk the model wrote about itself. A small local model, handed a
   propose_memory_update tool, will cheerfully try to store "Nova = I am a
   helpful AI assistant". That is not a fact about Manish and should never
   have been proposed. Those get dropped.

Writes a timestamped backup first.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
STORE = os.path.join(BASE, "nova_memory.json")

# Phrases that mark a "fact" as the model describing itself rather than
# remembering something about the user.
SELF_DESCRIPTION = re.compile(
    r"\b(i am|i'm) (a|an|your|the)?\s*(helpful|personal|ai|virtual|language)?\s*"
    r"(assistant|ai|model|program|bot)\b", re.I)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="old", required=True)
    ap.add_argument("--to", dest="new", required=True)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    with open(STORE, encoding="utf-8") as f:
        data = json.load(f)

    old, new = a.old, a.new
    changes: list[str] = []

    # 1. episodes — transcript lines
    speaker = re.compile(rf"^{re.escape(old)}:", re.M)
    eps = 0
    for ep in data.get("episodes", []):
        txt = ep.get("text", "")
        if speaker.search(txt):
            ep["text"] = speaker.sub(f"{new}:", txt)
            eps += 1
    if eps:
        changes.append(f"rewrote the speaker label in {eps} episode(s)")

    # 2. pending proposals keyed on the assistant itself
    before = len(data.get("pending", []))
    data["pending"] = [
        p for p in data.get("pending", [])
        if not (p.get("key", "").strip().lower() == old.lower()
                or SELF_DESCRIPTION.search(p.get("value", "")))
    ]
    dropped = before - len(data["pending"])
    if dropped:
        changes.append(f"dropped {dropped} proposal(s) where the model was "
                       f"describing itself rather than remembering you")

    # 3. facts keyed on the assistant's name — same problem, already accepted
    before = len(data.get("facts", []))
    data["facts"] = [
        fct for fct in data.get("facts", [])
        if not (fct.get("key", "").strip().lower() == old.lower()
                or SELF_DESCRIPTION.search(fct.get("value", "")))
    ]
    dropped_f = before - len(data["facts"])
    if dropped_f:
        changes.append(f"dropped {dropped_f} self-describing fact(s)")

    kept = [f["key"] for f in data.get("facts", []) if old.lower() in f.get("key", "").lower()]
    if kept:
        changes.append(f"left alone (genuinely about you): {', '.join(kept)}")

    if not changes:
        print("Nothing to change.")
        return

    print(f"{old} -> {new}")
    for c in changes:
        print(f"  · {c}")

    if a.dry_run:
        print("\n(dry run — nothing written)")
        return

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = f"{STORE}.{stamp}.bak"
    shutil.copy2(STORE, backup)

    tmp = STORE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, STORE)

    print(f"\nWritten. Backup: {os.path.basename(backup)}")


if __name__ == "__main__":
    main()
