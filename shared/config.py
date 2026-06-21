"""Centralized settings for Picky, loaded from environment / .env."""

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Hugging Face serverless inference — embeddings only (ingestion + query).
    HF_TOKEN: str
    HF_EMBEDDING_MODEL: str = "BAAI/bge-large-en-v1.5"

    # OpenAI — answer generation (chat completions).
    OPENAI_API_KEY: str
    OPENAI_GENERATION_MODEL: str = "gpt-4o-mini"

    # Pinecone
    PINECONE_API_KEY: str
    PINECONE_INDEX_NAME: str = "picky"
    PINECONE_CLOUD: str = "aws"
    PINECONE_REGION: str = "us-east-1"

    # Retrieval tuning
    RETRIEVAL_TOP_K: int = 5
    RETRIEVAL_MIN_SCORE: float = 0.4

    # LLM tuning
    LLM_MAX_NEW_TOKENS: int = 512
    LLM_TEMPERATURE: float = 0.3

    # Crawler tuning
    CRAWLER_MAX_DEPTH: int = 5
    CRAWLER_REQUEST_DELAY_SECONDS: float = 0.5
    CRAWLER_USER_AGENT: str = "picky-bot/0.1"

    # Service ports
    INGESTION_PORT: int = 8001
    API_PORT: int = 8000

    # Ingestion storage
    INGESTION_DB_PATH: str = "ingestion.db"


settings = Settings()
