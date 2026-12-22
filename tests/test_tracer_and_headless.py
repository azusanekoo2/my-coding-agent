"""Trace 黑匣子、成本统计与非交互 Headless 模式单元测试（零 API 费用）。"""

import json
from pathlib import Path
from types import SimpleNamespace

from agent import run_headless_task, run_turn
from safety import UndoManager
from tracer import (
    RunTracer,
    UsageInfo,
    classify_tool_result,
    estimate_cost_cny,
    extract_usage,
    format_summary_line,
    load_trace_events,
)


def _fake_resp(content: str = "", tool_calls: list | None = None, usage=None):
    class _Msg:
        def __init__(self):
            self.content = content
            self.tool_calls = tool_calls

        def model_dump(self, exclude_none: bool = True) -> dict:
            d: dict = {"role": "assistant", "content": self.content}
            if self.tool_calls:
                d["tool_calls"] = [
                    {
                        "id": c.id,
                        "type": "function",
                        "function": {"name": c.function.name, "arguments": c.function.arguments},
                    }
                    for c in self.tool_calls
                ]
            return d

    return SimpleNamespace(choices=[SimpleNamespace(message=_Msg())], usage=usage)


def _fake_tc(cid: str, name: str, args: dict):
    return SimpleNamespace(
        id=cid,
        function=SimpleNamespace(name=name, arguments=json.dumps(args, ensure_ascii=False)),
    )


def test_extract_usage_supports_deepseek_and_openai_cache_fields():
    # DeepSeek 原生字段
    ds = SimpleNamespace(prompt_tokens=1000, completion_tokens=200, prompt_cache_hit_tokens=800)
    u1 = extract_usage(ds)
    assert u1 == UsageInfo(prompt_tokens=1000, completion_tokens=200, cached_tokens=800)
    assert abs(u1.cache_hit_rate - 0.8) < 1e-6

    # OpenAI 标准字段
    oai = SimpleNamespace(
        prompt_tokens=1000,
        completion_tokens=100,
        prompt_tokens_details=SimpleNamespace(cached_tokens=500),
    )
    u2 = extract_usage(oai)
    assert u2 == UsageInfo(prompt_tokens=1000, completion_tokens=100, cached_tokens=500)

    # 费用校验：(200 * 2.0 + 800 * 0.2 + 200 * 3.0) / 1e6 = 0.00116 元
    cost = estimate_cost_cny("deepseek-chat", u1)
    assert abs(cost - 0.00116) < 1e-9


def test_classify_tool_result_categories():
    assert classify_tool_result("read_file", "1: ok") == (True, "")
    assert classify_tool_result(
        "edit_file", "Error: 修改未执行：\n第 1 处未找到精确匹配"
    ) == (False, "edit_mismatch")
    assert classify_tool_result("run_command", "退出码: 1\nFAILED") == (False, "command_nonzero")
    assert classify_tool_result("run_command", "退出码: 0\nOK") == (True, "")
    assert classify_tool_result("run_command", "Error: 已硬拦截高危命令（rm -rf）") == (
        False,
        "dangerous_blocked",
    )


