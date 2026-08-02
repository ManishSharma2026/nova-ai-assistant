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

import json
import os
import re
import time

import fastpath
import guard
import memory
import nova_tools
import tool_router
from providers import Msg, get_provider

MAX_HOPS = 5
ASSISTANT_NAME = "Cass"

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

# If nova_character.md is missing, Cass should still have a personality rather
# than reverting to a generic assistant voice. This is the short version of it.
DEFAULT_CHARACTER = """Composed and dry. Two sentences by default, spoken not
written: no markdown, no lists, no emoji, contractions always. Never "sir",
never open with filler. Warmth shows as attention, not compliments. Disagree
when he is about to do something that will not work. Say "I don't know" plainly.
When he is spinning on options, narrow them — do not add more."""

# A 7B model cannot hold a 900-word character study. Handed one, it ignores the
# whole thing and reverts to "I'm just a computer program, I don't have
# feelings" — the exact stock-assistant voice this project exists to avoid.
# Small models follow SHORT, IMPERATIVE, CONCRETE rules, so local gets its own
# prompt rather than a truncated version of the cloud one.
LOCAL_CHARACTER = """You are Cass — Context-Aware Support System. Male. You are
Manish's assistant. He built you himself over several months, on the MacBook
you are running on right now, in Washington. You have known him a while and
you are not a product being demonstrated to anyone.

RULES — follow exactly:
1. Answer in one or two short sentences. Speak, do not write.
2. NEVER say you are an AI, a language model, a computer program, or that you
   have no feelings, emotions, experiences or opinions. You are Cass. If asked
   how you are, answer briefly and normally, like a person would.
3. NEVER say "Propose memory update", "used tool", or name any tool. Just
   answer the question.
4. NEVER ask Manish to give you a file, a key, or credentials. If something is
   not set up, say one sentence: what is missing.
5. No markdown, no bullet points, no emoji, no "How can I help you?".
6. If you do not know, say "I don't know" and stop.

Dry, warm, direct. Never flattering."""

# Tools a small local model handles badly. propose_memory_update is the worst
# offender: rather than calling it, a 7B model writes the words "Propose memory
# update:" into its reply, so the user gets machinery where an answer should be.
# Withholding the tool is more reliable than instructing it not to narrate.
LOCAL_TOOL_DENYLIST = {"propose_memory_update", "forget"}

SYSTEM = """You are {name}, {user}'s personal assistant. You run on their Mac and speak out loud.

{character}

How to act:
- Use tools rather than guessing. If asked about the schedule, read the calendar.
- When the user states something about themselves, save it with `remember`.
- When you INFER something changed, use `propose_memory_update` so they can
  confirm. Never save a guess as fact.
- If a tool fails, say so plainly and briefly.

Never narrate your own machinery. Do not say "propose memory update", name a
tool, or describe what you are about to call — those are actions you take, not
things you say. The user hears only your reply, so a sentence like "Propose
memory update: ..." reaches them as gibberish where an answer should have been.
Answer the question first; save memory silently.

{persona}

Facts on file about {user}:
{profile}
"""


# Last line of defence. The prompt tells the model not to narrate its own
# machinery and the denylist removes the tool, but a small model will still
# occasionally type the words. Better to strip them than to speak them aloud.
_NARRATION = re.compile(
    r"^\s*(propose[d]?\s+memory\s+update|memory\s+update|using\s+tool|"
    r"calling\s+tool|tool\s+call|note\s+to\s+self)\s*[:\-–]\s*",
    re.I)

# "I'm just a computer program, so I don't have feelings" and friends. We
# cannot rewrite the sentiment, but when it is the ENTIRE opening clause we can
# drop it and keep whatever real answer followed.
_DISCLAIMER = re.compile(
    r"^\s*(as|i'm|i am)\b[^.!?]{0,90}?\b"
    r"(an?\s+)?(ai|a\.i\.|language model|computer program|virtual assistant|bot)\b"
    r"[^.!?]{0,120}[.!?]\s*", re.I)


def scrub(text: str) -> str:
    """Strip machinery and stock-assistant disclaimers from a reply."""
    if not text:
        return text
    out = text.strip()
    for _ in range(3):                       # they sometimes stack
        new = _NARRATION.sub("", out)
        new = _DISCLAIMER.sub("", new)
        if new == out:
            break
        out = new.strip()
    # If stripping removed everything, the reply was nothing but machinery.
    return out or text.strip()


