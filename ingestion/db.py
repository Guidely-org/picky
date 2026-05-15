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
    clean_text_hash   TEXT,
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


def _ensure_column(
    conn: sqlite3.Connection, table: str, column: str, ddl_type: str
) -> None:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    existing = {r["name"] for r in rows}
    if column not in existing:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl_type}")


def init_db() -> None:
    """Create tables if missing, enable WAL mode, run idempotent migrations."""
    with get_connection() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        _ensure_column(conn, "pages", "clean_text_hash", "TEXT")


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


KNOWN_PAGE_STATUSES = (
    "discovered",
    "fetched",
    "indexed",
    "failed",
    "skipped",
)


def count_pages_by_status() -> dict[str, int]:
    counts: dict[str, int] = {s: 0 for s in KNOWN_PAGE_STATUSES}
    with get_connection() as conn:
        cur = conn.execute(
            "SELECT status, COUNT(*) AS n FROM pages GROUP BY status"
        )
        for row in cur.fetchall():
            counts[row["status"]] = row["n"]
    return counts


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


def mark_page_indexed(url: str, clean_text_hash: str) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE pages
            SET status = 'indexed',
                clean_text_hash = ?
            WHERE url = ?
            """,
            (clean_text_hash, url),
        )


def get_pages_to_index(
    tools_filter: list[str] | None, force_reindex: bool
) -> list[sqlite3.Row]:
    statuses = ("fetched", "indexed") if force_reindex else ("fetched",)
    placeholders = ",".join("?" for _ in statuses)
    params: list = list(statuses)

    sql = f"SELECT * FROM pages WHERE status IN ({placeholders})"
    if tools_filter:
        tool_placeholders = ",".join("?" for _ in tools_filter)
        sql += f" AND tool_name IN ({tool_placeholders})"
        params.extend(tools_filter)

    with get_connection() as conn:
        return conn.execute(sql, params).fetchall()


def insert_chunks(rows: list[dict]) -> None:
    if not rows:
        return
    with get_connection() as conn:
        conn.executemany(
            """
            INSERT INTO chunks (
                pinecone_id, page_url, chunk_index, chunk_text,
                section_heading, created_at
            ) VALUES (
                :pinecone_id, :page_url, :chunk_index, :chunk_text,
                :section_heading, :created_at
            )
            """,
            rows,
        )


def get_chunk_ids_for_page(page_url: str) -> list[str]:
    with get_connection() as conn:
        cur = conn.execute(
            "SELECT pinecone_id FROM chunks WHERE page_url = ?", (page_url,)
        )
        return [row["pinecone_id"] for row in cur.fetchall()]


def delete_chunks_for_page(page_url: str) -> None:
    with get_connection() as conn:
        conn.execute("DELETE FROM chunks WHERE page_url = ?", (page_url,))


def count_chunks() -> int:
    with get_connection() as conn:
        cur = conn.execute("SELECT COUNT(*) AS n FROM chunks")
        return cur.fetchone()["n"]
