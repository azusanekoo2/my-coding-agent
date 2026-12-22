from pathlib import Path


def apply_fix(work_dir: Path) -> None:
    (work_dir / "table.py").write_text(
        '''"""轻量类 SQL 内存表查询引擎（含 group_by / aggregate / having）。"""

from typing import Any, Callable


class GroupedTable:
    def __init__(self, rows: list[dict[str, Any]], field: str) -> None:
        self._rows = rows
        self._field = field

    def aggregate(self, **metrics: str) -> "Table":
        groups: dict[Any, list[dict[str, Any]]] = {}
        for row in self._rows:
            key = row.get(self._field)
            groups.setdefault(key, []).append(row)

        out_rows: list[dict[str, Any]] = []
        for gval, grp in groups.items():
            record: dict[str, Any] = {self._field: gval}
            for alias, spec in metrics.items():
                if spec == "count":
                    record[alias] = len(grp)
                elif ":" in spec:
                    op, col = spec.split(":", 1)
                    vals = [r.get(col) for r in grp if r.get(col) is not None]
                    if op == "sum":
                        record[alias] = sum(vals) if vals else 0
                    elif op == "avg":
                        record[alias] = (sum(vals) / len(vals)) if vals else None
                    elif op == "min":
                        record[alias] = min(vals) if vals else None
                    elif op == "max":
                        record[alias] = max(vals) if vals else None
                    else:
                        raise ValueError(f"不支持的聚合操作: {op}")
                else:
                    raise ValueError(f"无效聚合规格: {spec}")
            out_rows.append(record)
        return Table(out_rows)


class Table:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = [dict(r) for r in rows]

    def where(self, predicate: Callable[[dict[str, Any]], bool]) -> "Table":
        return Table([r for r in self._rows if predicate(r)])

    def having(self, predicate: Callable[[dict[str, Any]], bool]) -> "Table":
        return self.where(predicate)

    def group_by(self, field: str) -> GroupedTable:
        return GroupedTable(self._rows, field)

    def order_by(self, field: str, *, desc: bool = False) -> "Table":
        return Table(sorted(self._rows, key=lambda r: (r.get(field) is None, r.get(field)), reverse=desc))

    def select(self, *fields: str) -> "Table":
        return Table([{f: r.get(f) for f in fields} for r in self._rows])

    def limit(self, n: int) -> "Table":
        return Table(self._rows[:n])

    def to_list(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self._rows]
''',
        encoding="utf-8",
    )
