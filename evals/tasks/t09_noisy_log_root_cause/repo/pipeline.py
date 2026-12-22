"""批处理汇总流水线。"""

from transform import parse_csv_records


def summarize_csv(raw_text: str) -> dict:
    records = parse_csv_records(raw_text)
    total = round(sum(float(r["amount"]) for r in records), 2)
    return {"count": len(records), "total_amount": total, "ids": [r["id"] for r in records]}
