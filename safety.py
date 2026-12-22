"""阶段 2：安全护栏模块（路径边界、Diff 预览、人工确认、内存 /undo 撤销）。"""

import difflib
import os
from pathlib import Path
import re
import shutil
import tempfile

# 高危命令硬拦截规则（正则 -> 风险说明）
DANGEROUS_COMMAND_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*f[a-zA-Z]*\s+(/|~|\*|\.\.)"), "递归强制删除高危路径"),
    (re.compile(r"\brm\s+-[a-zA-Z]*f[a-zA-Z]*r[a-zA-Z]*\s+(/|~|\*|\.\.)"), "递归强制删除高危路径"),
    (re.compile(r"\bgit\s+push\b[^\n]*(\s--force\b|\s-f\b)"), "强制推送可能覆盖远程提交历史"),
    (re.compile(r"\bgit\s+reset\s+--hard\b"), "硬重置会永久丢弃未提交改动"),
    (re.compile(r"\bgit\s+clean\b[^\n]*-[a-zA-Z]*f"), "强制清理会永久删除未追踪文件"),
    (re.compile(r"\b(rd|rmdir)\s+/s\s+/q\b", re.IGNORECASE), "Windows 静默递归删除目录"),
    (re.compile(r"\b(shutdown|mkfs|format\s+[a-zA-Z]:)\b", re.IGNORECASE), "系统级破坏性命令"),
    (re.compile(r"\b(cat|type|more|less|head|tail|get-content|gc)\b[^\n]*\.env(\b|\.(?!example|sample|template))", re.IGNORECASE), "禁止通过命令读取 .env 敏感密钥文件"),
]

SAFE_ENV_TEMPLATES = {".env.example", ".env.sample", ".env.template"}
SENSITIVE_FILENAMES = {"id_rsa", "id_ed25519", "credentials.json", "secrets.json"}
SENSITIVE_SUFFIXES = {".pem", ".key", ".p12", ".pfx"}


def is_sensitive_path(target: Path) -> bool:
    """判断路径是否指向 .env、私钥等敏感密钥文件（放行 .env.example 等模板）。"""
    name = target.name.lower()
    if name in SAFE_ENV_TEMPLATES:
        return False
    if name == ".env" or name.startswith(".env."):
        return True
    if name in SENSITIVE_FILENAMES or target.suffix.lower() in SENSITIVE_SUFFIXES:
        return True
    return False


def check_dangerous_command(command: str) -> str | None:
    """检查命令是否命中高危黑名单；命中时返回拦截原因，否则返回 None。"""
    for pattern, reason in DANGEROUS_COMMAND_PATTERNS:
        if pattern.search(command):
            return reason
    return None


def safe_path(workspace: Path, path: str) -> Path:
    """将相对路径解析到工作区内，禁止越界访问外部目录及敏感密钥文件。"""
    workspace_root = workspace.resolve()
    target = (workspace_root / path).resolve()
    if not target.is_relative_to(workspace_root):
        raise ValueError(f"路径越界，禁止访问工作区之外的文件: {path}")
    if is_sensitive_path(target):
        raise ValueError(f"禁止访问敏感密钥文件: {path}")
    return target


ANSI_RESET = "\033[0m"
ANSI_RED = "\033[31m"
ANSI_GREEN = "\033[32m"
ANSI_CYAN = "\033[36m"
ANSI_BOLD = "\033[1m"


def make_diff(path: str, old_text: str, new_text: str) -> str:
    """生成类似 git diff 的 unified diff 文本。"""
    lines = difflib.unified_diff(
        old_text.splitlines(),
        new_text.splitlines(),
        fromfile=f"a/{path}",
        tofile=f"b/{path}",
        lineterm="",
    )
    return "\n".join(lines) or "（无文本变化）"


def colorize_diff(diff_text: str) -> str:
    """给 unified diff 加上终端 ANSI 红/绿/青高亮（纯标准库，零依赖）。"""
    colored = []
    for line in diff_text.splitlines():
        if line.startswith(("+++", "---")):
            colored.append(f"{ANSI_BOLD}{line}{ANSI_RESET}")
        elif line.startswith("+"):
            colored.append(f"{ANSI_GREEN}{line}{ANSI_RESET}")
        elif line.startswith("-"):
            colored.append(f"{ANSI_RED}{line}{ANSI_RESET}")
        elif line.startswith("@@"):
            colored.append(f"{ANSI_CYAN}{line}{ANSI_RESET}")
        else:
            colored.append(line)
    return "\n".join(colored)


def confirm_action(title: str, detail: str) -> bool:
    """向用户展示操作详情并请求确认，默认拒绝（N）。"""
    print(f"\n--- {title} ---")
    print(detail)
    print("-" * 40)
    try:
        answer = input("确认执行？[y/N] ").strip().lower()
    except EOFError:
        return False
    return answer == "y"


def atomic_write_text(target: Path, content: str) -> None:
    """先写入同目录临时文件再 os.replace 原子替换，防止中途异常写残文件。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", newline="", dir=target.parent, delete=False
        ) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(content)
        if target.exists():
            shutil.copymode(target, tmp_path)
        os.replace(tmp_path, target)
        tmp_path = None
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


class UndoManager:
    """按轮次记录文件修改前的快照，支持 /undo 一键撤销。"""

    def __init__(self) -> None:
        # 历史栈：每一项是一个 dict[Path, str | None]
        # 值为 None 表示该文件原本不存在（撤销时需要删除）
        self._history: list[dict[Path, str | None]] = []
        self._current: dict[Path, str | None] | None = None

    def begin_turn(self) -> None:
        self._current = {}

    def record(self, target: Path) -> None:
        """在写入文件前调用，只保留本轮第一次修改前的原始状态（保留原换行符）。"""
        if self._current is None or target in self._current:
            return
        if target.exists():
            with target.open("r", encoding="utf-8", newline="") as f:
                self._current[target] = f.read()
        else:
            self._current[target] = None

    def commit_turn(self) -> None:
        if self._current:
            self._history.append(self._current)
        self._current = None

    def undo(self) -> str:
        if not self._history:
            return "当前没有可撤销的改动。"
        snapshot = self._history.pop()
        for target, original in snapshot.items():
            if original is None:
                target.unlink(missing_ok=True)
            else:
                atomic_write_text(target, original)
        return f"已撤销最近一轮改动，恢复 {len(snapshot)} 个文件。"
