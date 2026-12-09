import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


def reserve_analysis(conn: sqlite3.Connection, recording_id: str, provider: str) -> bool:
    return (
        conn.execute(
            """UPDATE recordings SET analysis_status='queued', analysis_provider=?, analysis_error=NULL
           WHERE id=? AND status='ready' AND analysis_status IN ('idle','failed')""",
            (provider, recording_id),
        ).rowcount
        == 1
    )


class Database:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with sqlite3.connect(self.path, timeout=10) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            yield conn

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS recordings (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, file_path TEXT NOT NULL,
                    status TEXT NOT NULL, error TEXT, language TEXT, duration REAL,
                    analysis_status TEXT NOT NULL DEFAULT 'idle', analysis_provider TEXT, analysis_error TEXT,
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
                );
                CREATE TABLE IF NOT EXISTS segments (
                    id TEXT PRIMARY KEY, recording_id TEXT NOT NULL REFERENCES recordings(id) ON DELETE CASCADE,
                    start REAL NOT NULL, end REAL NOT NULL, text TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS claims (
                    id TEXT PRIMARY KEY, recording_id TEXT NOT NULL REFERENCES recordings(id) ON DELETE CASCADE,
                    segment_id TEXT NOT NULL REFERENCES segments(id) ON DELETE CASCADE,
                    start_char INTEGER NOT NULL, end_char INTEGER NOT NULL, quote TEXT NOT NULL,
                    text TEXT NOT NULL, reason TEXT NOT NULL, query TEXT NOT NULL,
                    origin TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open', notes TEXT NOT NULL DEFAULT '',
                    claim_type TEXT, context_spans TEXT,
                    UNIQUE(segment_id, start_char, end_char, quote)
                );
                CREATE TABLE IF NOT EXISTS sources (
                    id TEXT PRIMARY KEY, claim_id TEXT NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
                    title TEXT NOT NULL, url TEXT NOT NULL, excerpt TEXT NOT NULL, provider TEXT NOT NULL,
                    query TEXT NOT NULL, retrieved_at TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '',
                    provenance TEXT NOT NULL, UNIQUE(claim_id,url)
                );
                CREATE TABLE IF NOT EXISTS research_runs (
                    claim_id TEXT PRIMARY KEY REFERENCES claims(id) ON DELETE CASCADE,
                    fingerprint TEXT NOT NULL, payload TEXT NOT NULL
                );
            """)
            conn.execute("BEGIN IMMEDIATE")
            recording_columns = {row["name"] for row in conn.execute("PRAGMA table_info(recordings)")}
            if "analysis_status" not in recording_columns:
                conn.execute("ALTER TABLE recordings ADD COLUMN analysis_status TEXT NOT NULL DEFAULT 'idle'")
            if "analysis_provider" not in recording_columns:
                conn.execute("ALTER TABLE recordings ADD COLUMN analysis_provider TEXT")
            if "analysis_error" not in recording_columns:
                conn.execute("ALTER TABLE recordings ADD COLUMN analysis_error TEXT")
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(claims)")}
            if "claim_type" not in columns:
                conn.execute("ALTER TABLE claims ADD COLUMN claim_type TEXT")
            if "context_spans" not in columns:
                conn.execute("ALTER TABLE claims ADD COLUMN context_spans TEXT")
            conn.execute(
                "UPDATE recordings SET status='failed', error=? WHERE status IN ('queued','transcribing')",
                ("De server werd herstart. Upload de opname opnieuw.",),
            )
            conn.execute(
                "UPDATE recordings SET analysis_status='failed', analysis_error=? "
                "WHERE analysis_status IN ('queued','running')",
                ("De analyse is onderbroken door een herstart. Probeer opnieuw.",),
            )

    def one(self, sql: str, params: tuple = ()) -> dict | None:
        with self.connect() as conn:
            row = conn.execute(sql, params).fetchone()
            return dict(row) if row else None

    def all(self, sql: str, params: tuple = ()) -> list[dict]:
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(sql, params).fetchall()]

    def execute(self, sql: str, params: tuple = ()) -> None:
        with self.connect() as conn:
            conn.execute(sql, params)
