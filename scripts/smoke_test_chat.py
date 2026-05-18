"""Smoke test for the chat API. Uses FastAPI's TestClient — no server needed.

Run from the repo root:

    python scripts/smoke_test_chat.py

Assumes the Pinecone index has already been populated (crawl + index).
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from api.main import app  # noqa: E402

COLD_START_RETRY_DELAY_SECONDS = 20


def _post_chat_with_cold_start_retry(
    client: TestClient, payload: dict
) -> "tuple[int, dict]":
    response = client.post("/chat", json=payload)
    if response.status_code == 503:
        print(
            f"503 from /chat; retrying once in {COLD_START_RETRY_DELAY_SECONDS}s...",
            file=sys.stderr,
        )
        time.sleep(COLD_START_RETRY_DELAY_SECONDS)
        response = client.post("/chat", json=payload)
    return response.status_code, response.json()


def _print_chat(label: str, payload: dict, status: int, body: dict) -> None:
    print(f"\n=== {label} ===")
    print(f"request : {json.dumps(payload)}")
    print(f"status  : {status}")
    print(f"fallback: {body.get('fallback')}")
    answer = body.get("answer", "")
    print(f"answer  : {answer[:500]}{'…' if len(answer) > 500 else ''}")
    sources = body.get("sources") or []
    print(f"sources : {len(sources)}")
    for s in sources:
        print(
            f"  - [{s.get('tool_name', '')}] {s.get('page_title', '')} "
            f"(score={s.get('score'):.3f}) {s.get('source_url', '')}"
        )


def main() -> int:
    client = TestClient(app)
    failures: list[str] = []

    # --- /health ---------------------------------------------------------
    r = client.get("/health")
    if r.status_code != 200 or r.json() != {"status": "ok"}:
        print(
            f"FAIL: /health returned status={r.status_code} body={r.text}",
            file=sys.stderr,
        )
        return 1
    print("/health: ok")

    # --- in-domain question ---------------------------------------------
    payload = {"question": "Does Cursor have a free tier?"}
    status, body = _post_chat_with_cold_start_retry(client, payload)
    _print_chat("In-domain question", payload, status, body)

    if status != 200:
        failures.append(f"in-domain: expected 200, got {status} body={body}")
    else:
        if body.get("fallback") is not False:
            failures.append(
                "in-domain: expected fallback=False — is the Pinecone index "
                "populated? Run the ingestion service first "
                "(POST /ingest/crawl then POST /ingest/index)."
            )
        if len(body.get("answer", "")) <= 20:
            failures.append(
                f"in-domain: expected answer length > 20, got "
                f"{len(body.get('answer', ''))}"
            )
        sources = body.get("sources") or []
        if not sources:
            failures.append("in-domain: expected at least 1 source")
        elif not any(s.get("tool_name") == "cursor" for s in sources):
            failures.append(
                "in-domain: expected at least one source with tool_name='cursor'"
            )

    # --- off-topic question (fallback path) ------------------------------
    payload = {"question": "What is the capital of France?"}
    status, body = _post_chat_with_cold_start_retry(client, payload)
    _print_chat("Off-topic question (fallback)", payload, status, body)

    if status != 200:
        failures.append(f"off-topic: expected 200, got {status} body={body}")
    else:
        if body.get("fallback") is not True:
            failures.append(
                f"off-topic: expected fallback=True, got "
                f"{body.get('fallback')!r}"
            )
        if body.get("sources") != []:
            failures.append(
                f"off-topic: expected sources=[], got {body.get('sources')!r}"
            )

    # --- filter on cursor only ------------------------------------------
    payload = {
        "question": "How does it handle a monorepo?",
        "tools": ["cursor"],
    }
    status, body = _post_chat_with_cold_start_retry(client, payload)
    _print_chat("Cursor-filtered question", payload, status, body)

    if status != 200:
        failures.append(f"filter: expected 200, got {status} body={body}")
    else:
        for s in body.get("sources") or []:
            if s.get("tool_name") != "cursor":
                failures.append(
                    f"filter: source with tool_name={s.get('tool_name')!r} "
                    "leaked past the cursor filter"
                )
                break

    if failures:
        print("\nFAIL:", file=sys.stderr)
        for f in failures:
            print(f"  - {f}", file=sys.stderr)
        return 1

    print("\nOK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
