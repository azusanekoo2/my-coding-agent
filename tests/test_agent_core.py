"""阶段 4：核心模块本地单元测试（零 API 费用，秒级运行）。"""

from pathlib import Path
import pytest

from agent import build_system_prompt
from context import PRUNED_PLACEHOLDER, prune_old_tool_results, truncate_output
from safety import UndoManager, safe_path
from tools import MAX_READ_LINES, READ_ONLY_TOOLS, execute, get_schemas, read_file, search_text


def test_safe_path_blocks_traversal(tmp_path: Path):
    inside = safe_path(tmp_path, "a/b.py")
    assert inside == (tmp_path / "a/b.py").resolve()

    with pytest.raises(ValueError, match="路径越界"):
        safe_path(tmp_path, "../../outside.py")


def test_undo_restores_modified_and_deletes_created(tmp_path: Path):
    existing = tmp_path / "app.py"
    existing.write_text("v1", encoding="utf-8")
    created = tmp_path / "new.py"

    undo = UndoManager()
    undo.begin_turn()
    # 同一轮连续改两次，只应保留最初的 v1
    undo.record(existing)
    existing.write_text("v2", encoding="utf-8")
    undo.record(existing)
    existing.write_text("v3", encoding="utf-8")
    # 新建文件
    undo.record(created)
    created.write_text("hello", encoding="utf-8")
    undo.commit_turn()

    msg = undo.undo()
    assert "恢复 2 个文件" in msg
    assert existing.read_text(encoding="utf-8") == "v1"
    assert not created.exists()


def test_read_file_pagination_and_cap_notice(tmp_path: Path):
    big = tmp_path / "big.txt"
    big.write_text("\n".join(f"line-{i}" for i in range(1, 501)), encoding="utf-8")

    undo = UndoManager()
    out = read_file(tmp_path, undo, "big.txt", start_line=1, end_line=500)
    assert "1: line-1" in out
    assert f"{MAX_READ_LINES}: line-{MAX_READ_LINES}" in out
    assert f"单次最多读取 {MAX_READ_LINES} 行" in out
    assert f"start_line={MAX_READ_LINES + 1}" in out


def test_search_text_finds_matches_and_ignores_venv(tmp_path: Path):
    (tmp_path / "main.py").write_text("def hello():\n    return 'world'\n", encoding="utf-8")
    venv_dir = tmp_path / ".venv"
    venv_dir.mkdir()
    (venv_dir / "ignored.py").write_text("def hello(): pass\n", encoding="utf-8")

    undo = UndoManager()
    res = search_text(tmp_path, undo, "hello")
    assert "main.py:1: def hello():" in res
    assert "ignored.py" not in res


def test_readonly_plan_mode_blocks_write(tmp_path: Path):
    schemas = get_schemas(READ_ONLY_TOOLS)
    names = {s["function"]["name"] for s in schemas}
    assert names == READ_ONLY_TOOLS

    undo = UndoManager()
    res = execute("edit_file", {"path": "a.py", "old_text": "1", "new_text": "2"}, tmp_path, undo, allowed=READ_ONLY_TOOLS)
    assert "只读计划模式" in res


def test_prune_old_tool_results_keeps_protocol_intact():
    messages = [{"role": "system", "content": "sys"}]
    for i in range(1, 6):
        messages.append({"role": "user", "content": f"q{i}"})
        messages.append({"role": "assistant", "tool_calls": [{"id": f"call_{i}"}]})
        messages.append({"role": "tool", "tool_call_id": f"call_{i}", "content": f"big_output_{i}"})
        messages.append({"role": "assistant", "content": f"a{i}"})

    pruned = prune_old_tool_results(messages, keep_recent_turns=2)
    assert pruned == 3

    tool_msgs = [m for m in messages if m["role"] == "tool"]
    assert len(tool_msgs) == 5  # 消息条数不能变，保证 tool_call_id 配对不断裂
    assert tool_msgs[0]["content"] == PRUNED_PLACEHOLDER
    assert tool_msgs[2]["content"] == PRUNED_PLACEHOLDER
    assert tool_msgs[3]["content"] == "big_output_4"
    assert tool_msgs[4]["content"] == "big_output_5"


def test_truncate_output():
    assert truncate_output("abc", max_chars=10) == "abc"
    cut = truncate_output("0123456789", max_chars=4)
    assert cut.startswith("0123")
    assert "已截断后 6 字符" in cut


def test_build_system_prompt_loads_agents_md(tmp_path: Path):
    base = build_system_prompt(tmp_path)
    assert "AGENTS.md" not in base
    assert "运行环境：OS=" in base
    (tmp_path / "AGENTS.md").write_text("所有函数必须写中文注释。", encoding="utf-8")
    prompt = build_system_prompt(tmp_path)
    assert "所有函数必须写中文注释。" in prompt


# --- 拓展 1：只读子 Agent（并行 delegate + 禁止嵌套）测试 ---

