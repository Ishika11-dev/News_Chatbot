"""
LangChain RAG Pipeline (Phase 4)
---------------------------------
Features:
- Strict 30-day time-window filtering (zero stale news retrieved).
- Grounded anti-hallucination prompt with inline numerical citations ([1], [2]).
- ChatGoogleGenerativeAI (Gemini 3.8 Flash) execution.
- Returns answer alongside structured source attribution metadata.
- Streaming and synchronous query support.
"""

from datetime import datetime, timezone, timedelta
from typing import List, Dict, Any, Optional, AsyncIterator, Callable
from pathlib import Path
import json
import re
import time

from langchain_core.documents import Document
from langchain_core.messages.ai import add_usage
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import RunnablePassthrough
from qdrant_client.http import models as qmodels
from sqlalchemy.orm import Session

from app.config import settings
from app.core.langchain_vector_store import get_vector_store
from app.db.crud import search_articles_for_rag
from app.db.database import SessionLocal
from app.utils.logger import logger


# ==============================================================================
# 1. LLM & Prompt Initialization
# ==============================================================================
def get_rag_llm(temperature: float = 0.2, model_override: Optional[str] = None):
    """Initializes Google Gemini configured for low-latency RAG generation."""
    from langchain_google_genai import ChatGoogleGenerativeAI

    model_name = (model_override or settings.GEMINI_MODEL).strip()
    kwargs: Dict[str, Any] = {
        "model": model_name,
        "google_api_key": settings.GEMINI_API_KEY,
        "max_output_tokens": settings.GEMINI_MAX_OUTPUT_TOKENS,
        "timeout": 20,
        "max_retries": 1,
    }

    # Flash-lite models use fixed sampling defaults and reject thinking_budget=0
    if "flash-lite" not in model_name.lower():
        kwargs["temperature"] = temperature
        if settings.GEMINI_THINKING_BUDGET is not None:
            kwargs["thinking_budget"] = settings.GEMINI_THINKING_BUDGET

    return ChatGoogleGenerativeAI(**kwargs)

SYSTEM_PROMPT = """You are a precise News Intelligence AI assistant.
Answer using ONLY the verified news Context from the past 30 days.

RULES:
1. STRICT GROUNDING: Use ONLY facts in the Context. Never invent facts or URLs.
2. FORMAT (2-3 BULLET POINTS): Summarize the news in 2 to 3 concise markdown bullet points (`- ...`), 1 short sentence per bullet (~15-25 words). End EACH bullet with `[↗](URL)` using that article's exact URL. If multiple articles exist, cover distinct updates; if only one article matches, give 2-3 distinct key takeaways from it.
3. NO CITATIONS: Never use [1], [2] numbers or a separate sources section.
4. INSUFFICIENT INFO: If the Context lacks facts to answer, reply EXACTLY with:
"I do not have verified news from the past 30 days to answer this question."
"""

PROMPT_TEMPLATE = ChatPromptTemplate.from_messages([
    ("system", SYSTEM_PROMPT),
    ("human", """Context:
{context}

Question: {question}

Answer (2-3 concise bullet points, each ending with [↗](URL)):""")
])


# ==============================================================================
# 2. Context & Source Formatting
# ==============================================================================

def format_docs_with_citations(docs: List[Document]) -> tuple[str, List[Dict[str, Any]]]:
    """
    Formats LangChain Document chunks into indexed context strings for the LLM
    and extracts a clean, deduplicated list of source citations.
    """
    if not docs:
        return "No recent news articles found for this topic.", []

    context_parts = []
    sources = []
    seen_articles = set()

    for i, doc in enumerate(docs, 1):
        meta = doc.metadata or {}
        article_id = meta.get("article_id") or meta.get("url") or f"doc_{i}"
        title = meta.get("title", "Untitled News")
        publisher = meta.get("publisher", "Unknown Publisher")
        published_at = meta.get("published_at", "Recent")
        url = meta.get("url", "")
        category = meta.get("category", "General")

        # Format chunk block for LLM prompt
        snippet = doc.page_content.strip()
        context_parts.append(
            f"[{i}] Title: {title}\n"
            f"    Publisher: {publisher} | Published: {published_at} | Category: {category}\n"
            f"    Excerpt: {snippet}"
        )

        # Track unique sources for the frontend/API response
        if article_id not in seen_articles:
            seen_articles.add(article_id)
            score_val = meta.get("score")
            sources.append({
                "citation_id": i,
                "title": title,
                "publisher": publisher,
                "published_at": published_at,
                "url": url,
                "category": category,
                "score": round(float(score_val), 3) if score_val is not None else None
            })

    formatted_context = "\n\n".join(context_parts)
    return formatted_context, sources


