"""拓展 3：纯标准库实现的极简 stdio MCP 客户端（JSON-RPC 2.0）。"""

import json
import os
from pathlib import Path
import subprocess
from typing import Any

from safety import confirm_action

DEFAULT_MCP_CONFIG = Path.home() / ".my_coding_agent" / "mcp.json"


class MCPServerClient:
    """管理单个基于 stdio（标准输入输出）通信的 MCP 子进程服务器。"""

    def __init__(self, name: str, command: str, args: list[str] | None = None):
        self.name = name
        self.command = command
        self.args = args or []
        self._proc: subprocess.Popen[str] | None = None
        self._next_id = 1

    def start(self) -> None:
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        self._proc = subprocess.Popen(
            [self.command, *self.args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        # 1. MCP 握手：initialize
        self._request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "my-coding-agent", "version": "0.1.0"},
            },
        )
        # 2. 发送初始化完成通知（notification 无 id，不等待响应）
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _send(self, payload: dict[str, Any]) -> None:
        if self._proc is None or self._proc.stdin is None:
            raise RuntimeError(f"MCP 服务 {self.name} 未启动")
        self._proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self._proc.stdin.flush()

    def _request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if self._proc is None or self._proc.stdout is None:
            raise RuntimeError(f"MCP 服务 {self.name} 未启动")
        req_id = self._next_id
        self._next_id += 1
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            payload["params"] = params
        self._send(payload)

        while True:
            line = self._proc.stdout.readline()
            if not line:
                err = self._proc.stderr.read().strip() if self._proc.stderr else ""
                raise RuntimeError(f"MCP 服务 {self.name} 意外退出: {err}")
            line = line.strip()
            if not line:
                continue
            resp = json.loads(line)
            if resp.get("id") != req_id:
                continue  # 忽略服务端主动推送的通知消息
            if "error" in resp:
                raise RuntimeError(f"MCP 错误: {resp['error']}")
            return resp.get("result", {})

    def list_tools(self) -> list[dict[str, Any]]:
        result = self._request("tools/list", {})
        return result.get("tools", [])

    def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> str:
        result = self._request("tools/call", {"name": tool_name, "arguments": arguments})
        blocks = result.get("content", [])
        texts = [b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"]
        return "\n".join(texts) if texts else json.dumps(result, ensure_ascii=False)

    def close(self) -> None:
        if self._proc is None:
            return
        try:
            if self._proc.stdin:
                self._proc.stdin.close()
            self._proc.terminate()
            self._proc.wait(timeout=3)
        except Exception:
            self._proc.kill()
        finally:
            self._proc = None


class MCPManager:
    """加载 mcp.json，发现所有外部工具，并在调用前强制人工确认。"""

    def __init__(self) -> None:
        self._servers: dict[str, MCPServerClient] = {}
        # full_name ("mcp_<server>__<tool>") -> (server_name, raw_tool_name)
        self._tool_map: dict[str, tuple[str, str]] = {}
        self._schemas: list[dict[str, Any]] = []

    def load_config(self, config_path: Path = DEFAULT_MCP_CONFIG) -> list[str]:
        """读取 mcp.json 并启动已配置的服务器，返回加载成功的工具名列表。"""
        if not config_path.is_file():
            return []
        data = json.loads(config_path.read_text(encoding="utf-8"))
        servers_cfg = data.get("mcpServers", {})
        loaded_tools: list[str] = []

        for server_name, cfg in servers_cfg.items():
            command = cfg.get("command")
            args = cfg.get("args", [])
            if not command:
                continue
            client = MCPServerClient(server_name, command, args)
            try:
                client.start()
                tools = client.list_tools()
            except Exception as exc:
                print(f"[MCP] 启动 {server_name} 失败，已跳过: {exc}")
                client.close()
                continue

            self._servers[server_name] = client
            for tool in tools:
                raw_name = tool["name"]
                full_name = f"mcp_{server_name}__{raw_name}"
                self._tool_map[full_name] = (server_name, raw_name)
                self._schemas.append(
                    {
                        "type": "function",
                        "function": {
                            "name": full_name,
                            "description": f"[MCP:{server_name}] {tool.get('description', '')}",
                            "parameters": tool.get(
                                "inputSchema", {"type": "object", "properties": {}}
                            ),
                        },
                    }
                )
                loaded_tools.append(full_name)
        return loaded_tools

    def has_tool(self, full_name: str) -> bool:
        return full_name in self._tool_map

    def get_schemas(self) -> list[dict[str, Any]]:
        return list(self._schemas)

    def call_tool(self, full_name: str, args: dict[str, Any]) -> str:
        if full_name not in self._tool_map:
            return f"Error: 未知 MCP 工具 -> {full_name}"
        detail = json.dumps(args, ensure_ascii=False, indent=2)
        if not confirm_action(f"调用外部 MCP 工具: {full_name}", detail):
            return "用户拒绝了本次 MCP 工具调用。"
        server_name, raw_name = self._tool_map[full_name]
        try:
            return self._servers[server_name].call_tool(raw_name, args)
        except Exception as exc:
            return f"Error: MCP 工具 {full_name} 执行失败 -> {exc}"

    def close_all(self) -> None:
        for client in self._servers.values():
            client.close()
        self._servers.clear()
        self._tool_map.clear()
        self._schemas.clear()