class _FakeFunction:
    def __init__(self, name: str, arguments: str):
        self.name = name
        self.arguments = arguments


class _FakeToolCall:
    def __init__(self, call_id: str, name: str, arguments: str):
        self.id = call_id
        self.function = _FakeFunction(name, arguments)


class _FakeMessage:
    def __init__(self, content: str = "", tool_calls: list | None = None):
        self.content = content
        self.tool_calls = tool_calls

    def model_dump(self, exclude_none: bool = True) -> dict:
        data: dict = {"role": "assistant", "content": self.content}
        if self.tool_calls:
            data["tool_calls"] = [
                {
                    "id": c.id,
                    "type": "function",
                    "function": {"name": c.function.name, "arguments": c.function.arguments},
                }
                for c in self.tool_calls
            ]
        return data


class _FakeResponse:
    def __init__(self, msg: _FakeMessage):
        self.choices = [type("Choice", (), {"message": msg})()]
        self.usage = None


def test_delegate_runs_in_parallel_and_forbids_nesting(tmp_path: Path):
    import json
    from agent import run_turn

    (tmp_path / "a.py").write_text("VALUE = 1\n", encoding="utf-8")
    seen_subagent_tool_names: list[set[str]] = []

    class _FakeCompletions:
        def create(self, *, model, messages, tools):
            tool_names = {t["function"]["name"] for t in tools}
            # 子 Agent 的请求：system prompt 里包含“只读代码调研子 Agent”
            if "只读代码调研子 Agent" in messages[0]["content"]:
                seen_subagent_tool_names.append(tool_names)
                return _FakeResponse(_FakeMessage(content=f"调研结论：{messages[1]['content']}"))

            # 主 Agent 第 1 步：并行派发 2 个 delegate
            if len(messages) == 2:
                return _FakeResponse(
                    _FakeMessage(
                        tool_calls=[
                            _FakeToolCall("c1", "delegate", json.dumps({"task": "查模块A"})),
                            _FakeToolCall("c2", "delegate", json.dumps({"task": "查模块B"})),
                        ]
                    )
                )
            # 主 Agent 第 2 步：汇总两个子 Agent 的结论
            return _FakeResponse(_FakeMessage(content="主 Agent 已汇总两个子 Agent 报告"))

    fake_client = type("FakeClient", (), {
        "chat": type("Chat", (), {"completions": _FakeCompletions()})()
    })()

    messages = [{"role": "system", "content": "main"}, {"role": "user", "content": "同时调研 A 和 B"}]
    reply = run_turn(fake_client, messages, tmp_path, UndoManager())

    assert reply == "主 Agent 已汇总两个子 Agent 报告"
    assert len(seen_subagent_tool_names) == 2
    for names in seen_subagent_tool_names:
        assert names == READ_ONLY_TOOLS
        assert "delegate" not in names
        assert "edit_file" not in names

    tool_contents = [m["content"] for m in messages if m.get("role") == "tool"]
    assert tool_contents == ["调研结论：查模块A", "调研结论：查模块B"]


# --- 拓展 2：会话持久化测试 ---

def test_session_save_load_refreshes_system_prompt(tmp_path: Path):
    from session import clear_session, load_session, save_session

    msgs, loaded = load_session("work-1", "sys-v1", base_dir=tmp_path)
    assert not loaded
    assert msgs == [{"role": "system", "content": "sys-v1"}]

    msgs.append({"role": "user", "content": "记住暗号 9527"})
    msgs.append({"role": "assistant", "content": "好的，已记住 9527。"})
    save_session("work-1", msgs, base_dir=tmp_path)

    restored, loaded2 = load_session("work-1", "sys-v2", base_dir=tmp_path)
    assert loaded2
    assert restored[0]["content"] == "sys-v2"
    assert restored[1]["content"] == "记住暗号 9527"

    clear_session("work-1", base_dir=tmp_path)
    _, loaded3 = load_session("work-1", "sys-v2", base_dir=tmp_path)
    assert not loaded3


def test_session_name_blocks_path_traversal(tmp_path: Path):
    from session import session_path

    with pytest.raises(ValueError, match="会话名只能包含"):
        session_path("../evil", base_dir=tmp_path)


def test_prune_only_triggers_above_token_threshold(tmp_path: Path):
    from agent import run_turn
    from context import PRUNE_TOKEN_THRESHOLD

    def _make_history():
        msgs = [{"role": "system", "content": "sys"}]
        for i in range(1, 6):
            msgs.append({"role": "user", "content": f"q{i}"})
            msgs.append({"role": "assistant", "tool_calls": [{"id": f"c{i}"}]})
            msgs.append({"role": "tool", "tool_call_id": f"c{i}", "content": f"out_{i}"})
            msgs.append({"role": "assistant", "content": f"a{i}"})
        msgs.append({"role": "user", "content": "q6"})
        return msgs

    class _SimpleCompletions:
        def create(self, *, model, messages, tools):
            return _FakeResponse(_FakeMessage(content="ok"))

    fake_client = type("FakeClient", (), {
        "chat": type("Chat", (), {"completions": _SimpleCompletions()})()
    })()

    # 1. 低于阈值：不清理旧工具结果，保护前缀缓存
    msgs_low = _make_history()
    run_turn(fake_client, msgs_low, tmp_path, UndoManager(), token_state={"prompt_tokens": 1000})
    assert msgs_low[3]["content"] == "out_1"

    # 2. 达到阈值：触发清理
    msgs_high = _make_history()
    run_turn(
        fake_client, msgs_high, tmp_path, UndoManager(),
        token_state={"prompt_tokens": PRUNE_TOKEN_THRESHOLD},
    )
    assert msgs_high[3]["content"] == PRUNED_PLACEHOLDER


