"""值班与维护时间窗判定工具。"""

from datetime import datetime, time


def _parse_hhmm(hhmm: str) -> time:
    h, m = hhmm.split(":")
    return time(int(h), int(m))


def is_in_window(
    dt: datetime,
    start_hhmm: str,
    end_hhmm: str,
    weekdays: set[int] | None = None,
) -> bool:
    """判断给定时间 dt 是否落在维护窗口内。"""
    if weekdays is not None and dt.weekday() not in weekdays:
        return False
    start = _parse_hhmm(start_hhmm)
    end = _parse_hhmm(end_hhmm)
    now_t = dt.time()
    return start <= now_t < end
