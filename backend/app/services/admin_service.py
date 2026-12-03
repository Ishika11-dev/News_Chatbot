from typing import Dict, Any, List, Optional, Union

from app.core.scheduler import scheduler_manager


def _normalize_categories(
    categories: Optional[Union[str, List[str]]],
) -> Optional[List[str]]:
    """Normalizes a single/comma-separated string or list of category names."""
    if not categories:
        return None
    items = [categories] if isinstance(categories, str) else categories
    parsed: List[str] = []
    for item in items:
        for part in item.split(","):
            cleaned = part.strip()
            if cleaned:
                parsed.append(cleaned)
    return parsed or None


def trigger_ingestion(
    categories: Optional[Union[str, List[str]]] = None,
) -> Dict[str, Any]:

    normalized = _normalize_categories(categories)

    try:
        stats = scheduler_manager.run_ingestion_pipeline(
            categories=normalized
        )

        # Determine status from actual pipeline statistics
        successful = stats.get("successful", 0)
        failed = stats.get("failed", 0)

        if failed == 0 and successful > 0:
            status = "SUCCESS"
        elif successful > 0 and failed > 0:
            status = "PARTIAL_SUCCESS"
        else:
            status = "FAILED"

        return {
            "status": status,
            "message": "Manual ingestion finished.",
            "stats": stats,
        }

    except Exception as e:
        return {
            "status": "FAILED",
            "message": "Manual ingestion failed.",
            "error": str(e),
        }

def trigger_cleanup() -> Dict[str, Any]:

    try:
        result = scheduler_manager.run_cleanup_pipeline()

        successful = result.get("successful", 0)
        failed = result.get("failed", 0)

        if failed == 0 and successful > 0:
            status = "SUCCESS"
        elif successful > 0 and failed > 0:
            status = "PARTIAL_SUCCESS"
        else:
            status = "FAILED"

        return {
            "status": status,
            "message": "30-day retention cleanup finished.",
            "result": result,
        }

    except Exception as e:
        return {
            "status": "FAILED",
            "message": "30-day retention cleanup failed.",
            "error": str(e),
        }


def get_configured_feeds() -> Dict[str, Any]:
    """Returns the RSS feeds currently configured in feeds.yaml."""
    feeds = scheduler_manager.ingestor.load_feed_configs()
    return {
        "total_feeds": len(feeds),
        "feeds": feeds,
    }

