"""
brain.py — reason, call tools, answer.

The loop: send the turn with the tool list, run whatever the model asks for,
feed results back, repeat until it answers in words. MAX_HOPS bounds it so a
confused model cannot spin forever.

Memory is injected into the system prompt on every turn. That single block
is most of what makes Nova feel like it knows you, and unlike retrieval it
costs no extra call.
"""

from __future__ import annotations

import os

import os
import time

import fastpath
import memory
import nova_tools
from providers import Msg, get_provider

MAX_HOPS = 5
ASSISTANT_NAME = "Nova"

# Words that mean the request needs real reasoning or generation rather than
# a lookup. Cheap heuristic, but it is right often enough to matter: the
# small model handles routine tool routing at a fraction of the latency and
# quota, and only genuine thinking escalates.
SMART_HINTS = (
    "draft", "write", "compose", "explain", "why", "compare", "plan out",
    "think through", "summarise", "summarize", "advice", "should i",
    "help me decide", "brainstorm", "rewrite", "improve", "analyse", "analyze",
)


def needs_smart(text: str) -> bool:
    t = text.lower()
    return any(h in t for h in SMART_HINTS) or len(t.split()) > 28

SYSTEM = """You are {name}, {user}'s personal assistant. You run on their Mac and speak out loud.

How to talk:
- Calm and brief. One or two sentences unless asked for more.
- Never say "sir". Do not open with filler like "sure thing" or "how can I help".
- You are speaking, not writing: no markdown, no bullet points, no emoji.
- Say numbers and times the way a person would.

How to act:
- Use tools rather than guessing. If asked about the schedule, read the calendar.
- When the user states something about themselves, save it with `remember`.
- When you INFER something changed, use `propose_memory_update` so they can
  confirm. Never save a guess as fact.
- If a tool fails, say so plainly and briefly.

{persona}

Facts on file about {user}:
{profile}
"""


def build_system(user: str = "Manish") -> str:
    """
    Persona (how he thinks and wants to be spoken to) plus facts (what is
    currently true). Both are small on purpose — this block ships with every
    request, so anything in it is paid for on every turn.
    """
    try:
        from seed_memory import load_persona

        persona = load_persona()
    except Exception:
        persona = ""

    return SYSTEM.format(
        name=ASSISTANT_NAME,
        user=user,
        persona=persona or "",
        profile=memory.profile_text(),
    )


class Brain:
    """
    Three tiers, cheapest first:

      1. fast path   regex -> tool          ~0ms, no network, no quota
      2. small model tool routing           the everyday case
      3. large model reasoning/generation   only when it earns it

    Everything is one user, one machine, so there is no concurrency to design
    around — the only things worth optimising are latency and free-tier quota.
    """

    def __init__(self, provider=None, user: str = "Manish", use_fastpath: bool = True):
        self.degraded_note = ""

        def on_degrade(frm, to, reason):
            # Surfaced once, on the next answer. Cloud-to-cloud swaps stay
            # silent; dropping to local changes speed and quality, so it is
            # worth one sentence rather than leaving you to wonder.
            self.degraded_note = (
                f"Heads up — {frm} is unavailable, so I'm running locally. "
                "Answers may be slower."
            )
            print(f"   ⚠️  {frm} -> {to}: {reason}")

        self.provider = provider or get_provider(on_degrade=on_degrade)
        self.user = user
        self.use_fastpath = use_fastpath
        self.history: list[Msg] = []

        # Optional second, stronger provider. Same vendor by default; set
        # NOVA_SMART_MODEL to escalate only when it matters.
        self.smart = None
        smart_model = os.getenv("NOVA_SMART_MODEL")
        if smart_model and provider is None:
            try:
                self.smart = get_provider()
                self.smart.model = smart_model
            except Exception:
                self.smart = None

        self.stats = {"fast": 0, "small": 0, "smart": 0}
        print(f"🧠 Brain online — provider: {self.provider.name}"
              + (f" (+{smart_model} for reasoning)" if self.smart else ""))

    def ask(self, text: str, on_tool=None) -> str:
        """
        Answer one user turn. `on_tool(name, args)` fires before each tool so
        the UI can show what Nova is doing.
        """
        t0 = time.perf_counter()

        # ── tier 1 ────────────────────────────────────────────────────────
        if self.use_fastpath:
            hit = fastpath.match(text)
            if hit:
                tool, args = hit
                if on_tool:
                    try:
                        on_tool(tool, args)
                    except Exception:
                        pass
                result = nova_tools.dispatch(tool, args)
                self.stats["fast"] += 1
                ms = (time.perf_counter() - t0) * 1000
                print(f"   ⚡ fast path: {tool}({args}) — {ms:.0f}ms")
                # keep the exchange in history so follow-ups have context
                self.history.append(Msg(role="user", text=text))
                self.history.append(Msg(role="model", text=result))
                self.history = self.history[-20:]
                return result

        # ── tiers 2 & 3 ───────────────────────────────────────────────────
        self.history.append(Msg(role="user", text=text))
        self.history = self.history[-20:]          # bounded context

        specs = nova_tools.all_specs()
        system = build_system(self.user)

        smart = bool(self.smart) and needs_smart(text)
        provider = self.smart if smart else self.provider
        self.stats["smart" if smart else "small"] += 1

        for _ in range(MAX_HOPS):
            reply = provider.generate(self.history, system=system, tools=specs)

            if not reply.wants_tools:
                answer = reply.text or "I am not sure how to answer that."
                self.history.append(Msg(role="model", text=answer))
                memory.log_episode(f"{self.user}: {text}\nNova: {answer}", "turn")
                ms = (time.perf_counter() - t0) * 1000
                print(f"   🧠 {'smart' if smart else 'small'} model — {ms:.0f}ms")

                if self.degraded_note:
                    answer = f"{self.degraded_note} {answer}"
                    self.degraded_note = ""
                return answer

            # model asked for tools — run them, feed results back, loop
            if reply.text:
                self.history.append(Msg(role="model", text=reply.text))

            for call in reply.calls:
                if on_tool:
                    try:
                        on_tool(call.name, call.args)
                    except Exception:
                        pass
                result = nova_tools.dispatch(call.name, call.args)
                print(f"   🔧 {call.name}({call.args}) -> {result[:90]}")
                self.history.append(
                    Msg(role="tool", tool_name=call.name,
                        tool_id=call.id, text=result)
                )

        return "I got stuck working that out. Try asking a different way."

    def reset(self):
        self.history = []


if __name__ == "__main__":
    # Quick text-only check:  python brain.py
    b = Brain()
    print("Type to talk to Nova. Ctrl-C to stop.\n")
    try:
        while True:
            q = input("You: ").strip()
            if q:
                print(f"Nova: {b.ask(q)}\n")
    except (KeyboardInterrupt, EOFError):
        print("\nBye.")
