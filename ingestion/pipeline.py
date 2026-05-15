"""Orchestrates clean → chunk → embed → upsert for already-fetched pages."""

from __future__ import annotations

import logging
import re
import sqlite3
import time
import uuid
from datetime import datetime, timezone

from langchain_text_splitters import RecursiveCharacterTextSplitter

from ingestion.cleaner import clean_html, compute_text_hash
from ingestion.db import (
    delete_chunks_for_page,
    get_chunk_ids_for_page,
    get_pages_to_index,
    insert_chunks,
    mark_page_indexed,
)
from shared.embeddings import EmbeddingsClient
from shared.pinecone_client import PineconeClient

logger = logging.getLogger("picky.ingestion.pipeline")

CHUNK_SIZE = 1500
CHUNK_OVERLAP = 150
METADATA_TEXT_CAP = 30_000

_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+?)\s*$", re.MULTILINE)


def _first_heading(chunk_text: str) -> str | None:
    for line in chunk_text.splitlines():
        m = _HEADING_RE.match(line)
        if m:
            return m.group(2).strip()
    return None


class IngestionPipeline:
    def __init__(
        self,
        embeddings: EmbeddingsClient,
        pinecone: PineconeClient,
    ) -> None:
        self._splitter = RecursiveCharacterTextSplitter(
            chunk_size=CHUNK_SIZE,
            chunk_overlap=CHUNK_OVERLAP,
            separators=["\n## ", "\n### ", "\n\n", "\n", ". ", " ", ""],
            length_function=len,
        )
        self._embeddings = embeddings
        self._pinecone = pinecone

    def run(
        self,
        tools_filter: list[str] | None = None,
        force_reindex: bool = False,
    ) -> dict:
        start = time.monotonic()
        rows = get_pages_to_index(tools_filter, force_reindex)
        counts = {"indexed": 0, "unchanged": 0, "failed": 0}

        for row in rows:
            outcome = self._index_page(row, force_reindex=force_reindex)
            counts[outcome] += 1

        counts["duration_seconds"] = round(time.monotonic() - start, 2)
        logger.info("pipeline summary: %s", counts)
        return counts

    def _index_page(
        self, page_row: sqlite3.Row, *, force_reindex: bool
    ) -> str:
        url = page_row["url"]
        raw_html = page_row["raw_html"]
        if not raw_html:
            logger.warning("empty raw_html for %s", url)
            return "failed"

        try:
            page_title, clean_markdown = clean_html(raw_html)
        except Exception:  # noqa: BLE001
            logger.exception("clean_html failed for %s", url)
            return "failed"

        new_hash = compute_text_hash(clean_markdown)

        if not force_reindex and page_row["clean_text_hash"] == new_hash:
            # Same content as last index; transition status to 'indexed' in
            # case the row was still 'fetched' from a prior run.
            mark_page_indexed(url, new_hash)
            logger.debug("unchanged: %s", url)
            return "unchanged"

        try:
            self._reindex_page(page_row, page_title, clean_markdown, new_hash)
        except Exception:  # noqa: BLE001
            # Leave status untouched so the next run retries this page.
            logger.exception("re-index failed for %s", url)
            return "failed"

        logger.info("indexed: %s", url)
        return "indexed"

    def _reindex_page(
        self,
        page_row: sqlite3.Row,
        page_title: str,
        clean_markdown: str,
        new_hash: str,
    ) -> None:
        url = page_row["url"]

        existing_ids = get_chunk_ids_for_page(url)
        if existing_ids:
            self._pinecone.delete(existing_ids)
            delete_chunks_for_page(url)

        chunk_texts = self._splitter.split_text(clean_markdown)
        if not chunk_texts:
            logger.warning("no chunks produced for %s; marking indexed", url)
            mark_page_indexed(url, new_hash)
            return

        embeddings = self._embeddings.embed_documents(chunk_texts)
        if len(embeddings) != len(chunk_texts):
            raise RuntimeError(
                f"embedding count mismatch for {url}: "
                f"{len(embeddings)} vs {len(chunk_texts)}"
            )

        now = datetime.now(timezone.utc).isoformat()
        vectors: list[dict] = []
        chunk_rows: list[dict] = []

        for idx, (text, vector) in enumerate(zip(chunk_texts, embeddings)):
            section_heading = _first_heading(text) or page_title
            pinecone_id = str(uuid.uuid4())
            metadata = {
                "tool_name": page_row["tool_name"] or "",
                "doc_type": page_row["doc_type"],
                "source_url": url,
                "page_title": page_title,
                "section_heading": section_heading or "",
                "chunk_text": text[:METADATA_TEXT_CAP],
                "chunk_index": idx,
            }
            vectors.append({"id": pinecone_id, "values": vector, "metadata": metadata})
            chunk_rows.append(
                {
                    "pinecone_id": pinecone_id,
                    "page_url": url,
                    "chunk_index": idx,
                    "chunk_text": text,
                    "section_heading": section_heading,
                    "created_at": now,
                }
            )

        self._pinecone.upsert(vectors)
        insert_chunks(chunk_rows)
        mark_page_indexed(url, new_hash)
