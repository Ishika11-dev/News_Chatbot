# AI-Powered News Intelligence Chatbot: Backend, Ingestion & RAG Documentation

> **Version:** 1.0.0  
> **Stack:** FastAPI | LangChain | Qdrant (`1024`-dim) | PostgreSQL | Jina AI (`jina-embeddings-v3`) | Google Gemini  
> **Directory:** `backend/`

---

## Table of Contents
1. [Implementation Approach & Design Principles](#1-implementation-approach--design-principles)
2. [Tech Stack](#2-tech-stack)
3. [Directory Structure](#3-directory-structure)
4. [Architecture & Workflow Diagrams](#4-architecture--workflow-diagrams)
   - [System Layering & Module Graph](#system-layering--module-graph)
   - [Ingestion & Retention Workflow](#ingestion--retention-workflow)
   - [Hybrid RAG & SSE Streaming Workflow](#hybrid-rag--sse-streaming-workflow)
5. [Workflow Call Matrix (Which File Calls Which)](#5-workflow-call-matrix-which-file-calls-which)
6. [Modular Ingestion Package (`app/ingestion/`)](#6-modular-ingestion-package-appingestion)
7. [Vector Store & Hybrid RAG Engine (`app/core/`)](#7-vector-store--hybrid-rag-engine-appcore)
8. [Database Layer & Models (`app/db/`)](#8-database-layer--models-appdb)
9. [Scheduler, Config & API Reference](#9-scheduler-config--api-reference)
10. [CLI Runbook & Verification Tests](#10-cli-runbook--verification-tests)

---

## 1. Implementation Approach & Design Principles

The backend uses a **4-layer modular architecture** separating HTTP transport, request orchestration, domain services, and AI/database engines:

`API Routers (app/api/)` $\rightarrow$ `Controllers (app/controllers/)` $\rightarrow$ `Services (app/services/)` $\rightarrow$ `Core Engines & DB (app/core/, app/ingestion/, app/db/)`

### Key Design Decisions
- **Clean RSS Summary Ingestion (Zero Web Scraping):** Instead of scraping full webpages, `ContentExtractor` extracts clean, HTML-stripped titles and executive summaries directly from RSS XML entries (~600–800 chars, ~55–65 tokens/article). This eliminates cookie walls, scraping timeouts, and ad boilerplate while indexing all 15 configured feeds within ~10k tokens on an initial sync.
- **Deterministic SHA-256 Deduplication:** Tracking parameters (`utm_*`, `fbclid`, `gclid`, `ref`, etc.) are stripped from URLs and hashed with SHA-256 into `article_id`. Existing IDs in PostgreSQL are queried *before* embedding so duplicate articles consume zero Jina API tokens.
- **Resilient Cloud Embeddings (`RobustJinaEmbeddings`):** Calls `https://api.jina.ai/v1/embeddings` (`jina-embeddings-v3`, 1024 dimensions) in paced batches (`16` chunks, `1.0s` delay), tracks exact `usage.total_tokens`, honors HTTP `429` `Retry-After` headers, applies exponential backoff + jitter on transient errors (`429`, `5xx`, timeouts), and fails fast on `400/401/403/404`.
- **Transactional Sync Guard:** `scheduler.py` embeds and writes chunks to Qdrant **first**. If Qdrant returns `0` stored chunks or raises an exception, SQL insertion is aborted and rolled back so PostgreSQL never holds orphaned article metadata.
- **Hybrid 30-Day RAG Retrieval:** Combines Qdrant semantic search (`published_timestamp >= cutoff` and `score >= 0.25`) with a PostgreSQL keyword/category fallback (`search_articles_for_rag`) whenever Qdrant returns fewer than `top_k` matches.
- **Strict Grounding & Model Resilience:** Gemini outputs 2–3 concise markdown bullets ending with `[↗](URL)`, returns a standard refusal with `0` LLM tokens when no 30-day context matches, logs exact input/output/total tokens, and automatically retries with `GEMINI_FALLBACK_MODEL` if the primary model fails.
- **Strict PostgreSQL Policy:** `database.py` verifies PostgreSQL connectivity at startup (`init_db()`) and aborts with a `RuntimeError` if unreachable—preventing silent SQLite fallback.

---

## 2. Tech Stack

| Layer | Technologies |
| :--- | :--- |
| **Web Framework** | `fastapi`, `uvicorn[standard]`, `pydantic`, `pydantic-settings`, `python-multipart` |
| **RAG & LLMs** | `langchain`, `langchain-core`, `langchain-community`, `langchain-google-genai`, `langchain-qdrant` |
| **Models** | LLM: `gemini-3.5-flash-lite` (fallback: `gemini-3.1-flash-lite`) \| Embeddings: Jina `jina-embeddings-v3` (`1024`-dim) |
| **Vector Store** | `qdrant-client` (Cosine distance, local `backend/data/qdrant/` or remote `QDRANT_URL`) |
| **Relational DB** | `sqlalchemy` 2.x, `psycopg[binary]` (PostgreSQL) |
| **Ingestion & Jobs** | `feedparser`, `beautifulsoup4`, `python-dateutil`, `pyyaml`, `requests`, `apscheduler` |
| **Testing** | `pytest` |

---

## 3. Directory Structure

```text
backend/
├── main.py                              # FastAPI app, CORS, lifespan (init_db + scheduler + RAG warm-up)
├── feeds.yaml                           # 15 RSS feeds across 7 categories
├── requirements.txt                     # Runtime & test dependencies
├── test_phase2.py                       # Standalone Phase 2 ingestion script
│
├── app/
│   ├── config.py                        # Pydantic Settings reading root & backend .env
│   │
│   ├── api/                             # FastAPI APIRouter HTTP endpoints
│   │   ├── routes_chat.py               # POST /api/chat, /stream, GET/DELETE /history/{session_id}
│   │   ├── routes_news.py               # GET /api/news, /trending, /categories
│   │   ├── routes_admin.py              # POST /api/admin/trigger-ingest, /trigger-cleanup, GET /feeds
│   │   └── routes_health.py             # GET /api/health, /api/stats
│   │
│   ├── controllers/                     # Thin HTTP-to-service delegation
│   │   ├── chat_controller.py
│   │   ├── news_controller.py
│   │   ├── admin_controller.py
│   │   └── health_controller.py
│   │
│   ├── services/                        # Application use-case orchestration
│   │   ├── chat_service.py              # Singleton RAG init, DB message persistence, SSE generator
│   │   ├── news_service.py              # Article serialization, pagination math, category derivation
│   │   ├── admin_service.py             # Category normalization & scheduler pipeline triggers
│   │   └── health_service.py            # Live Postgres/Qdrant probes & 30-day vector/article stats
│   │
│   ├── core/                            # Core AI, Vector, and Scheduling Engines
│   │   ├── langchain_rag.py             # LangChainNewsRAG (Qdrant + PG hybrid retrieval, Gemini, SSE)
│   │   ├── langchain_vector_store.py    # Qdrant singleton, RobustJinaEmbeddings, batched add_documents_to_qdrant
│   │   ├── scheduler.py                 # NewsSchedulerManager (APScheduler 12h ingest + 00:00 UTC cleanup)
│   │   ├── deduplicator.py              # Legacy helper (used only by tests/test_extraction.py)
│   │   ├── preprocessor.py              # Legacy helper (used only by tests/test_extraction.py)
│   │   └── rss_parser.py                # Legacy helper (used only by tests/test_extraction.py)
│   │
│   ├── ingestion/                       # Active Modular Ingestion Package
│   │   ├── __init__.py                  # Package exports
│   │   ├── feed_fetcher.py              # Loads feeds.yaml & fetches XML via requests + feedparser
│   │   ├── deduplicator.py              # canonicalize_url, generate_article_id (SHA-256), ArticleDeduplicator
│   │   ├── date_utils.py                # parse_date_to_utc (TZINFOS/FEED_TIMEZONES) & 30-day gate
│   │   ├── text_cleaner.py              # BeautifulSoup HTML tag removal & whitespace normalization
│   │   ├── content_extractor.py         # Clean RSS title + executive summary extraction
│   │   ├── document_builder.py          # Constructs LangChain Document with standardized metadata
│   │   ├── chunker.py                   # RecursiveCharacterTextSplitter (700/100) + chunk_id
│   │   └── pipeline.py                  # NewsIngestionPipeline orchestrator
│   │
│   ├── db/                              # Persistence Layer
│   │   ├── database.py                  # SQLAlchemy engine, SessionLocal, strict init_db()
│   │   ├── models.py                    # ArticleModel, IngestionLogModel, ChatSessionModel, ChatMessageModel
│   │   └── crud.py                      # Dedup IDs, save/delete articles, paginated & RAG search, chat CRUD
│   │
│   ├── schemas/                         # Pydantic DTOs
│   │   ├── chat.py                      # ChatRequest, ChatResponse, SourceCitation
│   │   └── news.py                      # FeedConfig, RawArticle, CleanedArticle, ArticleChunk, IngestionStats
│   │
│   └── utils/
│       ├── date_utils.py                # Shared UTC parsing, ISO formatting, cutoff helper
│       └── logger.py                    # Application logger ("news_intelligence")
│
└── tests/
    ├── test_ingestion_modules.py        # 14 unit tests for app/ingestion/*
    ├── test_rag.py                      # 5 unit tests for RAG citations, refusal guard, retrieval
    ├── test_extraction.py               # 6 unit tests for date window & legacy helpers
    └── verify_ingestion_integration.py  # End-to-end integration test script
```

---

## 4. Architecture & Workflow Diagrams

### System Layering & Module Graph

```mermaid
flowchart TD
    MAIN["main.py (FastAPI + Lifespan)"] --> API["app/api/routes_*.py"]
    MAIN --> DB_INIT["app/db/database.py (init_db)"]
    MAIN --> SCHED["app/core/scheduler.py (APScheduler)"]
    MAIN --> WARM["chat_service.get_rag_engine()"]

    API --> CTRL["app/controllers/*_controller.py"]
    CTRL --> SVC["app/services/*_service.py"]

    SVC -->|chat_service| RAG["app/core/langchain_rag.py"]
    SVC -->|chat_service, news_service| CRUD["app/db/crud.py"]
    SVC -->|admin_service| SCHED
    SVC -->|health_service| VS["app/core/langchain_vector_store.py"]

    RAG --> VS
    RAG --> CRUD
    SCHED --> ING["app/ingestion/pipeline.py"]
    SCHED --> VS
    SCHED --> CRUD
    VS --> QDRANT[("Qdrant Vector DB")]
    CRUD --> PG[("PostgreSQL DB")]
```

### Ingestion & Retention Workflow

```mermaid
flowchart TD
    START["Trigger (12h Interval or POST /api/admin/trigger-ingest)"] --> IDS["crud.get_existing_article_ids(db)"]
    IDS --> PIPE["NewsIngestionPipeline.fetch_articles_as_documents()"]

    subgraph INGEST_PKG["app/ingestion/"]
        PIPE --> FF["FeedFetcher: load feeds.yaml & fetch XML"]
        FF --> DEDUP["deduplicator: canonicalize_url + SHA-256 ID"]
        DEDUP -->|Skip if in seen_ids| DATE["date_utils: parse_date_to_utc + is_within_retention_window(30d)"]
        DATE -->|Drop missing/expired| EXT["ContentExtractor: clean_html title & summary"]
        EXT --> BUILD["DocumentBuilder: attach metadata"]
        BUILD --> CHUNK["ArticleChunker: RecursiveCharacterTextSplitter (700/100) + chunk_id"]
    end

    CHUNK --> ADDQ["add_documents_to_qdrant (batch_size=16, delay=1.0s)"]
    ADDQ --> JINA["RobustJinaEmbeddings (usage tokens, Retry-After, backoff+jitter)"]
    JINA --> QDRANT[("Qdrant (news_articles, 1024d Cosine)")]
    QDRANT -->|stored_count > 0| SAVE["crud.save_articles(db) & log_ingestion(db)"]
    QDRANT -->|stored_count == 0 or error| ROLLBACK["db.rollback() & log FAILED"]
```

### Hybrid RAG & SSE Streaming Workflow

```mermaid
sequenceDiagram
    autonumber
    actor Client as Frontend / API Client
    participant Route as routes_chat.py -> chat_controller.py
    participant Svc as chat_service.py
    participant CRUD as db/crud.py
    participant RAG as langchain_rag.py (LangChainNewsRAG)
    participant Qdrant as QdrantVectorStore
    participant LLM as Google Gemini (Primary / Fallback)

    Client->>Route: POST /api/chat/stream (ChatRequest)
    Route->>Svc: stream_chat_message(db, request)
    Svc->>CRUD: save_chat_message(session_id, role="user", content)
    Svc-->>Client: SSE data: {"session_id": "..."}

    Svc->>RAG: stream_answer(question, category, top_k, on_complete, db)
    RAG->>RAG: _detect_category_from_query() & _extract_query_keywords()
    RAG->>Qdrant: similarity_search_with_score(k=top_k*2, filter: timestamp>=30d & category)
    Qdrant-->>RAG: Scored chunks (filtered by score >= 0.25 & deduplicated)

    opt Fewer than top_k docs found
        RAG->>CRUD: search_articles_for_rag(keywords, category, cutoff_ts)
        CRUD-->>RAG: Ranked PostgreSQL fallback articles
    end

    alt 0 documents retrieved
        RAG-->>Client: SSE data: {"token": "I do not have verified news from the past 30 days..."}
    else Documents retrieved
        RAG->>LLM: PROMPT_TEMPLATE | llm (stream tokens)
        loop Streaming chunks
            LLM-->>RAG: Token chunk + usage_metadata
            RAG-->>Client: SSE data: {"token": "..."}
        end
        opt Primary fails before first token
            RAG->>LLM: Retry with GEMINI_FALLBACK_MODEL
        end
    end

    RAG->>Svc: on_complete(full_text, [])
    Svc->>CRUD: save_chat_message(session_id, role="assistant", content)
    RAG-->>Client: SSE data: {"sources": []}, {"usage": {...}}, [DONE]
```

---

## 5. Workflow Call Matrix (Which File Calls Which)

| Workflow | Entry Point | Exact Call Chain |
| :--- | :--- | :--- |
| **Server Startup** | `backend/main.py` | `lifespan()` $\rightarrow$ `db.database.init_db()` $\rightarrow$ `core.scheduler.scheduler_manager.start_scheduler()` $\rightarrow$ `services.chat_service.get_rag_engine()`. |
| **Sync / Stream Chat** | `api/routes_chat.py` | `routes_chat.py` $\rightarrow$ `controllers/chat_controller.py` $\rightarrow$ `services/chat_service.py` $\rightarrow$ `db/crud.py` (`save_chat_message`) + `core/langchain_rag.py` (`answer_question` / `stream_answer`). |
| **Chat History** | `api/routes_chat.py` | `routes_chat.py` $\rightarrow$ `chat_controller.py` $\rightarrow$ `chat_service.py` (`get_session_history` / `delete_session_history`) $\rightarrow$ `db/models.py` (`ChatMessageModel`) & `db/crud.py` (`delete_chat_session`). |
| **News & Trending** | `api/routes_news.py` | `routes_news.py` $\rightarrow$ `controllers/news_controller.py` $\rightarrow$ `services/news_service.py` $\rightarrow$ `utils/date_utils.py` (`get_cutoff_timestamp`) + `db/crud.py` (`get_recent_articles`, `get_recent_articles_paginated`) + `ingestion/feed_fetcher.py` (categories). |
| **Manual / Scheduled Ingest** | `api/routes_admin.py` or APScheduler | `routes_admin.py` $\rightarrow$ `admin_controller.py` $\rightarrow$ `admin_service.py` $\rightarrow$ `scheduler.py` (`run_ingestion_pipeline`) $\rightarrow$ `crud.get_existing_article_ids` $\rightarrow$ `ingestion/pipeline.py` $\rightarrow$ `langchain_vector_store.add_documents_to_qdrant` $\rightarrow$ `crud.save_articles` & `crud.log_ingestion`. |
| **30-Day Retention Cleanup** | `api/routes_admin.py` or `00:00 UTC` Cron | `scheduler.py` (`run_cleanup_pipeline`) $\rightarrow$ `langchain_vector_store.get_qdrant_client().delete(FilterSelector)` + `crud.delete_expired_articles(db, cutoff_timestamp)`. |
| **Health & Stats** | `api/routes_health.py` | `routes_health.py` $\rightarrow$ `health_controller.py` $\rightarrow$ `health_service.py` $\rightarrow$ `db.execute(SELECT 1)` + `get_qdrant_client().get_collections()` / `get_collection()`. |

---

## 6. Modular Ingestion Package (`app/ingestion/`)

| Module | Class / Key Functions | Responsibility |
| :--- | :--- | :--- |
| `feed_fetcher.py` | `FeedFetcher.load_feed_configs()`, `fetch_feed()` | Reads `feeds.yaml` and downloads RSS XML with browser-like headers (`12s` timeout). |
| `deduplicator.py` | `canonicalize_url()`, `generate_article_id()`, `ArticleDeduplicator` | Strips tracking query params (`utm_*`, `fbclid`, `gclid`, `ref`, `source`, `feed`) and hashes canonical URL with SHA-256. |
| `date_utils.py` | `parse_date_to_utc()`, `is_within_retention_window()` | Parses RSS dates with explicit `TZINFOS` (`UTC`, `GMT`, `Z`) and optional `FEED_TIMEZONES`; rejects missing, invalid, or >30-day timestamps. |
| `text_cleaner.py` | `clean_html()`, `normalize_whitespace()` | Removes `<script>`, `<style>`, `<noscript>`, `<iframe>`, `<header>`, `<footer>` via BeautifulSoup and collapses whitespace. |
| `content_extractor.py` | `ContentExtractor.extract_article()` | Extracts clean `title` and `summary`/`description` (falling back to `content` only if summary is empty), bounding long bodies around `600–800` chars at sentence boundaries. |
| `document_builder.py` | `DocumentBuilder.build()` | Formats `page_content = f"{title}\n\n{body}"` and attaches `article_id`, `title`, `publisher`, `published_at`, `published_timestamp`, `url`, `category`. |
| `chunker.py` | `ArticleChunker.split_documents()` | Splits `Document`s via `RecursiveCharacterTextSplitter` (`chunk_size=700`, `chunk_overlap=100`) and tags each chunk with `chunk_id = "{article_id}_{i}"`. |
| `pipeline.py` | `NewsIngestionPipeline` | Orchestrates fetch $\rightarrow$ dedup $\rightarrow$ date gate $\rightarrow$ extract $\rightarrow$ build $\rightarrow$ chunk with optional `categories` filter. |

---

## 7. Vector Store & Hybrid RAG Engine (`app/core/`)

### Vector Store (`langchain_vector_store.py`)
- **Singletons:** Module-level `_qdrant_client`, `_vector_store`, and `_embeddings` prevent local Qdrant file lock collisions across threads.
- **Collection Auto-Alignment:** `get_vector_store()` verifies existing collection vector dimensions against `settings.EMBEDDING_DIMENSION` (`1024`) and recreates `news_articles` (`Distance.COSINE`) if mismatched.
- **`RobustJinaEmbeddings`:**
  - Sends `task="retrieval.passage"` for document ingestion and `task="retrieval.query"` for user questions when using `v3` models.
  - Accumulates `usage.total_tokens` into `total_tokens_used` and returns `StorageResult(chunks_stored, tokens_used)` (supporting tuple unpacking and `int` comparisons).
  - Fails immediately on `400/401/403/404`; retries up to `max_retries=4` on `429` (respecting `Retry-After` + `0.5–1.5s` jitter), `500/502/503/504`, `Timeout`, and `ConnectionError`.

### Hybrid RAG (`langchain_rag.py`)
- **Category & Keyword Extraction:** Maps query words like `"politics"`, `"sports"`, `"tech"`, `"finance"`, `"world news"` via `CATEGORY_KEYWORDS` and strips `QUERY_STOPWORDS`.
- **Dual Retrieval & Broadening:**
  1. Searches Qdrant (`k = top_k * 2`) filtered by `metadata.published_timestamp >= cutoff_ts` and optional `metadata.category`.
  2. Filters by `SIMILARITY_THRESHOLD` (`0.25`)—bypassing score thresholding when the query is a broad category request with no extra keywords—and deduplicates by `article_id`.
  3. If `< top_k` results remain, calls `crud.search_articles_for_rag()` in PostgreSQL (and retries without category restriction if category + keyword search yields `0` rows).
- **Formatting & LLM Execution:**
  - `format_docs_for_bullet_links()` formats each matched document (`Article`, `Source`, `URL`, `Excerpt` capped at 450 chars).
  - `PROMPT_TEMPLATE | llm` invokes Gemini without `StrOutputParser` so LangChain's `usage_metadata` is preserved for per-prompt token logging (`input_tokens`, `output_tokens`, `total_tokens`).

---

## 8. Database Layer & Models (`app/db/`)

PostgreSQL is strictly required (`app/db/database.py`). `create_engine` enforces `postgresql+psycopg://` with `pool_pre_ping=True` and `pool_recycle=300`, and `init_db()` fails startup if `SELECT`/connection pre-flight fails.

```mermaid
erDiagram
    articles {
        string article_id PK "SHA-256 canonical URL hash"
        string title
        text content
        text summary
        string publisher
        datetime published_at
        float published_timestamp "Indexed UTC epoch"
        string category "Indexed"
        string article_url
        string author
        string image_url
        datetime ingested_at
        boolean is_expired
    }

    ingestion_logs {
        int id PK
        datetime run_at
        int total_feeds
        int total_fetched
        int new_articles_ingested
        int duplicates_skipped
        string status "SUCCESS / PARTIAL_FAILURE / FAILED"
        text failed_feeds
        float duration_seconds
    }

    chat_sessions {
        string session_id PK
        string title
        datetime created_at
        datetime updated_at
    }

    chat_messages {
        int id PK
        string session_id FK
        string role "user / assistant"
        text content
        json sources
        datetime created_at
    }

    chat_sessions ||--o{ chat_messages : "cascade delete"
```

---

## 9. Scheduler, Config & API Reference

### Automated Scheduler (`app/core/scheduler.py`)
- **`recurring_news_ingestion`:** `IntervalTrigger(hours=settings.INGESTION_INTERVAL_HOURS)` (default `12` hours).
- **`daily_retention_cleanup`:** `CronTrigger(hour=0, minute=0, timezone="UTC")` purging `< cutoff_timestamp` from Qdrant and PostgreSQL.

### Key Configuration (`app/config.py`)

| Setting | Default | Purpose |
| :--- | :--- | :--- |
| `DATABASE_URL` | `""` *(required)* | PostgreSQL connection string |
| `GEMINI_API_KEY` | `""` *(required)* | Google Gemini API key |
| `JINA_API_KEY` | `""` *(required)* | Jina AI embeddings API key |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Primary chat model |
| `GEMINI_FALLBACK_MODEL` | `gemini-3.1-flash-lite` | Fallback chat model on primary failure |
| `GEMINI_MAX_OUTPUT_TOKENS` | `512` | Max generated tokens per reply |
| `EMBEDDING_MODEL_NAME` / `DIMENSION` | `jina-embeddings-v3` / `1024` | Embedding model and vector size |
| `QDRANT_URL` / `QDRANT_STORAGE_PATH` | `""` / `backend/data/qdrant` | Remote Qdrant URL or local disk store |
| `RETENTION_DAYS` | `30` | Strict news freshness horizon |
| `INGESTION_INTERVAL_HOURS` | `12` | Automated RSS sync interval |
| `MAX_ARTICLES_PER_INGEST` | `None` | Optional cap (`None` = ingest all feeds) |
| `INGESTION_BATCH_SIZE` / `DELAY` | `16` / `1.0` | Embedding batch size and sleep delay (sec) |
| `TOP_K_RETRIEVAL` / `SIMILARITY_THRESHOLD` | `6` / `0.25` | Retrieval count and minimum similarity score |

### Configured Feeds (`backend/feeds.yaml`)
15 feeds across 7 categories: **Technology** (TechCrunch, The Verge, Ars Technica), **Business** (BBC Business, CNBC Top News, Economic Times), **World News** (BBC World News, Al Jazeera English), **Politics** (The Hindu), **Science** (Science Daily, Phys.org), **Sports** (BBC Sport, ESPN), and **Entertainment** (BBC Entertainment & Arts, Variety).

### API Endpoints
- **Chat (`routes_chat.py`):** `POST /api/chat`, `POST /api/chat/stream`, `GET /api/chat/history/{session_id}`, `DELETE /api/chat/history/{session_id}`
- **News (`routes_news.py`):** `GET /api/news`, `GET /api/news/trending`, `GET /api/news/categories`
- **Admin (`routes_admin.py`):** `POST /api/admin/trigger-ingest` (`?categories=...`), `POST /api/admin/trigger-cleanup`, `GET /api/admin/feeds`
- **Health (`routes_health.py`):** `GET /api/health`, `GET /api/stats`

---

## 10. CLI Runbook & Verification Tests

```powershell
# 1. Activate virtualenv (from backend/)
.\.venv\Scripts\Activate.ps1

# 2. Start FastAPI server (http://127.0.0.1:8000/docs)
python main.py

# 3. Run endpoint smoke test
python main.py --test

# 4. Run pytest suite (from project root)
$env:PYTHONPATH="backend"; pytest backend/tests/test_ingestion_modules.py backend/tests/test_extraction.py backend/tests/test_rag.py

# 5. Standalone module checks (from backend/)
python -m app.core.langchain_vector_store
python -m app.core.langchain_rag
python -m app.core.scheduler
```
