from datetime import datetime, timezone, timedelta
from app.utils.date_utils import (
    datetime_to_epoch,
    is_within_retention_window,
    get_cutoff_timestamp,
)


def test_date_utils_30_day_window():
    now_utc = datetime.now(timezone.utc)
    recent_date = now_utc - timedelta(days=10)
    old_date = now_utc - timedelta(days=40)

    assert is_within_retention_window(recent_date, retention_days=30)
    assert not is_within_retention_window(old_date, retention_days=30)

    cutoff = get_cutoff_timestamp(retention_days=30)
    assert datetime_to_epoch(recent_date) >= cutoff
    assert datetime_to_epoch(old_date) < cutoff