# --- 拓展 3：MCP stdio 客户端集成测试 ---

def test_mcp_stdio_handshake_confirm_and_readonly_block(tmp_path: Path, monkeypatch):
    import json
    import sys
    from mcp_client import MCPManager

    server_script = Path(__file__).resolve().parent.parent / "demo_mcp_server.py"
    cfg_path = tmp_path / "mcp.json"
    cfg_path.write_text(
        json.dumps(
            {"mcpServers": {"demo": {"command": sys.executable, "args": [str(server_script)]}}}
        ),
        encoding="utf-8",
    )

    mcp = MCPManager()
    try:
        loaded = mcp.load_config(cfg_path)
        assert "mcp_demo__word_count" in loaded
        assert "mcp_demo__get_time" in loaded

        # 只读模式下不暴露任何 MCP 工具
        readonly_names = {
            s["function"]["name"]
            for s in get_schemas(READ_ONLY_TOOLS, extra_schemas=mcp.get_schemas())
        }
        assert "mcp_demo__word_count" not in readonly_names

        # 用户拒绝确认时不执行
        monkeypatch.setattr("mcp_client.confirm_action", lambda title, detail: False)
        denied = mcp.call_tool("mcp_demo__word_count", {"text": "hello\nworld"})
        assert "拒绝" in denied

        # 用户同意确认时真实调用 demo_mcp_server.py
        monkeypatch.setattr("mcp_client.confirm_action", lambda title, detail: True)
        res = mcp.call_tool("mcp_demo__word_count", {"text": "hello\nworld"})
        assert "字符数: 11" in res
        assert "行数: 2" in res
    finally:
        mcp.close_all()


def test_load_dotenv_sets_missing_vars_without_overriding(tmp_path: Path, monkeypatch):
    import os
    from agent import load_dotenv

    env_file = tmp_path / ".env"
    env_file.write_text(
        '# 注释行\nTEST_DOTENV_NEW="sk-from-file"\nTEST_DOTENV_EXIST=file-val\n',
        encoding="utf-8",
    )
    monkeypatch.delenv("TEST_DOTENV_NEW", raising=False)
    monkeypatch.setenv("TEST_DOTENV_EXIST", "shell-val")

    load_dotenv(env_file)
    assert os.environ["TEST_DOTENV_NEW"] == "sk-from-file"
    assert os.environ["TEST_DOTENV_EXIST"] == "shell-val"


def test_colorize_diff_adds_ansi_codes():
    from safety import ANSI_CYAN, ANSI_GREEN, ANSI_RED, colorize_diff, make_diff

    diff = make_diff("demo.py", "a = 1\nb = 2\n", "a = 1\nb = 3\n")
    colored = colorize_diff(diff)
    assert ANSI_CYAN in colored
    assert f"{ANSI_RED}-b = 2" in colored
    assert f"{ANSI_GREEN}+b = 3" in colored


def test_streaming_reassembles_text_and_tool_calls(tmp_path: Path):
    from types import SimpleNamespace
    from agent import run_turn

    (tmp_path / "note.txt").write_text("hello stream", encoding="utf-8")

    def _chunk(content=None, tool_calls=None, usage=None):
        delta = SimpleNamespace(content=content, tool_calls=tool_calls)
        return SimpleNamespace(
            choices=[SimpleNamespace(delta=delta)] if (content or tool_calls) else [],
            usage=usage,
        )

    step = {"n": 0}

    class _StreamCompletions:
        def create(self, *, model, messages, tools, stream=False, stream_options=None):
            assert stream is True
            step["n"] += 1
            if step["n"] == 1:
                # 模拟分片返回的 tool_calls 参数
                return iter([
                    _chunk(tool_calls=[SimpleNamespace(
                        index=0, id="call_1",
                        function=SimpleNamespace(name="read_", arguments='{"path":'),
                    )]),
                    _chunk(tool_calls=[SimpleNamespace(
                        index=0, id=None,
                        function=SimpleNamespace(name="file", arguments=' "note.txt"}'),
                    )]),
                    _chunk(usage=SimpleNamespace(prompt_tokens=100, completion_tokens=20)),
                ])
            return iter([
                _chunk(content="文件内容是："),
                _chunk(content="hello stream"),
                _chunk(usage=SimpleNamespace(prompt_tokens=150, completion_tokens=10)),
            ])

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=_StreamCompletions()))
    messages = [{"role": "system", "content": "sys"}, {"role": "user", "content": "读 note.txt"}]
    token_state = {"prompt_tokens": 0}

    reply = run_turn(
        fake_client, messages, tmp_path, UndoManager(),
        token_state=token_state, stream=True,
    )
    assert reply == "文件内容是：hello stream"
    assert token_state["prompt_tokens"] == 150
    assert any(m.get("role") == "tool" and "hello stream" in m["content"] for m in messages)