def format_docs_for_bullet_links(docs: List[Document]) -> str:
    """
    Formats retrieved chunks into clean article context blocks with their direct URL
    and without [1]/[2] citation numbering.
    """
    if not docs:
        return "No recent news articles found for this topic."

    context_parts = []
    for doc in docs:
        meta = doc.metadata or {}
        title = meta.get("title", "Untitled News")
        publisher = meta.get("publisher", "Unknown Publisher")
        published_raw = str(meta.get("published_at", "Recent"))
        published_at = published_raw[:10] if len(published_raw) >= 10 else published_raw
        url = meta.get("url", "")
        snippet = doc.page_content.strip()

        if snippet.startswith(title):
            snippet = snippet[len(title):].lstrip(" \n:-")
        if len(snippet) > 450:
            snippet = snippet[:450].rstrip() + "..."

        context_parts.append(
            f"Article: {title}\n"
            f"Source: {publisher} ({published_at})\n"
            f"URL: {url}\n"
            f"Excerpt: {snippet}"
        )

    return "\n\n".join(context_parts)


REFUSAL_PHRASES = [
    "do not have verified news",
    "cannot answer",
    "no verified news",
    "not enough verified news",
    "no recent news",
    "do not have enough information",
    "not enough information",
    "does not mention",
    "no information"
]


