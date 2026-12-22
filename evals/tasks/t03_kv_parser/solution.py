from pathlib import Path


SOLUTION_CODE = r'''"""轻量 key=value 配置解析器（支持双引号、转义与续行）。"""


def _join_continuations(text: str) -> list[str]:
    logical: list[str] = []
    buf = ""
    continuing = False
    for raw in text.splitlines():
        part = raw.lstrip() if continuing else raw
        # 行尾奇数个反斜杠视为续行
        trailing_bs = len(part) - len(part.rstrip("\\"))
        if trailing_bs % 2 == 1:
            buf += part[:-1]
            continuing = True
        else:
            buf += part
            logical.append(buf)
            buf = ""
            continuing = False
    if continuing:
        logical.append(buf)
    return logical


def _parse_value(raw_val: str) -> str:
    s = raw_val.lstrip()
    if not s:
        return ""
    if s.startswith('"'):
        out: list[str] = []
        i = 1
        n = len(s)
        closed = False
        while i < n:
            ch = s[i]
            if ch == "\\":
                if i + 1 >= n:
                    raise ValueError("引号内存在孤立转义符")
                nxt = s[i + 1]
                if nxt == '"':
                    out.append('"')
                elif nxt == "\\":
                    out.append("\\")
                elif nxt == "n":
                    out.append("\n")
                else:
                    out.append(nxt)
                i += 2
            elif ch == '"':
                closed = True
                rest = s[i + 1 :].strip()
                if rest and not rest.startswith("#"):
                    raise ValueError(f"引号后存在多余字符: {rest}")
                break
            else:
                out.append(ch)
                i += 1
        if not closed:
            raise ValueError("双引号未闭合")
        return "".join(out)
    return s.split("#", 1)[0].strip()


def parse_config(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in _join_continuations(text):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if "=" not in line:
            raise ValueError(f"无效配置行: {line}")
        k, v = line.split("=", 1)
        key = k.strip()
        if not key:
            raise ValueError(f"配置键为空: {line}")
        result[key] = _parse_value(v)
    return result
'''


def apply_fix(work_dir: Path) -> None:
    (work_dir / "config_parser.py").write_text(SOLUTION_CODE, encoding="utf-8")