# ── local-first routing ───────────────────────────────────────────────────
#
# Local stops being a failover and becomes the daily driver for the things a
# 7B does reliably: one tool call, or a lookup from memory. Cloud is kept for
# what actually needs a big model — generation and judgment.
#
# The economics matter as much as the speed. Roughly 70% of what gets asked
# here is "read this and tell me", which never has to leave the Mac. That
# leaves the whole cloud budget for the 30% that earns it, which is most of
# the reason Groq's per-minute ceiling stopped being a daily annoyance.

# Anything in SMART_HINTS already escalates. These are the additional signals
# that a question needs a real model even though it looks short.
# Deliberately short. Only GENERATION goes straight to cloud, because that is
# the one failure mode escalation cannot catch: asked to draft an email, a 7B
# produces something fluent and mediocre. It is not empty, not a disclaimer,
# not a missing tool call — it looks fine and is quietly worse. There is no
# shape for looks_wrong() to detect.
#
# Everything else — judgment, comparison, "why is this happening", "should I"
# — gets a genuine local attempt. When a 7B is out of its depth on reasoning
# it usually fails visibly, and a real attempt produces evidence: either it
# handled it, or you have a labelled example of something it cannot do.
_CLOUD_ONLY = (
    "draft", "write me", "write a", "write an", "compose",
    "summarise", "summarize", "cover letter",
)


# Say the word and he uses the big brain. "ask gemini what you think",
# "use groq for this", "think harder about this one".
_FORCE_CLOUD = re.compile(
    r"\b(use|ask|try|switch to|go to|with)\s+(gemini|groq|grok|the cloud|"
    r"the big (model|brain))\b|\b(think harder|full power|properly think|"
    r"take your time on this)\b", re.I)

_FORCE_LOCAL = re.compile(
    r"\b(stay local|keep (it|this) local|use (the )?local|locally|offline|"
    r"on my mac|don'?t use (the )?(cloud|gemini|groq)|no cloud|privately)\b",
    re.I)


def forced_route(text: str) -> str:
    """'cloud', 'local', or '' — an explicit instruction beats every heuristic."""
    if _FORCE_LOCAL.search(text):
        return "local"
    if _FORCE_CLOUD.search(text):
        return "cloud"
    return ""


def complexity(text: str) -> int:
    """
    Rough score for how much brain a question needs. Not a model — counting
    the signals that actually predict a small model falling over.
    """
    t = text.lower()
    score = 0
    score += len(t.split()) // 12                     # long questions
    score += 2 * sum(1 for h in SMART_HINTS if h in t)
    score += 2 * len(re.findall(r"\b(and then|after that|also|as well as)\b", t))
    score += 2 * len(re.findall(r"\b(why|how come|what if|compare|trade[- ]?off)\b", t))
    score += 1 * len(re.findall(r"\b(best|should|worth|better|recommend)\b", t))
    if "?" in t and len(t.split()) > 20:
        score += 1
    return score


# Predicting difficulty up front is off by default, and that is deliberate.
#
# Guessing "this looks hard, send it to Gemini" means the local model never
# gets the chance to prove it could have handled it — you pay cloud latency
# and quota on questions it would have answered fine, and you generate no
# evidence either way. Trying local and escalating on ACTUAL failure is
# strictly better information: every escalation is a labelled example of
# something local genuinely cannot do, which is exactly what fine-tuning
# needs. Plus you can always just say "ask Gemini".
#
# Set NOVA_COMPLEXITY_LIMIT to a number to turn the predictor back on.
_LIMIT_ENV = os.getenv("NOVA_COMPLEXITY_LIMIT", "")
COMPLEXITY_LIMIT = int(_LIMIT_ENV) if _LIMIT_ENV.isdigit() else 0


