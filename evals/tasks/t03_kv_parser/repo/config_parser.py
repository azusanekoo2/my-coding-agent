"""轻量 key=value 配置解析器。"""


def parse_config(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        if "=" not in line:
            raise ValueError(f"无效配置行: {raw_line}")
        k, v = line.split("=", 1)
        result[k.strip()] = v.strip().strip('"')
    return result
