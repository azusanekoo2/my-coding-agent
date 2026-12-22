"""极简本地示例 MCP Server（纯标准库 stdio JSON-RPC 2.0），用于测试与体验 MCP 协议。"""

from datetime import datetime
import json
import sys

TOOLS = [
    {
        "name": "get_time",
        "description": "返回当前本地日期和时间。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "word_count",
        "description": "统计一段文本的字符数和行数。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "要统计的文本内容。"}
            },
            "required": ["text"],
        },
    },
]


def handle_request(req: dict) -> dict | None:
    method = req.get("method")
    req_id = req.get("id")
    params = req.get("params") or {}

    if req_id is None:
        return None  # 通知消息不需要回复

    if method == "initialize":
        result = {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "demo-mcp-server", "version": "0.1.0"},
        }
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        if name == "get_time":
            text = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        elif name == "word_count":
            content = str(args.get("text", ""))
            lines = len(content.splitlines()) if content else 0
            text = f"字符数: {len(content)}, 行数: {lines}"
        else:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"未知工具: {name}"}}
        result = {"content": [{"type": "text", "text": text}]}
    else:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"不支持的方法: {method}"}}

    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def main() -> None:
    for stdio in (sys.stdin, sys.stdout):
        if hasattr(stdio, "reconfigure"):
            stdio.reconfigure(encoding="utf-8")
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        resp = handle_request(json.loads(line))
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
