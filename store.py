"""
store.py — where Nova's data actually lives.

Nova needs to run in three places that cannot share a filesystem:

    Cloud Run   always up, but stateless — the container is thrown away
    the Dell    always on at home, but only while it is on
    your Mac    only while the lid is open

A JSON file works for exactly one of those. So storage is an interface, and
the backend is a config choice:

    NOVA_STORE=json        local file        (default, zero setup)
    NOVA_STORE=sqlite      local database    (real queries, still one file)
    NOVA_STORE=supabase    Postgres          (shared across all three)

The interface is deliberately tiny — get/set/list/delete over named
collections. That keeps every backend honest and means memory.py, tasks and
the action queue all ride on the same thing.

Why Supabase rather than Firestore, for you specifically: it is Postgres.
Real SQL, which is your PL-300 study and your job target. Firestore would
mean learning a query language that transfers nowhere.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from typing import Any, Protocol

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.getenv("NOVA_STORE", "json").lower().strip()


class Store(Protocol):
    def get(self, collection: str) -> list[dict]: ...
    def put(self, collection: str, rows: list[dict]) -> None: ...


# ── json: the default, no setup ───────────────────────────────────────────

class JsonStore:
    name = "json"

    def __init__(self, path: str | None = None):
        self.path = path or os.path.join(BASE_DIR, "nova_data.json")
        self._lock = threading.Lock()

    def _load(self) -> dict:
        if not os.path.exists(self.path):
            return {}
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def get(self, collection: str) -> list[dict]:
        return self._load().get(collection, [])

    def put(self, collection: str, rows: list[dict]) -> None:
        with self._lock:
            data = self._load()
            data[collection] = rows
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            os.replace(tmp, self.path)      # atomic


# ── sqlite: real queries, still one local file ────────────────────────────

class SqliteStore:
    name = "sqlite"

    def __init__(self, path: str | None = None):
        self.path = path or os.path.join(BASE_DIR, "nova.db")
        self._lock = threading.Lock()
        with self._conn() as c:
            c.execute(
                "CREATE TABLE IF NOT EXISTS docs ("
                " collection TEXT NOT NULL,"
                " id TEXT NOT NULL,"
                " body TEXT NOT NULL,"
                " PRIMARY KEY (collection, id))"
            )

    def _conn(self):
        c = sqlite3.connect(self.path, timeout=10)
        c.execute("PRAGMA journal_mode=WAL")   # concurrent reads while writing
        return c

    def get(self, collection: str) -> list[dict]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT body FROM docs WHERE collection=? ORDER BY rowid",
                (collection,),
            ).fetchall()
        return [json.loads(r[0]) for r in rows]

    def put(self, collection: str, rows: list[dict]) -> None:
        with self._lock, self._conn() as c:
            c.execute("DELETE FROM docs WHERE collection=?", (collection,))
            c.executemany(
                "INSERT INTO docs (collection, id, body) VALUES (?,?,?)",
                [(collection, r.get("id") or str(i), json.dumps(r))
                 for i, r in enumerate(rows)],
            )


# ── supabase: shared by Cloud Run, the Dell and your Mac ──────────────────

class SupabaseStore:
    """
    One table does the whole job:

        create table nova_docs (
          collection text not null,
          id         text not null,
          body       jsonb not null,
          updated_at timestamptz default now(),
          primary key (collection, id)
        );
        alter table nova_docs enable row level security;

    Use the SERVICE ROLE key, server-side only. It bypasses row level
    security, so it must never reach the phone — the phone talks to Nova,
    and Nova talks to Postgres.
    """

    name = "supabase"

    def __init__(self, url: str | None = None, key: str | None = None):
        import requests

        self.url = (url or os.getenv("SUPABASE_URL", "")).rstrip("/")
        self.key = key or os.getenv("SUPABASE_SERVICE_KEY", "")
        if not self.url or not self.key:
            raise RuntimeError("SUPABASE_URL and SUPABASE_SERVICE_KEY are required")
        self.rest = f"{self.url}/rest/v1/nova_docs"
        self._requests = requests
        self._headers = {
            "apikey": self.key,
            "Authorization": f"Bearer {self.key}",
            "Content-Type": "application/json",
        }

    def get(self, collection: str) -> list[dict]:
        r = self._requests.get(
            self.rest,
            headers=self._headers,
            params={"collection": f"eq.{collection}", "select": "body",
                    "order": "updated_at.asc"},
            timeout=15,
        )
        r.raise_for_status()
        return [row["body"] for row in r.json()]

    def put(self, collection: str, rows: list[dict]) -> None:
        # Replace the collection. Fine at personal scale; if this ever gets
        # hot, switch to per-row upserts keyed on id.
        self._requests.delete(
            self.rest, headers=self._headers,
            params={"collection": f"eq.{collection}"}, timeout=15,
        ).raise_for_status()

        if not rows:
            return

        payload = [{"collection": collection,
                    "id": r.get("id") or str(i),
                    "body": r} for i, r in enumerate(rows)]
        r = self._requests.post(
            self.rest, headers={**self._headers, "Prefer": "resolution=merge-duplicates"},
            json=payload, timeout=20,
        )
        r.raise_for_status()


# ── selection ─────────────────────────────────────────────────────────────

_store: Store | None = None


def get_store() -> Store:
    """
    Falls back to local storage if the configured backend cannot be reached.
    Nova running on stale local data beats Nova not running.
    """
    global _store
    if _store is not None:
        return _store

    def _sqlite_or_json():
        # SQLite needs real file locking, which some network and container
        # mounts do not provide. JSON works anywhere, so it is the true floor.
        try:
            return SqliteStore()
        except Exception as e:
            print(f"⚠️  SQLite unavailable ({e}) — using JSON instead.")
            return JsonStore()

    if BACKEND == "supabase":
        try:
            _store = SupabaseStore()
        except Exception as e:
            print(f"⚠️  Supabase unavailable ({e}) — falling back to local storage.")
            _store = _sqlite_or_json()
    elif BACKEND == "sqlite":
        _store = _sqlite_or_json()
    else:
        _store = JsonStore()

    return _store


if __name__ == "__main__":
    s = get_store()
    print(f"backend: {s.name}")
    s.put("_test", [{"id": "1", "hello": "world"}])
    print("roundtrip:", s.get("_test"))
    s.put("_test", [])
    print("cleared :", s.get("_test"))
