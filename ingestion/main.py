"""FastAPI app for the ingestion service."""

from __future__ import annotations

import logging
from threading import Lock

from fastapi import BackgroundTasks, FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from ingestion.crawler import Crawler
from ingestion.db import count_pages_by_status, init_db
from ingestion.seeds import load_seeds_config
from shared.config import settings

logging.basicConfig(level=logging.INFO)

app = FastAPI(title="Picky — Ingestion Service")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


_crawl_in_progress: bool = False
_crawl_lock = Lock()


@app.on_event("startup")
def _startup() -> None:
    init_db()
    app.state.seeds_config = load_seeds_config()


class CrawlRequest(BaseModel):
    tools: list[str] | None = None
    force_recrawl: bool = False


def _run_crawl(tools: list[str] | None, force_recrawl: bool) -> None:
    global _crawl_in_progress
    try:
        crawler = Crawler(settings, app.state.seeds_config)
        crawler.run(tools_filter=tools, force_recrawl=force_recrawl)
    finally:
        with _crawl_lock:
            _crawl_in_progress = False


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


@app.get("/ingest/status")
def crawl_status() -> dict:
    return {
        "crawl_in_progress": _crawl_in_progress,
        "page_counts": count_pages_by_status(),
    }
