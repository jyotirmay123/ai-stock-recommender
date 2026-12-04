import json
import os
import sqlite3
from contextlib import contextmanager
from core import initial


class Store:
    def __init__(self, mode):
        self.mode = mode
        self.url = os.getenv("DATABASE_URL")
        self.path = os.getenv("PILOT_DB", "pilot.sqlite3")
        if os.getenv("DYNO") and not self.url:
            raise RuntimeError("Heroku requires DATABASE_URL for durable order state")
        with self.connection() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS pilot_state (mode TEXT PRIMARY KEY, payload TEXT NOT NULL)")
            placeholder = "%s" if self.url else "?"
            conn.execute(f"INSERT INTO pilot_state VALUES ({placeholder},{placeholder}) ON CONFLICT (mode) DO NOTHING",
                         (mode, json.dumps(initial())))

    @contextmanager
    def connection(self):
        if self.url:
            import psycopg
            conn = psycopg.connect(self.url, sslmode=os.getenv("PGSSLMODE", "require"), connect_timeout=7)
        else:
            conn = sqlite3.connect(self.path, timeout=10)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def change(self, fn):
        p = "%s" if self.url else "?"
        with self.connection() as conn:
            if not self.url:
                conn.execute("BEGIN IMMEDIATE")
            lock = " FOR UPDATE" if self.url else ""
            raw = conn.execute(f"SELECT payload FROM pilot_state WHERE mode={p}{lock}", (self.mode,)).fetchone()
            s = json.loads(raw[0])
            result = fn(s)
            conn.execute(f"UPDATE pilot_state SET payload={p} WHERE mode={p}", (json.dumps(s), self.mode))
            return result

    def read(self):
        p = "%s" if self.url else "?"
        with self.connection() as conn:
            return json.loads(conn.execute(f"SELECT payload FROM pilot_state WHERE mode={p}", (self.mode,)).fetchone()[0])
