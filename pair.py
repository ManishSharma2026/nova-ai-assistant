"""
pair.py — get Nova onto your phone in one command.

    ./run.sh pair

Does the fiddly parts for you: makes a token if you have not got one, saves it
to .env so it survives restarts, finds your Tailscale address, and prints the
URL plus a QR code you point your phone camera at.

You can run this with the phone nowhere near you. Nothing here touches the
phone — it just works out what the phone will need to know. Run it now, run it
again when the phone is back, and it prints the same URL both times.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import socket
import subprocess
from pathlib import Path

ENV = Path(__file__).with_name(".env")
PORT = int(os.getenv("NOVA_PORT", "8765"))


# ---------------------------------------------------------------- token

def _read_env() -> dict[str, str]:
    out: dict[str, str] = {}
    if not ENV.exists():
        return out
    for line in ENV.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        # `export FOO=bar` is valid in a file you source, and .env here uses it.
        # Splitting on "=" alone gives the key "export FOO", which matches
        # nothing — so we would think the value was missing and overwrite it.
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def ensure_token() -> tuple[str, bool]:
    """Return (token, was_created). Persisted so phone bookmarks keep working."""
    env = _read_env()
    tok = env.get("NOVA_API_TOKEN", "").strip()
    if tok:
        return tok, False

    tok = secrets.token_urlsafe(32)
    lines = ENV.read_text().splitlines() if ENV.exists() else []

    # Fill the placeholder in place if there is one. Appending instead would
    # leave two NOVA_API_TOKEN lines, and which one wins depends on the order
    # the file happens to be read in — fine today, a confusing bug later.
    for i, line in enumerate(lines):
        if re.match(r"\s*(export\s+)?NOVA_API_TOKEN\s*=", line) and not line.lstrip().startswith("#"):
            lines[i] = f'export NOVA_API_TOKEN="{tok}"'
            break
    else:
        if lines and lines[-1].strip():
            lines.append("")
        lines += ["# Phone access. Anyone with this string can talk to Nova.",
                  f"NOVA_API_TOKEN={tok}"]

    ENV.write_text("\n".join(lines) + "\n")
    ENV.chmod(0o600)
    return tok, True


# ------------------------------------------------------------- tailscale

def _tailscale_bin() -> str | None:
    for c in ("tailscale",
              "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
              "/usr/local/bin/tailscale"):
        if shutil.which(c) or os.path.exists(c):
            return shutil.which(c) or c
    return None


def tailscale_host() -> tuple[str | None, str]:
    """
    Return (hostname_or_ip, status_message).

    Prefers the MagicDNS name over the raw 100.x IP — it does not change, so a
    bookmark made today still works next month.
    """
    bin_ = _tailscale_bin()
    if not bin_:
        return None, "Tailscale is not installed yet."

    try:
        r = subprocess.run([bin_, "status", "--json"],
                           capture_output=True, text=True, timeout=10)
    except Exception as e:
        return None, f"Could not ask Tailscale: {e}"

    if r.returncode != 0:
        err = (r.stderr or "").lower()
        if "logged out" in err or "not running" in err or "stopped" in err:
            return None, "Tailscale is installed but not signed in — open the app and log in."
        return None, "Tailscale is installed but not running."

    try:
        data = json.loads(r.stdout)
    except Exception:
        return None, "Tailscale returned something unreadable."

    self_ = data.get("Self") or {}
    dns = (self_.get("DNSName") or "").rstrip(".")
    ips = self_.get("TailscaleIPs") or []

    if dns:
        return dns, "Tailscale is up."
    if ips:
        return ips[0], "Tailscale is up (no MagicDNS name — using the IP)."
    return None, "Tailscale is running but this Mac has no address yet."


def peers() -> list[tuple[str, bool]]:
    """Other devices on your tailnet, as (name, online)."""
    bin_ = _tailscale_bin()
    if not bin_:
        return []
    try:
        r = subprocess.run([bin_, "status", "--json"],
                           capture_output=True, text=True, timeout=10)
        data = json.loads(r.stdout)
    except Exception:
        return []
    out = []
    for p in (data.get("Peer") or {}).values():
        name = (p.get("DNSName") or p.get("HostName") or "?").rstrip(".").split(".")[0]
        out.append((name, bool(p.get("Online"))))
    return sorted(out)


def lan_ip() -> str:
    """Fallback for same-Wi-Fi use, so pairing is not blocked on Tailscale."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


# -------------------------------------------------------------------- qr

def qr(text: str) -> str | None:
    try:
        import qrcode  # type: ignore
    except ImportError:
        return None
    import io
    q = qrcode.QRCode(border=1)
    q.add_data(text)
    q.make(fit=True)
    buf = io.StringIO()
    q.print_ascii(out=buf, invert=True)
    return buf.getvalue()


# ------------------------------------------------------------------ main

def main() -> None:
    print()
    print("  NOVA — phone pairing")
    print("  " + "─" * 52)

    token, created = ensure_token()
    print(f"  token       {'created and saved to .env' if created else 'already in .env'}")

    host, msg = tailscale_host()
    print(f"  tailscale   {msg}")

    if host:
        url = f"http://{host}:{PORT}/?t={token}"
        where = "from anywhere"
    else:
        url = f"http://{lan_ip()}:{PORT}/?t={token}"
        where = "only on your home Wi-Fi (until Tailscale is set up)"

    print()
    print(f"  Open this on your phone — works {where}:")
    print()
    print(f"    {url}")
    print()

    art = qr(url)
    if art:
        print(art)
        print("  Point your phone camera at that.")
    else:
        print("  For a scannable QR code:  pip install qrcode")
    print()

    if host:
        devices = peers()
        if devices:
            print("  Other devices on your tailnet:")
            for name, online in devices:
                print(f"    {'●' if online else '○'} {name}")
        else:
            print("  No other devices yet — install Tailscale on your phone and")
            print("  sign in with the same account. It will show up here.")
    else:
        print("  To get this working away from home:")
        print("    1. Install Tailscale on this Mac, sign in")
        print("    2. Install Tailscale on your phone, sign in with the SAME account")
        print("    3. Run this again — the URL will change to a name that works anywhere")
    print()
    print("  Then start Nova:   ./run.sh phone")
    print("  On the phone, Share → Add to Home Screen for a real app icon.")
    print()
    print("  The token is in that URL. Nova strips it from the address bar after")
    print("  the first load and keeps it in a cookie, so it will not sit in your")
    print("  history — but do not paste this link anywhere.")
    print()


if __name__ == "__main__":
    main()
