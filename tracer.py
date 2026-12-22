"""结构化 Trace 轨迹记录与成本账单引擎（支持 DeepSeek V4 峰谷动态计费与路由事件）。"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import threading
import time
import uuid

DEFAULT_TRACES_DIR = Path.home() / ".my_coding_agent" / "traces"

# 北京时间时区（UTC+8）
_CST_TZ = timezone(timedelta(hours=8))

# V4 峰谷人民币定价（元 / 百万 tokens）：(未命中输入, 缓存命中输入, 输出)
# 高峰时段：北京时间周一至周五 09:00-12:00、14:00-18:00；空闲时段统一半价。
MODEL_PEAK_PRICING_CNY: dict[str, tuple[float, float, float]] = {
    "deepseek-flash": (2.00, 0.04, 8.00),
    "deepseek-v4-pro": (9.00, 0.30, 27.00),
}
MODEL_OFF_PEAK_PRICING_CNY: dict[str, tuple[float, float, float]] = {
    "deepseek-flash": (1.00, 0.02, 4.00),
    "deepseek-v4-pro": (4.50, 0.15, 13.50),
}

# 平价/兼容定价表（旧型号与外部可选模型参考价）
MODEL_PRICING_CNY: dict[str, tuple[float, float, float]] = {
    "deepseek-chat": (2.0, 0.2, 3.0),
    "deepseek-reasoner": (2.0, 0.2, 3.0),
    "gemini-2.5-flash": (2.2, 0.55, 18.0),
    "gemini-2.5-pro": (9.0, 2.25, 72.0),
}
DEFAULT_PRICING_CNY: tuple[float, float, float] = (2.00, 0.04, 8.00)

_EXIT_CODE_RE = re.compile(r"^退出码:\s*(-?\d+)", re.MULTILINE)


@dataclass(frozen=True)
class UsageInfo:
    """单次 LLM 调用的 Token 用量（兼容 DeepSeek 与 OpenAI 缓存字段）。"""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0

    @property
    def uncached_prompt_tokens(self) -> int:
        return max(0, self.prompt_tokens - self.cached_tokens)

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    @property
    def cache_hit_rate(self) -> float:
        if self.prompt_tokens <= 0:
            return 0.0
        return self.cached_tokens / self.prompt_tokens


def is_deepseek_peak_hour(now_dt: datetime | None = None) -> bool:
    """判断给定时间是否处于 DeepSeek 官方高峰时段（北京时间工作日 9-12 点、14-18 点）。"""
    dt = now_dt if now_dt is not None else datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt_cst = dt.replace(tzinfo=_CST_TZ)
    else:
        dt_cst = dt.astimezone(_CST_TZ)
    # 周六(5)、周日(6) 全天为空闲时段
    if dt_cst.weekday() >= 5:
        return False
    hour = dt_cst.hour
    return (9 <= hour < 12) or (14 <= hour < 18)


def get_model_pricing_cny(
    model: str,
    *,
    is_peak: bool | None = None,
    now_dt: datetime | None = None,
) -> tuple[float, float, float]:
    """返回指定模型当前时段的 (未命中输入, 缓存命中输入, 输出) 人民币单价。"""
    if model in MODEL_PEAK_PRICING_CNY:
        peak = is_deepseek_peak_hour(now_dt) if is_peak is None else is_peak
        return MODEL_PEAK_PRICING_CNY[model] if peak else MODEL_OFF_PEAK_PRICING_CNY[model]
    return MODEL_PRICING_CNY.get(model, DEFAULT_PRICING_CNY)


def extract_usage(usage_obj) -> UsageInfo | None:
    """从 OpenAI / DeepSeek 响应的 usage 对象中提取结构化 Token 用量。"""
    if usage_obj is None:
        return None
    prompt = int(getattr(usage_obj, "prompt_tokens", 0) or 0)
    completion = int(getattr(usage_obj, "completion_tokens", 0) or 0)

    # 优先读 DeepSeek 原生字段，再兼容 OpenAI 标准 prompt_tokens_details.cached_tokens
    cached = getattr(usage_obj, "prompt_cache_hit_tokens", None)
    if cached is None:
        details = getattr(usage_obj, "prompt_tokens_details", None)
        if details is not None:
            cached = getattr(details, "cached_tokens", 0)
    cached_int = max(0, min(prompt, int(cached or 0)))
    return UsageInfo(
        prompt_tokens=prompt,
        completion_tokens=completion,
        cached_tokens=cached_int,
    )


def estimate_cost_cny(
    model: str,
    usage: UsageInfo | None,
    *,
    is_peak: bool | None = None,
    now_dt: datetime | None = None,
) -> float:
    """按模型当前峰谷单价估算本次 LLM 调用费用（单位：人民币元）。"""
    if usage is None:
        return 0.0
    uncached_price, cached_price, output_price = get_model_pricing_cny(
        model, is_peak=is_peak, now_dt=now_dt
    )
    cost = (
        usage.uncached_prompt_tokens * uncached_price
        + usage.cached_tokens * cached_price
        + usage.completion_tokens * output_price
    ) / 1_000_000.0
    return cost


def classify_tool_result(tool_name: str, result: str) -> tuple[bool, str]:
    """判断一次工具调用是否成功，并返回细粒度的错误分类。"""
    if not result:
        return True, ""
    if "被 pre_tool Hook 阻断" in result:
        return False, "hook_blocked"
    if result.startswith(("用户拒绝", "审核模型拒绝")):
        return False, "approval_denied"
    if result.startswith("Error: 工具参数不是合法 JSON"):
        return False, "json_error"
    if result.startswith("Error:"):
        if tool_name == "edit_file" and ("未找到精确匹配" in result or "出现了" in result):
            return False, "edit_mismatch"
        if "已硬拦截高危命令" in result:
            return False, "dangerous_blocked"
        if "超时" in result or "超过 30 秒" in result:
            return False, "timeout"
        return False, "tool_error"
    if tool_name == "run_command":
        match = _EXIT_CODE_RE.search(result)
        if match and int(match.group(1)) != 0:
            return False, "command_nonzero"
    return True, ""


def default_trace_path(run_id: str | None = None, base_dir: Path = DEFAULT_TRACES_DIR) -> Path:
    """生成带时间戳的默认 JSONL Trace 文件路径。"""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    rid = run_id or uuid.uuid4().hex[:8]
    return base_dir / f"{ts}_{rid}.jsonl"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class RunTracer:
    """线程安全的单次任务轨迹记录器（支持落盘 JSONL、费用实时累加与路由事件追踪）。"""

    def __init__(
        self,
        *,
        model: str,
        workspace: Path | None = None,
        task_id: str = "",
        strategy: str = "baseline",
        trace_path: Path | None = None,
        run_id: str | None = None,
    ) -> None:
        self.run_id = run_id or uuid.uuid4().hex[:8]
        self.model = model
        self.workspace = str(workspace) if workspace is not None else ""
        self.task_id = task_id
        self.strategy = strategy
        self.trace_path = trace_path
        self._lock = threading.Lock()
        self._start_perf = time.perf_counter()
        self._pricing_period = "peak" if is_deepseek_peak_hour() else "off_peak"

        # 累计指标
        self._main_steps = 0
        self._llm_calls = 0
        self._subagent_llm_calls = 0
        self._tool_calls = 0
        self._tool_errors = 0
        self._tool_error_by_type: dict[str, int] = {}
        self._tool_count_by_name: dict[str, int] = {}
        self._models_used: dict[str, int] = {}
        self._route_retries = 0
        self._route_fallbacks = 0
        self._prompt_tokens = 0
        self._cached_tokens = 0
        self._completion_tokens = 0
        self._cost_cny = 0.0
        self._llm_latency_ms = 0.0
        self._tool_latency_ms = 0.0
        self._context_prunes = 0
        self._context_compacts = 0
        self._truncated_tool_outputs = 0
        self._events: list[dict] = []
        self._summary: dict | None = None

        if self.trace_path is not None:
            self.trace_path.parent.mkdir(parents=True, exist_ok=True)

        self._write_event(
            {
                "type": "run_start",
                "run_id": self.run_id,
                "task_id": self.task_id,
                "strategy": self.strategy,
                "model": self.model,
                "pricing_period": self._pricing_period,
                "workspace": self.workspace,
            }
        )

    @property
    def summary(self) -> dict | None:
        return self._summary

    @property
    def current_cost_cny(self) -> float:
        """线程安全返回当前累计已产生费用（元），供预算硬熔断器实时核对。"""
        with self._lock:
            return self._cost_cny

    def _write_event(self, payload: dict) -> None:
        event = {"ts": _utc_now_iso(), **payload}
        self._events.append(event)
        if self.trace_path is not None:
            with self.trace_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(event, ensure_ascii=False) + "\n")

    def record_llm_call(
        self,
        *,
        step: int,
        model: str,
        latency_ms: float,
        usage: UsageInfo | None,
        tool_call_names: list[str],
        is_subagent: bool = False,
        phase: str = "execute",
    ) -> float:
        """记录一次 LLM 调用并返回估算费用（元）。"""
        cost = estimate_cost_cny(model, usage)
        with self._lock:
            self._llm_calls += 1
            self._models_used[model] = self._models_used.get(model, 0) + 1
            if is_subagent:
                self._subagent_llm_calls += 1
            else:
                self._main_steps += 1
            self._llm_latency_ms += latency_ms
            if usage is not None:
                self._prompt_tokens += usage.prompt_tokens
                self._cached_tokens += usage.cached_tokens
                self._completion_tokens += usage.completion_tokens
                self._cost_cny += cost
            self._write_event(
                {
                    "type": "llm_call",
                    "run_id": self.run_id,
                    "phase": phase,
                    "step": step,
                    "is_subagent": is_subagent,
                    "model": model,
                    "latency_ms": round(latency_ms, 1),
                    "prompt_tokens": usage.prompt_tokens if usage else 0,
                    "cached_tokens": usage.cached_tokens if usage else 0,
                    "completion_tokens": usage.completion_tokens if usage else 0,
                    "cache_hit_rate": round(usage.cache_hit_rate, 4) if usage else 0.0,
                    "cost_cny": round(cost, 6),
                    "tool_calls": tool_call_names,
                }
            )
        return cost

    def record_route_event(
        self,
        *,
        event_kind: str,
        role: str,
        primary_model: str,
        actual_model: str,
        reason: str = "",
        attempt: int = 1,
    ) -> None:
        """记录路由退避重试、主备降级（fallback）或费用熔断事件。"""
        with self._lock:
            if event_kind == "retry":
                self._route_retries += 1
            elif event_kind == "fallback":
                self._route_fallbacks += 1
            self._write_event(
                {
                    "type": "route_event",
                    "run_id": self.run_id,
                    "event_kind": event_kind,
                    "role": role,
                    "primary_model": primary_model,
                    "actual_model": actual_model,
                    "attempt": attempt,
                    "reason": reason[:240],
                }
            )

    def record_tool_call(
        self,
        *,
        step: int,
        tool_name: str,
        args_preview: str,
        latency_ms: float,
        ok: bool,
        error_type: str,
        output_chars: int,
        truncated: bool = False,
        is_subagent: bool = False,
        phase: str = "execute",
    ) -> None:
        """记录一次工具执行及状态分类。"""
        with self._lock:
            self._tool_calls += 1
            self._tool_latency_ms += latency_ms
            self._tool_count_by_name[tool_name] = self._tool_count_by_name.get(tool_name, 0) + 1
            if truncated:
                self._truncated_tool_outputs += 1
            if not ok:
                self._tool_errors += 1
                err_key = error_type or "unknown"
                self._tool_error_by_type[err_key] = self._tool_error_by_type.get(err_key, 0) + 1
            self._write_event(
                {
                    "type": "tool_call",
                    "run_id": self.run_id,
                    "phase": phase,
                    "step": step,
                    "is_subagent": is_subagent,
                    "tool": tool_name,
                    "args_preview": args_preview[:200],
                    "latency_ms": round(latency_ms, 1),
                    "ok": ok,
                    "error_type": error_type,
                    "output_chars": output_chars,
                    "truncated": truncated,
                }
            )

    def record_context_event(self, *, step: int, event_type: str, detail: str) -> None:
        """记录上下文清理（prune）或摘要压缩（compact）事件。"""
        with self._lock:
            if event_type == "prune":
                self._context_prunes += 1
            elif event_type == "compact":
                self._context_compacts += 1
            self._write_event(
                {
                    "type": "context_event",
                    "run_id": self.run_id,
                    "step": step,
                    "event_type": event_type,
                    "detail": detail,
                }
            )

    def finish(self, *, status: str, final_reply_preview: str = "") -> dict:
        """封口本次运行并写入 run_summary 汇总事件。"""
        total_ms = (time.perf_counter() - self._start_perf) * 1000.0
        with self._lock:
            cache_rate = (
                self._cached_tokens / self._prompt_tokens
                if self._prompt_tokens > 0
                else 0.0
            )
            summary = {
                "run_id": self.run_id,
                "task_id": self.task_id,
                "strategy": self.strategy,
                "model": self.model,
                "models_used": dict(self._models_used),
                "pricing_period": self._pricing_period,
                "status": status,
                "steps": self._main_steps,
                "llm_calls": self._llm_calls,
                "subagent_llm_calls": self._subagent_llm_calls,
                "tool_calls": self._tool_calls,
                "tool_errors": self._tool_errors,
                "tool_error_by_type": dict(self._tool_error_by_type),
                "tool_count_by_name": dict(self._tool_count_by_name),
                "route_retries": self._route_retries,
                "route_fallbacks": self._route_fallbacks,
                "truncated_tool_outputs": self._truncated_tool_outputs,
                "prompt_tokens": self._prompt_tokens,
                "cached_tokens": self._cached_tokens,
                "completion_tokens": self._completion_tokens,
                "total_tokens": self._prompt_tokens + self._completion_tokens,
                "cache_hit_rate": round(cache_rate, 4),
                "cost_cny": round(self._cost_cny, 6),
                "total_latency_ms": round(total_ms, 1),
                "llm_latency_ms": round(self._llm_latency_ms, 1),
                "tool_latency_ms": round(self._tool_latency_ms, 1),
                "context_prunes": self._context_prunes,
                "context_compacts": self._context_compacts,
                "trace_path": str(self.trace_path) if self.trace_path else "",
            }
            self._summary = summary
            self._write_event(
                {
                    "type": "run_summary",
                    **summary,
                    "final_reply_preview": final_reply_preview[:300],
                }
            )
            return summary


def format_summary_line(summary: dict) -> str:
    """将 run_summary 压缩成一行易读的终端账单。"""
    cache_pct = summary.get("cache_hit_rate", 0.0) * 100.0
    sec = summary.get("total_latency_ms", 0.0) / 1000.0
    cost = summary.get("cost_cny", 0.0)
    period = "峰" if summary.get("pricing_period") == "peak" else "谷"
    models = summary.get("models_used") or {}
    model_str = ",".join(f"{k}:{v}" for k, v in models.items()) if models else summary.get("model", "")
    extra = ""
    if summary.get("route_fallbacks") or summary.get("route_retries"):
        extra = f" | retry={summary.get('route_retries', 0)}/fb={summary.get('route_fallbacks', 0)}"
    return (
        f"[Trace] status={summary.get('status')} | models=[{model_str}] | steps={summary.get('steps')} | "
        f"tools={summary.get('tool_calls')}(err={summary.get('tool_errors')}){extra} | "
        f"tokens={summary.get('prompt_tokens')}+{summary.get('completion_tokens')} "
        f"(cache {cache_pct:.1f}%) | 耗时 {sec:.1f}s | 约 ¥{cost:.4f}({period})"
    )


def load_trace_events(trace_path: Path) -> list[dict]:
    """读取 JSONL Trace 文件中的所有事件。"""
    events: list[dict] = []
    for raw in trace_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        events.append(json.loads(line))
    return events
