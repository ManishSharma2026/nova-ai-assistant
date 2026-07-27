"""
providers — one interface, swappable brains.

v1 called Ollama directly from think_streaming(). That coupled Nova's
reasoning to one runtime, so switching models meant editing the main loop.
Here everything speaks the same small vocabulary:

    Msg        one turn of conversation
    ToolSpec   something Nova can do
    ToolCall   the model asking to do it
    Reply      what came back

Select with NOVA_LLM_PROVIDER=gemini|ollama. Nothing else changes.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Protocol


# ── vocabulary ────────────────────────────────────────────────────────────

class ProviderError(Exception):
    """Base for anything that should make the chain try the next brain."""


class RateLimited(ProviderError):
    """
    Quota exhausted. `retry_after` is seconds; `daily` distinguishes a
    per-minute wall (wait a moment) from a per-day one (wait for reset) —
    Gemini and Groq bind on different axes, so this matters.
    """

    def __init__(self, msg: str = "", retry_after: float = 60.0, daily: bool = False):
        super().__init__(msg or "rate limited")
        self.retry_after = retry_after
        self.daily = daily


class ProviderUnavailable(ProviderError):
    """Network failure, timeout, 5xx — transient, worth retrying later."""


class ProviderMisconfigured(ProviderError):
    """Bad or missing key. Retrying will not help; disable for the session."""


@dataclass
class Msg:
    role: str                      # "user" | "model" | "tool"
    text: str = ""
    tool_name: str = ""            # set when role == "tool"
    tool_id: str = ""              # OpenAI-compatible APIs correlate by id


@dataclass
class ToolSpec:
    name: str
    description: str
    # JSON-schema-ish: {"city": {"type": "string", "description": "..."}}
    params: dict[str, dict[str, Any]] = field(default_factory=dict)
    required: list[str] = field(default_factory=list)


@dataclass
class ToolCall:
    name: str
    args: dict[str, Any] = field(default_factory=dict)
    id: str = ""


@dataclass
class Reply:
    text: str = ""
    calls: list[ToolCall] = field(default_factory=list)

    @property
    def wants_tools(self) -> bool:
        return bool(self.calls)


class LLMProvider(Protocol):
    name: str

    def generate(
        self,
        messages: list[Msg],
        system: str = "",
        tools: list[ToolSpec] | None = None,
    ) -> Reply:
        ...


# ── factory ───────────────────────────────────────────────────────────────

OPENAI_COMPAT = ("groq", "grok", "mistral", "openrouter")

# Tried in order when the requested provider is unavailable, so a missing
# key or a rate-limited vendor degrades Nova instead of stopping her.
FALLBACK_ORDER = ("gemini", "groq", "grok", "mistral", "openrouter", "ollama")


def _build(name: str) -> LLMProvider:
    if name == "gemini":
        from .gemini import GeminiProvider

        return GeminiProvider()

    if name in OPENAI_COMPAT:
        from .openai_compat import OpenAICompatProvider

        return OpenAICompatProvider(name)

    if name == "ollama":
        from .ollama import OllamaProvider

        return OllamaProvider()

    raise ValueError(
        f"Unknown provider {name!r}. Use one of: "
        f"gemini, {', '.join(OPENAI_COMPAT)}, ollama"
    )


def get_provider(name: str | None = None, on_degrade=None) -> LLMProvider:
    """
    By default returns a ChainProvider: tries the best healthy brain on every
    request and falls through on failure, rather than picking one at startup
    and dying with it.

    Pin a single provider with NOVA_LLM_PROVIDER=groq, or pass a name.
    """
    wanted = (name or os.getenv("NOVA_LLM_PROVIDER", "")).lower().strip()

    if wanted and wanted != "chain":
        return _build(wanted)

    from .chain import ChainProvider

    order = None
    if wanted != "chain" and name is None:
        # honour an explicit order if one is set
        raw = os.getenv("NOVA_PROVIDER_ORDER", "")
        if raw:
            order = tuple(n.strip() for n in raw.split(",") if n.strip())

    return ChainProvider(order=order, on_degrade=on_degrade)


def available() -> dict[str, bool]:
    """Which providers are currently usable — used by doctor.py."""
    out = {}
    for n in FALLBACK_ORDER:
        try:
            _build(n)
            out[n] = True
        except Exception:
            out[n] = False
    return out
