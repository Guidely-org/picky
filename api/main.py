"""FastAPI app for the chat API service."""

from __future__ import annotations

import logging
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from api.generator import Generator
from api.retriever import Retriever
from shared.config import settings
from shared.embeddings import EmbeddingsClient
from shared.pinecone_client import PineconeClient

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("picky.api.main")

FALLBACK_ANSWER = (
    "I don't have enough information in my knowledge base to answer that confidently. "
    "Try rephrasing, or ask about a specific aspect of Claude Code, Codex, Cursor, or GitHub Copilot "
    "(features, pricing, IDE support, migration steps, etc.)."
)
MAX_SOURCES = 5

app = FastAPI(
    title="Picky — Chat API",
    description="Choose your AI coding assistant.",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

embeddings = EmbeddingsClient()
pinecone = PineconeClient()
pinecone.verify_index()
retriever = Retriever(embeddings, pinecone)
generator = Generator()


class ChatRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=2000)
    tools: list[str] | None = None


class Source(BaseModel):
    tool_name: str
    page_title: str
    source_url: str
    section_heading: str
    score: float


class ChatResponse(BaseModel):
    answer: str
    sources: list[Source]
    fallback: bool


def _dedupe_sources(chunks: list[dict]) -> list[Source]:
    """Keep the highest-scoring chunk per source_url, up to MAX_SOURCES."""
    by_url: dict[str, dict] = {}
    for chunk in chunks:
        meta = chunk.get("metadata") or {}
        url = meta.get("source_url") or ""
        if not url:
            continue
        score = chunk.get("score") or 0.0
        existing = by_url.get(url)
        if existing is None or score > (existing.get("score") or 0.0):
            by_url[url] = chunk

    ranked = sorted(
        by_url.values(),
        key=lambda c: c.get("score") or 0.0,
        reverse=True,
    )[:MAX_SOURCES]

    out: list[Source] = []
    for chunk in ranked:
        meta = chunk.get("metadata") or {}
        out.append(
            Source(
                tool_name=meta.get("tool_name") or "",
                page_title=meta.get("page_title") or "",
                source_url=meta.get("source_url") or "",
                section_heading=meta.get("section_heading") or "",
                score=float(chunk.get("score") or 0.0),
            )
        )
    return out


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest) -> ChatResponse:
    chunks = retriever.retrieve(
        req.question,
        top_k=settings.RETRIEVAL_TOP_K,
        tools_filter=req.tools,
    )

    top_score = chunks[0]["score"] if chunks else None
    if not chunks or (top_score is not None and top_score < settings.RETRIEVAL_MIN_SCORE):
        logger.info(
            "fallback: q_len=%d top_score=%s", len(req.question), top_score
        )
        return ChatResponse(answer=FALLBACK_ANSWER, sources=[], fallback=True)

    try:
        answer = generator.generate(req.question, chunks)
    except Exception:  # noqa: BLE001
        logger.exception("generation failed")
        raise HTTPException(
            status_code=503,
            detail="The generation model is warming up. Please try again in a few seconds.",
        )

    sources = _dedupe_sources(chunks)
    return ChatResponse(answer=answer, sources=sources, fallback=False)


# Static frontend mount. Must come after route definitions so /chat and /health
# take priority over StaticFiles' catch-all. The is_dir() guard means the API
# still starts when frontend/ is absent (useful in CI).
frontend_dir = Path(__file__).resolve().parent.parent / "frontend"
if frontend_dir.is_dir():
    app.mount(
        "/",
        StaticFiles(directory=str(frontend_dir), html=True),
        name="frontend",
    )
