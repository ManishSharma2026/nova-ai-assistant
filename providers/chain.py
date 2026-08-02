"""
chain.py — keep Nova alive when a brain goes down.

The problem this solves: get_provider() used to pick one provider at startup
and keep it forever. That protects against a *missing key*, not against a
provider dying mid-use — which is the failure you actually hit. Gemini's free
tier binds at ~250 requests/day; the 251st request just fails, and Nova with
it.

How it works: try the best healthy provider. On failure, classify it, put
that provider on a cooldown that matches the real reset window, and move on.

Cooldowns are reset-aware because Gemini and Groq bind on different axes:

    per-minute wall  -> ~60s          (Groq: 6k tokens/min)
    per-day wall     -> until reset   (Gemini: ~250 req/day)
    bad key          -> whole session (retrying cannot help)
    unreachable      -> short backoff, doubling

Providers are built lazily, so a missing GROQ_API_KEY costs nothing until
the chain actually reaches for it.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

from . import (
    LLMProvider,
    Msg,
    ProviderError,
    ProviderMisconfigured,
    ProviderUnavailable,
    RateLimited,
    Reply,
    ToolSpec,
)

# Cloud first (better tool calling), local last (always available).
DEFAULT_ORDER = ("gemini", "groq", "grok", "mistral", "openrouter", "ollama")
LOCAL = ("ollama",)


def on_battery() -> bool:
    """
    True if running unplugged. Cached briefly — this is checked per request
    and shelling out every time would be silly.
    """
    global _batt_cache, _batt_checked
    now = time.time()
    if now - _batt_checked < 60:
        return _batt_cache

    _batt_checked = now
    _batt_cache = False
    try:
        if sys.platform == "darwin":
            out = subprocess.run(["pmset", "-g", "batt"],
                                 capture_output=True, text=True, timeout=3)
            _batt_cache = "Battery Power" in out.stdout
        else:
            p = "/sys/class/power_supply/AC/online"
            if os.path.exists(p):
                with open(p) as f:
                    _batt_cache = f.read().strip() == "0"
    except Exception:
        pass
    return _batt_cache


_batt_cache = False
_batt_checked = 0.0


def _seconds_until_utc_midnight() -> float:
    now = datetime.now(timezone.utc)
    nxt = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(60.0, (nxt - now).total_seconds())


class _Slot:
    """One provider plus its health."""

    def __init__(self, name: str):
        self.name = name
        self.provider: LLMProvider | None = None
        self.cooldown_until = 0.0
        self.dead = False              # misconfigured; do not retry this run
        self.failures = 0
        self.successes = 0
        self.last_error = ""           # so the HUD can say WHY, not just "not OK"

    @property
    def healthy(self) -> bool:
        return not self.dead and time.time() >= self.cooldown_until

    @property
    def cooling_for(self) -> float:
        return max(0.0, self.cooldown_until - time.time())

    def load(self):
        if self.provider is None:
            from . import _build

            self.provider = _build(self.name)
        return self.provider

    def penalise(self, err: Exception):
        self.failures += 1
        self.last_error = str(err)[:160]

        if isinstance(err, ProviderMisconfigured):
            self.dead = True
            return

        if isinstance(err, RateLimited):
            wait = _seconds_until_utc_midnight() if err.daily else err.retry_after
            self.cooldown_until = time.time() + wait
            return

        # transient: short backoff that doubles, capped at 5 minutes
        self.cooldown_until = time.time() + min(300.0, 15.0 * (2 ** min(self.failures, 5)))


class ChainProvider:
    """
    Quacks like a single provider. `on_degrade(from, to, reason)` fires only
    when the fallback is worth mentioning — swapping between cloud providers
    is invisible; dropping to local is not.
    """

    name = "chain"

    def __init__(self, order: tuple[str, ...] | None = None, on_degrade=None):
        names = order or tuple(
            n.strip() for n in
            os.getenv("NOVA_PROVIDER_ORDER", ",".join(DEFAULT_ORDER)).split(",")
            if n.strip()
        )
        self.slots = [_Slot(n) for n in names]
        self.on_degrade = on_degrade
        self.active: str | None = None
        self._announced: str | None = None   # so we say it once, not every turn

    # ── introspection (doctor.py, debugging) ──────────────────────────────

    def status(self) -> list[dict]:
        return [{
            "name": s.name,
            "healthy": s.healthy,
            "dead": s.dead,
            "cooling_for": round(s.cooling_for),
            "ok": s.successes,
            "failed": s.failures,
            "last_error": s.last_error,
            # A slot that failed and then finished a 30s backoff reports
            # healthy=True, which renders as a confident green OK and hides
            # the fact that it is the reason you dropped to local.
            "flaky": s.failures > 0 and s.successes == 0,
        } for s in self.slots]

    def likely_name(self) -> str:
        """
        Which provider the next call will probably use.

        Needed because the system prompt has to be built *before* generate()
        runs, and a 7B local model needs a completely different prompt to a
        cloud model — short and imperative, or it ignores the persona and
        falls back to stock-assistant voice. Predicting one call ahead is
        accurate in every case except the one where the provider dies mid-call,
        which self-corrects on the next turn.
        """
        slots = self.slots
        if on_battery():
            slots = ([s for s in self.slots if s.name not in LOCAL]
                     + [s for s in self.slots if s.name in LOCAL])
        for s in slots:
            if s.healthy:
                return s.name
        return self.slots[-1].name if self.slots else ""

    def is_local(self) -> bool:
        return self.likely_name() in LOCAL

    def local_provider(self):
        """
        The local provider, loaded, or None.

        Used to run local FIRST for simple questions rather than only as a
        failover. Returns None if local is unhealthy or cannot be built, so
        callers can fall straight through to the normal chain.
        """
        for s in self.slots:
            if s.name in LOCAL and s.healthy:
                try:
                    return s.load()
                except Exception:
                    s.dead = True
                    return None
        return None

    def cloud_healthy(self) -> bool:
        """Is there a cloud provider worth escalating to?"""
        return any(s.healthy for s in self.slots if s.name not in LOCAL)

    # ── the interface everything else uses ────────────────────────────────

    def generate(
        self,
        messages: list[Msg],
        system: str = "",
        tools: list[ToolSpec] | None = None,
    ) -> Reply:
        last_err: Exception | None = None
        tried: list[str] = []

        # On battery, run local last. Counterintuitive but correct: a network
        # call costs almost no power, while generating tokens locally pins the
        # GPU and is one of the fastest ways to drain a laptop.
        slots = self.slots
        if on_battery():
            slots = ([s for s in self.slots if s.name not in LOCAL]
                     + [s for s in self.slots if s.name in LOCAL])

        for slot in slots:
            if not slot.healthy:
                continue

            try:
                provider = slot.load()
            except Exception as e:
                slot.dead = True                 # cannot even construct it
                last_err = e
                continue

            try:
                reply = provider.generate(messages, system=system, tools=tools)
            except ProviderError as e:
                slot.penalise(e)
                last_err = e
                tried.append(slot.name)
                cooling = f" (cooling {slot.cooling_for/60:.0f}m)" if slot.cooling_for > 90 else ""
                print(f"   ↪ {slot.name} failed: {e}{cooling}")
                continue
            except Exception as e:                # unexpected — treat as transient
                slot.penalise(ProviderUnavailable(str(e)))
                last_err = e
                tried.append(slot.name)
                continue

            slot.successes += 1

            # Speak up only when the fallback actually affects the answer:
            # cloud -> local. Swapping between cloud providers is invisible.
            # Note this must also fire on the FIRST request — there is no
            # previous `active` then, but the degradation is just as real.
            if self.on_degrade and slot.name in LOCAL and tried:
                # Name EVERY cloud provider that failed, not just the first.
                # Reporting only tried[0] said "gemini is unavailable" when
                # Gemini and Groq had both died — which reads as "the fallback
                # never fired" when in fact it fired and also failed. That
                # sends you debugging the wrong thing.
                cloud_failed = [n for n in tried if n not in LOCAL]
                if cloud_failed and self._announced != slot.name:
                    self._announced = slot.name
                    try:
                        self.on_degrade(", ".join(cloud_failed), slot.name,
                                        str(last_err or ""))
                    except Exception:
                        pass
            elif slot.name not in LOCAL:
                self._announced = None      # back on cloud; re-arm the notice

            self.active = slot.name
            return reply

        waits = [f"{s.name} {s.cooling_for/60:.0f}m" for s in self.slots
                 if not s.healthy and not s.dead and s.cooling_for > 0]
        detail = f" Cooling down: {', '.join(waits)}." if waits else ""
        raise ProviderUnavailable(
            f"Every provider failed (tried: {', '.join(tried) or 'none'}).{detail} "
            f"Last error: {last_err}"
        )
