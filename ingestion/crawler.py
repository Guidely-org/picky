"""Recursive crawler for the ingestion service.

Stateful only within a single run; all persistent state lives in SQLite.
Stores raw fetched HTML — cleaning, chunking, and embedding happen in a
separate pipeline.
"""

from __future__ import annotations

import hashlib
import logging
import re
import time
from collections import deque
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import urldefrag, urljoin, urlparse, urlunparse
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup

from ingestion.db import (
    count_pages_by_status,
    get_connection,
    mark_page_failed,
    mark_page_fetched,
    mark_page_skipped,
    page_exists,
    reset_page_to_discovered,
    upsert_page_discovered,
)

if TYPE_CHECKING:
    from ingestion.seeds import Seed, SeedsConfig

logger = logging.getLogger("picky.ingestion.crawler")

FETCH_TIMEOUT_SECONDS = 30.0


def normalize_url(url: str) -> str:
    """Lowercase scheme+host, drop fragment, drop trailing slash from non-root paths."""
    url, _frag = urldefrag(url.strip())
    parsed = urlparse(url)

    scheme = parsed.scheme.lower()
    netloc = parsed.netloc.lower()
    path = parsed.path or "/"
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")

    return urlunparse((scheme, netloc, path, parsed.params, parsed.query, ""))


@dataclass
class _QueueItem:
    url: str
    depth: int
    seed_url: str
    seed_scope: str
    tool_name: str | None
    doc_type: str


