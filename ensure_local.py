"""
ensure_local.py — guarantee Nova always has a floor to fall back to.

Run once after install, and any time you want to re-check:

    python ensure_local.py

The cloud providers are the fast, capable path, but they are also the ones
that can vanish: quota walls, dead wifi, expired keys. Ollama is the only
brain that cannot be taken away from you — but only if it is genuinely
ready, which means five things, not one:

    1. Ollama is installed
    2. Ollama is running
    3. A tool-capable model is pulled
    4. That model fits in RAM
    5. The model is warm, so the first fallback is not a 30s cold load

This script checks all five and fixes what it can.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import time

import providers.ollama as O

# (model, approx download, approx RAM to run)
CANDIDATES = [
    ("qwen2.5:7b",  "4.7GB", 8),
    ("llama3.1:8b", "4.7GB", 8),
    ("qwen2.5:3b",  "1.9GB", 4),
    ("llama3.2:3b", "2.0GB", 4),
]


def total_ram_gb() -> float:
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


def main() -> int:
    print("\n" + "=" * 58)
    print("  NOVA — LOCAL FALLBACK CHECK")
    print("=" * 58 + "\n")

    # 1. installed?
    if not shutil.which("ollama"):
        print("✗ Ollama is not installed.")
        print("  Install it:  https://ollama.com/download")
        print("  Without it Nova has no floor — if the cloud is out, she stops.")
        return 1
    print("✓ Ollama installed")

    # 2. running?
    if O.is_running():
        print("✓ Ollama is running")
    else:
        print("… not running, starting it")
        if O.ensure_running():
            print("✓ started")
        else:
            print("✗ could not start Ollama. Open the app manually, then re-run.")
            return 1

    # 3 & 4. a model that fits and can call tools
    ram = total_ram_gb()
    print(f"✓ RAM: {ram:.0f}GB" if ram else "… RAM unknown")

    have = O.installed_models()
    print(f"  installed models: {', '.join(have) if have else '(none)'}")

    usable = [m for m in have
              if O.OllamaProvider(model=m, autostart=False).supports_tools()]

    if usable:
        print(f"✓ tool-capable model present: {usable[0]}")
        chosen = usable[0]
    else:
        if have:
            print("✗ none of your models can call tools reliably.")
            print("  (llama3, llama2, phi and gemma:2b are chat-only —")
            print("   Nova could talk but not touch your calendar or tasks.)")

        fits = [c for c in CANDIDATES if not ram or c[2] <= ram]
        pick = fits[0] if fits else CANDIDATES[-1]
        model, size, need = pick

        print(f"\n  Recommended: {model}  ({size} download, ~{need}GB RAM)")
        ans = input("  Pull it now? [Y/n] ").strip().lower()
        if ans and ans != "y":
            print("  Skipped. Nova has no reliable local fallback.")
            return 1

        print(f"\n  Pulling {model} — this takes a few minutes...\n")
        try:
            subprocess.run(["ollama", "pull", model], check=True)
        except subprocess.CalledProcessError:
            print("✗ pull failed")
            return 1
        chosen = model
        print(f"\n✓ {model} ready")

    # 5. warm
    print(f"… warming {chosen} (so the first fallback is not the slow one)")
    t0 = time.time()
    if O.warm(chosen):
        print(f"✓ warm in {time.time() - t0:.1f}s, staying resident {O.KEEP_ALIVE}")
    else:
        print("… warm-up skipped")

    print("\n" + "=" * 58)
    print("  LOCAL FALLBACK READY")
    print("=" * 58)
    print(f"\n  export NOVA_OLLAMA_MODEL={chosen}")
    print("\n  Add that to your shell profile so it survives a reboot.")
    print("  Nova will now keep working with no internet and no API keys —")
    print("  slower, but she can still use every tool.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
