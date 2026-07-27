"""
list_models.py — what can this key actually use?

Google deprecates model names faster than any doc gets updated, and the error
you get ("no longer available to new users") does not tell you what to switch
to. This asks your key directly, which is the only authoritative answer.

    python3 list_models.py
"""

from __future__ import annotations

import os
import sys


def main() -> int:
    key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    if not key:
        print("GEMINI_API_KEY not set. Run:  source .env")
        return 1

    try:
        from google import genai
    except ImportError:
        print("pip install google-genai")
        return 1

    client = genai.Client(api_key=key)

    try:
        models = list(client.models.list())
    except Exception as e:
        print(f"Could not list models: {e}")
        return 1

    # Not chat models, or not suitable for a tool-calling assistant.
    EXCLUDE = ("embedding", "aqa", "image", "tts", "robotics", "lyria",
               "nano-banana", "deep-research", "antigravity", "computer-use",
               "gemma", "omni")

    usable = []
    for m in models:
        actions = getattr(m, "supported_actions", None) or []
        if "generateContent" not in actions:
            continue
        name = m.name.replace("models/", "")
        if any(x in name for x in EXCLUDE):
            continue
        usable.append(name)

    if not usable:
        print("No suitable text models available to this key.")
        return 1

    print(f"\n{len(usable)} chat-capable model(s):\n")
    for n in sorted(usable):
        print(f"   {n}")

    def version(name: str) -> float:
        """Sort by version number, not alphabetically — '3.6' beats '3.10'
        alphabetically but not numerically, and 'omni' beats both."""
        import re

        m = re.search(r"gemini-(\d+(?:\.\d+)?)", name)
        return float(m.group(1)) if m else 0.0

    def rank(names: list[str]) -> list[str]:
        # '-latest' aliases first: Google repoints them, so they never expire.
        # Then stable over preview. Then highest version.
        return sorted(
            names,
            key=lambda n: (n.endswith("-latest"), "preview" not in n, version(n)),
            reverse=True,
        )

    flash = rank([n for n in usable if "flash" in n and "lite" not in n])
    lite = rank([n for n in usable if "lite" in n])
    pro = rank([n for n in usable if "pro" in n])

    pick = (flash or lite or rank(usable))[0]

    print(f"\nRecommended for Nova:  {pick}")
    if pick.endswith("-latest"):
        print("   (an alias — Google keeps it pointed at the current model,")
        print("    so it cannot go stale the way a pinned version does)")

    print("\nAdd to .env:")
    print(f'   export NOVA_GEMINI_MODEL="{pick}"')
    if pro:
        print(f'   export NOVA_SMART_MODEL="{pro[0]}"      # reasoning + drafting only')
    return 0


if __name__ == "__main__":
    sys.exit(main())
