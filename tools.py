"""阶段 3：支持代码搜索（search_text）与大文件分段读取（read_file）的工具层。"""

import difflib
import fnmatch
import os
from pathlib import Path
import re
import shutil
import subprocess

from safety import (
    UndoManager,
    atomic_write_text,
    check_dangerous_command,
    colorize_diff,
    confirm_action,
    is_sensitive_path,
    make_diff,
    safe_path,
)
from skills import load_skill_content

IGNORED_DIRS = {".git", "__pycache__", ".venv", "venv", "node_modules", ".pytest_cache"}
SECRET_ENV_KEYS = ("DEEPSEEK_API_KEY", "API_KEY", "OPENAI_API_KEY")
DEFAULT_READ_LINES = 200
MAX_READ_LINES = 400
MAX_SEARCH_MATCHES = 40
MAX_SUBDIR_NOTE_CHARS = 4_000


def _collect_subdir_notes(
    workspace: Path,
    target: Path,
    loaded_notes: set[Path] | None,
) -> str:
    """沿目标文件向上查找未加载过的子目录 AGENTS.md（不含根目录，已常驻 system）。"""
    if loaded_notes is None:
        return ""
    root = workspace.resolve()
    curr = target.parent.resolve()
    dirs: list[Path] = []
    while curr != root and curr.is_relative_to(root):
        dirs.append(curr)
        curr = curr.parent
    dirs.reverse()  # 从外层子目录到内层子目录

    sections: list[str] = []
    for folder in dirs:
        note_file = folder / "AGENTS.md"
        if not note_file.is_file() or note_file in loaded_notes:
            continue
        try:
            text = note_file.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        loaded_notes.add(note_file)
        if not text:
            continue
        if len(text) > MAX_SUBDIR_NOTE_CHARS:
            text = text[:MAX_SUBDIR_NOTE_CHARS] + "\n...（已截断）"
        rel = note_file.relative_to(root).as_posix()
        sections.append(f"[子目录规范: {rel}]\n{text}")
    return ("\n\n" + "\n\n".join(sections)) if sections else ""


def list_dir(workspace: Path, undo: UndoManager, path: str = ".") -> str:
    """列出指定目录下的文件和子目录（只读，自动放行）。"""
    target = safe_path(workspace, path)
    if not target.is_dir():
        return f"Error: 目录不存在 -> {path}"
    items = []
    for entry in sorted(target.iterdir(), key=lambda p: p.name):
        if entry.name in IGNORED_DIRS:
            continue
        suffix = "/" if entry.is_dir() else ""
        items.append(f"{entry.name}{suffix}")
    return "\n".join(items) if items else "（空目录）"


def read_file(
    workspace: Path,
    undo: UndoManager,
    path: str,
    start_line: int = 1,
    end_line: int | None = None,
    loaded_notes: set[Path] | None = None,
) -> str:
    """按行号区间读取 UTF-8 文本文件（只读，自动放行；首次触碰子目录时附带子目录 AGENTS.md）。"""
    if start_line < 1:
        return "Error: start_line 必须大于等于 1。"
    if end_line is None:
        end_line = start_line + DEFAULT_READ_LINES - 1
    if end_line < start_line:
        return "Error: end_line 不能小于 start_line。"
    capped = end_line - start_line + 1 > MAX_READ_LINES
    if capped:
        end_line = start_line + MAX_READ_LINES - 1

    target = safe_path(workspace, path)
    if not target.is_file():
        return f"Error: 文件不存在 -> {path}"

    lines = target.read_text(encoding="utf-8").splitlines()
    total = len(lines)
    if total == 0:
        return "（空文件）" + _collect_subdir_notes(workspace, target, loaded_notes)
    if start_line > total:
        return f"Error: start_line ({start_line}) 超过文件总行数 ({total})。"

    actual_end = min(end_line, total)
    chunk = lines[start_line - 1 : actual_end]
    body = "\n".join(f"{i}: {line}" for i, line in enumerate(chunk, start=start_line))
    if actual_end < total:
        cap_hint = f"（单次最多读取 {MAX_READ_LINES} 行）" if capped else ""
        body += (
            f"\n...（当前显示第 {start_line}-{actual_end} 行，共 {total} 行{cap_hint}，"
            f"可传 start_line={actual_end + 1} 续读）"
        )
    return body + _collect_subdir_notes(workspace, target, loaded_notes)