class Crawler:
    def __init__(self, settings, seeds_config: "SeedsConfig"):
        self._settings = settings
        self._seeds_config = seeds_config
        self._robots_cache: dict[str, RobotFileParser | None] = {}
        self._last_fetch_at: dict[str, float] = {}
        self._exclude_regexes: list[re.Pattern[str]] = [
            re.compile(p) for p in seeds_config.exclude_patterns
        ]
        self._http = httpx.Client(
            headers={"User-Agent": settings.CRAWLER_USER_AGENT},
            follow_redirects=True,
            timeout=FETCH_TIMEOUT_SECONDS,
        )

    # ---- public API ------------------------------------------------------

    def run(
        self,
        tools_filter: list[str] | None = None,
        force_recrawl: bool = False,
    ) -> dict:
        start = time.monotonic()

        seeds = self._select_seeds(tools_filter)
        queue: deque[_QueueItem] = deque()

        for seed in seeds:
            self._enqueue_seed(seed, queue, force_recrawl=force_recrawl)

        summary = {"discovered": 0, "fetched": 0, "failed": 0, "skipped": 0}

        try:
            while queue:
                item = queue.popleft()
                self._process(item, queue, summary, force_recrawl=force_recrawl)
        finally:
            self._http.close()

        summary["duration_seconds"] = round(time.monotonic() - start, 2)
        logger.info("crawl summary: %s", summary)
        return summary

    def run_for_url(self, url: str) -> dict:
        """Crawl exactly one URL as a page-scope seed. Used by the smoke test."""
        from ingestion.seeds import Seed  # local import avoids a cycle

        seed = Seed(
            url=normalize_url(url),
            tool_name=None,
            doc_type="docs",
            scope="page",
        )
        # Build a tiny throwaway config so the regular run path drives this.
        self._seeds_config = type(self._seeds_config)(
            seeds=[seed], exclude_patterns=self._seeds_config.exclude_patterns
        )
        return self.run()

    # ---- internals -------------------------------------------------------

    def _select_seeds(self, tools_filter: list[str] | None) -> list["Seed"]:
        if not tools_filter:
            return list(self._seeds_config.seeds)
        keep = set(tools_filter)
        return [s for s in self._seeds_config.seeds if s.tool_name in keep]

    def _enqueue_seed(
        self,
        seed: "Seed",
        queue: deque[_QueueItem],
        *,
        force_recrawl: bool,
    ) -> None:
        upsert_page_discovered(
            url=seed.url,
            tool_name=seed.tool_name,
            doc_type=seed.doc_type,
            source_seed_url=seed.url,
            seed_scope=seed.scope,
            depth=0,
        )
        if force_recrawl:
            reset_page_to_discovered(seed.url)

        queue.append(
            _QueueItem(
                url=seed.url,
                depth=0,
                seed_url=seed.url,
                seed_scope=seed.scope,
                tool_name=seed.tool_name,
                doc_type=seed.doc_type,
            )
        )

    def _process(
        self,
        item: _QueueItem,
        queue: deque[_QueueItem],
        summary: dict,
        *,
        force_recrawl: bool,
    ) -> None:
        existing_status = self._lookup_status(item.url)
        if (
            existing_status in {"fetched", "failed", "skipped"}
            and not force_recrawl
        ):
            return

        if not self._robots_allows(item.url):
            mark_page_skipped(item.url, "robots.txt disallow")
            summary["skipped"] += 1
            logger.debug("robots disallow: %s", item.url)
            return

        self._respect_polite_delay(item.url)

        try:
            response = self._http.get(item.url)
        except httpx.HTTPError as exc:
            mark_page_failed(item.url, None, f"{type(exc).__name__}: {exc}")
            summary["failed"] += 1
            logger.warning("fetch error %s: %s", item.url, exc)
            return

        host = urlparse(item.url).netloc
        self._last_fetch_at[host] = time.monotonic()

        if response.status_code >= 400:
            mark_page_failed(
                item.url, response.status_code, f"HTTP {response.status_code}"
            )
            summary["failed"] += 1
            logger.warning("fetch %s -> %s", item.url, response.status_code)
            return

        raw_html = response.text
        content_hash = hashlib.sha256(raw_html.encode("utf-8")).hexdigest()
        mark_page_fetched(item.url, raw_html, response.status_code, content_hash)
        summary["fetched"] += 1
        logger.info("fetched %s (%s)", item.url, response.status_code)

        if (
            item.seed_scope == "prefix"
            and item.depth < self._settings.CRAWLER_MAX_DEPTH
        ):
            new_links = self._discover_links(raw_html, item)
            for link in new_links:
                queue.append(link)
                summary["discovered"] += 1

    def _lookup_status(self, url: str) -> str | None:
        with get_connection() as conn:
            cur = conn.execute("SELECT status FROM pages WHERE url = ?", (url,))
            row = cur.fetchone()
            return row["status"] if row else None

    def _discover_links(
        self, raw_html: str, item: _QueueItem
    ) -> list[_QueueItem]:
        soup = BeautifulSoup(raw_html, "html.parser")
        seed_parsed = urlparse(item.seed_url)
        seed_host = seed_parsed.netloc.lower()
        seed_prefix = seed_parsed.path or "/"

        out: list[_QueueItem] = []
        for anchor in soup.find_all("a", href=True):
            href = anchor["href"]
            absolute = urljoin(item.url, href)
            parsed = urlparse(absolute)

            if parsed.scheme not in {"http", "https"}:
                continue

            normalized = normalize_url(absolute)

            if parsed.netloc.lower() != seed_host:
                continue

            link_path = urlparse(normalized).path or "/"
            if not link_path.startswith(seed_prefix):
                continue

            if any(rx.search(normalized) for rx in self._exclude_regexes):
                logger.debug("excluded by pattern: %s", normalized)
                continue

            if page_exists(normalized):
                continue

            upsert_page_discovered(
                url=normalized,
                tool_name=item.tool_name,
                doc_type=item.doc_type,
                source_seed_url=item.seed_url,
                seed_scope=item.seed_scope,
                depth=item.depth + 1,
            )
            out.append(
                _QueueItem(
                    url=normalized,
                    depth=item.depth + 1,
                    seed_url=item.seed_url,
                    seed_scope=item.seed_scope,
                    tool_name=item.tool_name,
                    doc_type=item.doc_type,
                )
            )

        return out

    # ---- politeness ------------------------------------------------------

    def _respect_polite_delay(self, url: str) -> None:
        host = urlparse(url).netloc
        last = self._last_fetch_at.get(host)
        if last is None:
            return
        elapsed = time.monotonic() - last
        delay = self._settings.CRAWLER_REQUEST_DELAY_SECONDS
        if elapsed < delay:
            time.sleep(delay - elapsed)

    def _robots_allows(self, url: str) -> bool:
        parsed = urlparse(url)
        host = parsed.netloc
        if host in self._robots_cache:
            rp = self._robots_cache[host]
        else:
            rp = self._load_robots(f"{parsed.scheme}://{host}/robots.txt")
            self._robots_cache[host] = rp

        if rp is None:
            return True  # unreachable robots.txt -> permissive
        return rp.can_fetch(self._settings.CRAWLER_USER_AGENT, url)

    def _load_robots(self, robots_url: str) -> RobotFileParser | None:
        rp = RobotFileParser()
        try:
            response = self._http.get(robots_url)
            if response.status_code >= 400:
                return None
            rp.parse(response.text.splitlines())
            return rp
        except httpx.HTTPError as exc:
            logger.debug("robots.txt fetch failed for %s: %s", robots_url, exc)
            return None


def crawl_summary() -> dict[str, int]:
    """Snapshot of page-status counts. Wired up by the API for /ingest/status."""
    return count_pages_by_status()
