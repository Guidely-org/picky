"""LLM wrapper: grounded answer generation via Qwen3 on HF serverless inference."""

from __future__ import annotations

import logging
import time

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_huggingface import ChatHuggingFace, HuggingFaceEndpoint

from shared.config import settings

logger = logging.getLogger("picky.api.generator")

COLD_START_RETRY_DELAY_SECONDS = 20

SYSTEM_PROMPT = """You are Picky, an assistant that helps developers choose between AI coding tools (Claude Code, Codex, Cursor, GitHub Copilot).

Rules:
- Answer ONLY using the provided context. Do not invent features, prices, or capabilities.
- If the context does not contain enough information to answer, say so clearly and suggest what to look up.
- Be concrete and practical. Prefer specifics (commands, plan names, numbers) over generalities.
- Keep answers concise: typically 2-5 sentences. Use a short bulleted list only when comparing tools or listing steps.
- Do not include inline citations in the answer text — sources are returned separately by the system.
- Never speculate about anything outside the AI coding tools domain."""


def _is_cold_start_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "503" in msg or "loading" in msg or "currently loading" in msg


def _format_context(chunks: list[dict]) -> str:
    sections: list[str] = []
    for i, chunk in enumerate(chunks, start=1):
        meta = chunk.get("metadata") or {}
        tool_name = meta.get("tool_name") or "unspecified"
        page_title = meta.get("page_title") or meta.get("source_url", "")
        chunk_text = meta.get("chunk_text", "")
        sections.append(
            f"--- [{i}] {tool_name} — {page_title} ---\n{chunk_text}"
        )
    return "\n\n".join(sections)


class Generator:
    def __init__(self) -> None:
        self._llm = HuggingFaceEndpoint(
            repo_id=settings.HF_GENERATION_MODEL,
            huggingfacehub_api_token=settings.HF_TOKEN,
            task="text-generation",
            max_new_tokens=settings.LLM_MAX_NEW_TOKENS,
            temperature=settings.LLM_TEMPERATURE,
            do_sample=True,
            repetition_penalty=1.05,
        )
        self._chat = ChatHuggingFace(llm=self._llm)

    def generate(self, question: str, chunks: list[dict]) -> str:
        context_block = _format_context(chunks)
        messages = [
            SystemMessage(content=SYSTEM_PROMPT),
            HumanMessage(
                content=(
                    f"Question: {question}\n\n"
                    f"Context from official documentation:\n\n{context_block}"
                )
            ),
        ]

        try:
            response = self._chat.invoke(messages)
        except Exception as exc:  # noqa: BLE001
            if not _is_cold_start_error(exc):
                raise
            logger.warning(
                "generation model appears cold; retrying once in %ss",
                COLD_START_RETRY_DELAY_SECONDS,
            )
            time.sleep(COLD_START_RETRY_DELAY_SECONDS)
            response = self._chat.invoke(messages)

        answer = (response.content or "").strip()
        logger.info(
            "generate q_len=%d a_len=%d", len(question), len(answer)
        )
        return answer
