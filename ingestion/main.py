"""FastAPI app for the ingestion service."""

from __future__ import annotations

import logging
from threading import Lock

from fastapi import BackgroundTasks, FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from ingestion.crawler import Crawler
from ingestion.db import count_chunks, count_pages_by_status, init_db
from ingestion.pipeline import IngestionPipeline
from ingestion.seeds import load_seeds_config
from shared.config import settings
from shared.embeddings import EmbeddingsClient
from shared.pinecone_client import PineconeClient

logging.basicConfig(level=logging.INFO)

app = FastAPI(title="Picky — Ingestion Service")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

embeddings = EmbeddingsClient()
pinecone = PineconeClient()
pipeline = IngestionPipeline(embeddings, pinecone)


_crawl_in_progress: bool = False
_crawl_lock = Lock()
_index_in_progress: bool = False
_index_lock = Lock()


@app.on_event("startup")
def _startup() -> None:
    init_db()
    pinecone.verify_index()
    app.state.seeds_config = load_seeds_config()


class CrawlRequest(BaseModel):
    tools: list[str] | None = None
    force_recrawl: bool = False


class IndexRequest(BaseModel):
    tools: list[str] | None = None
    force_reindex: bool = False


def _run_crawl(tools: list[str] | None, force_recrawl: bool) -> None:
    global _crawl_in_progress
    try:
        crawler = Crawler(settings, app.state.seeds_config)
        crawler.run(tools_filter=tools, force_recrawl=force_recrawl)
    finally:
        with _crawl_lock:
            _crawl_in_progress = False


def _run_index(tools: list[str] | None, force_reindex: bool) -> None:
    global _index_in_progress
    try:
        pipeline.run(tools_filter=tools, force_reindex=force_reindex)
    finally:
        with _index_lock:
            _index_in_progress = False


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/ingest/crawl", status_code=status.HTTP_202_ACCEPTED)
def trigger_crawl(req: CrawlRequest, background_tasks: BackgroundTasks) -> dict:
    global _crawl_in_progress
    with _crawl_lock:
        if _crawl_in_progress:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A crawl is already in progress. "
                "Check GET /ingest/status for progress.",
            )
        _crawl_in_progress = True

    background_tasks.add_task(_run_crawl, req.tools, req.force_recrawl)
    return {
        "message": "crawl started",
        "tools": req.tools,
        "force_recrawl": req.force_recrawl,
    }


@app.post("/ingest/index", status_code=status.HTTP_202_ACCEPTED)
def trigger_index(req: IndexRequest, background_tasks: BackgroundTasks) -> dict:
    global _index_in_progress
    with _index_lock:
        if _index_in_progress:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An index run is already in progress. "
                "Check GET /ingest/status for progress.",
            )
        _index_in_progress = True

    background_tasks.add_task(_run_index, req.tools, req.force_reindex)
    return {
        "message": "index started",
        "tools": req.tools,
        "force_reindex": req.force_reindex,
    }


@app.get("/ingest/status")
def crawl_status() -> dict:
    return {
        "crawl_in_progress": _crawl_in_progress,
        "index_in_progress": _index_in_progress,
        "page_counts": count_pages_by_status(),
        "chunks_count": count_chunks(),
    }
