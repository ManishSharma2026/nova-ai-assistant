"""
evaluate.py — did the fine-tune actually help?

The README warns that a LoRA on a small dataset can come out WORSE than the
base model. That is not a hedge — it is common. Without measurement you will
keep a worse model because you spent an afternoon making it.

So: score both, on the same held-out set, on the things that matter.

    python3 train/evaluate.py --model base
    python3 train/evaluate.py --model nova
    python3 train/evaluate.py --compare base nova

WHAT IT MEASURES

  tool accuracy   given a request, does it pick the right tool
  arg accuracy    are the extracted arguments right
  restraint       does it correctly NOT call a tool for "thanks"
  latency         how long a response takes

Restraint matters more than it sounds. An overfitted model fires tools at
everything, which is worse than being slightly wrong about which tool — a
spurious draft_email is a real problem, a missed weather lookup is not.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "valid.jsonl")


def load_cases(path=DATA):
    if not os.path.exists(path):
        print(f"no eval set at {path} — run build_dataset.py first")
        sys.exit(1)
    cases = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            msgs = r["messages"]
            user = next(m["content"] for m in msgs if m["role"] == "user")
            asst = next(m for m in msgs if m["role"] == "assistant")
            calls = asst.get("tool_calls") or []
            cases.append({
                "user": user,
                "want_tool": calls[0]["name"] if calls else None,
                "want_args": calls[0]["arguments"] if calls else {},
            })
    return cases


def make_provider(which: str):
    """which: 'base' | 'nova' | any NOVA_PROVIDER_ORDER name."""
    from providers.ollama import OllamaProvider

    if which in ("base", "qwen"):
        return OllamaProvider(model=os.getenv("NOVA_BASE_MODEL", "qwen2.5:3b"),
                              autostart=True)
    if which in ("nova", "tuned"):
        return OllamaProvider(model=os.getenv("NOVA_TUNED_MODEL", "nova"),
                              autostart=True)
    if which == "gemini":
        from providers.gemini import GeminiProvider

        return GeminiProvider()
    return OllamaProvider(model=which, autostart=True)


def run(provider, cases, verbose=False):
    import nova_tools
    from brain import build_system
    from providers import Msg

    specs = nova_tools.all_specs()
    system = build_system()

    tool_hits = tool_total = 0
    arg_hits = arg_total = 0
    restraint_hits = restraint_total = 0
    times = []
    misses = []

    for c in cases:
        t0 = time.perf_counter()
        try:
            reply = provider.generate([Msg(role="user", text=c["user"])],
                                      system=system, tools=specs)
        except Exception as e:
            misses.append((c["user"], f"ERROR {e}"))
            continue
        times.append((time.perf_counter() - t0) * 1000)

        got_tool = reply.calls[0].name if reply.calls else None
        got_args = reply.calls[0].args if reply.calls else {}

        if c["want_tool"] is None:
            # should NOT have called a tool
            restraint_total += 1
            if got_tool is None:
                restraint_hits += 1
            else:
                misses.append((c["user"], f"fired {got_tool} when it should just reply"))
            continue

        tool_total += 1
        if got_tool == c["want_tool"]:
            tool_hits += 1
            if c["want_args"]:
                arg_total += 1
                # partial credit: every expected key present and equal
                if all(str(got_args.get(k, "")).lower() == str(v).lower()
                       for k, v in c["want_args"].items()):
                    arg_hits += 1
        else:
            misses.append((c["user"], f"wanted {c['want_tool']}, got {got_tool}"))

    return {
        "tool_acc": tool_hits / tool_total if tool_total else 0,
        "tool_n": tool_total,
        "arg_acc": arg_hits / arg_total if arg_total else 0,
        "arg_n": arg_total,
        "restraint": restraint_hits / restraint_total if restraint_total else 1,
        "restraint_n": restraint_total,
        "p50_ms": statistics.median(times) if times else 0,
        "misses": misses,
    }


def show(name, r, verbose=False):
    print(f"\n  {name}")
    print(f"    tool choice   {r['tool_acc']*100:5.1f}%   ({r['tool_n']} cases)")
    print(f"    arguments     {r['arg_acc']*100:5.1f}%   ({r['arg_n']} cases)")
    print(f"    restraint     {r['restraint']*100:5.1f}%   ({r['restraint_n']} cases)"
          f"   <- not firing tools at chat")
    print(f"    median time   {r['p50_ms']:5.0f} ms")
    if verbose and r["misses"]:
        print("    misses:")
        for u, why in r["misses"][:12]:
            print(f"      {u[:44]:<46} {why}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="base")
    ap.add_argument("--compare", nargs=2, metavar=("A", "B"))
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()

    cases = load_cases()
    if a.limit:
        cases = cases[:a.limit]
    print(f"eval set: {len(cases)} cases")

    if a.compare:
        results = {}
        for name in a.compare:
            print(f"\nrunning {name}...")
            results[name] = run(make_provider(name), cases, a.verbose)
            show(name, results[name], a.verbose)

        x, y = a.compare
        print("\n  " + "-" * 52)
        print(f"  {'metric':<16}{x:>12}{y:>12}{'change':>12}")
        for key, label in (("tool_acc", "tool choice"), ("arg_acc", "arguments"),
                           ("restraint", "restraint")):
            d = (results[y][key] - results[x][key]) * 100
            arrow = "better" if d > 1 else "worse" if d < -1 else "same"
            print(f"  {label:<16}{results[x][key]*100:>11.1f}%"
                  f"{results[y][key]*100:>11.1f}%{d:>+9.1f}pt  {arrow}")

        gain = ((results[y]["tool_acc"] - results[x]["tool_acc"]) +
                (results[y]["restraint"] - results[x]["restraint"])) / 2
        print()
        if gain > 0.03:
            print(f"  KEEP the fine-tune — {gain*100:.0f}pt better on average.")
        elif gain < -0.03:
            print(f"  DISCARD it — {abs(gain)*100:.0f}pt worse. Likely overfitting:")
            print("  more data (--distil 800) or fewer iterations.")
        else:
            print("  No meaningful difference. Not worth the extra moving part.")
        return

    r = run(make_provider(a.model), cases, a.verbose)
    show(a.model, r, a.verbose)


if __name__ == "__main__":
    main()
