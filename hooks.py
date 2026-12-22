"""Hooks 生命周期钩子模块：支持 pre_tool（事前阻断）与 post_tool（事后自动检查/联动）。"""

import json
import os
from pathlib import Path
import subprocess
from typing import Any

DEFAULT_GLOBAL_HOOKS = Path.home() / ".my_coding_agent" / "hooks.json"
SECRET_ENV_KEYS = ("DEEPSEEK_API_KEY", "API_KEY", "OPENAI_API_KEY")
HOOK_TIMEOUT_SECONDS = 15


def _matches_tool(rule: dict[str, Any], tool_name: str) -> bool:
    tools = rule.get("tools")
    if not tools or "*" in tools:
        return True
    return tool_name in tools


def _run_hook_command(
    command: str,
    workspace: Path,
    payload: dict[str, Any],
) -> tuple[int, str]:
    """在工作区执行单个 hook 命令，通过 stdin JSON 与环境变量传递上下文，并屏蔽 API 密钥。"""
    env = os.environ.copy()
    for key in SECRET_ENV_KEYS:
        env.pop(key, None)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["HOOK_EVENT"] = str(payload.get("event", ""))
    env["HOOK_TOOL"] = str(payload.get("tool", ""))
    env["HOOK_ARGS"] = json.dumps(payload.get("args", {}), ensure_ascii=False)

    try:
        res = subprocess.run(
            command,
            shell=True,
            cwd=workspace,
            env=env,
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=HOOK_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return 124, f"Hook 执行超过 {HOOK_TIMEOUT_SECONDS} 秒已超时"
    except OSError as exc:
        return 1, f"Hook 启动失败: {exc}"

    output = ((res.stdout or "") + (res.stderr or "")).strip()
    return res.returncode, output


class HookManager:
    """加载全局与工作区 Hook 配置，并在工具调用前后自动触发。"""

    def __init__(self, workspace: Path) -> None:
        self.workspace = workspace.resolve()
        self.pre_rules: list[dict[str, Any]] = []
        self.post_rules: list[dict[str, Any]] = []

    def load(
        self,
        global_path: Path = DEFAULT_GLOBAL_HOOKS,
        workspace_path: Path | None = None,
    ) -> int:
        """合并加载全局 ~/.my_coding_agent/hooks.json 与工作区 .hooks.json，返回加载条数。"""
        ws_path = workspace_path or (self.workspace / ".hooks.json")
        self.pre_rules.clear()
        self.post_rules.clear()

        for cfg_path in (global_path, ws_path):
            if not cfg_path.is_file():
                continue
            try:
                data = json.loads(cfg_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                print(f"[Hooks] 读取 {cfg_path} 失败，已跳过: {exc}")
                continue
            for item in data.get("pre_tool", []):
                if isinstance(item, dict) and item.get("command"):
                    self.pre_rules.append(item)
            for item in data.get("post_tool", []):
                if isinstance(item, dict) and item.get("command"):
                    self.post_rules.append(item)
        return len(self.pre_rules) + len(self.post_rules)

    def run_pre(self, tool_name: str, args: dict[str, Any]) -> str | None:
        """执行 pre_tool 钩子：任一钩子返回非 0 退出码即阻断工具执行。"""
        payload = {"event": "pre_tool", "tool": tool_name, "args": args}
        for rule in self.pre_rules:
            if not _matches_tool(rule, tool_name):
                continue
            code, output = _run_hook_command(rule["command"], self.workspace, payload)
            if code != 0:
                reason = output or f"退出码 {code}"
                print(f"[Hook 阻断] pre_tool({tool_name}) -> {reason[:120]}")
                return f"Error: 被 pre_tool Hook 阻断（退出码 {code}）: {reason}"
        return None

    def run_post(self, tool_name: str, args: dict[str, Any], result: str) -> str:
        """执行 post_tool 钩子：收集所有输出并附在工具结果后返回给模型。"""
        payload = {"event": "post_tool", "tool": tool_name, "args": args, "result": result[:2000]}
        notes: list[str] = []
        for rule in self.post_rules:
            if not _matches_tool(rule, tool_name):
                continue
            code, output = _run_hook_command(rule["command"], self.workspace, payload)
            status = "通过" if code == 0 else f"失败(退出码 {code})"
            print(f"[Hook] post_tool({tool_name}) {status}")
            if output or code != 0:
                body = output or "（无输出）"
                notes.append(f"[post_tool Hook {status}: {rule['command']}]\n{body}")
        return ("\n\n" + "\n\n".join(notes)) if notes else ""
