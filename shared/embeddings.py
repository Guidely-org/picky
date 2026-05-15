"""Embeddings client wrapping the HF serverless inference API.

Exposes a stable interface (`embed_query`, `embed_documents`) so callers in
ingestion and api don't depend directly on LangChain. Swap the backend by
editing this file only.
"""

from langchain_huggingface import HuggingFaceEndpointEmbeddings

from shared.config import settings

EMBEDDING_DIMENSION = 1024


class EmbeddingsClient:
    def __init__(self) -> None:
        self._client = HuggingFaceEndpointEmbeddings(
            model=settings.HF_EMBEDDING_MODEL,
            huggingfacehub_api_token=settings.HF_TOKEN,
            task="feature-extraction",
        )

    def embed_query(self, text: str) -> list[float]:
        return self._client.embed_query(text)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self._client.embed_documents(texts)
