"""Checksum-verified forward migrations, atomic per file and serialized in PG."""
import hashlib
from pathlib import Path

from app.db import connect


def migrate():
    with connect() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(59002003)")
        conn.execute("""CREATE TABLE IF NOT EXISTS schema_migrations (
            name text PRIMARY KEY, digest text NOT NULL,
            installed_at timestamptz NOT NULL DEFAULT now())""")
        applied = {r["name"]: r["digest"] for r in conn.execute(
            "SELECT name,digest FROM schema_migrations"
        )}
        for path in sorted(Path(__file__).with_name("migrations").glob("*.sql")):
            data = path.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            if path.name in applied:
                if applied[path.name] != digest:
                    raise RuntimeError(f"migration checksum mismatch: {path.name}")
                continue
            conn.execute(data.decode())
            conn.execute("INSERT INTO schema_migrations(name,digest) VALUES (%s,%s)",
                         (path.name, digest))


if __name__ == "__main__":
    migrate()
    print("migrations PASS")
