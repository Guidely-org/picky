"""SQLite storage for the ingestion service.

All DDL lives here. The crawler uses the helpers in this module rather than
writing inline SQL, so there's one place to change the schema or query shape.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from shared.config import settings


SCHEMA = """
CREATE TABLE IF NOT EXISTS pages (
    url               TEXT PRIMARY KEY,
    tool_name         TEXT,
    doc_type          TEXT NOT NULL,
    source_seed_url   TEXT NOT NULL,
    seed_scope        TEXT NOT NULL,
    depth             INTEGER NOT NULL,
    status            TEXT NOT NULL,
    http_status       INTEGER,
    raw_html          TEXT,
    raw_content_hash  TEXT,
    error_message     TEXT,
    first_seen_at     TEXT NOT NULL,
    last_crawled_at   TEXT
);

CREATE INDEX IF NOT EXISTS idx_pages_status ON pages(status);
CREATE INDEX IF NOT EXISTS idx_pages_tool   ON pages(tool_name);
CREATE INDEX IF NOT EXISTS idx_pages_seed   ON pages(source_seed_url);

CREATE TABLE IF NOT EXISTS chunks (
    pinecone_id       TEXT PRIMARY KEY,
    page_url          TEXT NOT NULL,
    chunk_index       INTEGER NOT NULL,
    chunk_text        TEXT NOT NULL,
    section_heading   TEXT,
    created_at        TEXT NOT NULL,
    FOREIGN KEY (page_url) REFERENCES pages(url) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_chunks_page ON chunks(page_url);
"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_connection() -> sqlite3.Connection:
    """Return a configured sqlite3 connection.

    Callers own the connection and should use a `with` block to ensure it is
    committed and closed.
    """
    conn = sqlite3.connect(settings.INGESTION_DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    """Create tables if missing, enable WAL mode for concurrent readers."""
    with get_connection() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)


def upsert_page_discovered(
    url: str,
    tool_name: str | None,
    doc_type: str,
    source_seed_url: str,
    seed_scope: str,
    depth: int,
) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO pages (
                url, tool_name, doc_type, source_seed_url, seed_scope,
                depth, status, first_seen_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'discovered', ?)
            """,
            (
                url,
                tool_name,
                doc_type,
                source_seed_url,
                seed_scope,
                depth,
                _now_iso(),
            ),
        )


def mark_page_fetched(
    url: str,
    raw_html: str,
    http_status: int,
    raw_content_hash: str,
) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE pages
            SET status = 'fetched',
                http_status = ?,
                raw_html = ?,
                raw_content_hash = ?,
                error_message = NULL,
                last_crawled_at = ?
            WHERE url = ?
            """,
            (http_status, raw_html, raw_content_hash, _now_iso(), url),
        )


def mark_page_failed(url: str, http_status: int | None, error_message: str) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE pages
            SET status = 'failed',
                http_status = ?,
                error_message = ?,
                last_crawled_at = ?
            WHERE url = ?
            """,
            (http_status, error_message, _now_iso(), url),
        )


def mark_page_skipped(url: str, reason: str) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE pages
            SET status = 'skipped',
                error_message = ?,
                last_crawled_at = ?
            WHERE url = ?
            """,
            (reason, _now_iso(), url),
        )


def get_pages_by_status(status: str) -> list[sqlite3.Row]:
    with get_connection() as conn:
        cur = conn.execute("SELECT * FROM pages WHERE status = ?", (status,))
        return cur.fetchall()


def count_pages_by_status() -> dict[str, int]:
    with get_connection() as conn:
        cur = conn.execute(
            "SELECT status, COUNT(*) AS n FROM pages GROUP BY status"
        )
        return {row["status"]: row["n"] for row in cur.fetchall()}


def page_exists(url: str) -> bool:
    with get_connection() as conn:
        cur = conn.execute("SELECT 1 FROM pages WHERE url = ?", (url,))
        return cur.fetchone() is not None


def reset_page_to_discovered(url: str) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE pages
            SET status = 'discovered',
                http_status = NULL,
                raw_html = NULL,
                raw_content_hash = NULL,
                error_message = NULL,
                last_crawled_at = NULL
            WHERE url = ?
            """,
            (url,),
        )