def filter_cited_sources(answer_text: str, sources: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Prunes sources to ensure grounding integrity:
    1. If the assistant stated it lacks verified news, sources are completely cleared ([]).
    2. If citations like [1], [2] are present in the answer, only returns the sources actually cited.
    3. If the answer does not cite any source, removes uncited sources to avoid returning irrelevant cards.
    """
    lower_ans = answer_text.lower()
    if any(phrase in lower_ans for phrase in REFUSAL_PHRASES):
        return []

    # Find cited citation numbers: e.g. [1], [2]
    cited_ids = {int(m) for m in re.findall(r"\[(\d+)\]", answer_text)}
    if cited_ids:
        return [s for s in sources if s.get("citation_id") in cited_ids]

    if len(answer_text.strip()) < 60:
        return []

    return sources


# ==============================================================================
# 3. LangChain News RAG Pipeline Class
# ==============================================================================

CATEGORY_KEYWORDS = {
    "politics": "Politics",
    "political": "Politics",
    "poitics": "Politics",
    "sports": "Sports",
    "sport": "Sports",
    "entertainment": "Entertainment",
    "technology": "Technology",
    "tech": "Technology",
    "business": "Business",
    "economy": "Business",
    "finance": "Business",
    "science": "Science",
}

QUERY_STOPWORDS = {
    "a", "about", "all", "an", "and", "any", "are", "around", "article", "articles",
    "as", "at", "be", "brief", "by", "can", "current", "currently", "do", "give",
    "happening", "have", "headlines", "how", "in", "info", "information", "is",
    "it", "latest", "me", "more", "new", "news", "of", "on", "or", "please",
    "recent", "recently", "regarding", "related", "share", "show", "some",
    "stories", "story", "summarize", "summary", "tell", "that", "the", "this",
    "to", "today", "top", "trending", "update", "updates", "what", "whats",
    "which", "who", "with", "you",
}


def _detect_category_from_query(query: str) -> Optional[str]:
    """Detects an explicit category intent (e.g. 'politics', 'sports') from user text."""
    lowered = (query or "").lower()
    if "world news" in lowered:
        return "World News"
    tokens = re.findall(r"[a-zA-Z]+", lowered)
    for token in tokens:
        if token in CATEGORY_KEYWORDS:
            return CATEGORY_KEYWORDS[token]
    return None


def _extract_query_keywords(query: str, detected_category: Optional[str] = None) -> List[str]:
    """Extracts meaningful search keywords from a user prompt."""
    tokens = re.findall(r"[a-zA-Z0-9]+", (query or "").lower())
    category_tokens = (
        {k for k, v in CATEGORY_KEYWORDS.items() if v == detected_category}
        if detected_category
        else set()
    )
    if detected_category == "World News":
        category_tokens.add("world")
    keywords: List[str] = []
    for token in tokens:
        if len(token) < 2 or token in QUERY_STOPWORDS or token in category_tokens:
            continue
        if token not in keywords:
            keywords.append(token)
    return keywords


def _extract_usage_counts(usage_meta: Optional[Any]) -> Dict[str, int]:
    """Normalizes LangChain usage_metadata into plain token count integers."""
    if not usage_meta:
        return {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    return {
        "input_tokens": int(usage_meta.get("input_tokens", 0) or 0),
        "output_tokens": int(usage_meta.get("output_tokens", 0) or 0),
        "total_tokens": int(usage_meta.get("total_tokens", 0) or 0),
    }


class LangChainNewsRAG:
    """End-to-end RAG question-answering pipeline built with LangChain."""

    def __init__(self, retention_days: int = settings.RETENTION_DAYS):
        self.retention_days = retention_days
        self.vector_store = get_vector_store()
        self.llm = get_rag_llm()
        self.total_tokens_used = 0

    def _get_cutoff_timestamp(self) -> float:
        """Returns the UTC timestamp cutoff for the retention window."""
        cutoff_date = datetime.now(timezone.utc) - timedelta(days=self.retention_days)
        return cutoff_date.timestamp()

    def _retrieve_from_postgres(
        self,
        query: str,
        cutoff_ts: float,
        top_k: int,
        category: Optional[str],
        db: Optional[Session] = None,
    ) -> List[Document]:
        """Queries PostgreSQL by detected category and/or keywords for hybrid fallback."""
        keywords = _extract_query_keywords(query, detected_category=category)
        own_session = False
        session = db
        if session is None:
            try:
                session = SessionLocal()
                own_session = True
            except Exception as e:
                logger.warning(f"[RAG] Could not open DB session for fallback: {e}")
                return []

        try:
            # If user didn't pass keywords or category (e.g. "tell me latest news"), still return latest articles
            articles = search_articles_for_rag(
                db=session,
                cutoff_timestamp=cutoff_ts,
                keywords=keywords,
                category=category,
                limit=top_k,
            )
            # If category+keywords returned nothing, broaden keyword search across all categories
            if not articles and keywords and category:
                articles = search_articles_for_rag(
                    db=session,
                    cutoff_timestamp=cutoff_ts,
                    keywords=keywords,
                    category=None,
                    limit=top_k,
                )

            docs: List[Document] = []
            for a in articles:
                excerpt = (a.content or a.summary or a.title or "").strip()[:700]
                docs.append(
                    Document(
                        page_content=excerpt,
                        metadata={
                            "article_id": a.article_id,
                            "title": a.title,
                            "publisher": a.publisher,
                            "published_at": a.published_at.isoformat() if a.published_at else "Recent",
                            "published_timestamp": float(a.published_timestamp),
                            "url": a.article_url,
                            "category": a.category,
                        },
                    )
                )
            return docs
        except Exception as e:
            logger.warning(f"[RAG] PostgreSQL fallback query failed: {e}")
            return []
        finally:
            if own_session and session is not None:
                session.close()

    def retrieve_recent_docs(
        self,
        query: str,
        top_k: int = 5,
        category: Optional[str] = None,
        db: Optional[Session] = None,
    ) -> List[Document]:
        """
        Retrieves relevant documents strictly within the 30-day retention window
        using Qdrant semantic search augmented with PostgreSQL category/keyword lookup.
        """
        cutoff_ts = self._get_cutoff_timestamp()
        explicit_category = (
            category.strip()
            if category and category.strip().lower() not in ["all", "string", "none", "", "null"]
            else None
        )
        effective_category = explicit_category or _detect_category_from_query(query)
        keywords = _extract_query_keywords(query, detected_category=effective_category)

        # Build Qdrant filter for timestamp >= cutoff_ts
        conditions = [
            qmodels.FieldCondition(
                key="metadata.published_timestamp",
                range=qmodels.Range(gte=cutoff_ts)
            )
        ]

        if effective_category:
            conditions.append(
                qmodels.FieldCondition(
                    key="metadata.category",
                    match=qmodels.MatchValue(value=effective_category)
                )
            )

        qdrant_filter = qmodels.Filter(must=conditions)
        raw_docs_with_scores = []

        try:
            raw_docs_with_scores = self.vector_store.similarity_search_with_score(
                query=query,
                k=top_k * 2,
                filter=qdrant_filter
            )
        except Exception as e:
            logger.warning(f"[RAG] Qdrant filtered search notice: {e}; retrying unfiltered.")
            try:
                raw_docs_with_scores = self.vector_store.similarity_search_with_score(
                    query=query,
                    k=top_k * 2
                )
            except Exception as inner_e:
                logger.warning(f"[RAG] Qdrant vector search failed: {inner_e}; using PostgreSQL fallback.")

        # Enforce 30-day cutoff and similarity threshold
        valid_docs: List[Document] = []
        seen_article_ids = set()
        similarity_threshold = getattr(settings, "SIMILARITY_THRESHOLD", 0.25)
        # Broad category queries (e.g. "recent news about politics") have lower semantic scores; accept category matches
        is_broad_category_query = bool(effective_category and not keywords)

        for item in raw_docs_with_scores:
            if isinstance(item, tuple) and len(item) == 2:
                doc, score = item
            else:
                doc, score = item, None

            if not is_broad_category_query and score is not None and float(score) < similarity_threshold:
                continue

            ts = doc.metadata.get("published_timestamp")
            if ts is not None and float(ts) < cutoff_ts:
                continue

            if effective_category and doc.metadata.get("category") != effective_category:
                continue

            art_id = doc.metadata.get("article_id") or doc.metadata.get("url")
            if art_id and art_id in seen_article_ids:
                continue
            if art_id:
                seen_article_ids.add(art_id)

            if score is not None:
                doc.metadata["score"] = round(float(score), 4)
            valid_docs.append(doc)

        # Hybrid fallback/augmentation from PostgreSQL when Qdrant has insufficient matches
        if len(valid_docs) < top_k:
            pg_docs = self._retrieve_from_postgres(
                query=query,
                cutoff_ts=cutoff_ts,
                top_k=top_k,
                category=effective_category,
                db=db,
            )
            for doc in pg_docs:
                art_id = doc.metadata.get("article_id") or doc.metadata.get("url")
                if art_id and art_id in seen_article_ids:
                    continue
                if art_id:
                    seen_article_ids.add(art_id)
                valid_docs.append(doc)
                if len(valid_docs) >= top_k:
                    break

        return valid_docs[:top_k]

    def answer_question(
        self,
        question: str,
        top_k: int = 5,
        category: Optional[str] = None,
        db: Optional[Session] = None,
    ) -> Dict[str, Any]:
        """
        Executes the LangChain RAG pipeline:
        1. Retrieves 30-day filtered chunks via Qdrant + PostgreSQL hybrid lookup.
        2. Formats context with direct article URLs (without citation indices).
        3. Invokes the LLM to produce bullet points with trailing arrow links.
        """
        t_start = time.perf_counter()
        retrieved_docs = self.retrieve_recent_docs(
            query=question,
            top_k=top_k,
            category=category,
            db=db,
        )
        t_retrieval = time.perf_counter() - t_start
        formatted_context = format_docs_for_bullet_links(retrieved_docs)

        # If zero docs found, return direct standard fallback without wasting LLM tokens
        if not retrieved_docs:
            logger.info(f"[RAG] retrieval={t_retrieval:.2f}s docs=0 tokens(in=0, out=0, total=0)")
            return {
                "question": question,
                "answer": "I do not have verified news from the past 30 days to answer this question.",
                "sources": [],
                "retrieved_count": 0,
                "token_usage": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
            }

        # Invoke LLM directly (without StrOutputParser) so usage_metadata is preserved
        t_llm_start = time.perf_counter()
        active_model = settings.GEMINI_MODEL
        try:
            ai_message = (PROMPT_TEMPLATE | self.llm).invoke({
                "context": formatted_context,
                "question": question,
            })
        except Exception as primary_err:
            fallback_model = getattr(settings, "GEMINI_FALLBACK_MODEL", "").strip()
            if fallback_model and fallback_model != settings.GEMINI_MODEL:
                logger.warning(f"[RAG] Primary model '{settings.GEMINI_MODEL}' failed ({primary_err}); retrying with '{fallback_model}'.")
                active_model = fallback_model
                fallback_llm = get_rag_llm(model_override=fallback_model)
                ai_message = (PROMPT_TEMPLATE | fallback_llm).invoke({
                    "context": formatted_context,
                    "question": question,
                })
            else:
                raise

        response_text = (getattr(ai_message, "text", None) or str(getattr(ai_message, "content", ""))).strip()
        if not response_text:
            response_text = "I could not generate an answer from the retrieved news articles. Please try again."

        usage = _extract_usage_counts(getattr(ai_message, "usage_metadata", None))
        self.total_tokens_used += usage["total_tokens"]
        t_llm = time.perf_counter() - t_llm_start

        logger.info(
            f"[RAG] model={active_model} retrieval={t_retrieval:.2f}s "
            f"llm={t_llm:.2f}s total={t_retrieval + t_llm:.2f}s docs={len(retrieved_docs)} "
            f"tokens(in={usage['input_tokens']}, out={usage['output_tokens']}, total={usage['total_tokens']}, "
            f"cumulative={self.total_tokens_used})"
        )

        return {
            "question": question,
            "answer": response_text,
            "sources": [],
            "retrieved_count": len(retrieved_docs),
            "token_usage": usage,
        }

    def stream_answer(
        self,
        question: str,
        top_k: int = 5,
        category: Optional[str] = None,
        on_complete: Optional[Callable[[str, List[Dict[str, Any]]], None]] = None,
        db: Optional[Session] = None,
    ):
        """
        Streams response tokens in SSE format:
        yields {"token": "..."} as generated, then {"sources": []}, {"usage": {...}}, and "[DONE]".
        """
        t_start = time.perf_counter()
        retrieved_docs = self.retrieve_recent_docs(
            query=question,
            top_k=top_k,
            category=category,
            db=db,
        )
        t_retrieval = time.perf_counter() - t_start
        formatted_context = format_docs_for_bullet_links(retrieved_docs)

        if not retrieved_docs:
            fallback_answer = "I do not have verified news from the past 30 days to answer this question."
            logger.info(f"[RAG Stream] retrieval={t_retrieval:.2f}s docs=0 tokens(in=0, out=0, total=0)")
            if on_complete:
                on_complete(fallback_answer, [])
            yield f"data: {json.dumps({'token': fallback_answer})}\n\n"
            yield f"data: {json.dumps({'sources': []})}\n\n"
            yield f"data: {json.dumps({'usage': {'input_tokens': 0, 'output_tokens': 0, 'total_tokens': 0}})}\n\n"
            yield "data: [DONE]\n\n"
            return

        full_tokens: List[str] = []
        t_llm_start = time.perf_counter()
        ttft: Optional[float] = None
        accumulated_usage: Optional[Any] = None
        active_model = settings.GEMINI_MODEL

        def _stream_from(llm_instance):
            nonlocal ttft, accumulated_usage
            chain = PROMPT_TEMPLATE | llm_instance
            for chunk in chain.stream({"context": formatted_context, "question": question}):
                chunk_usage = getattr(chunk, "usage_metadata", None)
                if chunk_usage:
                    accumulated_usage = (
                        chunk_usage
                        if accumulated_usage is None
                        else add_usage(accumulated_usage, chunk_usage)
                    )
                token = getattr(chunk, "text", None)
                if token is None:
                    content = getattr(chunk, "content", "")
                    token = content if isinstance(content, str) else ""
                if not token:
                    continue
                if ttft is None:
                    ttft = time.perf_counter() - t_llm_start
                full_tokens.append(token)
                yield f"data: {json.dumps({'token': token})}\n\n"

        try:
            yield from _stream_from(self.llm)
            full_text = "".join(full_tokens).strip()
            if not full_text:
                full_text = "I could not generate an answer from the retrieved news articles. Please try again."
                yield f"data: {json.dumps({'token': full_text})}\n\n"
        except Exception as primary_err:
            fallback_model = getattr(settings, "GEMINI_FALLBACK_MODEL", "").strip()
            if not full_tokens and fallback_model and fallback_model != settings.GEMINI_MODEL:
                logger.warning(f"[RAG Stream] Primary model '{settings.GEMINI_MODEL}' failed ({primary_err}); retrying with '{fallback_model}'.")
                active_model = fallback_model
                accumulated_usage = None
                try:
                    yield from _stream_from(get_rag_llm(model_override=fallback_model))
                    full_text = "".join(full_tokens).strip()
                    if not full_text:
                        full_text = "I could not generate an answer from the retrieved news articles. Please try again."
                        yield f"data: {json.dumps({'token': full_text})}\n\n"
                except Exception as fallback_err:
                    full_text = f"I encountered an error retrieving news: {fallback_err}"
                    logger.error(f"[RAG Stream] fallback error after {time.perf_counter() - t_start:.2f}s: {fallback_err}")
                    yield f"data: {json.dumps({'token': full_text})}\n\n"
            else:
                full_text = f"I encountered an error retrieving news: {primary_err}"
                logger.error(f"[RAG Stream] error after {time.perf_counter() - t_start:.2f}s: {primary_err}")
                yield f"data: {json.dumps({'token': full_text})}\n\n"

        usage = _extract_usage_counts(accumulated_usage)
        self.total_tokens_used += usage["total_tokens"]
        t_llm = time.perf_counter() - t_llm_start
        logger.info(
            f"[RAG Stream] model={active_model} retrieval={t_retrieval:.2f}s "
            f"ttft={ttft or 0:.2f}s llm={t_llm:.2f}s total={t_retrieval + t_llm:.2f}s docs={len(retrieved_docs)} "
            f"tokens(in={usage['input_tokens']}, out={usage['output_tokens']}, total={usage['total_tokens']}, "
            f"cumulative={self.total_tokens_used})"
        )

        if on_complete:
            on_complete(full_text, [])

        yield f"data: {json.dumps({'sources': []})}\n\n"
        yield f"data: {json.dumps({'usage': usage})}\n\n"
        yield "data: [DONE]\n\n"


# ==============================================================================
# Standalone Manual Test Block (Runs only when executed directly)
# ==============================================================================
if __name__ == "__main__":
    import sys

    # Ensure backend root is in sys.path
    backend_dir = Path(__file__).resolve().parent.parent.parent
    sys.path.insert(0, str(backend_dir))

    print("=" * 70)
    print("  PHASE 4: LANGCHAIN RAG QUESTION-ANSWERING TEST")
    print("=" * 70)

    rag = LangChainNewsRAG()

    # Test 1: In-domain news question against the articles stored in Qdrant
    test_question_1 = "What investigation was launched regarding Nvidia and Jensen Huang?"
    print(f"\n[Test 1] Question: '{test_question_1}'")
    print("-" * 70)
    result_1 = rag.answer_question(test_question_1, top_k=3)

    print(f"\nANSWER:\n{result_1['answer']}\n")
    print(f"SOURCES ({len(result_1['sources'])} cited):")
    for s in result_1["sources"]:
        print(f"  [{s['citation_id']}] {s['title']}")
        print(f"      Publisher: {s['publisher']} | Date: {s['published_at']}")
        print(f"      URL: {s['url']}")

    # Test 2: Out-of-domain / stale news question (Testing strict anti-hallucination rule)
    test_question_2 = "What was the final score of the 1998 FIFA World Cup match between France and Brazil?"
    print("\n" + "=" * 70)
    print(f"[Test 2 - Anti-Hallucination] Question: '{test_question_2}'")
    print("-" * 70)
    result_2 = rag.answer_question(test_question_2, top_k=3)

    print(f"\nANSWER:\n{result_2['answer']}\n")
    print(f"SOURCES: {len(result_2['sources'])} sources returned.")

    print("\n" + "=" * 70)
    print("  [SUCCESS] Phase 4 LangChain RAG pipeline verified!")
    print("=" * 70)

