"""
mac_agent.py — the small piece that runs on your Mac.

Nova's brain lives on the always-on machine. This drains the queue of things
only your Mac can do: opening apps, opening a browser tab, and later touching
local files.

Deliberately tiny. It polls one endpoint, runs a whitelisted tool, reports the
result. About 15MB of RAM and effectively no CPU — less than a browser tab —
because anything heavier defeats the point of moving the brain off your Mac.

    export NOVA_SERVER=http://dell-tailscale-name:8765
    export NOVA_API_TOKEN=<same token as the server>
    python mac_agent.py

Outbound polling, on purpose: your Mac opens the connection, so nothing needs
to be exposed or port-forwarded, and it works on any network.
"""

from __future__ import annotations

import os
import time

import requests

import nova_tools

SERVER = os.getenv("NOVA_SERVER", "http://localhost:8765").rstrip("/")
TOKEN = os.getenv("NOVA_API_TOKEN", "")
POLL_SECONDS = float(os.getenv("NOVA_AGENT_POLL", "3"))

# Only these may be executed by the agent. A queue is remote input, so it gets
# an explicit allowlist rather than trusting whatever name arrives.
ALLOWED = set(nova_tools.LOCAL_ONLY)


def _headers() -> dict:
    return {"Authorization": f"Bearer {TOKEN}"} if TOKEN else {}


def fetch() -> list[dict]:
    r = requests.get(f"{SERVER}/agent/pending", headers=_headers(), timeout=10)
    if r.status_code == 401:
        raise SystemExit("✗ Bad NOVA_API_TOKEN — it must match the server's.")
    r.raise_for_status()
    return r.json().get("actions", [])


def report(action_id: str, result: str) -> None:
    try:
        requests.post(
            f"{SERVER}/agent/complete",
            headers=_headers(),
            json={"id": action_id, "result": result},
            timeout=10,
        )
    except Exception as e:
        print(f"   ⚠️  could not report {action_id}: {e}")


def run(action: dict) -> str:
    tool = action.get("tool", "")
    if tool not in ALLOWED:
        return f"refused: {tool} is not an agent-executable tool"

    entry = nova_tools.REGISTRY.get(tool)
    if not entry:
        return f"unknown tool: {tool}"

    try:
        return str(entry["fn"](**(action.get("args") or {})))
    except Exception as e:
        return f"{tool} failed: {e}"


def main() -> None:
    print(f"\n  Nova Mac agent → {SERVER}")
    print(f"  Handling: {', '.join(sorted(ALLOWED))}")
    print(f"  Polling every {POLL_SECONDS:.0f}s. Ctrl-C to stop.\n")

    backoff = POLL_SECONDS
    while True:
        try:
            actions = fetch()
            backoff = POLL_SECONDS          # reachable again

            for a in actions:
                print(f"  ▸ {a['tool']}({a.get('args')})")
                result = run(a)
                print(f"    {result}")
                report(a["id"], result)

        except SystemExit:
            raise
        except requests.exceptions.RequestException:
            # Server asleep or off-network. Back off quietly rather than
            # filling the terminal — this is expected, not an error.
            backoff = min(60.0, backoff * 1.6)
        except Exception as e:
            print(f"  ⚠️  {e}")
            backoff = min(60.0, backoff * 1.6)

        time.sleep(backoff)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n  Agent stopped.")
