"""
build_dataset.py — make training data for your own Cass model.

WHAT FINE-TUNING ACTUALLY BUYS YOU
It teaches style and format, not knowledge. A fine-tuned 3B will not out-think
Gemini. What it will do is Cass's specific job — his voice, and routing your
37 tools correctly — which generic small models are mediocre at. The point is
that the local fallback stops being a downgrade.

WHERE THE DATA COMES FROM
Three sources, blended:

  1. REAL turns from memory (nova_memory.json episodes). Best quality, but
     you have dozens, not thousands.
  2. SYNTHETIC tool calls generated from your own registry — every tool
     crossed with many phrasings. This is the bulk.
  3. DISTILLED from Gemini: ask the big model to produce varied ways you
     might phrase each request, then train the small one to imitate it.

That third one is why you do not have to wait a year to collect data.

    python3 train/build_dataset.py                  # synthetic + real
    python3 train/build_dataset.py --distil 400     # + Gemini phrasings
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")

# Phrasings per tool. Deliberately varied in register — clipped, polite,
# typo'd, spoken — because that is how you actually talk to it.
TEMPLATES: dict[str, list[str]] = {
    "get_datetime": ["what time is it", "time?", "whats the time",
                     "what's the date today", "what day is it"],
    "read_calendar": ["what's on my calendar", "am I free this afternoon",
                      "what do I have today", "anything tomorrow",
                      "whats my schedule", "do I have meetings today"],
    "create_event": ["add gym at 6pm", "put a call with datadog thursday at 2",
                     "schedule study time tomorrow at 9",
                     "book dentist next tuesday 3pm"],
    "open_app": ["open chrome", "launch spotify", "open vs code",
                 "can you open terminal"],
    "open_website": ["open github", "go to linkedin", "pull up gmail"],
    "remember": ["remember my gym is mon wed fri at 6",
                 "note that I live in seattle",
                 "my sister's birthday is august 3rd",
                 "remember I'm saving for japan in october"],
    "recall": ["what do you know about my gym", "when is priya's birthday",
               "what did I say about the japan trip"],
    "forget": ["forget about the gym schedule", "remove what you know about my car"],
    "add_task": ["add a task to renew car insurance",
                 "remind me to call the dentist", "add finish rust chapter 8",
                 "todo: update resume"],
    "list_tasks": ["what are my tasks", "whats on my list", "show my todos"],
    "complete_task": ["mark the dentist task done", "I finished the rust chapter",
                      "completed renew insurance"],
    "weather": ["whats the weather", "do I need a jacket", "is it going to rain"],
    "device_battery": ["how's my battery", "is my phone charged",
                       "what's my macbook at"],
    "log_application": ["I applied to stripe", "log a job at datadog",
                        "add vercel to my tracker, data analyst role"],
    "list_applications": ["what have I applied to", "show my applications"],
    "stale_applications": ["who hasn't replied", "what applications are stale",
                           "anything I should follow up on"],
    "search_email": ["any email from the recruiter", "check my unread mail",
                     "search email for interview"],
    "job_email": ["any replies about jobs", "did anyone respond to my applications"],
    "draft_email": ["draft a follow up to the stripe recruiter",
                    "write a thank you email after the datadog interview"],
    "spending": ["how much have I spent", "what am I spending on food",
                 "am I over budget"],
    "subscriptions": ["what subscriptions do I have", "what am I paying monthly"],
    "savings_goal": ["how's the japan fund", "am I on track for the trip"],
    "finances": ["how are my finances", "give me a money summary"],
}

# Requests that must NOT produce a tool call — the model has to learn when to
# just talk. Without these it fires tools at everything.
CHAT_ONLY = [
    ("thanks", "Anytime."),
    ("hey", "Hey Manish. What's up?"),
    ("what do you think about that", "Depends what matters most to you here — "
     "want me to lay out the trade-offs?"),
    ("I'm tired", "Long day? You could push the applications to tomorrow — "
     "nothing on the list is urgent tonight."),
    ("explain what an index does in sql",
     "It's a lookup structure so the database can find rows without scanning "
     "the whole table. Costs you write speed and disk to gain read speed."),
    ("nevermind", "Okay."),
    ("who are you", "I'm Cass. I keep track of your day, your applications, "
     "and whatever you tell me to remember."),
]

SYSTEM = ("You are Cass, Manish's assistant. Male. Calm and brief, one or "
          "two sentences. Use tools rather than guessing. No markdown, you "
          "are being spoken aloud. Never say you are an AI or a program.")


def load_tools():
    import nova_tools

    return {name: entry["spec"] for name, entry in nova_tools.REGISTRY.items()}


def synth_args(tool: str, phrase: str) -> dict:
    """Plausible arguments for the phrasing, so the model learns extraction."""
    p = phrase.lower()
    if tool == "read_calendar":
        return {"day": "tomorrow" if "tomorrow" in p else "today"}
    if tool == "open_app":
        for a in ("chrome", "spotify", "vs code", "terminal", "safari", "notes"):
            if a in p:
                return {"name": a}
        return {"name": "chrome"}
    if tool == "open_website":
        for s in ("github", "linkedin", "gmail", "youtube", "drive"):
            if s in p:
                return {"site": s}
        return {"site": "github"}
    if tool == "add_task":
        t = p.split("to ", 1)[-1] if " to " in p else p.split(":", 1)[-1]
        return {"title": t.strip() or "new task"}
    if tool == "complete_task":
        return {"title": "dentist" if "dentist" in p else "task"}
    if tool == "remember":
        if "gym" in p:
            return {"key": "gym", "value": "Mon/Wed/Fri 6pm"}
        if "seattle" in p:
            return {"key": "location", "value": "Seattle, WA"}
        if "birthday" in p:
            return {"key": "sister birthday", "value": "August 3"}
        return {"key": "note", "value": phrase}
    if tool == "recall":
        for k in ("gym", "birthday", "japan", "car"):
            if k in p:
                return {"key": k}
        return {"key": "gym"}
    if tool == "forget":
        return {"key": "gym" if "gym" in p else "car"}
    if tool == "log_application":
        for c in ("stripe", "datadog", "vercel", "notion", "figma"):
            if c in p:
                return {"company": c.title()}
        return {"company": "Stripe"}
    if tool == "search_email":
        return {"query": "is:unread newer_than:3d"}
    if tool == "draft_email":
        return {"to": "recruiter@example.com", "subject": "Following up",
                "body": "Hi, just following up on my application. Thanks!"}
    if tool == "spending":
        return {"category": "groceries"} if "food" in p or "grocer" in p else {}
    if tool == "create_event":
        return {"title": "Gym" if "gym" in p else "Meeting", "start": "6 PM"}
    return {}


def build_synthetic(tools) -> list[dict]:
    rows = []
    for tool, phrases in TEMPLATES.items():
        if tool not in tools:
            continue
        for phrase in phrases:
            rows.append({
                "messages": [
                    {"role": "system", "content": SYSTEM},
                    {"role": "user", "content": phrase},
                    {"role": "assistant", "content": "",
                     "tool_calls": [{"name": tool, "arguments": synth_args(tool, phrase)}]},
                ]
            })
    for user, reply in CHAT_ONLY:
        rows.append({"messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": user},
            {"role": "assistant", "content": reply},
        ]})
    return rows


# Replies that must never become training data. Every one of these is a
# behaviour we are actively trying to remove, and a fine-tune learns whatever
# it is shown — train on these and you permanently teach your own model to do
# the exact thing that made you want to train it in the first place.
REJECT = (
    # narrating machinery instead of answering
    "propose memory update", "memory update:", "used tool", "calling tool",
    # stock-assistant disclaimers
    "i'm just a computer", "i am just a computer", "as an ai", "as a language model",
    "i don't have feelings", "i do not have feelings", "i don't have personal",
    "i don't have emotions", "i'm an ai", "i am an ai", "language model",
    # asking the user to hand over things it cannot receive
    "provide me with the", "please provide", "can you give me the file",
    "upload the", "paste the",
    # filler
    "how can i help you", "how can i assist", "is there anything else",
    "sure thing", "certainly!", "i'd be happy to",
)

MAX_REPLY = 420          # matches MAX_RESPONSE_CHARS; longer is not the voice


def is_good(user: str, reply: str) -> tuple[bool, str]:
    """Should this real exchange be trained on? Returns (keep, why_not)."""
    low = reply.lower()

    for bad in REJECT:
        if bad in low:
            return False, f"contains {bad!r}"

    if len(reply) > MAX_REPLY:
        return False, f"too long ({len(reply)} chars)"
    if len(reply.strip()) < 3:
        return False, "empty"
    if len(user.strip()) < 3:
        return False, "no question"
    # Markdown means it was written, not spoken.
    if any(m in reply for m in ("**", "\n- ", "\n* ", "\n1. ", "```", "###")):
        return False, "markdown"
    # Truncated logs teach the model to stop mid-sentence.
    if reply.rstrip().endswith((",", "and", "the", "to", "of", "a")):
        return False, "truncated"

    return True, ""


def load_real(verbose: bool = False) -> list[dict]:
    """
    Real exchanges you have already had — the highest quality source, but only
    the good ones. Filtering is not optional here: the logs contain the failure
    modes, not just the successes.
    """
    try:
        import memory
        from brain import ASSISTANT_NAME

        data = json.load(open(memory.MEMORY_FILE, encoding="utf-8"))
    except Exception:
        return []

    marker = f"\n{ASSISTANT_NAME}:"
    rows, dropped, escalated = [], [], []
    for ep in data.get("episodes", []):
        text = ep.get("text", "")
        if marker not in text:
            continue
        user, _, reply = text.partition(marker)
        user = user.split(":", 1)[-1].strip()
        reply = reply.strip()

        keep, why = is_good(user, reply)
        if not keep:
            dropped.append((user[:40], why))
            continue

        row = {"messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": user},
            {"role": "assistant", "content": reply},
        ]}

        # An escalated turn is the most valuable row in the file. The local
        # model failed here and a bigger one succeeded, so this is precisely
        # the gap fine-tuning exists to close — worth weighting up rather
        # than treating as one example among many.
        if ep.get("escalated"):
            row["weight"] = 3
            row["note"] = f"local failed: {ep.get('local_failed','')[:80]}"
            escalated.append(user[:40])
        elif ep.get("by") == "local":
            # Local already handles this. Training on it teaches nothing new,
            # but it does reinforce the voice, so keep it at normal weight.
            row["weight"] = 1
        else:
            row["weight"] = 2

        rows.append(row)

    total = len(rows) + len(dropped)
    if total:
        print(f"   real exchanges: kept {len(rows)}/{total}, "
              f"dropped {len(dropped)} as bad examples")
        if escalated:
            print(f"   {len(escalated)} of those are escalations — local "
                  f"failed, cloud fixed it. Weighted 3x:")
            for q in escalated[:5]:
                print(f"      · {q!r}")
        if verbose:
            for q, why in dropped:
                print(f"      - {q!r}: {why}")
    return rows


def distil(tools, n: int) -> list[dict]:
    """
    Ask Gemini for more ways you might phrase each request, then train the
    small model on them. This is why you do not need a year of logs.
    """
    try:
        from providers import Msg
        from providers.gemini import GeminiProvider

        p = GeminiProvider()
    except Exception as e:
        print(f"⚠️  distillation needs a Gemini key ({e}) — skipping")
        return []

    rows = []
    per = max(1, n // max(1, len(TEMPLATES)))
    for tool, phrases in TEMPLATES.items():
        if tool not in tools:
            continue
        spec = tools[tool]
        prompt = (
            f"Tool: {tool} — {spec.description}\n"
            f"Existing phrasings: {phrases}\n\n"
            f"Write {per} MORE ways a busy person might ask for this out loud. "
            f"Vary the register: clipped, polite, with typos, spoken. "
            f"One per line, no numbering, no quotes."
        )
        try:
            r = p.generate([Msg(role="user", text=prompt)],
                           system="You produce training phrasings. Output lines only.")
            for line in (r.text or "").splitlines():
                line = line.strip().lstrip("-•0123456789. ").strip()
                if 2 < len(line) < 120:
                    rows.append({"messages": [
                        {"role": "system", "content": SYSTEM},
                        {"role": "user", "content": line},
                        {"role": "assistant", "content": "",
                         "tool_calls": [{"name": tool,
                                         "arguments": synth_args(tool, line)}]},
                    ]})
            print(f"   {tool}: +{per}")
        except Exception as e:
            print(f"   {tool}: failed ({e})")
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--distil", type=int, default=0,
                    help="extra phrasings to generate with Gemini")
    ap.add_argument("--out", default=OUT_DIR)
    a = ap.parse_args()

    tools = load_tools()
    print(f"tools in registry: {len(tools)}")

    rows = build_synthetic(tools)
    print(f"synthetic       : {len(rows)}")

    real = load_real()
    print(f"real exchanges  : {len(real)}")
    rows += real * 3          # weight real data higher than synthetic

    if a.distil:
        print(f"distilling {a.distil} phrasings from Gemini...")
        d = distil(tools, a.distil)
        print(f"distilled       : {len(d)}")
        rows += d

    random.seed(7)
    random.shuffle(rows)
    cut = max(1, int(len(rows) * 0.9))
    train, valid = rows[:cut], rows[cut:]

    os.makedirs(a.out, exist_ok=True)
    for name, part in (("train", train), ("valid", valid)):
        path = os.path.join(a.out, f"{name}.jsonl")
        with open(path, "w", encoding="utf-8") as f:
            for r in part:
                f.write(json.dumps(r) + "\n")
        print(f"wrote {len(part):>5}  {path}")

    print(f"\ntotal {len(rows)} examples")
    if len(rows) < 400:
        print("⚠️  under ~400 examples a LoRA tends to overfit and get worse.")
        print("   Run with --distil 600 to top it up.")
    else:
        print("\nNext:")
        print("   pip install mlx-lm")
        print("   mlx_lm.lora --model Qwen/Qwen2.5-3B-Instruct \\")
        print("     --train --data train/data --iters 600 --batch-size 4")


if __name__ == "__main__":
    main()
