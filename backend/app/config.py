from pathlib import Path
from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict

# Base backend directory
BASE_DIR = Path(__file__).resolve().parent.parent

class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(BASE_DIR.parent / ".env"), str(BASE_DIR / ".env")),
        env_file_encoding="utf-8",
        extra="ignore"
    )

    # Core Application
    PROJECT_NAME: str = "AI-Powered News Intelligence Chatbot"
    VERSION: str = "1.0.0"
    DEBUG: bool = False
    SERVER_HOST: str = "127.0.0.1"
    SERVER_PORT: int = 8000

    # Secrets & Connection Links (loaded strictly from .env)
    DATABASE_URL: str = ""
    GEMINI_API_KEY: str = ""
    OLLAMA_BASE_URL: str = ""
    QDRANT_URL: str = ""
    QDRANT_API_KEY: str = ""

    # Models & Providers (overridable via .env)
    LLM_PROVIDER: str = "gemini"
    JINA_API_KEY: str = ""  
    GEMINI_MODEL: str = "gemini-3.5-flash-lite"
    GEMINI_FALLBACK_MODEL: str = "gemini-3.1-flash-lite"
    GEMINI_MAX_OUTPUT_TOKENS: int = 512
    GEMINI_THINKING_BUDGET: Optional[int] = None
    EMBEDDING_PROVIDER: str = "jina"
    EMBEDDING_MODEL_NAME: str = "jina-embeddings-v3"
    EMBEDDING_DIMENSION: int = 1024

    # Storage Paths
    QDRANT_STORAGE_PATH: str = str(BASE_DIR / "data" / "qdrant")
    QDRANT_COLLECTION_NAME: str = "news_articles"
    FEEDS_CONFIG_PATH: str = str(BASE_DIR / "feeds.yaml")

    # Ingestion & Retention Rules
    RETENTION_DAYS: int = 30
    INGESTION_INTERVAL_HOURS: int = 12
    CLEANUP_INTERVAL_HOURS: int = 24
    TOP_K_RETRIEVAL: int = 6
    SIMILARITY_THRESHOLD: float = 0.25
    MAX_ARTICLES_PER_INGEST: Optional[int] = None  # None = ingest all fresh articles from every link in feeds.yaml
    INGESTION_BATCH_SIZE: int = 16                 # Jina embedding batch size
    INGESTION_BATCH_DELAY_SECONDS: float = 1.0     # Pacing delay between batches (seconds)

settings = Settings()
