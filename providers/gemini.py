"""
Gemini provider — Nova's brain, with tool calling.

Tool calling is the actual upgrade over v1. The old router was a chain of
`if "calendar" in text` checks, so Nova only understood phrasings that were
anticipated in advance. Here the model is handed the list of things Nova can
do and decides which to invoke, so "am I free Thursday afternoon?" and
"what's on for Thu?" both land on the same tool without either being
hard-coded.

Setup:
    pip install google-genai
    export GEMINI_API_KEY=...        # aistudio.google.com/apikey
"""

from __future__ import annotations

import os

from . import (
    Msg,
    ProviderMisconfigured,
    ProviderUnavailable,
    RateLimited,
    Reply,
    ToolCall,
    ToolSpec,
)

# Google retires model names faster than anything documents it, and the error
# ("no longer available to new users") does not say what to use instead. So we
# try a ladder, newest first, and cache whichever one answers.
# Ordered by FREE DAILY QUOTA, not by capability. That is deliberate and it
# is the opposite of the obvious choice.
#
# The newest flash models get roughly 20 requests a day on the free tier.
# Twenty. That is gone before lunch, and then Cass falls to Groq, and when
# Groq's per-minute cap bites he drops to local — so chasing the best model
# produced the *worst* experience, because it was unavailable almost all the
# time.
#
# Flash-Lite gets ~1,000 a day. It is a slightly weaker model that is
# actually there when you ask, which for an assistant is worth far more.
# Local handles the easy work anyway; cloud only sees the hard remainder, so
# it never gets close to a thousand.
#
# Override with NOVA_GEMINI_MODEL if you would rather have capability.
MODEL_LADDER = [
    "gemini-2.5-flash-lite",      # ~1000/day
    "gemini-flash-lite-latest",   # ~1000/day
    "gemini-2.0-flash-lite",
    "gemini-2.0-flash",           # ~200/day
    "gemini-2.5-flash",
    "gemini-flash-latest",        # newest, but ~20/day — last resort
]
DEFAULT_MODEL = os.getenv("NOVA_GEMINI_MODEL", "")


class GeminiProvider:
    name = "gemini"

    def __init__(self, api_key: str | None = None, model: str | None = None):
        from google import genai  # imported here so a missing dep is catchable

        key = api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        if not key:
            raise RuntimeError("GEMINI_API_KEY is not set")

        self._genai = genai
        self.client = genai.Client(api_key=key)
        self.model = model or DEFAULT_MODEL or self._discover_model()

    def _discover_model(self) -> str:
        """
        Ask the key what it can use, rather than hard-coding a name that will
        be retired. Falls back to the ladder if listing is unavailable.
        """
        try:
            available = set()
            for m in self.client.models.list():
                actions = getattr(m, "supported_actions", None) or []
                if "generateContent" in actions:
                    available.add(m.name.replace("models/", ""))

            for candidate in MODEL_LADDER:
                if candidate in available:
                    return candidate

            # nothing on the ladder — take the newest flash-class model there is
            flash = sorted([n for n in available
                            if "flash" in n and "embedding" not in n], reverse=True)
            if flash:
                print(f"   ℹ️  Gemini: using {flash[0]}")
                return flash[0]
        except Exception:
            pass

        return MODEL_LADDER[0]

    # ── translation to the SDK's shapes ───────────────────────────────────

    def _to_contents(self, messages: list[Msg]):
        from google.genai import types

        contents = []
        for m in messages:
            if m.role == "tool":
                contents.append(
                    types.Content(
                        role="user",
                        parts=[
                            types.Part.from_function_response(
                                name=m.tool_name,
                                response={"result": m.text},
                            )
                        ],
                    )
                )
            else:
                role = "model" if m.role == "model" else "user"
                contents.append(
                    types.Content(role=role, parts=[types.Part.from_text(text=m.text)])
                )
        return contents

    def _to_tools(self, tools: list[ToolSpec] | None):
        if not tools:
            return None

        from google.genai import types

        decls = []
        for t in tools:
            schema = {
                "type": "OBJECT",
                "properties": {
                    k: {
                        "type": v.get("type", "string").upper(),
                        "description": v.get("description", ""),
                    }
                    for k, v in t.params.items()
                },
            }
            if t.required:
                schema["required"] = list(t.required)

            decls.append(
                types.FunctionDeclaration(
                    name=t.name,
                    description=t.description,
                    parameters=schema if t.params else None,
                )
            )

        return [types.Tool(function_declarations=decls)]

    # ── the one method everything else depends on ─────────────────────────

    def generate(
        self,
        messages: list[Msg],
        system: str = "",
        tools: list[ToolSpec] | None = None,
    ) -> Reply:
        from google.genai import types

        cfg_kwargs = {"temperature": 0.4}
        if system:
            cfg_kwargs["system_instruction"] = system

        sdk_tools = self._to_tools(tools)
        if sdk_tools:
            cfg_kwargs["tools"] = sdk_tools

        # The SDK raises its own exception types; translate them so the
        # fallback chain can tell "wait a minute" from "wait until tomorrow".
        try:
            response = self.client.models.generate_content(
                model=self.model,
                contents=self._to_contents(messages),
                config=types.GenerateContentConfig(**cfg_kwargs),
            )
        except Exception as e:
            msg = str(e).lower()
            if "429" in msg or "resource_exhausted" in msg or "quota" in msg:
                daily = "per day" in msg or "daily" in msg
                raise RateLimited(
                    f"gemini quota: {e}",
                    retry_after=3600.0 if daily else 60.0,
                    daily=daily,
                ) from e
            if "api key" in msg or "401" in msg or "403" in msg or "permission" in msg:
                raise ProviderMisconfigured(f"gemini key rejected: {e}") from e
            raise ProviderUnavailable(f"gemini failed: {e}") from e

        text_parts: list[str] = []
        calls: list[ToolCall] = []

        # Defensive: the response shape varies with safety blocks and
        # finish reasons, so never assume candidates[0].content.parts exists.
        for cand in (getattr(response, "candidates", None) or []):
            content = getattr(cand, "content", None)
            for part in (getattr(content, "parts", None) or []):
                fc = getattr(part, "function_call", None)
                if fc is not None and getattr(fc, "name", None):
                    calls.append(ToolCall(name=fc.name, args=dict(fc.args or {})))
                    continue
                txt = getattr(part, "text", None)
                if txt:
                    text_parts.append(txt)

        return Reply(text="".join(text_parts).strip(), calls=calls)
