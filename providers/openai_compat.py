"""
openai_compat.py — one provider, four brains.

Groq, xAI (Grok), Mistral and OpenRouter all expose the same OpenAI-shaped
`/chat/completions` endpoint, including the same tool-calling format. So
rather than four near-identical files, this is one implementation with a
different base URL and key per vendor.

Uses plain `requests` — no vendor SDKs to install or keep in sync.

    NOVA_LLM_PROVIDER=groq        GROQ_API_KEY=...        (fastest)
    NOVA_LLM_PROVIDER=grok        XAI_API_KEY=...         (most free credit)
    NOVA_LLM_PROVIDER=mistral     MISTRAL_API_KEY=...     (biggest quota)
    NOVA_LLM_PROVIDER=openrouter  OPENROUTER_API_KEY=...  (everything else)
"""

from __future__ import annotations

import json
import os

import requests

from . import (
    Msg,
    ProviderMisconfigured,
    ProviderUnavailable,
    RateLimited,
    Reply,
    ToolCall,
    ToolSpec,
)

# Preference order per vendor, best first. These are *wishes*, not promises —
# _discover_model() intersects them with what the key can actually see, so a
# retired model drops out of the list instead of taking Nova down with it.
# This is the same failure that killed gemini-2.5-flash: the name was fine
# right up until the day the provider removed it.
MODEL_LADDER = {
    "groq": [
        "llama-3.3-70b-versatile",
        "moonshotai/kimi-k2-instruct",
        "openai/gpt-oss-120b",
        "meta-llama/llama-4-maverick-17b-128e-instruct",
        "meta-llama/llama-4-scout-17b-16e-instruct",
        "qwen/qwen3-32b",
        "openai/gpt-oss-20b",
        "llama-3.1-8b-instant",
    ],
    "grok": ["grok-4-1-fast", "grok-4-fast", "grok-3-mini", "grok-2-latest"],
    "mistral": ["mistral-large-latest", "mistral-small-latest", "open-mistral-nemo"],
    "openrouter": [
        "meta-llama/llama-3.3-70b-instruct:free",
        "google/gemma-2-9b-it:free",
    ],
}

# Models that cannot do tool calling are worse than useless here — Nova would
# lose every capability that makes her an assistant rather than a chatbot.
_NO_TOOLS = ("whisper", "tts", "guard", "embed", "vision", "distil", "prompt-guard")


# vendor -> (base url, env var, default model)
VENDORS = {
    "groq": (
        "https://api.groq.com/openai/v1/chat/completions",
        "GROQ_API_KEY",
        "llama-3.3-70b-versatile",
    ),
    "grok": (
        "https://api.x.ai/v1/chat/completions",
        "XAI_API_KEY",
        "grok-4-1-fast",
    ),
    "mistral": (
        "https://api.mistral.ai/v1/chat/completions",
        "MISTRAL_API_KEY",
        "mistral-large-latest",
    ),
    "openrouter": (
        "https://openrouter.ai/api/v1/chat/completions",
        "OPENROUTER_API_KEY",
        "meta-llama/llama-3.3-70b-instruct:free",
    ),
}


