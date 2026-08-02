"""
backup.py — encrypt everything irreplaceable into one file you can commit.

    python3 backup.py                 # create secrets/cass-backup.enc
    python3 backup.py --restore       # put it all back
    python3 backup.py --list          # what is inside, without decrypting all

WHY THIS EXISTS
memory, persona, .env and (later) your LoRA adapter are all gitignored — which
is correct, they must never be public — but "not in git" currently means one
copy on one laptop. This encrypts them into a single blob that is safe to push,
so the mechanism protecting your code also protects the parts of Cass that
cannot be rebuilt.

ENCRYPTION
AES-256-CBC via openssl, with PBKDF2 key derivation and a random salt. openssl
ships on every Mac, so restoring never depends on installing something first —
which matters, because you restore on the day everything has gone wrong.

READ THIS PART
Encryption is not recoverable. There is no reset link, no support desk, and I
cannot help you. **Forget the passphrase and the backup is mathematically
gone** — that is the entire point of it. Write it down somewhere physical
before you rely on this.

Note also that git history is permanent. Never commit these files unencrypted
even once: removing them from a later commit does not remove them from history.
"""

from __future__ import annotations

import argparse
import getpass
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(BASE, "secrets")
BLOB = os.path.join(OUT_DIR, "cass-backup.enc")

# Ordered by how irreplaceable each item is, which is also the order you would
# want them back in.
ASSETS = [
    ("train/adapters",      "LoRA adapter — exists nowhere else on earth"),
    ("nova_memory.json",    "facts, episodes, and your training corpus"),
    ("nova_persona.md",     "who you are"),
    ("nova_character.md",   "who Cass is"),
    (".env",                "API keys and phone token"),
    ("token.json",          "Google authorisation — re-earnable, but a faff"),
    ("credentials.json",    "Google OAuth client"),
    ("nova_devices.json",   "paired devices"),
    ("nova_briefs.json",    "saved briefs"),
    ("nova_data.json",      "dashboard state"),
]


def _present() -> list[tuple[str, str]]:
    return [(p, why) for p, why in ASSETS if os.path.exists(os.path.join(BASE, p))]


def _passphrase(confirm: bool) -> str:
    p = getpass.getpass("Passphrase: ")
    if len(p) < 12:
        # Short passphrases are the weak point in an otherwise strong scheme.
        # This blob may sit in a public repo indefinitely, where an attacker
        # can grind at it offline for as long as they like.
        print("⚠️  Under 12 characters is too short for something you may push "
              "to GitHub.")
        if input("   Use it anyway? [y/N] ").strip().lower() != "y":
            sys.exit(1)
    if confirm:
        again = getpass.getpass("Again: ")
        if p != again:
            print("They do not match.")
            sys.exit(1)
    return p


def _openssl(args: list[str], passphrase: str, stdin=None) -> subprocess.CompletedProcess:
    # Passphrase goes via an env var, not argv — anything in argv is visible to
    # every other process on the machine through `ps`.
    env = dict(os.environ, CASS_PASS=passphrase)
    return subprocess.run(["openssl", *args, "-pass", "env:CASS_PASS"],
                          env=env, capture_output=True, stdin=stdin)


