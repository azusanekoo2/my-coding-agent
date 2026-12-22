"""hooks 模块自测脚本（临时，验证后应删除）。"""

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))

from hooks import HookManager  # noqa: E402

ws = Path(tempfile.mkdtemp())

# 钩子脚本 1：阻断写 secret.txt，其他放行
(ws / "pre_check.py").write_text(
    "import json, os, sys\n"
    "payload = json.loads(sys.stdin.read())\n"
    "args = payload.get('args', {})\n"
    "if args.get('path') == 'secret.txt':\n"
    "    print('禁止写入 secret.txt')\n"
    "    sys.exit(3)\n"
    "sys.exit(0)\n",
    encoding="utf-8",
)

# 钩子脚本 2：回显环境变量，验证事件上下文传递
(ws / "post_echo.py").write_text(
    "import os, sys, json\n"
    "payload = json.loads(sys.stdin.read())\n"
    "print('EVENT=%s TOOL=%s RESULT_LEN=%d' % (\n"
    "    os.environ['HOOK_EVENT'], os.environ['HOOK_TOOL'], len(payload.get('result', ''))))\n"
    "print('PY_THINKS_SECRET=%s' % ('API_KEY' in os.environ))\n"
    "sys.exit(0)\n",
    encoding="utf-8",
)

(ws / ".hooks.json").write_text(
    json.dumps(
        {
            "pre_tool": [{"tools": ["write_file"], "command": "python pre_check.py"}],
            "post_tool": [{"tools": ["*"], "command": "python post_echo.py"}],
        },
        ensure_ascii=False,
    ),
    encoding="utf-8",
)

m = HookManager(ws)
m.load()

print("=" * 50)
r = m.run_pre("write_file", {"path": "secret.txt"})
print("1) pre 阻断 secret.txt ->", "已阻断" if r else "未阻断", "|", r)

r = m.run_pre("write_file", {"path": "normal.txt"})
print("2) pre 放行 normal.txt ->", "放行" if r is None else f"误拦截: {r}")

r = m.run_pre("read_file", {"path": "secret.txt"})
print("3) pre 非匹配工具 read_file ->", "放行(规则未命中)" if r is None else "误拦截")

out = m.run_post("edit_file", {"path": "a.py"}, "x" * 3000)
print("4) post 输出 ->", out.replace("\n", " / "))

print("=" * 50)
# 5) 非法 JSON 配置应被跳过且不崩溃
(ws / ".hooks.json").write_text("{ bad json", encoding="utf-8")
m2 = HookManager(ws)
print("5) 损坏配置 load 条数 ->", m2.load(), "（应为 0）")

# 6) 超时保护：超时上限 15 秒，单独用 run_hook_timeout.py 验证，此处不重复等待