def test_compact_messages_keeps_system_and_recent_turns():
    from types import SimpleNamespace
    from context import compact_messages

    messages = [{"role": "system", "content": "sys"}]
    for i in range(1, 5):
        messages.append({"role": "user", "content": f"q{i}"})
        messages.append({"role": "assistant", "content": f"a{i}"})

    class _SummaryCompletions:
        def create(self, *, model, messages):
            return _FakeResponse(_FakeMessage(content="摘要：完成了 q1 和 q2"))

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=_SummaryCompletions()))
    new_msgs, did_compact = compact_messages(fake_client, "deepseek-chat", messages, keep_recent_turns=2)

    assert did_compact is True
    assert new_msgs[0]["content"] == "sys"
    assert "摘要：完成了 q1 和 q2" in new_msgs[1]["content"]
    # 保留最近 2 轮（q3/a3, q4/a4）
    kept_users = [m["content"] for m in new_msgs[3:] if m["role"] == "user"]
    assert kept_users == ["q3", "q4"]


def test_run_turn_auto_compacts_above_hard_threshold(tmp_path: Path):
    from types import SimpleNamespace
    from agent import run_turn
    from context import COMPACT_TOKEN_THRESHOLD

    messages = [{"role": "system", "content": "sys"}]
    for i in range(1, 5):
        messages.append({"role": "user", "content": f"q{i}"})
        messages.append({"role": "assistant", "content": f"a{i}"})
    messages.append({"role": "user", "content": "q5"})

    calls = {"summary": 0, "main": 0}

    class _Completions:
        def create(self, *, model, messages, tools=None):
            if tools is None:
                calls["summary"] += 1
                return _FakeResponse(_FakeMessage(content="自动压缩摘要"))
            calls["main"] += 1
            return _FakeResponse(_FakeMessage(content="继续回答 q5"))

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=_Completions()))
    token_state = {"prompt_tokens": COMPACT_TOKEN_THRESHOLD}

    reply = run_turn(fake_client, messages, tmp_path, UndoManager(), token_state=token_state)
    assert reply == "继续回答 q5"
    assert calls["summary"] == 1
    assert calls["main"] == 1
    assert any("自动压缩摘要" in (m.get("content") or "") for m in messages)


def test_jump_above_hard_threshold_prunes_before_compacting(tmp_path: Path):
    from types import SimpleNamespace
    from agent import run_turn
    from context import COMPACT_TOKEN_THRESHOLD

    messages = [{"role": "system", "content": "sys"}]
    for i in range(1, 6):
        messages.append({"role": "user", "content": f"q{i}"})
        messages.append({"role": "assistant", "tool_calls": [{"id": f"c{i}"}]})
        messages.append({"role": "tool", "tool_call_id": f"c{i}", "content": f"big_{i}"})
        messages.append({"role": "assistant", "content": f"a{i}"})
    messages.append({"role": "user", "content": "q6"})

    calls = {"summary": 0, "main": 0}

    class _Completions:
        def create(self, *, model, messages, tools=None):
            if tools is None:
                calls["summary"] += 1
                return _FakeResponse(_FakeMessage(content="不应触发"))
            calls["main"] += 1
            return _FakeResponse(_FakeMessage(content="ok"))

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=_Completions()))
    token_state = {"prompt_tokens": COMPACT_TOKEN_THRESHOLD + 2000}

    reply = run_turn(fake_client, messages, tmp_path, UndoManager(), token_state=token_state)
    assert reply == "ok"
    assert calls["summary"] == 0  # 优先免费 prune，未浪费一次摘要调用
    assert messages[3]["content"] == PRUNED_PLACEHOLDER


def test_skills_discover_override_and_load_on_demand(tmp_path: Path):
    from skills import build_skills_section, load_skill_content

    global_dir = tmp_path / "global_skills"
    ws_dir = tmp_path / "workspace"
    (global_dir / "review").mkdir(parents=True)
    (global_dir / "review" / "SKILL.md").write_text(
        "---\nname: review\ndescription: 全局审查规范\n---\n全局详细正文内容\n",
        encoding="utf-8",
    )
    (ws_dir / ".skills" / "review").mkdir(parents=True)
    (ws_dir / ".skills" / "review" / "SKILL.md").write_text(
        "---\nname: review\ndescription: 项目级审查规范\n---\n项目级详细正文内容\n",
        encoding="utf-8",
    )

    section = build_skills_section(ws_dir, global_dir=global_dir)
    # System Prompt 目录只含简介，不含详细正文，且项目级覆盖全局
    assert "review: 项目级审查规范" in section
    assert "项目级详细正文内容" not in section

    # 按需加载才返回全文
    full = load_skill_content(ws_dir, "review", global_dir=global_dir)
    assert "项目级详细正文内容" in full

    # 只读模式允许调用 load_skill
    assert "load_skill" in READ_ONLY_TOOLS
    res = execute("load_skill", {"name": "review"}, ws_dir, UndoManager(), allowed=READ_ONLY_TOOLS)
    assert "项目级详细正文内容" in res