def create() -> None:
    items = _present()
    if not items:
        print("Nothing to back up.")
        return

    print("Backing up:")
    for p, why in items:
        size = ""
        full = os.path.join(BASE, p)
        if os.path.isfile(full):
            size = f"  ({os.path.getsize(full)/1024:.0f} KB)"
        print(f"  · {p}{size} — {why}")

    pw = _passphrase(confirm=True)
    os.makedirs(OUT_DIR, exist_ok=True)

    with tempfile.NamedTemporaryFile(suffix=".tar.gz", delete=False) as tmp:
        tar_path = tmp.name
    try:
        with tarfile.open(tar_path, "w:gz") as tar:
            for p, _ in items:
                tar.add(os.path.join(BASE, p), arcname=p)
            # Stamp so a restored backup can tell you how old it is.
            meta = os.path.join(tempfile.gettempdir(), "BACKUP_INFO.txt")
            with open(meta, "w") as f:
                f.write(f"Cass backup\ncreated: {datetime.now().isoformat()}\n"
                        f"host: {os.uname().nodename}\n"
                        f"contents:\n" + "\n".join(f"  {p}" for p, _ in items) + "\n")
            tar.add(meta, arcname="BACKUP_INFO.txt")
            os.unlink(meta)

        with open(tar_path, "rb") as f:
            r = _openssl(["enc", "-aes-256-cbc", "-pbkdf2", "-iter", "600000",
                          "-salt"], pw, stdin=f)
        if r.returncode != 0:
            print("Encryption failed:", r.stderr.decode()[:200])
            sys.exit(1)

        with open(BLOB, "wb") as f:
            f.write(r.stdout)
        os.chmod(BLOB, 0o600)
    finally:
        os.unlink(tar_path)

    kb = os.path.getsize(BLOB) / 1024
    print(f"\n✅ {os.path.relpath(BLOB, BASE)}  ({kb:.0f} KB)")
    print("\nSafe to commit — it is ciphertext. Then:")
    print("    git add secrets/cass-backup.enc && git commit -m 'backup' && git push")
    print("\nIf you forget the passphrase this file is unrecoverable. Write it down.")


def restore(force: bool = False) -> None:
    if not os.path.exists(BLOB):
        print(f"No backup at {os.path.relpath(BLOB, BASE)}")
        sys.exit(1)

    pw = _passphrase(confirm=False)
    with open(BLOB, "rb") as f:
        r = _openssl(["enc", "-d", "-aes-256-cbc", "-pbkdf2", "-iter", "600000"],
                     pw, stdin=f)
    if r.returncode != 0:
        print("Could not decrypt — wrong passphrase, or the file is damaged.")
        sys.exit(1)

    with tempfile.NamedTemporaryFile(suffix=".tar.gz", delete=False) as tmp:
        tmp.write(r.stdout)
        tar_path = tmp.name

    try:
        with tarfile.open(tar_path, "r:gz") as tar:
            names = [n for n in tar.getnames() if n != "BACKUP_INFO.txt"]

            # Never silently overwrite live data — restoring onto a working
            # install is exactly how you lose the thing you were protecting.
            clashes = [n for n in names if os.path.exists(os.path.join(BASE, n))]
            if clashes and not force:
                print("These already exist here:")
                for c in clashes:
                    print(f"  · {c}")
                if input("\nOverwrite them? [y/N] ").strip().lower() != "y":
                    print("Nothing changed.")
                    return
                for c in clashes:
                    src = os.path.join(BASE, c)
                    dst = src + ".before-restore"
                    shutil.move(src, dst)
                    print(f"  kept your current copy as {os.path.basename(dst)}")

            for name in tar.getnames():
                # Refuse absolute paths and traversal — a tampered blob should
                # not be able to write outside the project.
                if name.startswith("/") or ".." in name.split("/"):
                    print(f"Refusing suspicious path in archive: {name}")
                    sys.exit(1)
            tar.extractall(BASE)

        print("\n✅ Restored:")
        for n in names:
            print(f"  · {n}")
    finally:
        os.unlink(tar_path)


def listing() -> None:
    if not os.path.exists(BLOB):
        print("No backup yet.")
        return
    pw = _passphrase(confirm=False)
    with open(BLOB, "rb") as f:
        r = _openssl(["enc", "-d", "-aes-256-cbc", "-pbkdf2", "-iter", "600000"],
                     pw, stdin=f)
    if r.returncode != 0:
        print("Could not decrypt.")
        sys.exit(1)
    with tempfile.NamedTemporaryFile(suffix=".tar.gz", delete=False) as tmp:
        tmp.write(r.stdout)
        path = tmp.name
    try:
        with tarfile.open(path, "r:gz") as tar:
            info = tar.extractfile("BACKUP_INFO.txt")
            if info:
                print(info.read().decode())
            for m in tar.getmembers():
                if m.name != "BACKUP_INFO.txt":
                    print(f"  {m.size/1024:8.0f} KB  {m.name}")
    finally:
        os.unlink(path)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Encrypted backup of everything irreplaceable")
    ap.add_argument("--restore", action="store_true")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--force", action="store_true", help="overwrite without asking")
    a = ap.parse_args()

    if a.restore:
        restore(force=a.force)
    elif a.list:
        listing()
    else:
        create()