def test_run_turn_records_jsonl_trace_and_subagent_usage(tmp_path: Path):
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    trace_file = tmp_path / "traces" / "run.jsonl"
    tracer = RunTracer(
        model="deepseek-chat",
        workspace=tmp_path,
        task_id="demo_task",
        trace_path=trace_file,
    )

    state = {"main_step": 0}

    class _Completions:
        def create(self, *, model, messages, tools):
            if "只读代码调研子 Agent" in messages[0]["content"]:
                return _fake_resp(
                    content="子代理结论：app.py 定义了 x=1",
                    usage=SimpleNamespace(
                        prompt_tokens=300, completion_tokens=50, prompt_cache_hit_tokens=100
                    ),
                )
            state["main_step"] += 1
            if state["main_step"] == 1:
                return _fake_resp(
                    tool_calls=[
                        _fake_tc("c1", "delegate", {"task": "查 app.py"}),
                        _fake_tc("c2", "edit_file", {"path": "app.py", "old_text": "nope", "new_text": "y"}),
                    ],
                    usage=SimpleNamespace(
                        prompt_tokens=1000, completion_tokens=60, prompt_cache_hit_tokens=600
                    ),
                )
            return _fake_resp(
                content="完成",
                usage=SimpleNamespace(
                    prompt_tokens=1200, completion_tokens=40, prompt_cache_hit_tokens=1000
                ),
            )

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=_Completions()))
    msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "check"}]
    reply = run_turn(fake_client, msgs, tmp_path, UndoManager(), tracer=tracer, quiet=True)
    summary = tracer.finish(status="completed", final_reply_preview=reply)

    assert reply == "完成"
    assert summary["steps"] == 2
    assert summary["llm_calls"] == 3  # 主代理 2 次 + 子代理 1 次
    assert summary["subagent_llm_calls"] == 1
    assert summary["prompt_tokens"] == 2500
    assert summary["cached_tokens"] == 1700
    assert summary["completion_tokens"] == 150
    assert summary["tool_calls"] == 2
    assert summary["tool_errors"] == 1
    assert summary["tool_error_by_type"] == {"edit_mismatch": 1}

    events = load_trace_events(trace_file)
    types = [e["type"] for e in events]
    assert types[0] == "run_start"
    assert types[-1] == "run_summary"
    assert "约 ¥" in format_summary_line(summary)


def test_run_headless_task_auto_approves_edit_but_blocks_dangerous_cmd(tmp_path: Path):
    target = tmp_path / "calc.py"
    target.write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    trace_file = tmp_path / "headless.jsonl"

    step = {"n": 0}

    class _Completions:
        def create(self, *, model, messages, tools):
            step["n"] += 1
            if step["n"] == 1:
                return _fake_resp(
                    tool_calls=[
                        _fake_tc(
                            "c1",
                            "edit_file",
                            {"path": "calc.py", "old_text": "return a - b", "new_text": "return a + b"},
                        ),
                        _fake_tc("c2", "run_command", {"command": "git reset --hard"}),
                    ],
                    usage=SimpleNamespace(prompt_tokens=500, completion_tokens=40),
                )
            return _fake_resp(
                content="已修复 add 函数",
                usage=SimpleNamespace(prompt_tokens=600, completion_tokens=20),
            )

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=_Completions()))
    outcome = run_headless_task(
        tmp_path,
        "修复 add 函数减法 bug",
        client=fake_client,
        trace_path=trace_file,
        task_id="t_calc",
    )
    assert outcome["status"] == "completed"
    assert target.read_text(encoding="utf-8") == "def add(a, b):\n    return a + b\n"
    assert outcome["summary"]["tool_error_by_type"].get("dangerous_blocked") == 1
    assert trace_file.is_file()


def test_run_headless_task_plan_first_and_max_steps(tmp_path: Path):
    (tmp_path / "a.py").write_text("VAL = 1\n", encoding="utf-8")
    seen_phases: list[tuple[bool, int]] = []

    class _Completions:
        def create(self, *, model, messages, tools):
            tool_names = {t["function"]["name"] for t in tools}
            is_readonly = "edit_file" not in tool_names
            seen_phases.append((is_readonly, len(messages)))
            if is_readonly:
                return _fake_resp(content="计划：修改 a.py 的 VAL 为 2")
            # 执行阶段持续调工具直到撞 max_steps
            return _fake_resp(tool_calls=[_fake_tc("c", "read_file", {"path": "a.py"})])

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=_Completions()))
    outcome = run_headless_task(
        tmp_path,
        "把 VAL 改为 2",
        client=fake_client,
        plan_first=True,
        max_steps=2,
    )
    assert seen_phases[0][0] is True  # 第 1 阶段强制只读
    assert seen_phases[1][0] is False  # 第 2 阶段开放写入
    assert outcome["status"] == "max_steps"
    assert outcome["summary"]["steps"] == 3  # plan 1 步 + execute 2 步