def _iter_searchable_files(root: Path):
    """递归遍历可搜索文件，自动跳过忽略目录与敏感密钥文件。"""
    if root.is_file():
        if not is_sensitive_path(root):
            yield root
        return
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIRS)
        for filename in sorted(filenames):
            file_path = Path(dirpath) / filename
            if not is_sensitive_path(file_path):
                yield file_path


def _search_with_rg(
    workspace_root: Path,
    target: Path,
    query: str,
    *,
    regex: bool,
    ignore_case: bool,
    glob: str | None,
) -> str | None:
    """优先调用 ripgrep (rg) 搜索；若系统未安装 rg 则返回 None 触发 Python 兜底。"""
    rg = shutil.which("rg")
    if not rg:
        return None

    rel_target = target.relative_to(workspace_root).as_posix() or "."
    cmd = [
        rg,
        "--line-number",
        "--no-heading",
        "--with-filename",
        "--color=never",
        "--glob", "!.env",
        "--glob", "!*.pem",
        "--glob", "!*.key",
    ]
    if not regex:
        cmd.append("--fixed-strings")
    if ignore_case:
        cmd.append("--ignore-case")
    if glob:
        cmd.extend(["--glob", glob])
    cmd.extend(["--", query, rel_target])

    try:
        res = subprocess.run(
            cmd,
            cwd=workspace_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None

    if res.returncode == 1:
        return "未找到匹配文本。"
    if res.returncode != 0:
        err = (res.stderr or res.stdout or "").strip()
        return f"Error: rg 搜索失败 -> {err}"

    matches: list[str] = []
    for raw_line in res.stdout.splitlines():
        # 统一把 Windows 反斜杠路径转成正斜杠，并过滤敏感文件（如 .env.local）
        parts = raw_line.split(":", 2)
        if len(parts) == 3:
            file_part, line_no, text_part = parts
            norm_file = file_part.replace("\\", "/")
            if is_sensitive_path(Path(norm_file)):
                continue
            matches.append(f"{norm_file}:{line_no}: {text_part.strip()[:200]}")
        else:
            matches.append(raw_line[:240])
        if len(matches) >= MAX_SEARCH_MATCHES:
            matches.append(f"...（已达到 {MAX_SEARCH_MATCHES} 条上限，请缩小 path 或更精确的 query）")
            break
    return "\n".join(matches) if matches else "未找到匹配文本。"


def search_text(
    workspace: Path,
    undo: UndoManager,
    query: str,
    path: str = ".",
    regex: bool = False,
    ignore_case: bool = False,
    glob: str | None = None,
) -> str:
    """在指定文件或目录内搜索文本（优先 rg，无 rg 时自动回退纯 Python 正则搜索）。"""
    if not query:
        return "Error: query 不能为空。"
    target = safe_path(workspace, path)
    if not target.exists():
        return f"Error: 路径不存在 -> {path}"

    workspace_root = workspace.resolve()
    rg_result = _search_with_rg(
        workspace_root, target, query, regex=regex, ignore_case=ignore_case, glob=glob
    )
    if rg_result is not None:
        return rg_result

    flags = re.IGNORECASE if ignore_case else 0
    try:
        pattern = re.compile(query if regex else re.escape(query), flags)
    except re.error as exc:
        return f"Error: 无效的正则表达式 -> {exc}"

    matches = []
    for file_path in _iter_searchable_files(target):
        if glob and not fnmatch.fnmatch(file_path.name, glob):
            continue
        try:
            text = file_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        rel = file_path.relative_to(workspace_root).as_posix()
        for line_no, line in enumerate(text.splitlines(), start=1):
            if pattern.search(line):
                snippet = line.strip()[:200]
                matches.append(f"{rel}:{line_no}: {snippet}")
                if len(matches) >= MAX_SEARCH_MATCHES:
                    matches.append(f"...（已达到 {MAX_SEARCH_MATCHES} 条上限，请缩小 path 或更精确的 query）")
                    return "\n".join(matches)
    return "\n".join(matches) if matches else "未找到匹配文本。"


def _request_approval(
    reviewer,
    title: str,
    plain_detail: str,
    *,
    display_detail: str | None = None,
) -> tuple[bool, str]:
    """统一审批入口：有审核官时走三层权限漏斗，否则直接走人工确认。"""
    if reviewer is not None:
        return reviewer.approve(title, plain_detail, display_detail=display_detail)
    shown = display_detail if display_detail is not None else plain_detail
    if confirm_action(title, shown):
        return True, ""
    return False, "用户拒绝了本次操作。"


def write_file(
    workspace: Path,
    undo: UndoManager,
    path: str,
    content: str,
    reviewer=None,
) -> str:
    """新建或整文件覆盖写入 UTF-8 文本文件（需审核/确认，原子写入）。"""
    target = safe_path(workspace, path)
    old_content = target.read_text(encoding="utf-8") if target.is_file() else ""
    plain_diff = make_diff(path, old_content, content)
    action = "覆盖文件" if target.exists() else "新建文件"

    approved, reason = _request_approval(
        reviewer,
        f"{action}: {path}",
        plain_diff,
        display_detail=colorize_diff(plain_diff),
    )
    if not approved:
        return f"{reason} 文件未写入。"

    undo.record(target)
    atomic_write_text(target, content)
    return f"已写入文件: {path}（{len(content)} 字符）"


def _find_closest_line_hint(content: str, old_text: str) -> str:
    """在精确匹配失败时，查找与 old_text 首行最接近的行号，帮助模型快速修正。"""
    first_line = next((line.strip() for line in old_text.splitlines() if line.strip()), "")
    if not first_line:
        return ""
    lines = content.splitlines()
    stripped_lines = [line.strip() for line in lines]
    matches = difflib.get_close_matches(first_line, stripped_lines, n=1, cutoff=0.5)
    if not matches:
        return ""
    line_no = stripped_lines.index(matches[0]) + 1
    return f"（第 {line_no} 行附近最接近：{lines[line_no - 1].strip()[:80]}）"


def edit_file(
    workspace: Path,
    undo: UndoManager,
    path: str,
    old_text: str | None = None,
    new_text: str | None = None,
    edits: list[dict[str, str]] | None = None,
    reviewer=None,
    loaded_notes: set[Path] | None = None,
) -> str:
    """支持单处或批量精确替换（保留原 CRLF/LF、失败提示近似行号、审核/确认、原子写入）。"""
    target = safe_path(workspace, path)
    if not target.is_file():
        return f"Error: 文件不存在 -> {path}"

    if edits is not None:
        if not isinstance(edits, list) or not edits:
            return "Error: edits 必须是非空列表，每项包含 old_text 和 new_text。"
        ops = edits
    elif old_text is not None and new_text is not None:
        ops = [{"old_text": old_text, "new_text": new_text}]
    else:
        return "Error: 请提供 old_text + new_text，或提供 edits 列表。"

    with target.open("r", encoding="utf-8", newline="") as f:
        raw_content = f.read()
    use_crlf = "\r\n" in raw_content
    normalized = raw_content.replace("\r\n", "\n")

    # 统一在 LF 空间做原子校验与依次替换，任意一处失败则整批不写入
    updated = normalized
    errors: list[str] = []
    for idx, op in enumerate(ops, start=1):
        old_part = str(op.get("old_text", "")).replace("\r\n", "\n")
        new_part = str(op.get("new_text", "")).replace("\r\n", "\n")
        count = updated.count(old_part) if old_part else 0
        if not old_part or count == 0:
            hint = _find_closest_line_hint(updated, old_part)
            errors.append(f"第 {idx} 处未找到精确匹配{hint}，请检查原文缩进与空行。")
        elif count > 1:
            errors.append(f"第 {idx} 处 old_text 出现了 {count} 次，请补充更多上下文确保唯一。")
        else:
            updated = updated.replace(old_part, new_part, 1)

    if errors:
        return "Error: 修改未执行：\n" + "\n".join(errors)

    plain_diff = make_diff(path, normalized, updated)
    approved, reason = _request_approval(
        reviewer,
        f"修改文件: {path}（共 {len(ops)} 处）",
        plain_diff,
        display_detail=colorize_diff(plain_diff),
    )
    if not approved:
        return f"{reason} 文件未修改。"

    final_content = updated.replace("\n", "\r\n") if use_crlf else updated
    undo.record(target)
    atomic_write_text(target, final_content)
    return f"已成功修改文件: {path}（共 {len(ops)} 处）" + _collect_subdir_notes(
        workspace, target, loaded_notes
    )


def run_command(
    workspace: Path,
    undo: UndoManager,
    command: str,
    reviewer=None,
    sandbox=None,
) -> str:
    """在工作区执行命令（高危硬拦截 -> 真沙箱内免审放行 / 无沙箱走审核确认 -> 屏蔽密钥环境变量）。"""
    danger = check_dangerous_command(command)
    if danger:
        return f"Error: 已硬拦截高危命令（{danger}）。如确需执行，请由用户在终端手动运行。"

    use_sandbox = sandbox is not None and sandbox.active
    if use_sandbox:
        print(f"[沙箱:{sandbox.backend}] 自动放行命令: {command}")
    else:
        detail = f"目录: {workspace}\n命令: {command}"
        approved, reason = _request_approval(reviewer, "执行命令", detail)
        if not approved:
            return f"{reason} 命令未执行。"

    env = os.environ.copy()
    for key in SECRET_ENV_KEYS:
        env.pop(key, None)

    try:
        if use_sandbox:
            result = sandbox.run(workspace, command, env=env, timeout=30)
        else:
            result = subprocess.run(
                command,
                shell=True,
                cwd=workspace,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
    except subprocess.TimeoutExpired:
        return "Error: 命令执行超过 30 秒，已终止。"

    output = (result.stdout or "") + (result.stderr or "")
    output = output.strip() or "（无输出）"
    return f"退出码: {result.returncode}\n{output}"


def _run_git_readonly(workspace: Path, git_args: list[str]) -> str:
    """用参数列表（非 shell=True）安全执行只读 git 命令。"""
    try:
        result = subprocess.run(
            ["git", *git_args],
            cwd=workspace,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
    except FileNotFoundError:
        return "Error: 未检测到 git 命令。"
    except subprocess.TimeoutExpired:
        return "Error: git 命令执行超时。"

    if result.returncode != 0:
        err = (result.stderr or result.stdout or "").strip()
        return f"Error: git 命令失败 -> {err}"
    return (result.stdout or "").strip()


def git_status(workspace: Path, undo: UndoManager) -> str:
    """查看当前工作区的 git 分支与变更文件状态（只读，免确认）。"""
    out = _run_git_readonly(workspace, ["status", "--short", "--branch"])
    return out or "（工作区干净）"


def git_diff(
    workspace: Path,
    undo: UndoManager,
    path: str | None = None,
    staged: bool = False,
) -> str:
    """查看当前工作区或暂存区的 git diff（只读，免确认）。"""
    args = ["diff"]
    if staged:
        args.append("--staged")
    if path:
        target = safe_path(workspace, path)
        rel = target.relative_to(workspace.resolve()).as_posix()
        args.extend(["--", rel])
    out = _run_git_readonly(workspace, args)
    return out or "（无未提交改动）"


def load_skill(workspace: Path, undo: UndoManager, name: str) -> str:
    """按需加载指定技能的 SKILL.md 完整说明（只读，自动放行）。"""
    return load_skill_content(workspace, name)


READ_ONLY_TOOLS = {"list_dir", "read_file", "search_text", "load_skill", "git_status", "git_diff"}

TOOL_FUNCS = {
    "list_dir": list_dir,
    "read_file": read_file,
    "search_text": search_text,
    "load_skill": load_skill,
    "git_status": git_status,
    "git_diff": git_diff,
    "write_file": write_file,
    "edit_file": edit_file,
    "run_command": run_command,
}

SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "列出工作区内指定目录的文件和子目录。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "相对路径，默认 '.' 表示根目录。"}
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "按行号区间读取文本文件（带行号），默认一次最多读 200 行。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "文件相对路径。"},
                    "start_line": {"type": "integer", "description": "起始行号（从 1 开始），默认 1。"},
                    "end_line": {"type": "integer", "description": "结束行号（包含），留空默认读 200 行。"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_text",
            "description": "在工作区搜索代码（优先 ripgrep），支持正则、忽略大小写和文件名过滤，返回 相对路径:行号: 匹配行。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "要搜索的文本或正则表达式。"},
                    "path": {"type": "string", "description": "搜索范围相对路径，默认 '.'。"},
                    "regex": {"type": "boolean", "description": "是否按正则表达式匹配，默认 false。"},
                    "ignore_case": {"type": "boolean", "description": "是否忽略大小写，默认 false。"},
                    "glob": {"type": "string", "description": "可选，文件名过滤模式（例如 '*.py'）。"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "load_skill",
            "description": "按技能名称按需加载对应的 SKILL.md 完整操作指南。",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "技能名称（见系统提示词中的可用技能列表）。"}
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "git_status",
            "description": "查看工作区当前的 Git 分支与变更文件状态（只读，免确认）。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "git_diff",
            "description": "查看工作区未提交的 Git 差异（只读，免确认）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "可选，只看指定相对路径的差异。"},
                    "staged": {"type": "boolean", "description": "为 true 时查看已暂存（--staged）的差异，默认 false。"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "新建文件，或整文件覆盖写入内容。修改已有小段代码优先用 edit_file。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "文件相对路径。"},
                    "content": {"type": "string", "description": "完整文件内容。"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": (
                "在已有文件中做精确替换（保留原换行符、合并 Diff 确认）。"
                "单处修改传 old_text 与 new_text；同一文件改多处优先传 edits 列表。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "文件相对路径。"},
                    "old_text": {"type": "string", "description": "单处修改时，文件中原样存在的旧代码片段。"},
                    "new_text": {"type": "string", "description": "单处修改时，替换后的新代码片段。"},
                    "edits": {
                        "type": "array",
                        "description": "同一文件批量修改多处时的替换列表。",
                        "items": {
                            "type": "object",
                            "properties": {
                                "old_text": {"type": "string"},
                                "new_text": {"type": "string"},
                            },
                            "required": ["old_text", "new_text"],
                        },
                    },
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": "在工作区目录下执行终端命令（例如运行单元测试）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "要执行的命令。"}
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delegate",
            "description": (
                "派发一个拥有独立上下文的只读子 Agent 去调研代码、搜索定义或阅读多个文件，"
                "最终只返回精炼结论，避免污染主对话上下文。多个互不依赖的调研任务可一次并行派发。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "task": {"type": "string", "description": "交给子 Agent 的具体调研任务说明。"}
                },
                "required": ["task"],
            },
        },
    },
]


def get_schemas(
    allowed: set[str] | None = None,
    extra_schemas: list[dict] | None = None,
) -> list[dict]:
    """按白名单筛选工具 Schema；只读白名单模式不会包含外部 MCP 工具。"""
    if allowed is None:
        return SCHEMAS + (extra_schemas or [])
    return [s for s in SCHEMAS if s["function"]["name"] in allowed]


REVIEWED_TOOLS = {"write_file", "edit_file", "run_command"}
SUBDIR_NOTE_TOOLS = {"read_file", "edit_file"}


def execute(
    name: str,
    args: dict,
    workspace: Path,
    undo: UndoManager,
    allowed: set[str] | None = None,
    reviewer=None,
    loaded_notes: set[Path] | None = None,
    sandbox=None,
) -> str:
    """统一执行工具：所有异常（含路径越界与只读拦截）都转成 Error 字符串返回给模型。"""
    if allowed is not None and name not in allowed:
        return f"Error: 当前为只读计划模式，禁止调用工具 -> {name}"
    func = TOOL_FUNCS.get(name)
    if func is None:
        return f"Error: 未知工具 -> {name}"
    try:
        extra: dict = {}
        if name in REVIEWED_TOOLS:
            extra["reviewer"] = reviewer
        if name in SUBDIR_NOTE_TOOLS:
            extra["loaded_notes"] = loaded_notes
        if name == "run_command":
            extra["sandbox"] = sandbox
        return func(workspace, undo, **extra, **args)
    except Exception as exc:
        return f"Error: 工具 {name} 执行失败 -> {exc}"