class OpenAICompatProvider:
    def __init__(self, vendor: str, api_key: str | None = None, model: str | None = None):
        if vendor not in VENDORS:
            raise ValueError(f"Unknown vendor {vendor!r}")

        url, env, default_model = VENDORS[vendor]
        key = api_key or os.getenv(env)
        if not key:
            raise RuntimeError(f"{env} is not set")

        self.name = vendor
        self.url = url
        self.key = key
        self.model = model or os.getenv(f"NOVA_{vendor.upper()}_MODEL", default_model)
        self._pinned = bool(model or os.getenv(f"NOVA_{vendor.upper()}_MODEL"))
        self._rediscovered = False

    # ── model discovery ───────────────────────────────────────────────────

    def list_models(self) -> list[str]:
        """Ask the key what it can actually see."""
        url = self.url.replace("/chat/completions", "/models")
        try:
            r = requests.get(url, headers={"Authorization": f"Bearer {self.key}"},
                             timeout=float(os.getenv("NOVA_HTTP_TIMEOUT", "30")))
            r.raise_for_status()
            return sorted(m.get("id", "") for m in (r.json().get("data") or []))
        except Exception:
            return []

    def _discover_model(self) -> str | None:
        """
        Pick the best model this key can reach.

        Preference order first; if none of those survive, fall back to any
        general-purpose chat model rather than giving up — a working assistant
        on an unfamiliar model beats no assistant at all.
        """
        available = set(self.list_models())
        if not available:
            return None

        for want in MODEL_LADDER.get(self.name, []):
            if want in available:
                return want

        usable = [m for m in sorted(available)
                  if not any(bad in m.lower() for bad in _NO_TOOLS)]
        return usable[0] if usable else None

    # ── translation ───────────────────────────────────────────────────────

    def _to_messages(self, messages: list[Msg], system: str) -> list[dict]:
        out: list[dict] = []
        if system:
            out.append({"role": "system", "content": system})

        for m in messages:
            if m.role == "tool":
                out.append({
                    "role": "tool",
                    "tool_call_id": m.tool_id or m.tool_name,
                    "name": m.tool_name,
                    "content": m.text,
                })
            elif m.role == "model":
                out.append({"role": "assistant", "content": m.text})
            else:
                out.append({"role": "user", "content": m.text})
        return out

    def _to_tools(self, tools: list[ToolSpec] | None):
        if not tools:
            return None
        return [{
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": {
                    "type": "object",
                    "properties": {
                        k: {"type": v.get("type", "string"),
                            "description": v.get("description", "")}
                        for k, v in t.params.items()
                    },
                    "required": list(t.required),
                },
            },
        } for t in tools]

    # ── generate ──────────────────────────────────────────────────────────

    def generate(
        self,
        messages: list[Msg],
        system: str = "",
        tools: list[ToolSpec] | None = None,
    ) -> Reply:
        body: dict = {
            "model": self.model,
            "messages": self._to_messages(messages, system),
            "temperature": 0.4,
        }
        spec = self._to_tools(tools)
        if spec:
            body["tools"] = spec
            body["tool_choice"] = "auto"

        # Fail fast. A long timeout here is paid twice: once waiting, once
        # again on the provider we fall back to.
        try:
            r = requests.post(
                self.url,
                headers={
                    "Authorization": f"Bearer {self.key}",
                    "Content-Type": "application/json",
                },
                json=body,
                timeout=float(os.getenv("NOVA_HTTP_TIMEOUT", "30")),
            )
        except requests.exceptions.Timeout as e:
            raise ProviderUnavailable(f"{self.name} timed out") from e
        except requests.exceptions.RequestException as e:
            raise ProviderUnavailable(f"{self.name} unreachable: {e}") from e

        if r.status_code == 429:
            retry = r.headers.get("retry-after")
            try:
                secs = float(retry) if retry else 60.0
            except ValueError:
                secs = 60.0
            body_txt = (r.text or "").lower()
            daily = "day" in body_txt or secs > 3600
            raise RateLimited(f"{self.name} rate limited", retry_after=secs, daily=daily)

        if r.status_code in (401, 403):
            raise ProviderMisconfigured(f"{self.name} rejected the API key")

        # A retired model returns 404 (sometimes 400). Left alone this reads as
        # a generic bad response, gets a short backoff, and Nova quietly drops
        # to local forever while the HUD still shows the provider as fine.
        # Re-discover once and retry — the key knows what it can use.
        if r.status_code in (400, 404) and not self._rediscovered:
            txt = (r.text or "").lower()
            if "model" in txt and ("not found" in txt or "does not exist" in txt
                                   or "decommission" in txt or "invalid" in txt):
                self._rediscovered = True
                found = self._discover_model()
                if found and found != self.model:
                    print(f"   ↪ {self.name}: '{self.model}' is gone, switching to '{found}'")
                    self.model = found
                    return self.generate(messages, system=system, tools=tools)
                raise ProviderMisconfigured(
                    f"{self.name} model '{self.model}' no longer exists and no "
                    f"replacement was found"
                )

        if r.status_code >= 500:
            raise ProviderUnavailable(f"{self.name} server error {r.status_code}")

        try:
            r.raise_for_status()
            data = r.json()
        except Exception as e:
            raise ProviderUnavailable(f"{self.name} bad response: {e}") from e

        choices = data.get("choices") or []
        if not choices:
            return Reply(text="")

        msg = choices[0].get("message") or {}
        calls: list[ToolCall] = []

        for tc in (msg.get("tool_calls") or []):
            fn = tc.get("function") or {}
            raw = fn.get("arguments") or "{}"
            try:
                args = json.loads(raw) if isinstance(raw, str) else dict(raw)
            except Exception:
                args = {}
            calls.append(ToolCall(name=fn.get("name", ""), args=args, id=tc.get("id", "")))

        return Reply(text=(msg.get("content") or "").strip(), calls=calls)


# thin named constructors, so the factory stays readable
def GroqProvider(**kw):        return OpenAICompatProvider("groq", **kw)        # noqa: E704
def GrokProvider(**kw):        return OpenAICompatProvider("grok", **kw)        # noqa: E704
def MistralProvider(**kw):     return OpenAICompatProvider("mistral", **kw)     # noqa: E704
def OpenRouterProvider(**kw):  return OpenAICompatProvider("openrouter", **kw)  # noqa: E704