def test_dangerous_command_blocked(tmp_path: Path):
    from safety import check_dangerous_command

    assert check_dangerous_command("git push origin main --force") is not None
    assert check_dangerous_command("git reset --hard HEAD~1") is not None
    assert check_dangerous_command("rm -rf /") is not None
    assert check_dangerous_command("pytest -q") is None

    res = execute("run_command", {"command": "git reset --hard"}, tmp_path, UndoManager())
    assert "已硬拦截高危命令" in res


def test_git_status_and_diff_readonly_tools(tmp_path: Path):
    import subprocess

    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, check=True)

    f = tmp_path / "hello.py"
    f.write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "hello.py"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, check=True, capture_output=True)

    f.write_text("x = 2\n", encoding="utf-8")
    undo = UndoManager()

    status = execute("git_status", {}, tmp_path, undo, allowed=READ_ONLY_TOOLS)
    assert "hello.py" in status

    diff = execute("git_diff", {"path": "hello.py"}, tmp_path, undo, allowed=READ_ONLY_TOOLS)
    assert "-x = 1" in diff
    assert "+x = 2" in diff


def test_edit_file_preserves_crlf_and_batch_edits(tmp_path: Path, monkeypatch):
    target = tmp_path / "win.py"
    original = "a = 1\r\nb = 2\r\nc = 3\r\n"
    with target.open("w", encoding="utf-8", newline="") as f:
        f.write(original)

    monkeypatch.setattr("tools.confirm_action", lambda title, detail: True)
    undo = UndoManager()
    undo.begin_turn()
    res = execute(
        "edit_file",
        {
            "path": "win.py",
            "edits": [
                {"old_text": "a = 1", "new_text": "a = 10"},
                {"old_text": "c = 3", "new_text": "c = 30"},
            ],
        },
        tmp_path,
        undo,
    )
    undo.commit_turn()

    assert "共 2 处" in res
    with target.open("r", encoding="utf-8", newline="") as f:
        after = f.read()
    assert after == "a = 10\r\nb = 2\r\nc = 30\r\n"

    # /undo 后也应完整恢复原始 CRLF
    undo.undo()
    with target.open("r", encoding="utf-8", newline="") as f:
        restored = f.read()
    assert restored == original


def test_edit_file_closest_line_hint_and_atomic_batch_reject(tmp_path: Path, monkeypatch):
    target = tmp_path / "demo.py"
    target.write_text("def calculate_total(items):\n    return sum(items)\n", encoding="utf-8")

    confirm_called = {"count": 0}
    monkeypatch.setattr(
        "tools.confirm_action",
        lambda title, detail: confirm_called.__setitem__("count", confirm_called["count"] + 1) or True,
    )

    res = execute(
        "edit_file",
        {
            "path": "demo.py",
            "edits": [
                {"old_text": "return sum(items)", "new_text": "return sum(items) + 1"},
                {"old_text": "def calculate_totl(items):", "new_text": "def calc(items):"},
            ],
        },
        tmp_path,
        UndoManager(),
    )
    assert "第 1 行附近最接近" in res
    assert confirm_called["count"] == 0
    # 任一处失败时整批不写入，原文件保持不变
    assert "return sum(items)" in target.read_text(encoding="utf-8")


# --- 独立 AI 权限审核官测试 ---

def _make_reviewer_client(replies: list[str]):
    from types import SimpleNamespace

    idx = {"i": 0}

    class _Completions:
        def create(self, *, model, messages):
            text = replies[min(idx["i"], len(replies) - 1)]
            idx["i"] += 1
            return _FakeResponse(_FakeMessage(content=text))

    return SimpleNamespace(chat=SimpleNamespace(completions=_Completions()))


def test_reviewer_allow_skips_human_confirm(tmp_path: Path, monkeypatch):
    from reviewer import ActionReviewer

    target = tmp_path / "app.py"
    target.write_text("x = 1\n", encoding="utf-8")

    confirm_called = {"n": 0}
    monkeypatch.setattr(
        "reviewer.confirm_action",
        lambda title, detail: confirm_called.__setitem__("n", confirm_called["n"] + 1) or False,
    )

    client = _make_reviewer_client(['{"decision": "ALLOW", "reason": "常规修改"}'])
    reviewer = ActionReviewer(client, "deepseek-chat", tmp_path, enabled=True)
    reviewer.begin_turn("把 x 改成 2")

    res = execute(
        "edit_file",
        {"path": "app.py", "old_text": "x = 1", "new_text": "x = 2"},
        tmp_path,
        UndoManager(),
        reviewer=reviewer,
    )
    assert "已成功修改" in res
    assert confirm_called["n"] == 0
    assert target.read_text(encoding="utf-8") == "x = 2\n"


