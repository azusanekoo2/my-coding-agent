"""拓展 2：极简会话持久化（将历史 messages 存到工作区之外的 JSON 文件）。"""

import json
from pathlib import Path
import re

DEFAULT_SESSIONS_DIR = Path.home() / ".my_coding_agent" / "sessions"
VALID_NAME_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def session_path(name: str, base_dir: Path = DEFAULT_SESSIONS_DIR) -> Path:
    """校验会话名并返回对应的 JSON 文件路径，防止路径穿越。"""
    if not VALID_NAME_RE.match(name):
        raise ValueError("会话名只能包含字母、数字、下划线和连字符（例如 work-1）。")
    return base_dir / f"{name}.json"


def load_session(
    name: str,
    system_prompt: str,
    base_dir: Path = DEFAULT_SESSIONS_DIR,
) -> tuple[list[dict], bool]:
    """加载已有会话并刷新 messages[0]；若不存在则初始化新会话。

    返回 (messages, loaded_from_disk)。
    """
    path = session_path(name, base_dir)
    if path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list) and data:
            # 只有当系统提示词实际变化时才会改变前缀；未变化时与原内容完全一致，不破坏前缀缓存
            data[0] = {"role": "system", "content": system_prompt}
            return data, True
    return [{"role": "system", "content": system_prompt}], False


def save_session(
    name: str,
    messages: list[dict],
    base_dir: Path = DEFAULT_SESSIONS_DIR,
) -> Path:
    """将当前会话历史保存到磁盘。"""
    path = session_path(name, base_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(messages, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def clear_session(name: str, base_dir: Path = DEFAULT_SESSIONS_DIR) -> None:
    """删除磁盘上对应的会话文件。"""
    session_path(name, base_dir).unlink(missing_ok=True)
