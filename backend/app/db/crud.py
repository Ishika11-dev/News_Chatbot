from sqlalchemy.orm import Session
from sqlalchemy import desc, or_
from datetime import datetime
from typing import List, Set, Optional, Tuple

from app.db.models import ArticleModel, IngestionLogModel, ChatSessionModel, ChatMessageModel
from app.schemas.news import CleanedArticle, IngestionStats

def get_existing_article_ids(db: Session) -> Set[str]:
    """Retrieves all active article IDs to avoid redundant embedding calls."""
    try:
        rows = db.query(ArticleModel.article_id).all()
        return {r[0] for r in rows}
    except Exception:
        return set()

def save_articles(db: Session, articles: List[CleanedArticle]) -> int:
    """Inserts new cleaned articles into the database."""
    saved_count = 0
    for a in articles:
        db_article = ArticleModel(
            article_id=a.article_id,
            title=a.title,
            content=a.content,
            summary=a.summary,
            publisher=a.publisher,
            published_at=a.published_at,
            published_timestamp=a.published_timestamp,
            category=a.category,
            article_url=a.article_url,
            author=a.author,
            image_url=a.image_url,
            ingested_at=a.ingested_at,
            is_expired=False
        )
        db.merge(db_article)
        saved_count += 1
    db.commit()
    return saved_count

def _build_recent_articles_query(
    db: Session,
    cutoff_timestamp: float,
    category: Optional[str] = None,
    search: Optional[str] = None,
):
    """Builds a base query for non-expired articles within the 30-day window."""
    query = db.query(ArticleModel).filter(
        ArticleModel.published_timestamp >= cutoff_timestamp,
        ArticleModel.is_expired == False
    )
    if category and category.lower() != "all":
        query = query.filter(ArticleModel.category == category)
    if search and search.strip():
        pattern = f"%{search.strip()}%"
        query = query.filter(
            or_(
                ArticleModel.title.ilike(pattern),
                ArticleModel.publisher.ilike(pattern),
                ArticleModel.summary.ilike(pattern),
            )
        )
    return query


def get_recent_articles(
    db: Session,
    cutoff_timestamp: float,
    category: Optional[str] = None,
    limit: int = 20,
    offset: int = 0,
    search: Optional[str] = None,
) -> List[ArticleModel]:
    """Retrieves recent articles published within the 30-day window."""
    query = _build_recent_articles_query(
        db=db,
        cutoff_timestamp=cutoff_timestamp,
        category=category,
        search=search,
    )
    return query.order_by(desc(ArticleModel.published_timestamp)).offset(offset).limit(limit).all()


def get_recent_articles_paginated(
    db: Session,
    cutoff_timestamp: float,
    page: int = 1,
    page_size: int = 8,
    category: Optional[str] = None,
    search: Optional[str] = None,
) -> Tuple[List[ArticleModel], int]:
    """Retrieves paginated recent articles and total matching count."""
    query = _build_recent_articles_query(
        db=db,
        cutoff_timestamp=cutoff_timestamp,
        category=category,
        search=search,
    )
    total_items = query.count()
    offset = (page - 1) * page_size
    items = (
        query.order_by(desc(ArticleModel.published_timestamp))
        .offset(offset)
        .limit(page_size)
        .all()
    )
    return items, total_items


def search_articles_for_rag(
    db: Session,
    cutoff_timestamp: float,
    keywords: Optional[List[str]] = None,
    category: Optional[str] = None,
    limit: int = 5,
) -> List[ArticleModel]:
    """
    Searches recent 30-day articles in PostgreSQL by category and/or keywords.
    Used to complement Qdrant vector retrieval for category queries and exact entity/keyword lookups.
    """
    query = db.query(ArticleModel).filter(
        ArticleModel.published_timestamp >= cutoff_timestamp,
        ArticleModel.is_expired == False,
    )
    if category and category.lower() != "all":
        query = query.filter(ArticleModel.category == category)

    clean_keywords = [kw.strip() for kw in (keywords or []) if kw and kw.strip()]
    if not clean_keywords:
        return (
            query.order_by(desc(ArticleModel.published_timestamp))
            .limit(limit)
            .all()
        )

    keyword_clauses = [
        or_(
            ArticleModel.title.ilike(f"%{kw}%"),
            ArticleModel.summary.ilike(f"%{kw}%"),
            ArticleModel.content.ilike(f"%{kw}%"),
            ArticleModel.publisher.ilike(f"%{kw}%"),
        )
        for kw in clean_keywords
    ]
    candidates = (
        query.filter(or_(*keyword_clauses))
        .order_by(desc(ArticleModel.published_timestamp))
        .limit(limit * 4)
        .all()
    )

    def _relevance_score(article: ArticleModel) -> Tuple[int, float]:
        title_l = (article.title or "").lower()
        body_l = f"{article.summary or ''} {article.content or ''} {article.publisher or ''}".lower()
        hits = 0
        for kw in clean_keywords:
            kw_l = kw.lower()
            if kw_l in title_l:
                hits += 3
            elif kw_l in body_l:
                hits += 1
        return (hits, float(article.published_timestamp or 0.0))

    candidates.sort(key=_relevance_score, reverse=True)
    return candidates[:limit]


def count_recent_articles(
    db: Session,
    cutoff_timestamp: float,
    category: Optional[str] = None
) -> int:
    """Counts recent, non-expired articles matching the filters."""

    query = db.query(ArticleModel).filter(
        ArticleModel.published_timestamp >= cutoff_timestamp,
        ArticleModel.is_expired == False
    )

    if category and category.lower() != "all":
        query = query.filter(ArticleModel.category == category)

    return query.count()


def delete_expired_articles(db: Session, cutoff_timestamp: float) -> int:
    """Purges articles older than 30 days from the database."""
    deleted = db.query(ArticleModel).filter(
        ArticleModel.published_timestamp < cutoff_timestamp
    ).delete(synchronize_session=False)
    db.commit()
    return deleted

def log_ingestion(db: Session, stats: IngestionStats, status: str = "SUCCESS"):
    """Records ingestion run statistics."""
    log = IngestionLogModel(
        total_feeds=stats.total_feeds,
        total_fetched=stats.total_fetched,
        new_articles_ingested=stats.new_articles_ingested,
        duplicates_skipped=stats.duplicates_skipped,
        status=status,
        failed_feeds=", ".join(stats.failed_feeds) if stats.failed_feeds else None,
        duration_seconds=stats.duration_seconds
    )
    db.add(log)
    db.commit()

def save_chat_message(
    db: Session,
    session_id: str,
    role: str,
    content: str,
    sources: Optional[List[dict]] = None
):
    """Saves a user or assistant message to the chat history."""
    # Ensure session exists
    session = db.query(ChatSessionModel).filter(ChatSessionModel.session_id == session_id).first()
    if not session:
        session = ChatSessionModel(session_id=session_id, title=content[:50])
        db.add(session)
        db.commit()

    msg = ChatMessageModel(
        session_id=session_id,
        role=role,
        content=content,
        sources=sources
    )
    db.add(msg)
    db.commit()


def delete_chat_session(db: Session, session_id: str) -> int:
    """Deletes a chat session and all associated messages. Returns deleted message count."""
    session = db.query(ChatSessionModel).filter(
        ChatSessionModel.session_id == session_id
    ).first()
    if not session:
        deleted_messages = db.query(ChatMessageModel).filter(
            ChatMessageModel.session_id == session_id
        ).delete(synchronize_session=False)
        db.commit()
        return deleted_messages

    deleted_messages = len(session.messages)
    db.delete(session)
    db.commit()
    return deleted_messages

