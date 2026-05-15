# Picky

> Choose your AI coding assistant.

Picky is a RAG-powered chat assistant that helps developers compare AI coding tools — Claude Code, Codex, Cursor, and GitHub Copilot — grounded in official docs, pricing pages, and changelogs.

## What it does

- **Side-by-side tool comparisons** — "How does Cursor compare to Claude Code for refactoring?"
- **Single-tool questions** — "Does GitHub Copilot support custom instructions?"
- **Task and migration questions** — "I'm moving from Copilot to Cursor — what changes for me?"
- **Pricing questions** — "What's the cheapest plan that includes Claude Sonnet?"

Every answer is grounded in retrieved chunks from the official sources, with citations.

## Tech stack

- Python 3.11+
- FastAPI for the ingestion service and the chat API
- LangChain (text splitters, HF embeddings wrapper, Pinecone vector store) — used lightly; orchestration is plain Python
- Pinecone Serverless (cosine, single namespace, metadata filtering)
- Hugging Face Serverless Inference API for embeddings (`Qwen/Qwen3-Embedding-0.6B`, 1024-dim) and generation (`Qwen/Qwen3-4B-Instruct-2507`)
- SQLite (stdlib `sqlite3`) for crawl bookkeeping
- BeautifulSoup4 + httpx for crawling

## Setup

Both Python services (ingestion and api) share **one** virtual environment at the repo root. There is a single `requirements.txt` at the repo root — no per-service venvs, no per-service requirements files.

1. **Create the virtual environment:**
   ```bash
   python -m venv .venv
   ```
2. **Activate it:**
   - macOS / Linux: `source .venv/bin/activate`
   - Windows: `.venv\Scripts\activate`
3. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```
4. **Configure environment variables:**
   ```bash
   cp .env.example .env
   ```
   Then fill in `HF_TOKEN` (from https://huggingface.co/settings/tokens — read access is enough) and `PINECONE_API_KEY`.
5. **Create the Pinecone index manually** in the Pinecone dashboard:
   - Name: `picky`
   - Dimension: `1024`
   - Metric: `cosine`
   - Type: Serverless, on `aws` / `us-east-1`
6. **Run the smoke test:**
   ```bash
   python scripts/smoke_test_embeddings.py
   ```
   It should print the embedding dimension (1024) and the first 5 values, then exit 0.

> The same `.venv` is shared by the ingestion service and the API (added in later steps). Activate it once per shell session and you're good for both.

> The first embedding call may take 15–30 seconds while the serverless model cold-starts on Hugging Face. The smoke test handles this automatically with one retry.

## Running the ingestion service

Start the FastAPI app (from the repo root, with the venv activated):

```bash
uvicorn ingestion.main:app --reload --port 8001
```

Trigger a crawl — `tools` is optional (omit it or pass `null` to crawl every tool in `config/seeds.yaml`):

```bash
curl -X POST http://localhost:8001/ingest/crawl \
  -H "Content-Type: application/json" \
  -d '{"tools": ["cursor"], "force_recrawl": false}'
```

The endpoint returns 202 immediately and runs the crawl in the background. To re-fetch pages that are already stored, pass `"force_recrawl": true`.

Check progress:

```bash
curl http://localhost:8001/ingest/status
```

You'll get the in-progress flag and a breakdown of pages by status (`discovered` / `fetched` / `failed` / `skipped`).

> The first full crawl may take several minutes — the docs sites for these tools link to a lot of pages, and the crawler is intentionally polite (one request at a time per host, with a delay between hits).

> At this stage the ingestion service only stores raw HTML in SQLite. The pipeline that cleans, chunks, embeds, and pushes vectors to Pinecone comes in the next step.

## Smoke tests

Two standalone scripts that don't require the FastAPI server to be running:

- `python scripts/smoke_test_embeddings.py` — verifies the HF serverless embedding endpoint works (from the scaffold step).
- `python scripts/smoke_test_crawler.py` — wipes `ingestion.db`, crawls `https://www.cursor.com/pricing` as a single page-scope seed, and asserts the page row is stored with `status='fetched'`, `http_status=200`, and non-empty HTML.

## Project structure

```
picky/
├── README.md
├── .env.example
├── .gitignore
├── requirements.txt
├── config/         # seed URLs and crawl config
├── ingestion/      # crawler + chunker + indexer service (added later)
├── api/            # chat API service (added later)
├── shared/         # config and embeddings client used by both services
└── scripts/        # one-off scripts (smoke tests, utilities)
```

## Status

- Scaffold ✅
- Ingestion crawler (raw HTML → SQLite) ✅
- Ingestion pipeline (clean → chunk → embed → Pinecone) ⏳
- Chat API ⏳
- Frontend ⏳
