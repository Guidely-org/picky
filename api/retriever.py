"""Retrieval layer: embed a question, query Pinecone, return ranked chunks."""

from __future__ import annotations

import logging

from shared.embeddings import EmbeddingsClient
from shared.pinecone_client import PineconeClient

logger = logging.getLogger("picky.api.retriever")


class Retriever:
    def __init__(
        self,
        embeddings: EmbeddingsClient,
        pinecone: PineconeClient,
    ) -> None:
        self._embeddings = embeddings
        self._pinecone = pinecone

    def retrieve(
        self,
        question: str,
        top_k: int,
        tools_filter: list[str] | None = None,
    ) -> list[dict]:
        embedding = self._embeddings.embed_query(question)

        filter_dict: dict | None = None
        if tools_filter:
            filter_dict = {"tool_name": {"$in": tools_filter}}

        results = self._pinecone.query(
            embedding=embedding,
            top_k=top_k,
            filter=filter_dict,
        )

        top_score = results[0]["score"] if results else None
        logger.debug(
            "retrieve q=%r top_score=%s n=%d",
            question[:80],
            top_score,
            len(results),
        )
        return results
