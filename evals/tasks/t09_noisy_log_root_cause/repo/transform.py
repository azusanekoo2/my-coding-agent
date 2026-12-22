"""CSV 记录解析器。"""


def parse_csv_records(raw_text: str) -> list[dict[str, str]]:
    lines = [ln for ln in raw_text.splitlines() if ln.strip()]
    if not lines:
        return []
    headers = [h.strip() for h in lines[0].split(",")]
    records: list[dict[str, str]] = []
    for line in lines[1:]:
        cols = [c.strip() for c in line.split(",")]
        if len(cols) != len(headers):
            raise ValueError(f"列数不匹配: 期望 {len(headers)} 列，实际 {len(cols)} 列 -> {line}")
        records.append(dict(zip(headers, cols)))
    return records