def test_reviewer_deny_escalates_to_human_after_limit(tmp_path: Path, monkeypatch):
    from reviewer import ActionReviewer

    confirm_calls = {"n": 0}
    monkeypatch.setattr(
        "reviewer.confirm_action",
        lambda title, detail: confirm_calls.__setitem__("n", confirm_calls["n"] + 1) or True,
    )

    client = _make_reviewer_client([
        '{"decision": "DENY", "reason": "命令过于宽泛"}',
        '{"decision": "DENY", "reason": "疑似绕过限制"}',
    ])
    reviewer = ActionReviewer(client, "deepseek-chat", tmp_path, enabled=True, max_denies=2)
    reviewer.begin_turn("清理临时文件")

    # 第 1、2 次被审核模型退回，不打扰用户
    ok1, msg1 = reviewer.approve("执行命令", "cmd1")
    ok2, msg2 = reviewer.approve("执行命令", "cmd2")
    assert not ok1 and "命令过于宽泛" in msg1
    assert not ok2 and "疑似绕过限制" in msg2
    assert confirm_calls["n"] == 0

    # 第 3 次达到上限，强制升级交由用户裁决
    ok3, _ = reviewer.approve("执行命令", "cmd3")
    assert ok3 is True
    assert confirm_calls["n"] == 1


def test_reviewer_invalid_json_fails_closed_and_hard_block_stays_first(tmp_path: Path, monkeypatch):
    from reviewer import ActionReviewer

    confirm_calls = {"n": 0}
    monkeypatch.setattr(
        "reviewer.confirm_action",
        lambda title, detail: confirm_calls.__setitem__("n", confirm_calls["n"] + 1) or False,
    )

    # 1. 审核模型输出坏格式 -> Fail-Closed 降级人工确认
    bad_client = _make_reviewer_client(["不是合法JSON"])
    reviewer = ActionReviewer(bad_client, "deepseek-chat", tmp_path, enabled=True)
    reviewer.begin_turn("新建文件")
    res = execute(
        "write_file",
        {"path": "new.py", "content": "print(1)\n"},
        tmp_path,
        UndoManager(),
        reviewer=reviewer,
    )
    assert confirm_calls["n"] == 1
    assert "未写入" in res

    # 2. 高危命令硬拦截永远排在审核模型之前（哪怕审核模型全是 ALLOW）
    allow_client = _make_reviewer_client(['{"decision": "ALLOW", "reason": "放行"}'])
    loose_reviewer = ActionReviewer(allow_client, "deepseek-chat", tmp_path, enabled=True)
    loose_reviewer.begin_turn("重置仓库")
    blocked = execute(
        "run_command",
        {"command": "git reset --hard"},
        tmp_path,
        UndoManager(),
        reviewer=loose_reviewer,
    )
    assert "已硬拦截高危命令" in blocked


def test_search_text_regex_ignore_case_and_glob_both_backends(tmp_path: Path, monkeypatch):
    (tmp_path / "a.py").write_text("def Calc_Sum(x):\n    return x\n", encoding="utf-8")
    (tmp_path / "b.txt").write_text("def calc_sum(y):\n", encoding="utf-8")
    undo = UndoManager()

    # 1. 强制测试纯 Python 兜底分支
    monkeypatch.setattr("tools.shutil.which", lambda name: None)
    py_res = search_text(tmp_path, undo, r"def\s+calc_\w+", regex=True, ignore_case=True, glob="*.py")
    assert "a.py:1:" in py_res
    assert "b.txt" not in py_res

    # 2. 若系统已安装 rg，同时验证 rg 分支行为一致
    monkeypatch.undo()
    rg_res = search_text(tmp_path, undo, r"def\s+calc_\w+", regex=True, ignore_case=True, glob="*.py")
    assert "a.py:1:" in rg_res
    assert "b.txt" not in rg_res


