"""Smoke test: verify HF serverless inference works for embeddings.

Run from the repo root:

    python scripts/smoke_test_embeddings.py
"""

import sys
import time
from pathlib import Path

# Make `shared` importable when running as a script from the repo root.
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from shared.embeddings import EMBEDDING_DIMENSION, EmbeddingsClient  # noqa: E402

QUERY = "How does Cursor handle a large monorepo?"
COLD_START_RETRY_DELAY_SECONDS = 20


def _is_model_loading_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "503" in msg or "loading" in msg or "currently loading" in msg


def main() -> int:
    client = EmbeddingsClient()

    try:
        vector = client.embed_query(QUERY)
    except Exception as exc:  # noqa: BLE001
        if _is_model_loading_error(exc):
            print(
                f"Model appears to be cold-starting on HF serverless inference. "
                f"Retrying once in {COLD_START_RETRY_DELAY_SECONDS}s...",
                file=sys.stderr,
            )
            time.sleep(COLD_START_RETRY_DELAY_SECONDS)
            try:
                vector = client.embed_query(QUERY)
            except Exception as retry_exc:  # noqa: BLE001
                print(
                    "Embedding request failed after one retry. The serverless "
                    "model may still be warming up — please wait a minute and "
                    "try again.\n"
                    f"Underlying error: {retry_exc}",
                    file=sys.stderr,
                )
                return 1
        else:
            print(f"Embedding request failed: {exc}", file=sys.stderr)
            return 1

    dim = len(vector)
    print(f"Embedding dimension: {dim}")
    print(f"First 5 values: {vector[:5]}")

    if dim != EMBEDDING_DIMENSION:
        print(
            f"Dimension mismatch: expected {EMBEDDING_DIMENSION}, got {dim}.",
            file=sys.stderr,
        )
        return 1

    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())

