"""End-to-end smoke test: crawl one page, run the pipeline, verify Pinecone.

Run from the repo root:

    python scripts/smoke_test_pipeline.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from ingestion.crawler import Crawler, normalize_url  # noqa: E402
from ingestion.db import (  # noqa: E402
    count_chunks,
    get_connection,
    init_db,
)
from ingestion.pipeline import IngestionPipeline  # noqa: E402
from ingestion.seeds import Seed, SeedsConfig  # noqa: E402
from shared.config import settings  # noqa: E402
from shared.embeddings import EmbeddingsClient  # noqa: E402
from shared.pinecone_client import PineconeClient  # noqa: E402

TARGET_URL = "https://docs.cursor.com/en/welcome"
TOOL_NAME = "cursor"
COLD_START_RETRY_DELAY_SECONDS = 20


def _is_model_loading_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "503" in msg or "loading" in msg or "currently loading" in msg


def _wipe_db() -> None:
    db_path = Path(settings.INGESTION_DB_PATH)
    if db_path.exists():
        db_path.unlink()
    for suffix in ("-wal", "-shm"):
        side = db_path.with_name(db_path.name + suffix)
        if side.exists():
            side.unlink()


def _crawl_one(url: str, tool_name: str) -> None:
    seed = Seed(
        url=normalize_url(url),
        tool_name=tool_name,
        doc_type="docs",
        scope="page",
    )
    seeds_config = SeedsConfig(seeds=[seed], exclude_patterns=[])
    crawler = Crawler(settings, seeds_config)
    summary = crawler.run()
    print(f"crawl summary: {summary}")


def _run_pipeline_with_cold_start_retry(
    pipeline: IngestionPipeline,
) -> dict:
    try:
        return pipeline.run()
    except Exception as exc:  # noqa: BLE001
        if not _is_model_loading_error(exc):
            raise
        print(
            f"HF serverless model appears cold; retrying in "
            f"{COLD_START_RETRY_DELAY_SECONDS}s...",
            file=sys.stderr,
        )
        time.sleep(COLD_START_RETRY_DELAY_SECONDS)
        return pipeline.run()


def main() -> int:
    _wipe_db()
    init_db()

    _crawl_one(TARGET_URL, TOOL_NAME)

    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM pages WHERE url = ?", (normalize_url(TARGET_URL),)
        ).fetchone()

    if row is None or row["status"] != "fetched" or not row["raw_html"]:
        print(
            f"FAIL: could not fetch {TARGET_URL}. "
            f"row={dict(row) if row else None}",
            file=sys.stderr,
        )
        return 1

    embeddings = EmbeddingsClient()
    pinecone = PineconeClient()
    pinecone.verify_index()
    pipeline = IngestionPipeline(embeddings, pinecone)

    try:
        summary = _run_pipeline_with_cold_start_retry(pipeline)
    except Exception as exc:  # noqa: BLE001
        print(
            f"FAIL: pipeline raised after retry. {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 1

    print(f"pipeline summary: {summary}")

    failures: list[str] = []
    if summary.get("indexed", 0) < 1:
        failures.append(
            f"expected indexed >= 1, got {summary.get('indexed')}"
        )

    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM pages WHERE url = ?", (normalize_url(TARGET_URL),)
        ).fetchone()
        chunk_rows = conn.execute(
            "SELECT pinecone_id, chunk_index, section_heading, chunk_text "
            "FROM chunks WHERE page_url = ? ORDER BY chunk_index",
            (normalize_url(TARGET_URL),),
        ).fetchall()

    if row["status"] != "indexed":
        failures.append(f"page status: expected 'indexed', got {row['status']!r}")
    if not row["clean_text_hash"]:
        failures.append("clean_text_hash: expected non-empty")

    chunks_total = count_chunks()
    if chunks_total < 1:
        failures.append(f"count_chunks(): expected >= 1, got {chunks_total}")

    if chunk_rows:
        sample_id = chunk_rows[0]["pinecone_id"]
        try:
            fetched = pinecone.raw_index.fetch(ids=[sample_id])
        except Exception as exc:  # noqa: BLE001
            failures.append(f"Pinecone fetch failed: {type(exc).__name__}: {exc}")
        else:
            vectors = (
                fetched.get("vectors")
                if isinstance(fetched, dict)
                else getattr(fetched, "vectors", None)
            ) or {}
            vec = vectors.get(sample_id) if isinstance(vectors, dict) else None
            metadata = None
            if vec is not None:
                metadata = (
                    vec.get("metadata")
                    if isinstance(vec, dict)
                    else getattr(vec, "metadata", None)
                )
            if not metadata:
                failures.append(
                    f"Pinecone returned no metadata for id {sample_id}"
                )
            elif metadata.get("tool_name") != TOOL_NAME:
                failures.append(
                    f"Pinecone metadata.tool_name: expected {TOOL_NAME!r}, "
                    f"got {metadata.get('tool_name')!r}"
                )
    else:
        failures.append("no chunk rows found in SQLite to spot-check")

    print()
    sample_heading = chunk_rows[0]["section_heading"] if chunk_rows else ""
    sample_text = chunk_rows[0]["chunk_text"][:80] if chunk_rows else ""
    print(f"{'URL':<55} {'status':<10} {'chunks':<8}")
    print("-" * 80)
    print(f"{row['url']:<55} {row['status']:<10} {len(chunk_rows):<8}")
    print(f"first chunk heading: {sample_heading!r}")
    print(f"first chunk text   : {sample_text!r}")

    if failures:
        print("\nFAIL:", file=sys.stderr)
        for f in failures:
            print(f"  - {f}", file=sys.stderr)
        return 1

    print("\nOK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