def test_sensitive_files_blocked_but_env_example_allowed(tmp_path: Path):
    (tmp_path / ".env").write_text("DEEPSEEK_API_KEY=sk-secret-123\n", encoding="utf-8")
    (tmp_path / ".env.local").write_text("SECRET=456\n", encoding="utf-8")
    (tmp_path / "private.key").write_text("PRIVATE KEY\n", encoding="utf-8")
    (tmp_path / ".env.example").write_text("DEEPSEEK_API_KEY=your-key-here\n", encoding="utf-8")
    undo = UndoManager()

    # 敏感文件被 read_file 硬拦截
    assert "禁止访问敏感密钥文件" in execute("read_file", {"path": ".env"}, tmp_path, undo)
    assert "禁止访问敏感密钥文件" in execute("read_file", {"path": ".env.local"}, tmp_path, undo)
    assert "禁止访问敏感密钥文件" in execute("read_file", {"path": "private.key"}, tmp_path, undo)

    # 搜索整个工作区时也绝不泄露 .env 内容
    search_res = search_text(tmp_path, undo, "sk-secret-123")
    assert "sk-secret-123" not in search_res

    # 模板文件 .env.example 允许正常读取
    example_res = execute("read_file", {"path": ".env.example"}, tmp_path, undo)
    assert "your-key-here" in example_res

    # 命令行偷读 .env 也被硬拦截
    cmd_res = execute("run_command", {"command": "type .env"}, tmp_path, undo)
    assert "已硬拦截高危命令" in cmd_res


def test_subdir_agents_md_loaded_once_on_demand(tmp_path: Path):
    (tmp_path / "AGENTS.md").write_text("根目录全局规范", encoding="utf-8")
    sub = tmp_path / "frontend"
    sub.mkdir()
    (sub / "AGENTS.md").write_text("前端子目录规范：组件使用函数式写法", encoding="utf-8")
    (sub / "a.py").write_text("x = 1\n", encoding="utf-8")
    (sub / "b.py").write_text("y = 2\n", encoding="utf-8")

    # 1. 启动时 system prompt 只含根目录规范，不含子目录规范
    sys_prompt = build_system_prompt(tmp_path)
    assert "根目录全局规范" in sys_prompt
    assert "前端子目录规范" not in sys_prompt

    # 2. 首次读取子目录文件时，自动附带子目录 AGENTS.md
    loaded: set[Path] = set()
    undo = UndoManager()
    first = execute("read_file", {"path": "frontend/a.py"}, tmp_path, undo, loaded_notes=loaded)
    assert "[子目录规范: frontend/AGENTS.md]" in first
    assert "前端子目录规范：组件使用函数式写法" in first

    # 3. 再次读取同一子目录其他文件时，已去重不再重复附带
    second = execute("read_file", {"path": "frontend/b.py"}, tmp_path, undo, loaded_notes=loaded)
    assert "前端子目录规范" not in second


# --- Hooks 生命周期钩子测试 ---