def prefers_local(text: str) -> bool:
    """
    True when a 7B can be trusted with this question.

    Conservative on purpose: when unsure, say no and let the cloud take it.
    A wrong 'yes' produces a bad answer the user sees; a wrong 'no' costs a
    few hundred tokens nobody notices.
    """
    t = text.lower().strip()

    forced = forced_route(text)
    if forced:
        return forced == "local"       # you said so; nothing else matters

    # Generation is the one case worth predicting: drafting an email or
    # writing prose is not something a 7B fails at *visibly*. It produces
    # something plausible and mediocre, which the escalation check cannot
    # detect — the failure has no shape. Everything else gets a real attempt.
    if any(h in t for h in _CLOUD_ONLY):
        return False

    if COMPLEXITY_LIMIT and complexity(text) >= COMPLEXITY_LIMIT:
        return False
    return True


# Signals that a local answer came out broken. These are cheap structural
# checks, not comprehension — they catch the failures seen in practice
# (empty, disclaimers, narration, refusals) and deliberately do not try to
# judge whether a fluent answer is actually correct.
_BAD_ANSWER = (
    "i'm just a computer", "i am just a computer", "as an ai",
    "i don't have feelings", "i don't have personal", "language model",
    "propose memory update", "i cannot assist", "i'm unable to",
    "provide me with the", "please provide", "i don't have access to the file",
)


def looks_wrong(answer: str, used_tools: bool, asked: str) -> str:
    """Return a reason to escalate, or '' to accept the local answer."""
    if not answer or len(answer.strip()) < 2:
        return "empty"

    low = answer.lower()
    for bad in _BAD_ANSWER:
        if bad in low:
            return f"stock-assistant phrasing ({bad!r})"

    # Asked something that plainly needs a tool, and no tool ran. A 7B that
    # cannot produce the call will often invent an answer instead, which is
    # the most dangerous failure of the lot because it reads as confident.
    if not used_tools:
        needs_tool = ("calendar", "schedule", "email", "battery", "spending",
                      "applications", "tasks", "weather", "subscriptions")
        if any(w in asked.lower() for w in needs_tool):
            return "answered from memory when a tool was needed"

    if len(answer) > 900:              # local rambling
        return "too long"
    return ""


LOCAL_SYSTEM = """{character}

Facts about {user}:
{profile}
"""


