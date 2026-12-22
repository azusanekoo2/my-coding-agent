from pathlib import Path


def apply_fix(work_dir: Path) -> None:
    (work_dir / "schedule.py").write_text(
        '''"""值班与维护时间窗判定工具。"""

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
    """判断给定时间 dt 是否落在维护窗口内（支持跨午夜与前一日星期归属）。"""
    start = _parse_hhmm(start_hhmm)
    end = _parse_hhmm(end_hhmm)
    now_t = dt.time()
    today_wd = dt.weekday()

    if start == end:
        return True if weekdays is None else (today_wd in weekdays)

    if start < end:
        if not (start <= now_t < end):
            return False
        return True if weekdays is None else (today_wd in weekdays)

    # 跨午夜窗口：start > end
    if now_t >= start:
        return True if weekdays is None else (today_wd in weekdays)
    if now_t < end:
        prev_wd = (today_wd - 1) % 7
        return True if weekdays is None else (prev_wd in weekdays)
    return False
''',
        encoding="utf-8",
    )
