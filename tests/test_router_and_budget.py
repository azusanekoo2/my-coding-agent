"""多模型分层路由、V4 峰谷计费、指数退避重试、Fallback 降级与费用硬熔断单元测试。"""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent import run_headless_task
from llm_router import BudgetExceededError, ModelRouter, is_retryable_error
from tracer import RunTracer, UsageInfo, estimate_cost_cny, is_deepseek_peak_hour, load_trace_events

_CST = timezone(timedelta(hours=8))


def _fake_resp(content: str = "", tool_calls: list | None = None, usage=None, reasoning_content: str | None = None):
    class _Msg:
        def __init__(self):
            self.content = content
            self.tool_calls = tool_calls
            self.reasoning_content = reasoning_content

        def model_dump(self, exclude_none: bool = True) -> dict:
            d: dict = {"role": "assistant", "content": self.content}
            if self.reasoning_content is not None:
                d["reasoning_content"] = self.reasoning_content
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


def test_v4_peak_and_off_peak_pricing():
    # 周二上午 10:30 北京时间 -> 高峰
    peak_dt = datetime(2026, 12, 22, 10, 30, tzinfo=_CST)
    # 周二晚上 18:30 北京时间 -> 空闲（半价）
    off_evening = datetime(2026, 12, 22, 18, 30, tzinfo=_CST)
    # 周六上午 10:30 北京时间 -> 空闲（半价）
    weekend = datetime(2026, 12, 26, 10, 30, tzinfo=_CST)

    assert is_deepseek_peak_hour(peak_dt) is True
    assert is_deepseek_peak_hour(off_evening) is False
    assert is_deepseek_peak_hour(weekend) is False

    u = UsageInfo(prompt_tokens=1_000_000, cached_tokens=500_000, completion_tokens=100_000)
    # deepseek-flash 高峰：(500k*2.0 + 500k*0.04 + 100k*8.0)/1e6 = 1.82 元；空闲正好一半 0.91 元
    assert abs(estimate_cost_cny("deepseek-flash", u, now_dt=peak_dt) - 1.82) < 1e-9
    assert abs(estimate_cost_cny("deepseek-flash", u, now_dt=off_evening) - 0.91) < 1e-9

    # deepseek-v4-pro 高峰：(500k*9.0 + 500k*0.30 + 100k*27.0)/1e6 = 7.35 元；空闲 3.675 元
    assert abs(estimate_cost_cny("deepseek-v4-pro", u, now_dt=peak_dt) - 7.35) < 1e-9
    assert abs(estimate_cost_cny("deepseek-v4-pro", u, now_dt=off_evening) - 3.675) < 1e-9


def test_router_retries_with_backoff_and_falls_back_to_secondary(tmp_path: Path):
    slept: list[float] = []
    calls: list[str] = []

    class _RateLimitErr(RuntimeError):
        status_code = 429

    class _Completions:
        def create(self, *, model, messages, tools=None, **kwargs):
            calls.append(model)
            if model == "deepseek-v4-pro":
                raise _RateLimitErr("429 rate limit")
            return _fake_resp(content="fallback ok")

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=_Completions()))
    tracer = RunTracer(model="deepseek-v4-pro", trace_path=tmp_path / "route.jsonl")
    router = ModelRouter(
        default_client=fake_client,
        fast_model="deepseek-flash",
        strong_model="deepseek-v4-pro",
        max_retries=2,
        base_backoff_sec=0.5,
        sleep_fn=slept.append,
    )

    resp, actual = router.create_completion(role="plan", messages=[{"role": "user", "content": "hi"}], tracer=tracer, quiet=True)
    summary = tracer.finish(status="completed")

    assert actual == "deepseek-flash"
    assert resp.choices[0].message.content == "fallback ok"
    # 主模型初试 1 次 + 重试 2 次（退避 0.5s, 1.0s）后降级到备选模型
    assert calls == ["deepseek-v4-pro", "deepseek-v4-pro", "deepseek-v4-pro", "deepseek-flash"]
    assert slept == [0.5, 1.0]
    assert summary["route_retries"] == 2
    assert summary["route_fallbacks"] == 1
    assert any(e.get("type") == "route_event" and e.get("event_kind") == "fallback" for e in load_trace_events(tmp_path / "route.jsonl"))


def test_router_does_not_retry_non_retryable_400_error():
    class _BadRequest(RuntimeError):
        status_code = 400

    assert is_retryable_error(_BadRequest("bad request")) is False
    assert is_retryable_error(TimeoutError("request timed out")) is True


def test_headless_role_routing_and_reasoning_content_passthrough(tmp_path: Path):
    target = tmp_path / "demo.py"
    target.write_text("x = 1\n", encoding="utf-8")

    seen_models: list[str] = []
    seen_reasoning_in_history = {"ok": False}

    class _Completions:
        def create(self, *, model, messages, tools=None, **kwargs):
            seen_models.append(model)
            if len(seen_models) == 1:
                # 第 1 步（plan 阶段）应路由到 deepseek-v4-pro
                return _fake_resp(
                    tool_calls=[_fake_tc("c0", "read_file", {"path": "demo.py"})],
                    reasoning_content="先读一下 demo.py",
                )
            if len(seen_models) == 2:
                # 验证上一轮的 reasoning_content 被完整透传回历史消息
                if any(m.get("reasoning_content") == "先读一下 demo.py" for m in messages):
                    seen_reasoning_in_history["ok"] = True
                return _fake_resp(content="计划：把 x 改成 2")
            if len(seen_models) == 3:
                # 第 3 步（execute 阶段）应路由到 deepseek-flash
                return _fake_resp(
                    tool_calls=[_fake_tc("c1", "edit_file", {"path": "demo.py", "old_text": "x = 1", "new_text": "x = 2"})]
                )
            return _fake_resp(content="修改完成")

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=_Completions()))
    outcome = run_headless_task(
        tmp_path,
        "把 x 改为 2",
        client=fake_client,
        model="deepseek-flash",
        plan_model="deepseek-v4-pro",
        plan_first=True,
        preserve_plan_cache=True,
        explicit_readonly_ban=True,
    )

    assert outcome["status"] == "completed"
    assert seen_models == ["deepseek-v4-pro", "deepseek-v4-pro", "deepseek-flash", "deepseek-flash"]
    assert seen_reasoning_in_history["ok"] is True
    assert target.read_text(encoding="utf-8") == "x = 2\n"
    assert outcome["summary"]["models_used"] == {"deepseek-v4-pro": 2, "deepseek-flash": 2}


def test_headless_budget_hard_circuit_breaker(tmp_path: Path):
    (tmp_path / "a.py").write_text("v = 1\n", encoding="utf-8")

    class _ExpensiveCompletions:
        def create(self, *, model, messages, tools=None, **kwargs):
            # 模拟一次调用消耗大量输出 token（远超 ¥0.01 上限）
            return _fake_resp(
                tool_calls=[_fake_tc("c1", "read_file", {"path": "a.py"})],
                usage=SimpleNamespace(prompt_tokens=20_000, completion_tokens=5_000, prompt_cache_hit_tokens=0),
            )

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=_ExpensiveCompletions()))
    outcome = run_headless_task(
        tmp_path,
        "测试预算熔断",
        client=fake_client,
        model="deepseek-flash",
        max_cost_cny=0.01,
        max_steps=10,
    )
    assert outcome["status"] == "budget_exceeded"
    assert "费用硬上限" in outcome["error"]
    # 第 1 步结算超限后立即熔断，绝不跑到第 2 步
    assert outcome["summary"]["steps"] == 1
