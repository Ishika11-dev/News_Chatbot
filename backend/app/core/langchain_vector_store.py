from pathlib import Path
from typing import List, Optional, Set
import time

from qdrant_client import QdrantClient
from qdrant_client.http import models as qmodels
from langchain_core.documents import Document
from langchain_qdrant import QdrantVectorStore

from app.config import settings
from app.core.embeddings import RobustJinaEmbeddings, get_embeddings  # noqa: F401

# Module-level singletons to avoid local file locking conflicts & redundant API calls
_qdrant_client: Optional[QdrantClient] = None
_vector_store: Optional[QdrantVectorStore] = None


class StorageResult(tuple):
    """
    Tuple containing (chunks_stored, tokens_used).
    Supports unpacking: `stored_count, tokens_used = add_documents_to_qdrant(...)`
    Supports named access: `result.chunks_stored`, `result.tokens_used`, `result.stored_article_ids`
    Supports integer comparison for full backward compatibility: `if result == 0:`
    """
    def __new__(
        cls,
        chunks_stored: int,
        tokens_used: int,
        stored_article_ids: Optional[Set[str]] = None,
        failed_article_ids: Optional[Set[str]] = None,
    ):
        instance = super().__new__(cls, (chunks_stored, tokens_used))
        instance.stored_article_ids = set(stored_article_ids) if stored_article_ids is not None else set()
        instance.failed_article_ids = set(failed_article_ids) if failed_article_ids is not None else set()
        return instance

    @property
    def chunks_stored(self) -> int:
        return self[0]

    @property
    def tokens_used(self) -> int:
        return self[1]

    def __int__(self) -> int:
        return self[0]

    def __index__(self) -> int:
        return self[0]

    def __eq__(self, other):
        if isinstance(other, int):
            return self[0] == other
        return super().__eq__(other)

    def __lt__(self, other):
        if isinstance(other, int):
            return self[0] < other
        return super().__lt__(other)

    def __gt__(self, other):
        if isinstance(other, int):
            return self[0] > other
        return super().__gt__(other)

    def __le__(self, other):
        if isinstance(other, int):
            return self[0] <= other
        return super().__le__(other)

    def __ge__(self, other):
        if isinstance(other, int):
            return self[0] >= other
        return super().__ge__(other)


def get_qdrant_client() -> QdrantClient:
    """Returns a singleton QdrantClient instance (local on-disk or remote)."""
    global _qdrant_client
    if _qdrant_client is not None:
        return _qdrant_client

    qdrant_url = getattr(settings, "QDRANT_URL", None)
    if qdrant_url:
        _qdrant_client = QdrantClient(
            url=qdrant_url,
            api_key=getattr(settings, "QDRANT_API_KEY", None) or None,
            timeout=20
        )
    else:
        storage_path = Path(settings.QDRANT_STORAGE_PATH)
        storage_path.mkdir(parents=True, exist_ok=True)
        _qdrant_client = QdrantClient(path=str(storage_path))

    return _qdrant_client


def get_vector_store() -> QdrantVectorStore:
    """
    Initializes and returns LangChain's QdrantVectorStore wrapper.
    Ensures the collection exists with the correct vector dimensions.
    Uses singleton caching to avoid redundant validation calls.
    """
    global _vector_store
    if _vector_store is not None:
        return _vector_store

    client = get_qdrant_client()
    embeddings = get_embeddings()
    collection_name = settings.QDRANT_COLLECTION_NAME

    # Check if collection exists
    collections = client.get_collections().collections
    exists = any(c.name == collection_name for c in collections)

    if exists:
        try:
            info = client.get_collection(collection_name)
            params = info.config.params.vectors
            curr_dim = getattr(params, "size", None)
            if curr_dim is None and isinstance(params, dict):
                curr_dim = getattr(list(params.values())[0], "size", None)

            if curr_dim and curr_dim != settings.EMBEDDING_DIMENSION:
                client.delete_collection(collection_name)
                exists = False
        except Exception:
            client.delete_collection(collection_name)
            exists = False

    if not exists:
        client.create_collection(
            collection_name=collection_name,
            vectors_config=qmodels.VectorParams(
                size=settings.EMBEDDING_DIMENSION,
                distance=qmodels.Distance.COSINE
            )
        )

    _vector_store = QdrantVectorStore(
        client=client,
        collection_name=collection_name,
        embedding=embeddings
    )
    return _vector_store
    
