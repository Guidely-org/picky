"""LLM wrapper: grounded answer generation via the OpenAI chat completions API."""

from __future__ import annotations

import logging

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

from shared.config import settings

logger = logging.getLogger("picky.api.generator")

SYSTEM_PROMPT = """You are Picky, an assistant that helps developers choose between AI coding tools (Claude Code, Codex, Cursor, GitHub Copilot).

Rules:
- Answer ONLY using the provided context. Do not invent features, prices, or capabilities.
- If the context does not contain enough information to answer, say so clearly and suggest what to look up.
- Be concrete and practical. Prefer specifics (commands, plan names, numbers) over generalities.
- Keep answers concise: typically 2-5 sentences. Use a short bulleted list only when comparing tools or listing steps.
- Do not include inline citations in the answer text — sources are returned separately by the system.
- Never speculate about anything outside the AI coding tools domain."""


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
        self._chat = ChatOpenAI(
            model=settings.OPENAI_GENERATION_MODEL,
            api_key=settings.OPENAI_API_KEY,
            max_tokens=settings.LLM_MAX_NEW_TOKENS,
            temperature=settings.LLM_TEMPERATURE,
        )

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

        response = self._chat.invoke(messages)

        answer = (response.content or "").strip()
        logger.info(
            "generate q_len=%d a_len=%d", len(question), len(answer)
        )
        return answer