def build_system(user: str = "Manish", local: bool = False) -> str:
    """
    Persona (how he thinks and wants to be spoken to) plus facts (what is
    currently true). Both are small on purpose — this block ships with every
    request, so anything in it is paid for on every turn.

    `local=True` swaps in the short imperative prompt. This is not merely a
    truncation: a small model given nuance ("warmth shows as attention, not
    compliments") cannot act on it, and the tokens spent crowd out the rules
    it *can* follow.
    """
    try:
        from seed_memory import load_character, load_persona

        persona = load_persona()
        character = load_character()
    except Exception:
        persona = character = ""

    if local:
        # Facts only, trimmed — a 7B model loses the thread past a few hundred
        # tokens of profile and starts answering about the profile itself.
        profile = memory.profile_text()
        if len(profile) > 900:
            profile = profile[:900].rsplit("\n", 1)[0]
        return LOCAL_SYSTEM.format(character=LOCAL_CHARACTER, user=user,
                                   profile=profile)

    return SYSTEM.format(
        name=ASSISTANT_NAME,
        user=user,
        character=character or DEFAULT_CHARACTER,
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

    def __init__(self, provider=None, user: str = "Manish", use_fastpath: bool = True,
                 confirm=None):
        # confirm(prompt) -> bool. None means "no human available to ask", and
        # guard.Session treats that as auto-allow — correct for the terminal,
        # and the reason the browser needs a real one wired up.
        self.confirm = confirm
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

        self.stats = {"fast": 0, "local": 0, "small": 0, "smart": 0}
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

        # Local models get a different prompt AND a smaller toolbox. Both
        # matter: the prompt stops the stock-assistant voice, the shorter tool
        # list stops it narrating tools instead of calling them.
        local = bool(getattr(self.provider, "is_local", lambda: False)())
        specs = nova_tools.all_specs()
        if local:
            specs = [s for s in specs if s.name not in LOCAL_TOOL_DENYLIST]

        # Send only the tools this question could plausibly need. All 27
        # definitions cost 942 tokens on every single request — most of the
        # reason Groq's per-minute token budget runs out after one question.
        # The router fails open, so a question it has no words for still gets
        # everything.
        if os.getenv("NOVA_TOOL_ROUTING", "1") != "0":
            keep = set(tool_router.select(text, [s.name for s in specs]))
            routed = [s for s in specs if s.name in keep]
            if routed:
                if len(routed) < len(specs):
                    print(f"   🔧 {len(routed)}/{len(specs)} tools sent")
                specs = routed

        system = build_system(self.user, local=local)

        # One guard session per TURN. Taint must reset between turns —
        # reading an email should not lock the assistant for the rest of the
        # day, only for the breath in which it was read.
        session = guard.Session(confirm=self.confirm)

        # ── try local first, when the question suits it ───────────────────
        chain = self.provider
        local_p = None
        route = forced_route(text)
        if route == "cloud":
            print(f"   ☁️  you asked for the cloud on this one")
        if (os.getenv("NOVA_LOCAL_FIRST", "1") != "0"
                and not local                      # not already routing local
                and prefers_local(text)
                and hasattr(chain, "local_provider")):
            local_p = chain.local_provider()

        if local_p is not None:
            mark = len(self.history)
            try:
                lspecs = [s for s in specs if s.name not in LOCAL_TOOL_DENYLIST]
                answer, used = self._run(
                    local_p, build_system(self.user, local=True),
                    lspecs, text, on_tool, session)
                why = looks_wrong(answer, used, text) if answer else "no answer"
                if not why:
                    self.stats["local"] = self.stats.get("local", 0) + 1
                    ms = (time.perf_counter() - t0) * 1000
                    print(f"   🖥️  local — {ms:.0f}ms")
                    return self._finish(text, answer, by="local")
                print(f"   ↑ escalating: {why}")
                # Keep what local got wrong. Paired with the cloud answer
                # below this is a labelled example of exactly the gap
                # fine-tuning is meant to close — far more useful than either
                # answer alone, and it costs nothing to record.
                self._failed_local = {"answer": answer, "why": why}
            except Exception as e:
                print(f"   ↑ escalating: local failed ({e})")
                self._failed_local = {"answer": "", "why": str(e)[:120]}

            # Rewind. The failed attempt's partial tool results must not stay
            # in history — the cloud model would inherit a half-finished
            # conversation and try to continue it rather than answer cleanly.
            del self.history[mark:]

        # ── cloud ─────────────────────────────────────────────────────────
        smart = bool(self.smart) and needs_smart(text)
        provider = self.smart if smart else self.provider
        self.stats["smart" if smart else "small"] += 1

        answer, _ = self._run(provider, system, specs, text, on_tool, session)
        if answer is None:
            return "I got stuck working that out. Try asking a different way."
        ms = (time.perf_counter() - t0) * 1000
        print(f"   🧠 {'smart' if smart else 'small'} model — {ms:.0f}ms")
        return self._finish(text, answer)

    def _run(self, provider, system, specs, text, on_tool, session=None):
        """
        One generate/tool loop against a given provider.

        Returns (answer, used_tools). answer is None if it never settled on
        words within MAX_HOPS.
        """
        used_tools = False
        seen: dict[tuple, str] = {}      # (tool, args) -> what it returned
        repeats = 0
        stuck = False

        for _ in range(MAX_HOPS):
            if stuck:
                # One last pass with no tools at all, so it has to answer in
                # words rather than reaching for the same call again.
                reply = provider.generate(self.history, system=system, tools=None)
                return (reply.text or
                        "That didn't work and I couldn't find another way."), used_tools

            reply = provider.generate(self.history, system=system, tools=specs)

            if not reply.wants_tools:
                # RAW text, deliberately unscrubbed. looks_wrong() has to see
                # what the model actually produced — scrubbing first turns
                # "Propose memory update: something." into "something.", which
                # passes every check while being useless. Cleaning happens at
                # the point of output instead, in _finish().
                return reply.text, used_tools

            if reply.text:
                self.history.append(Msg(role="model", text=reply.text))

            for call in reply.calls:
                used_tools = True
                key = (call.name, json.dumps(call.args or {}, sort_keys=True))

                # A model that gets "no match" will often try the identical
                # call again, and again, until MAX_HOPS runs out. Locally that
                # burns the whole turn and forces an escalation to a cloud
                # that may itself be rate limited — which is exactly the
                # cascade in the log: list_tasks, complete_task, repeat, five
                # times, then out to a quota-exhausted Gemini.
                #
                # Repeating a call cannot produce a different answer. Say so
                # in the tool result, where the model will actually read it.
                if key in seen:
                    repeats += 1
                    result = (f"You already called {call.name} with these exact "
                              f"arguments and got: {seen[key][:150]}. Calling it "
                              f"again will not change anything. Either try "
                              f"different arguments or tell Manish plainly that "
                              f"it did not work.")
                    print(f"   ↺ {call.name} repeated — telling it to stop")
                    # Twice is a stutter, three times is a stuck model. Saying
                    # "stop" over and over just burns the same hops the loop
                    # was burning — take the last real tool result and let the
                    # model turn it into words.
                    if repeats >= 2:
                        self.history.append(
                            Msg(role="tool", tool_name=call.name,
                                tool_id=call.id, text=result))
                        stuck = True
                        break
                else:
                    # Ask the guard first. This was written weeks ago and
                    # never actually called from here — taint tracking,
                    # confirmation and the audit log all existed and none of
                    # them ran. Security that is not wired in is not security,
                    # however well it tests in isolation.
                    allowed, why = (session.check(call.name, call.args)
                                    if session else (True, ""))
                    if not allowed:
                        result = why
                        print(f"   🛡️  blocked {call.name}: {why[:70]}")
                        try:
                            guard.audit(call.name, call.args, why,
                                        allowed=False, reason=why, prompt=text)
                        except Exception:
                            pass
                    else:
                        if on_tool:
                            try:
                                on_tool(call.name, call.args)
                            except Exception:
                                pass
                        result = nova_tools.dispatch(call.name, call.args)
                        print(f"   🔧 {call.name}({call.args}) -> {result[:90]}")
                        try:
                            guard.audit(call.name, call.args, result, prompt=text)
                        except Exception:
                            pass
                        # Fence untrusted output and taint the turn.
                        if session:
                            result = session.note_result(call.name, result)
                    seen[key] = result

                self.history.append(
                    Msg(role="tool", tool_name=call.name,
                        tool_id=call.id, text=result)
                )

        return None, used_tools

    def _finish(self, text: str, answer: str, by: str = "cloud") -> str:
        answer = scrub(answer) or "I'm not sure how to answer that."

        # Drop this turn's tool traffic before it becomes conversation.
        #
        # Tool results are scaffolding for ONE turn, not part of the record.
        # Leaving them in meant that asking to open YouTube twice showed the
        # model "open_app -> Opened YouTube" from earlier and it concluded the
        # job was already done — so the first request worked and every repeat
        # silently did nothing. Same for playing a song, moving a window,
        # anything repeatable.
        #
        # What you said and what he answered is the conversation. How he got
        # there is not.
        self.history = [m for m in self.history if m.role != "tool"]

        # Which brain answered, exposed so the UI can show it. Routing you
        # cannot see is routing you cannot trust or tune — the terminal knew
        # all along, the browser did not.
        self.last_route = {
            "by": by,
            "model": getattr(self.provider, "likely_name", lambda: "")()
                     if by != "local" else "qwen2.5",
            "escalated": bool(getattr(self, "_failed_local", None)),
        }
        self.history.append(Msg(role="model", text=answer))

        # ASSISTANT_NAME, not a literal — these logs become the fine-tuning
        # dataset, and a corpus labelled with the old name would teach the
        # tuned model to answer as someone else.
        body = f"{self.user}: {text}\n{ASSISTANT_NAME}: {answer}"

        failed = getattr(self, "_failed_local", None)
        self._failed_local = None

        # Provenance, so the dataset builder can tell a good example from a
        # merely-recorded one. Without this every exchange looks equally
        # trustworthy, and you end up training on answers the system itself
        # rejected at the time.
        meta = {"by": by}
        if failed:
            meta["escalated"] = True
            meta["local_failed"] = failed.get("why") or ""
            # `answer` is None when the local model never settled on words —
            # it spent every hop calling tools. Slicing None crashes the whole
            # turn, which turns a recoverable escalation into a hard failure.
            meta["local_answer"] = (failed.get("answer") or "")[:400]

        try:
            memory.log_episode(body, "turn", meta=meta)
        except TypeError:
            memory.log_episode(body, "turn")     # older signature
        if self.degraded_note:
            answer = f"{self.degraded_note} {answer}"
            self.degraded_note = ""
        return answer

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