def add_documents_to_qdrant(
    documents: List[Document],
    batch_size: Optional[int] = None,
    delay_seconds: Optional[float] = None
) -> StorageResult:
    """
    Embeds and stores LangChain Document chunks in Qdrant in controlled batches.
    Respects batch_size and delay_seconds to prevent API rate limit bursting (TPM/RPM).
    
    Returns:
        StorageResult: (chunks_stored, tokens_used)
    """
    if not documents:
        return StorageResult(0, 0)

    effective_batch_size = batch_size or getattr(settings, "INGESTION_BATCH_SIZE", 16)
    effective_delay = delay_seconds if delay_seconds is not None else getattr(settings, "INGESTION_BATCH_DELAY_SECONDS", 1.5)

    vector_store = get_vector_store()
    embeddings = get_embeddings()
    tokens_before = getattr(embeddings, "total_tokens_used", 0)

    total_added = 0
    errors: List[str] = []
    attempted_article_ids: Set[str] = set()
    failed_article_ids: Set[str] = set()
    total_batches = (len(documents) + effective_batch_size - 1) // effective_batch_size

    print(f"[*] Embedding and storing {len(documents)} document chunks in Qdrant using {settings.EMBEDDING_MODEL_NAME} "
          f"(Batch size: {effective_batch_size}, Pacing delay: {effective_delay}s)...")

    for idx, i in enumerate(range(0, len(documents), effective_batch_size), start=1):
        batch = documents[i : i + effective_batch_size]
        batch_article_ids = {
            (doc.metadata or {}).get("article_id")
            for doc in batch
            if (doc.metadata or {}).get("article_id")
        }
        batch_tokens_before = getattr(embeddings, "total_tokens_used", 0)
        t_start = time.time()
        try:
            vector_store.add_documents(batch)
            total_added += len(batch)
            attempted_article_ids.update(batch_article_ids)
            batch_tokens = getattr(embeddings, "total_tokens_used", 0) - batch_tokens_before
            elapsed = time.time() - t_start
            print(f"    -> [Batch {idx}/{total_batches}] Saved {len(batch)} chunks ({total_added}/{len(documents)} total) | "
                  f"Tokens: {batch_tokens} | Elapsed: {elapsed:.2f}s")
        except Exception as e:
            failed_article_ids.update(batch_article_ids)
            err_msg = f"Batch {idx}/{total_batches} failed: {e}"
            print(f"[!] {err_msg}")
            errors.append(err_msg)

        # Apply delay between batches to respect TPM and RPM budgets (omit after last batch)
        if i + effective_batch_size < len(documents) and effective_delay > 0:
            time.sleep(effective_delay)

    total_tokens = getattr(embeddings, "total_tokens_used", 0) - tokens_before
    stored_article_ids = attempted_article_ids - failed_article_ids

    # If completely failed to store anything, raise so the scheduler knows
    if documents and total_added == 0:
        raise RuntimeError(f"Qdrant vector storage completely failed: {'; '.join(errors)}")

    print(f"[✓] Successfully stored {total_added}/{len(documents)} document chunks in Qdrant | Total tokens consumed: {total_tokens}")
    return StorageResult(
        total_added,
        total_tokens,
        stored_article_ids=stored_article_ids,
        failed_article_ids=failed_article_ids,
    )

# ==============================================================================
# Standalone Manual Test Block (Runs only when executed directly)
# ==============================================================================
if __name__ == "__main__":
    import sys
    from datetime import datetime, timezone, timedelta

    # Ensure backend directory is in path
    backend_dir = Path(__file__).resolve().parent.parent.parent
    sys.path.insert(0, str(backend_dir))

    from app.ingestion import NewsIngestionPipeline

    print("=" * 70)
    print("  PHASE 3: LANGCHAIN VECTOR STORE & EMBEDDINGS TEST")
    print("=" * 70)

    # 1. Fetch small batch of fresh news
    print("\n[1] Fetching a small batch of news articles to test storage...")
    ingestor = NewsIngestionPipeline()
    all_chunks = ingestor.load_and_chunk_news()

    # Take first 5 chunks for a fast test
    test_batch = all_chunks[:5]
    print(f"    Selected {len(test_batch)} test chunks to embed.")

    # 2. Store in Qdrant
    print("\n[2] Storing test chunks in LangChain QdrantVectorStore...")
    add_documents_to_qdrant(test_batch)

    # 3. Test Similarity Search
    print("\n[3] Testing LangChain Vector Search on Qdrant:")
    vector_store = get_vector_store()
    query = test_batch[0].metadata.get("title", "technology")
    print(f"    Search Query: '{query}'")

    results = vector_store.similarity_search(query, k=2)
    print(f"    Found {len(results)} matching documents from Qdrant:")
    for idx, doc in enumerate(results, 1):
        print(f"\n    Match [{idx}]:")
        print(f"    Title    : {doc.metadata.get('title')}")
        print(f"    Publisher: {doc.metadata.get('publisher')}")
        print(f"    URL      : {doc.metadata.get('url')}")
        print(f"    Snippet  : {doc.page_content[:150]}...")

    print("\n" + "=" * 70)
    print("  [SUCCESS] Phase 3 LangChain Vector Store verified!")
    print("=" * 70)