def test_benchmark_runner_isolates_hidden_tests_and_grades(tmp_path: Path):
    from evals.run_benchmark import aggregate_results, render_markdown_report, run_single_task

    task_dir = tmp_path / "t_demo"
    (task_dir / "repo").mkdir(parents=True)
    (task_dir / "hidden_tests").mkdir(parents=True)
    (task_dir / "meta.json").write_text(
        json.dumps(
            {
                "id": "t_demo",
                "category": "single_bug",
                "title": "加法修复",
                "difficulty": "easy",
                "prompt": "修复 calc.py 的 add",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (task_dir / "repo" / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    (task_dir / "hidden_tests" / "test_eval.py").write_text(
        "import unittest\nfrom calc import add\n"
        "class T(unittest.TestCase):\n    def test_add(self): self.assertEqual(add(2, 3), 5)\n",
        encoding="utf-8",
    )

    seen_files_during_run: list[str] = []
    step = {"n": 0}

    class _Completions:
        def create(self, *, model, messages, tools):
            step["n"] += 1
            if step["n"] == 1:
                return _fake_resp(tool_calls=[_fake_tc("c0", "list_dir", {})])
            if step["n"] == 2:
                # 记录 Agent 看到的工作区文件列表，确认隐藏测试绝不可见
                tool_msgs = [m["content"] for m in messages if m.get("role") == "tool"]
                seen_files_during_run.extend(tool_msgs)
                return _fake_resp(
                    tool_calls=[
                        _fake_tc(
                            "c1",
                            "edit_file",
                            {"path": "calc.py", "old_text": "return a - b", "new_text": "return a + b"},
                        )
                    ],
                    usage=SimpleNamespace(prompt_tokens=400, completion_tokens=30, prompt_cache_hit_tokens=200),
                )
            return _fake_resp(
                content="已修复",
                usage=SimpleNamespace(prompt_tokens=500, completion_tokens=20, prompt_cache_hit_tokens=400),
            )

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=_Completions()))
    out_dir = tmp_path / "run_out"
    res = run_single_task(
        task_dir,
        client=fake_client,
        model="deepseek-chat",
        strategy_name="baseline",
        max_steps=5,
        sandbox_mode="off",
        run_out_dir=out_dir,
    )
    assert res["passed"] is True
    assert res["failure_reason"] == "passed"
    assert res["diff_lines"] > 0
    assert all("test_eval.py" not in txt and "hidden_tests" not in txt for txt in seen_files_during_run)

    agg = aggregate_results("baseline", "deepseek-chat", 5, "off", [res])
    md = render_markdown_report([agg])
    assert "100.0%" in md and "t_demo" in md


def test_plan_cached_preserves_tool_schemas_while_blocking_writes(tmp_path: Path):
    target = tmp_path / "a.py"
    target.write_text("VAL = 1\n", encoding="utf-8")

    seen_tool_lists: list[list[str]] = []
    step = {"n": 0}

    class _Completions:
        def create(self, *, model, messages, tools):
            seen_tool_lists.append([t["function"]["name"] for t in tools])
            step["n"] += 1
            if step["n"] == 1:
                # 模拟模型在只读计划阶段“手贱”尝试调 edit_file
                return _fake_resp(
                    tool_calls=[
                        _fake_tc("c1", "edit_file", {"path": "a.py", "old_text": "VAL = 1", "new_text": "VAL = 999"})
                    ]
                )
            if step["n"] == 2:
                # 确认上一步被硬拦截后输出计划
                tool_err = [m["content"] for m in messages if m.get("role") == "tool"][-1]
                assert "只读计划模式" in tool_err
                return _fake_resp(content="计划：修改 a.py")
            if step["n"] == 3:
                # 进入执行阶段后允许修改
                return _fake_resp(
                    tool_calls=[
                        _fake_tc("c2", "edit_file", {"path": "a.py", "old_text": "VAL = 1", "new_text": "VAL = 2"})
                    ]
                )
            return _fake_resp(content="已按计划修改")

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=_Completions()))
    outcome = run_headless_task(
        tmp_path,
        "把 VAL 改为 2",
        client=fake_client,
        plan_first=True,
        preserve_plan_cache=True,
    )
    assert outcome["status"] == "completed"
    # 两阶段传给 API 的 tools 列表必须完全一致（保住 Prompt Cache 前缀）
    assert len(seen_tool_lists) == 4
    assert seen_tool_lists[0] == seen_tool_lists[2]
    assert "edit_file" in seen_tool_lists[0]
    # 计划阶段写被拦截，执行阶段写成功
    assert target.read_text(encoding="utf-8") == "VAL = 2\n"
    assert outcome["summary"]["tool_errors"] == 1


