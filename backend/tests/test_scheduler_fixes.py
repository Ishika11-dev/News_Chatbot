from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
from langchain_core.documents import Document

from app.core.langchain_vector_store import StorageResult, add_documents_to_qdrant
from app.core.scheduler import NewsSchedulerManager


def test_add_documents_to_qdrant_tracks_failed_articles():
    docs = [
        Document(page_content="A0", metadata={"article_id": "art_ok", "chunk_id": "art_ok_0"}),
        Document(page_content="B0", metadata={"article_id": "art_split", "chunk_id": "art_split_0"}),
        Document(page_content="B1", metadata={"article_id": "art_split", "chunk_id": "art_split_1"}),
        Document(page_content="C0", metadata={"article_id": "art_fail", "chunk_id": "art_fail_0"}),
    ]

    mock_vs = MagicMock()
    # Batch 1 (art_ok, art_split_0) succeeds; Batch 2 (art_split_1, art_fail) fails
    mock_vs.add_documents.side_effect = [None, RuntimeError("Qdrant batch timeout")]
    mock_embed = MagicMock()
    mock_embed.total_tokens_used = 120

    with patch("app.core.langchain_vector_store.get_vector_store", return_value=mock_vs), \
         patch("app.core.langchain_vector_store.get_embeddings", return_value=mock_embed):
        result = add_documents_to_qdrant(docs, batch_size=2, delay_seconds=0)

    stored_count, tokens_used = result
    assert stored_count == 2
    assert tokens_used == 0
    assert result.stored_article_ids == {"art_ok"}
    assert "art_split" in result.failed_article_ids
    assert "art_fail" in result.failed_article_ids


def test_scheduler_partial_storage_and_date_fallback():
    old_ts = 1700000000.0  # 2023-11-14T22:13:20+00:00
    expected_dt = datetime.fromtimestamp(old_ts, tz=timezone.utc)

    parent_docs = [
        Document(
            page_content="Article 1 body",
            metadata={
                "article_id": "art_1",
                "title": "Title 1",
                "publisher": "Pub 1",
                "published_at": "invalid-iso-date",
                "published_timestamp": old_ts,
                "category": "Technology",
                "url": "https://example.com/1",
            },
        ),
        Document(
            page_content="Article 2 body",
            metadata={
                "article_id": "art_2",
                "title": "Title 2",
                "publisher": "Pub 2",
                "published_at": "2026-12-01T10:00:00+00:00",
                "published_timestamp": 1796119200.0,
                "category": "Technology",
                "url": "https://example.com/2",
            },
        ),
    ]
    chunked_docs = [
        Document(page_content="Chunk 1", metadata={"article_id": "art_1", "chunk_id": "art_1_0"}),
        Document(page_content="Chunk 2", metadata={"article_id": "art_2", "chunk_id": "art_2_0"}),
    ]

    manager = NewsSchedulerManager()
    manager.ingestor = MagicMock()
    manager.ingestor.load_feed_configs.return_value = [{"name": "TestFeed"}]
    manager.ingestor.fetch_articles_as_documents.return_value = parent_docs
    manager.ingestor.chunk_documents.return_value = chunked_docs

    partial_result = StorageResult(1, 50, stored_article_ids={"art_1"}, failed_article_ids={"art_2"})
    mock_db = MagicMock()
    saved_articles_capture = []

    def fake_save_articles(db, articles):
        saved_articles_capture.extend(articles)
        return len(articles)

    with patch("app.core.scheduler.SessionLocal", return_value=mock_db), \
         patch("app.core.scheduler.get_existing_article_ids", return_value=set()), \
         patch("app.core.scheduler.add_documents_to_qdrant", return_value=partial_result), \
         patch("app.core.scheduler.save_articles", side_effect=fake_save_articles), \
         patch("app.core.scheduler.log_ingestion"):
        stats = manager.run_ingestion_pipeline()

    assert stats.status == "PARTIAL_FAILURE"
    assert stats.new_articles_ingested == 1
    assert len(saved_articles_capture) == 1
    assert saved_articles_capture[0].article_id == "art_1"
    # Fallback must match published_timestamp, not datetime.now()
    assert saved_articles_capture[0].published_at == expected_dt


def test_cleanup_skips_db_when_qdrant_fails():
    manager = NewsSchedulerManager()
    mock_client = MagicMock()
    mock_client.delete.side_effect = RuntimeError("Qdrant connection error")

    with patch("app.core.scheduler.get_qdrant_client", return_value=mock_client), \
         patch("app.core.scheduler.delete_expired_articles") as mock_delete_db:
        res = manager.run_cleanup_pipeline()

    mock_delete_db.assert_not_called()
    assert res["deleted_db_articles"] == 0
    assert res["qdrant_status"].startswith("FAILED:")


def test_cleanup_deletes_db_when_qdrant_succeeds():
    manager = NewsSchedulerManager()
    mock_client = MagicMock()
    mock_db = MagicMock()

    with patch("app.core.scheduler.get_qdrant_client", return_value=mock_client), \
         patch("app.core.scheduler.SessionLocal", return_value=mock_db), \
         patch("app.core.scheduler.delete_expired_articles", return_value=7) as mock_delete_db:
        res = manager.run_cleanup_pipeline()

    mock_delete_db.assert_called_once()
    assert res["deleted_db_articles"] == 7
    assert res["qdrant_status"] == "SUCCESS"
