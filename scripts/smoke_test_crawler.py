"""Smoke test: crawl a single page and verify DB state.

Run from the repo root:

    python scripts/smoke_test_crawler.py
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from ingestion.crawler import Crawler, normalize_url  # noqa: E402
from ingestion.db import get_connection, init_db  # noqa: E402
from ingestion.seeds import Seed, SeedsConfig  # noqa: E402
from shared.config import settings  # noqa: E402

TARGET_URL = "https://www.cursor.com/pricing"


def main() -> int:
    db_path = Path(settings.INGESTION_DB_PATH)
    if db_path.exists():
        db_path.unlink()
    # SQLite WAL files
    for suffix in ("-wal", "-shm"):
        side = db_path.with_name(db_path.name + suffix)
        if side.exists():
            side.unlink()

    init_db()

    seed = Seed(
        url=normalize_url(TARGET_URL),
        tool_name="cursor",
        doc_type="pricing",
        scope="page",
    )
    seeds_config = SeedsConfig(seeds=[seed], exclude_patterns=[])

    crawler = Crawler(settings, seeds_config)
    summary = crawler.run()
    print(f"crawl summary: {summary}")

    with get_connection() as conn:
        rows = conn.execute("SELECT * FROM pages").fetchall()

    if len(rows) != 1:
        print(
            f"FAIL: expected exactly 1 page row, got {len(rows)}",
            file=sys.stderr,
        )
        return 1

    row = rows[0]
    failures: list[str] = []

    if row["status"] != "fetched":
        failures.append(
            f"status: expected 'fetched', got {row['status']!r} "
            f"(error_message={row['error_message']!r})"
        )
    if row["http_status"] != 200:
        failures.append(
            f"http_status: expected 200, got {row['http_status']!r}"
        )
    html = row["raw_html"]
    if html is None or len(html) <= 100:
        failures.append(
            f"raw_html length: expected > 100, got "
            f"{0 if html is None else len(html)}"
        )
    if not row["raw_content_hash"]:
        failures.append("raw_content_hash: expected non-empty hex digest")

    html_len = 0 if row["raw_html"] is None else len(row["raw_html"])
    print()
    print(f"{'URL':<60} {'status':<10} {'http':<6} {'html_len':>10}")
    print("-" * 88)
    print(
        f"{row['url']:<60} {row['status']:<10} "
        f"{row['http_status'] or '':<6} {html_len:>10}"
    )

    if failures:
        print("\nFAIL:", file=sys.stderr)
        for f in failures:
            print(f"  - {f}", file=sys.stderr)
        print(
            "\nThe target page may be unreachable, or robots.txt may disallow "
            "fetching. Try opening the URL in a browser and re-running.",
            file=sys.stderr,
        )
        return 1

    print("\nOK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
