"""轻量类 SQL 内存表查询引擎。"""

from typing import Any, Callable


class Table:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = [dict(r) for r in rows]

    def where(self, predicate: Callable[[dict[str, Any]], bool]) -> "Table":
        return Table([r for r in self._rows if predicate(r)])

    def order_by(self, field: str, *, desc: bool = False) -> "Table":
        return Table(sorted(self._rows, key=lambda r: (r.get(field) is None, r.get(field)), reverse=desc))

    def select(self, *fields: str) -> "Table":
        return Table([{f: r.get(f) for f in fields} for r in self._rows])

    def limit(self, n: int) -> "Table":
        return Table(self._rows[:n])

    def to_list(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self._rows]