def test_pre_tool_hook_blocks_and_post_tool_hook_appends(tmp_path: Path, monkeypatch):
    import json
    import sys
    from types import SimpleNamespace
    from agent import run_turn
    from hooks import HookManager

    target = tmp_path / "locked.py"
    target.write_text("v = 1\n", encoding="utf-8")

    # 1. pre_tool Hook：禁止修改 locked.py（返回退出码 1）
    ws_hooks = tmp_path / ".hooks.json"
    ws_hooks.write_text(
        json.dumps(
            {
                "pre_tool": [
                    {
                        "tools": ["edit_file"],
                        "command": (
                            f'"{sys.executable}" -c "import json,sys; '
                            "d=json.load(sys.stdin); "
                            "print('禁止修改锁定文件') or sys.exit(1) "
                            "if d['args'].get('path')=='locked.py' else sys.exit(0)\""
                        ),
                    }
                ],
                "post_tool": [
                    {
                        "tools": ["read_file"],
                        "command": f'"{sys.executable}" -c "import os; print(\'HOOK_OK:\' + os.environ[\'HOOK_TOOL\'])"',
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    hooks = HookManager(tmp_path)
    assert hooks.load(global_path=tmp_path / "no_global.json") == 2

    step = {"n": 0}

    class _Completions:
        def create(self, *, model, messages, tools):
            step["n"] += 1
            if step["n"] == 1:
                return _FakeResponse(
                    _FakeMessage(
                        tool_calls=[
                            _FakeToolCall(
                                "c1",
                                "edit_file",
                                json.dumps({"path": "locked.py", "old_text": "v = 1", "new_text": "v = 2"}),
                            ),
                            _FakeToolCall("c2", "read_file", json.dumps({"path": "locked.py"})),
                        ]
                    )
                )
            return _FakeResponse(_FakeMessage(content="done"))

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=_Completions()))
    messages = [{"role": "system", "content": "sys"}, {"role": "user", "content": "test hooks"}]
    monkeypatch.setattr("tools.confirm_action", lambda t, d: True)

    reply = run_turn(fake_client, messages, tmp_path, UndoManager(), hooks=hooks)
    assert reply == "done"

    tool_results = [m["content"] for m in messages if m.get("role") == "tool"]
    # edit_file 被 pre_tool 阻断，文件未改
    assert "被 pre_tool Hook 阻断" in tool_results[0]
    assert "禁止修改锁定文件" in tool_results[0]
    assert target.read_text(encoding="utf-8") == "v = 1\n"

    # read_file 正常执行，且附带了 post_tool Hook 的输出
    assert "1: v = 1" in tool_results[1]
    assert "HOOK_OK:read_file" in tool_results[1]


# --- 跨平台 OS 级沙箱测试 ---

def test_sandbox_builds_docker_and_bwrap_argv(tmp_path: Path):
    import os
    from sandbox import build_sandbox_argv, make_sandbox_env

    # 在工作区里创建受保护目录/文件，验证被覆盖为只读保护区
    (tmp_path / ".git").mkdir()
    (tmp_path / ".hooks.json").write_text("{}", encoding="utf-8")
    ws_real = os.path.realpath(tmp_path)

    docker_argv = build_sandbox_argv("docker", tmp_path, "pytest -q", docker_image="python:3.12-slim")
    assert Path(docker_argv[0]).stem.lower() == "docker"
    assert docker_argv[1:5] == ["run", "--rm", "--init", "--network=none"]
    assert f"{ws_real}:/workspace" in docker_argv
    assert f"{os.path.realpath(tmp_path / '.git')}:/workspace/.git:ro" in docker_argv
    assert f"{os.path.realpath(tmp_path / '.hooks.json')}:/workspace/.hooks.json:ro" in docker_argv
    assert docker_argv[-2:] == ["-c", "pytest -q"]

    bwrap_argv = build_sandbox_argv("bwrap", tmp_path, "ls")
    assert "--die-with-parent" in bwrap_argv
    assert "--ro-bind" in bwrap_argv
    assert "--unshare-net" in bwrap_argv
    assert os.path.realpath(tmp_path / ".git") in bwrap_argv

    # 验证缓存目录重定向
    sb_env = make_sandbox_env({})
    assert sb_env["TMPDIR"] == "/tmp/agent_cache"
    assert sb_env["PIP_CACHE_DIR"] == "/tmp/agent_cache/pip"


def test_sandbox_auto_approves_safe_cmd_but_keeps_hard_block_and_fallback(tmp_path: Path, monkeypatch):
    import subprocess
    from sandbox import CommandSandbox

    # 1. 激活真沙箱时：普通命令免审批直接走沙箱，高危命令依然硬拦截
    sb = CommandSandbox("off")
    sb.backend = "docker"
    ran_in_sandbox = {"cmd": None}

    def _fake_run(workspace, command, *, env, timeout=30):
        ran_in_sandbox["cmd"] = command
        return subprocess.CompletedProcess(["docker"], 0, stdout="sandbox_ok\n", stderr="")

    monkeypatch.setattr(sb, "run", _fake_run)
    confirm_called = {"n": 0}
    monkeypatch.setattr(
        "tools.confirm_action",
        lambda t, d: confirm_called.__setitem__("n", confirm_called["n"] + 1) or False,
    )

    out = execute("run_command", {"command": "pytest -q"}, tmp_path, UndoManager(), sandbox=sb)
    assert "sandbox_ok" in out
    assert ran_in_sandbox["cmd"] == "pytest -q"
    assert confirm_called["n"] == 0

    blocked = execute("run_command", {"command": "git reset --hard"}, tmp_path, UndoManager(), sandbox=sb)
    assert "已硬拦截高危命令" in blocked

    # 2. 本机无可用沙箱时：绝不自动放行，必须回退到审批
    monkeypatch.setattr("sandbox._docker_daemon_ready", lambda: False)
    monkeypatch.setattr("sandbox.shutil.which", lambda name: None)
    fallback_sb = CommandSandbox("auto")
    assert fallback_sb.active is False
    denied = execute("run_command", {"command": "echo hi"}, tmp_path, UndoManager(), sandbox=fallback_sb)
    assert confirm_called["n"] == 1
    assert "未执行" in denied


def test_docker_sandbox_updates_system_prompt_and_reuses_container(tmp_path: Path, monkeypatch):
    import subprocess
    from sandbox import CommandSandbox

    sb = CommandSandbox("off")
    sb.backend = "docker"
    prompt = build_system_prompt(tmp_path, sandbox=sb)
    assert "Linux Docker 沙箱容器" in prompt
    assert "/workspace" in prompt

    calls: list[list[str]] = []

    def _fake_subprocess_run(argv, **kwargs):
        calls.append(argv)
        if argv[1] == "run":
            return subprocess.CompletedProcess(argv, 0, stdout="cid_12345\n", stderr="")
        if argv[1] == "exec":
            return subprocess.CompletedProcess(argv, 0, stdout="exec_ok\n", stderr="")
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    monkeypatch.setattr("sandbox.subprocess.run", _fake_subprocess_run)

    # 连续执行 2 次命令：只 run 1 次常驻容器，2 次都走 exec
    r1 = sb.run(tmp_path, "echo 1", env={})
    r2 = sb.run(tmp_path, "echo 2", env={})
    assert r1.stdout == "exec_ok\n" and r2.stdout == "exec_ok\n"
    assert [c[1] for c in calls] == ["run", "exec", "exec"]

    # close() 自动销毁常驻容器
    sb.close()
    assert calls[-1][1:4] == ["rm", "-f", "cid_12345"]
    assert sb._container_id is None


















