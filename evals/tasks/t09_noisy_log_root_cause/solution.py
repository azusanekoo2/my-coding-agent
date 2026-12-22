from pathlib import Path


def apply_fix(work_dir: Path) -> None:
    (work_dir / "transform.py").write_text(
        '''"""CSV 记录解析器（兼容 UTF-8 BOM 与 RFC 4180 引号逗号字段）。"""

import csv
import io


def parse_csv_records(raw_text: str) -> list[dict[str, str]]:
    cleaned = raw_text.lstrip("\ufeff")
    if not cleaned.strip():
        return []
    reader = csv.reader(io.StringIO(cleaned))
    rows = [row for row in reader if any(cell.strip() for cell in row)]
    if not rows:
        return []
    headers = [h.strip() for h in rows[0]]
    records: list[dict[str, str]] = []
    for row in rows[1:]:
        if len(row) != len(headers):
            raise ValueError(f"列数不匹配: 期望 {len(headers)} 列，实际 {len(row)} 列 -> {row}")
        records.append({h: v.strip() for h, v in zip(headers, row)})
    return records
''',
        encoding="utf-8",
    )
