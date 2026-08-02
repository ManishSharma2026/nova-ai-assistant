"""
Ollama provider — fully local, and no longer a downgrade to a chatbot.

The first version of this file returned no tool calls, so falling back to
Ollama meant Nova could talk but could not *do* anything: no calendar, no
tasks, no memory writes. That was over-cautious. Ollama has supported tool
calling since v0.3 via /api/chat, and several local models handle it well.

Model matters a lot here. Tool-capable, roughly best first:

    qwen2.5:7b          strong tool use, 4.7GB, good default
    llama3.1:8b         solid, 4.7GB
    mistral-nemo        good, 7GB
    llama3:8b           NOT reliable for tools — chat only

    ollama pull qwen2.5:7b
    export NOVA_OLLAMA_MODEL=qwen2.5:7b

If the model does not support tools, Ollama ignores the field and Nova
degrades to conversation rather than erroring.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time

import requests

from . import Msg, ProviderUnavailable, Reply, ToolCall, ToolSpec

OLLAMA_HOST = os.getenv("NOVA_OLLAMA_HOST", "http://localhost:11434")
CHAT_URL = f"{OLLAMA_HOST}/api/chat"
TAGS_URL = f"{OLLAMA_HOST}/api/tags"
OLLAMA_MODEL = os.getenv("NOVA_OLLAMA_MODEL", "qwen2.5:7b")

# Models known to be unreliable at function calling.
NO_TOOL_MODELS = ("llama3:", "llama2", "phi", "gemma:2b", "tinyllama")

# Preference order for the local floor. If the 7B will not load (not pulled,
# or not enough RAM) Nova drops to a smaller tool-capable model rather than
# losing local capability altogether.
# Best first. Ordered by how reliably they emit a well-formed tool call, which
# matters far more here than raw chat quality — a model that answers beautifully
# but will not call read_calendar is useless as an assistant.
#
# qwen2.5 leads because its function-calling is trained in rather than coaxed
# out with prompting. Llama 3.0 is deliberately absent: it predates native tool
# calling entirely and fakes it badly, which looks exactly like the model
# "narrating" tools instead of invoking them.
LOCAL_LADDER = (
    "qwen2.5:14b",      # 9GB  — noticeably better reasoning, needs 32GB RAM
    "qwen2.5:7b",       # 4.7GB — the sweet spot for 16GB machines
    "llama3.1:8b",      # 4.7GB — solid alternative, native tool calling
    "qwen2.5:3b",       # 2GB  — usable
    "llama3.2:3b",      # 2GB  — last resort, struggles with tools
)

# Models good enough to be a daily driver rather than an emergency fallback.
# Anything outside this set gets a warning at startup, because silently
# running a 3B and wondering why the assistant is stupid is a miserable way to
# lose an afternoon.
CAPABLE = ("qwen2.5:14b", "qwen2.5:7b", "llama3.1:8b", "qwen2.5:32b",
           "llama3.3", "mistral-nemo", "command-r")

def _total_ram_gb() -> float:
    try:
        if sys.platform == "darwin":
            out = subprocess.run(["sysctl", "-n", "hw.memsize"],
                                 capture_output=True, text=True, timeout=5)
            return int(out.stdout.strip()) / (1024 ** 3)
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal"):
                    return int(line.split()[1]) / (1024 ** 2)
    except Exception:
        pass
    return 0.0


def _default_keep_alive() -> str:
    """
    Ollama unloads an idle model after ~5 minutes, turning the next request
    into a 10-30s cold load. Holding it resident fixes that — but a 7B model
    pins ~5GB, and Nova already holds Whisper (~140MB) and Coqui TTS (~250MB).

    The old tiers treated 16GB as "plenty" and held the model for 30 minutes.
    On an 18GB machine that is wrong: qwen2.5:7b is ~6GB, and if you also run
    a browser with thirty tabs and an Electron app or two, holding 6GB for
    half an hour past the last question is what pushes the machine into swap.
    Swapping to keep a model warm defeats the point — you save ten seconds of
    load and pay it back in general sluggishness.

        32GB+     30m   genuinely plenty of headroom
        18-32GB   10m   long enough for a conversation, short enough to let go
        12-18GB    5m   Ollama's default
        <12GB       0    unload at once; a cold start beats swapping

    Override with NOVA_OLLAMA_KEEP_ALIVE if you disagree.
    """
    ram = _total_ram_gb()
    if not ram:
        return "5m"
    if ram >= 32:
        return "30m"
    if ram >= 18:
        return "10m"
    if ram >= 12:
        return "5m"
    return "0"


KEEP_ALIVE = os.getenv("NOVA_OLLAMA_KEEP_ALIVE") or _default_keep_alive()


# ── making sure the floor is actually there ───────────────────────────────

def is_running(timeout: float = 1.5) -> bool:
    try:
        return requests.get(TAGS_URL, timeout=timeout).status_code == 200
    except Exception:
        return False


def installed_models() -> list[str]:
    try:
        r = requests.get(TAGS_URL, timeout=3)
        r.raise_for_status()
        return [m.get("name", "") for m in (r.json().get("models") or [])]
    except Exception:
        return []


def ensure_running(wait: float = 12.0) -> bool:
    """
    Start Ollama if it is not up. Tries the macOS app first (it manages its
    own lifecycle and survives terminal exits), then a bare `ollama serve`.
    """
    if is_running():
        return True

    started = False
    if shutil.which("open"):
        try:
            subprocess.run(["open", "-a", "Ollama"],
                           capture_output=True, timeout=6)
            started = True
        except Exception:
            pass

    if not started and shutil.which("ollama"):
        try:
            subprocess.Popen(
                ["ollama", "serve"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True,      # outlives this process
            )
            started = True
        except Exception:
            pass

    if not started:
        return False

    deadline = time.time() + wait
    while time.time() < deadline:
        if is_running():
            return True
        time.sleep(0.6)
    return False


def pick_model(preferred: str | None = None) -> str | None:
    """Best installed model that can actually call tools."""
    have = installed_models()
    if not have:
        return None

    def present(name: str) -> str | None:
        for h in have:
            if h == name or h.startswith(name.split(":")[0] + ":"):
                return h
        return None

    if preferred:
        hit = present(preferred)
        if hit:
            return hit

    for candidate in LOCAL_LADDER:
        hit = present(candidate)
        if hit:
            _warn_if_weak(hit)
            return hit

    weakest = have[0]       # something is better than nothing
    _warn_if_weak(weakest)
    return weakest


_warned = False


def _warn_if_weak(model: str) -> None:
    """
    Say so, loudly and once, when the local brain is a model that cannot really
    do this job. The symptoms of running a 3B — narrating tools instead of
    calling them, stock-assistant disclaimers, asking you to hand over files —
    look like bugs in the assistant rather than a model too small for the task.
    """
    global _warned
    if _warned:
        return
    base = model.split(":")[0]
    if any(model.startswith(c.split(":")[0]) and c.split(":")[0] == base
           and (c in model or ":" not in c) for c in CAPABLE):
        return
    if any(model.startswith(c) for c in CAPABLE):
        return
    _warned = True
    print(f"⚠️  Local model is '{model}' — too small to route tools reliably.")
    print("    For a local brain you can actually rely on:")
    print("       ollama pull qwen2.5:7b        (4.7GB, 16GB RAM)")
    print("       ollama pull qwen2.5:14b       (9GB, 32GB RAM)")


def warm(model: str | None = None) -> bool:
    """
    Load the model into memory now, so the first real fallback is not also
    the slow one. Cheap: a single token with keep_alive set.
    """
    if not is_running():
        return False
    try:
        requests.post(
            f"{OLLAMA_HOST}/api/generate",
            json={"model": model or OLLAMA_MODEL, "prompt": "hi",
                  "stream": False, "keep_alive": KEEP_ALIVE,
                  "options": {"num_predict": 1}},
            timeout=180,
        )
        return True
    except Exception:
        return False


class OllamaProvider:
    name = "ollama"

    def __init__(self, url: str | None = None, model: str | None = None,
                 autostart: bool = True):
        self.url = url or CHAT_URL
        self.model = model or OLLAMA_MODEL

        # The local floor has to be genuinely reliable, so construction does
        # the work rather than failing at the moment Nova needs it most.
        if autostart and not is_running():
            ensure_running()

        chosen = pick_model(self.model)
        if chosen and chosen != self.model:
            print(f"   ℹ️  Ollama: {self.model} not installed, using {chosen}")
            self.model = chosen

    def supports_tools(self) -> bool:
        m = self.model.lower()
        return not any(m.startswith(p) or p in m for p in NO_TOOL_MODELS)

    def _to_messages(self, messages: list[Msg], system: str) -> list[dict]:
        out: list[dict] = []
        if system:
            out.append({"role": "system", "content": system})
        for m in messages:
            if m.role == "tool":
                out.append({"role": "tool", "content": m.text})
            elif m.role == "model":
                out.append({"role": "assistant", "content": m.text})
            else:
                out.append({"role": "user", "content": m.text})
        return out

    def _to_tools(self, tools: list[ToolSpec] | None):
        if not tools or not self.supports_tools():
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

    def generate(
        self,
        messages: list[Msg],
        system: str = "",
        tools: list[ToolSpec] | None = None,
    ) -> Reply:
        body: dict = {
            "model": self.model,
            "messages": self._to_messages(messages, system),
            "stream": False,
            "keep_alive": KEEP_ALIVE,        # stay resident between requests
            "options": {"temperature": 0.35, "num_ctx": 8192},
        }
        spec = self._to_tools(tools)
        if spec:
            body["tools"] = spec

        try:
            r = requests.post(self.url, json=body, timeout=180)
            r.raise_for_status()
            data = r.json()
        except requests.exceptions.ConnectionError as e:
            # Last-ditch: Ollama may have been quit since startup. Try once
            # to bring it back rather than failing the whole chain.
            if ensure_running(wait=8.0):
                try:
                    r = requests.post(self.url, json=body, timeout=180)
                    r.raise_for_status()
                    data = r.json()
                except Exception as e2:
                    raise ProviderUnavailable(f"Ollama restart failed: {e2}") from e2
            else:
                raise ProviderUnavailable("Ollama is not running") from e
        except requests.exceptions.Timeout as e:
            raise ProviderUnavailable("Ollama timed out") from e
        except Exception as e:
            raise ProviderUnavailable(f"Ollama failed: {e}") from e

        msg = data.get("message") or {}
        calls: list[ToolCall] = []

        for tc in (msg.get("tool_calls") or []):
            fn = tc.get("function") or {}
            args = fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except Exception:
                    args = {}
            calls.append(ToolCall(name=fn.get("name", ""), args=args))

        return Reply(text=(msg.get("content") or "").strip(), calls=calls)
