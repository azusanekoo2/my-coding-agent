"""支持 AGENTS.md、/plan 只读计划模式与并行只读子 Agent（delegate）的主循环。"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import json
import os
from pathlib import Path
import platform
import sys
import time

from openai import OpenAI

from context import (
    COMPACT_TOKEN_THRESHOLD,
    PRUNE_TOKEN_THRESHOLD,
    compact_messages,
    prune_old_tool_results,
    truncate_output,
)
from hooks import HookManager
from llm_router import (
    BudgetExceededError,
    DEFAULT_FAST_MODEL,
    DEFAULT_STRONG_MODEL,
    ModelRouter,
)
from mcp_client import DEFAULT_MCP_CONFIG, MCPManager
from reviewer import ActionReviewer
from safety import UndoManager
from sandbox import CommandSandbox
from session import clear_session, load_session, save_session
from skills import build_skills_section
from tools import READ_ONLY_TOOLS, execute, get_schemas
from tracer import (
    RunTracer,
    UsageInfo,
    classify_tool_result,
    default_trace_path,
    estimate_cost_cny,
    extract_usage,
    format_summary_line,
)

MODEL = os.environ.get("MODEL", DEFAULT_FAST_MODEL)
STRONG_MODEL = os.environ.get("STRONG_MODEL", DEFAULT_STRONG_MODEL)
BASE_URL = os.environ.get("BASE_URL", "https://api.deepseek.com")
MAX_STEPS = 15
SUBAGENT_MAX_STEPS = 8
MAX_AGENTS_MD_CHARS = 8_000

SYSTEM_PROMPT = (
    "你是一个本地编程助手，在用户指定的工作区目录内完成任务。\n"
    "工作原则：\n"
    "1. 定位函数、配置或报错时，优先用 search_text 找到文件和行号，再用 read_file 指定行号区间读取。\n"
    "2. 需要跨多个文件做大范围只读调研时，可调用 delegate 派发只读子 Agent（支持一次并行派发多个）。\n"
    "3. 修改已有文件优先使用 edit_file；新建文件使用 write_file。\n"
    "4. 修改完成后，如果有测试请用 run_command 运行验证，不要编造未运行的测试结果。\n"
    "5. 如果用户拒绝了某次写入或命令执行，不要强行重试同一操作，应停止或询问用户。\n"
)

SUBAGENT_PROMPT = (
    "你是一个只读代码调研子 Agent，在用户工作区内完成主 Agent 分配的调研任务。\n"
    "你只能使用只读工具（list_dir / read_file / search_text），不能修改文件，也不能再派发子 Agent。\n"
    "调研完成后，用简洁、结构化的中文汇报关键文件路径、行号和结论。"
)


def build_system_prompt(workspace: Path, sandbox: CommandSandbox | None = None) -> str:
    """构建系统提示词：注入运行环境（含沙箱环境）、Skills 简短目录，以及工作区 AGENTS.md 规范。"""
    if sandbox is not None and sandbox.active and sandbox.backend == "docker":
        env_line = (
            "\n运行环境：run_command 运行在断网的 Linux Docker 沙箱容器内"
            "（工作目录 /workspace，默认 Shell=sh，无法访问宿主机 .venv）。"
            "请使用 POSIX/Linux 命令（如 python、ls），不要使用 Windows cmd 专属命令或宿主机绝对路径。\n"
        )
    else:
        shell_name = "cmd.exe" if os.name == "nt" else "sh"
        env_line = (
            f"\n运行环境：OS={platform.system()}，run_command 默认 Shell={shell_name}，"
            f"Python 解释器={sys.executable}。请避免使用不兼容当前 Shell 或会阻塞等待输入的命令。\n"
        )
    base = f"{SYSTEM_PROMPT}{env_line}{build_skills_section(workspace)}"
    agents_md = workspace / "AGENTS.md"
    if not agents_md.is_file():
        return base
    try:
        notes = agents_md.read_text(encoding="utf-8").strip()
    except OSError:
        return base
    if not notes:
        return base
    notes = truncate_output(notes, max_chars=MAX_AGENTS_MD_CHARS)
    return f"{base}\n---\n当前项目规范（来自 AGENTS.md）：\n{notes}\n"


DEFAULT_ENV_FILE = Path.home() / ".my_coding_agent" / ".env"


def _load_env_file(path: Path) -> None:
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


def load_dotenv(env_path: Path | None = None) -> None:
    """加载 .env（默认优先工作区外的 ~/.my_coding_agent/.env，再兼容项目内 .env；不覆盖已有环境变量）。"""
    if env_path is not None:
        _load_env_file(env_path)
        return
    _load_env_file(DEFAULT_ENV_FILE)
    _load_env_file(Path(__file__).resolve().parent / ".env")


def make_client() -> OpenAI:
    load_dotenv()
    api_key = os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("API_KEY")
    if not api_key:
        raise SystemExit(
            f"请先在环境变量或 {DEFAULT_ENV_FILE} 中设置 DEEPSEEK_API_KEY（或 API_KEY）。"
        )
    return OpenAI(api_key=api_key, base_url=BASE_URL)


@dataclass
class _StreamFunction:
    name: str
    arguments: str


@dataclass
class _StreamToolCall:
    id: str
    function: _StreamFunction


class AutoApproveReviewer:
    """非交互 Headless / 隔离评测专用放行器（仍保留 safe_path 与高危命令硬拦截）。"""

    enabled = True

    def begin_turn(self, user_goal: str) -> None:
        return None

    def approve(
        self,
        title: str,
        plain_detail: str,
        *,
        display_detail: str | None = None,
    ) -> tuple[bool, str]:
        return True, ""


def _call_model(
    client: OpenAI,
    messages: list[dict],
    schemas: list[dict],
    *,
    stream: bool,
    stream_header: str = "\n助手> ",
    model: str | None = None,
    router: ModelRouter | None = None,
    role: str = "execute",
    tracer: RunTracer | None = None,
    quiet: bool = False,
) -> tuple[dict, list, UsageInfo | None, str]:
    """调用大模型，统一返回 (assistant_msg_dict, tool_calls, UsageInfo, actual_model)。"""
    active_model = model or MODEL
    if not stream:
        if router is not None:
            resp, actual_model = router.create_completion(
                role=role,
                messages=messages,
                tools=schemas,
                stream=False,
                override_model=model,
                tracer=tracer,
                quiet=quiet,
            )
        else:
            actual_model = active_model
            resp = client.chat.completions.create(
                model=active_model,
                messages=messages,
                tools=schemas,
            )
        msg = resp.choices[0].message
        usage = extract_usage(getattr(resp, "usage", None))
        dumped = msg.model_dump(exclude_none=True)
        # 兼容思考模型（如 deepseek-v4-pro / reasoner）多轮工具调用的 reasoning_content 透传
        reasoning = getattr(msg, "reasoning_content", None)
        if reasoning is not None and "reasoning_content" not in dumped:
            dumped["reasoning_content"] = reasoning
        return dumped, list(msg.tool_calls or []), usage, actual_model

    # 流式模式：逐块打印文本，同时按 index 拼接碎片化的 tool_calls 与 reasoning_content
    if router is not None:
        chunks, actual_model = router.create_completion(
            role=role,
            messages=messages,
            tools=schemas,
            stream=True,
            override_model=model,
            tracer=tracer,
            quiet=quiet,
        )
    else:
        actual_model = active_model
        chunks = client.chat.completions.create(
            model=active_model,
            messages=messages,
            tools=schemas,
            stream=True,
            stream_options={"include_usage": True},
        )
    content_parts: list[str] = []
    reasoning_parts: list[str] = []
    tool_buffers: dict[int, dict[str, str]] = {}
    usage: UsageInfo | None = None
    printed_header = False

    for chunk in chunks:
        chunk_usage = getattr(chunk, "usage", None)
        if chunk_usage:
            usage = extract_usage(chunk_usage)
        if not chunk.choices:
            continue
        delta = chunk.choices[0].delta
        if getattr(delta, "reasoning_content", None):
            reasoning_parts.append(delta.reasoning_content)
        if getattr(delta, "content", None):
            if not printed_header:
                print(stream_header, end="", flush=True)
                printed_header = True
            print(delta.content, end="", flush=True)
            content_parts.append(delta.content)
        for tc in getattr(delta, "tool_calls", None) or []:
            buf = tool_buffers.setdefault(tc.index, {"id": "", "name": "", "arguments": ""})
            if getattr(tc, "id", None):
                buf["id"] = tc.id
            fn = getattr(tc, "function", None)
            if fn:
                if getattr(fn, "name", None):
                    buf["name"] += fn.name
                if getattr(fn, "arguments", None):
                    buf["arguments"] += fn.arguments

    if printed_header:
        print("\n", flush=True)

    full_content = "".join(content_parts)
    tool_calls = [
        _StreamToolCall(
            id=buf["id"],
            function=_StreamFunction(name=buf["name"], arguments=buf["arguments"]),
        )
        for _, buf in sorted(tool_buffers.items())
    ]
    assistant_msg: dict = {"role": "assistant", "content": full_content}
    if reasoning_parts:
        assistant_msg["reasoning_content"] = "".join(reasoning_parts)
    if tool_calls:
        assistant_msg["tool_calls"] = [
            {
                "id": c.id,
                "type": "function",
                "function": {"name": c.function.name, "arguments": c.function.arguments},
            }
            for c in tool_calls
        ]
    return assistant_msg, tool_calls, usage, actual_model


def run_subagent(
    client: OpenAI,
    workspace: Path,
    undo: UndoManager,
    task: str,
    index: int,
    *,
    tracer: RunTracer | None = None,
    model: str | None = None,
    router: ModelRouter | None = None,
    quiet: bool = False,
) -> str:
    """用全新的独立上下文运行一个只读子 Agent（物理禁止写入与嵌套 delegate）。"""
    tag = f"[子Agent #{index}]"
    if not quiet:
        print(f"{tag} 启动调研: {task[:80]}")
    sub_messages = [
        {"role": "system", "content": SUBAGENT_PROMPT},
        {"role": "user", "content": task},
    ]
    report = run_turn(
        client,
        sub_messages,
        workspace,
        undo,
        allowed_tools=READ_ONLY_TOOLS,
        max_steps=SUBAGENT_MAX_STEPS,
        log_prefix=f"  {tag} ",
        track_undo=False,
        stream=False,
        loaded_notes=set(),
        tracer=tracer,
        model=None if router is not None else model,
        router=router,
        role="subagent",
        is_subagent=True,
        quiet=quiet,
    )
    if not quiet:
        print(f"{tag} 调研完成")
    return report


def _execute_tool_calls(
    tool_calls: list,
    client: OpenAI,
    workspace: Path,
    undo: UndoManager,
    allowed_tools: set[str] | None,
    log_prefix: str,
    mcp: MCPManager | None = None,
    reviewer: ActionReviewer | None = None,
    loaded_notes: set[Path] | None = None,
    hooks: HookManager | None = None,
    sandbox: CommandSandbox | None = None,
    *,
    step: int = 0,
    tracer: RunTracer | None = None,
    model: str | None = None,
    router: ModelRouter | None = None,
    is_subagent: bool = False,
    phase: str = "execute",
    quiet: bool = False,
) -> dict[str, str]:
    """执行本步所有工具调用：多个 delegate 并行执行，其余工具按顺序执行。"""
    results: dict[str, str] = {}
    delegate_jobs: list[tuple[str, str, str]] = []
    normal_calls = []

    for call in tool_calls:
        name = call.function.name
        raw_args = call.function.arguments or "{}"
        if not quiet:
            print(f"{log_prefix}[工具] {name}({raw_args[:100]})")

        try:
            args = json.loads(raw_args)
        except json.JSONDecodeError:
            err_msg = "Error: 工具参数不是合法 JSON，请检查后重试。"
            results[call.id] = err_msg
            if tracer is not None:
                tracer.record_tool_call(
                    step=step,
                    tool_name=name,
                    args_preview=raw_args,
                    latency_ms=0.0,
                    ok=False,
                    error_type="json_error",
                    output_chars=len(err_msg),
                    is_subagent=is_subagent,
                    phase=phase,
                )
            continue

        if name == "delegate":
            if allowed_tools is not None and "delegate" not in allowed_tools:
                err_msg = "Error: 当前模式禁止调用 delegate（不允许嵌套或只读计划模式限制）。"
                results[call.id] = err_msg
                if tracer is not None:
                    tracer.record_tool_call(
                        step=step,
                        tool_name=name,
                        args_preview=raw_args,
                        latency_ms=0.0,
                        ok=False,
                        error_type="tool_error",
                        output_chars=len(err_msg),
                        is_subagent=is_subagent,
                        phase=phase,
                    )
            elif not isinstance(args.get("task"), str) or not args["task"].strip():
                err_msg = "Error: delegate 需要非空的字符串参数 task。"
                results[call.id] = err_msg
                if tracer is not None:
                    tracer.record_tool_call(
                        step=step,
                        tool_name=name,
                        args_preview=raw_args,
                        latency_ms=0.0,
                        ok=False,
                        error_type="tool_error",
                        output_chars=len(err_msg),
                        is_subagent=is_subagent,
                        phase=phase,
                    )
            else:
                delegate_jobs.append((call.id, args["task"].strip(), raw_args))
        else:
            normal_calls.append((call.id, name, args, raw_args))

    # 并行执行多个只读子 Agent
    if len(delegate_jobs) > 1:
        if not quiet:
            print(f"{log_prefix}[并行] 同时启动 {len(delegate_jobs)} 个只读子 Agent...")
        t0_del = time.perf_counter()
        with ThreadPoolExecutor(max_workers=min(4, len(delegate_jobs))) as pool:
            futures = {
                call_id: (
                    raw_args,
                    pool.submit(
                        run_subagent,
                        client,
                        workspace,
                        undo,
                        task,
                        idx,
                        tracer=tracer,
                        model=model,
                        router=router,
                        quiet=quiet,
                    ),
                )
                for idx, (call_id, task, raw_args) in enumerate(delegate_jobs, start=1)
            }
            for call_id, (raw_args, future) in futures.items():
                try:
                    res = future.result()
                except Exception as exc:
                    res = f"Error: 子 Agent 执行失败 -> {exc}"
                results[call_id] = res
                if tracer is not None:
                    ok, err_type = classify_tool_result("delegate", res)
                    tracer.record_tool_call(
                        step=step,
                        tool_name="delegate",
                        args_preview=raw_args,
                        latency_ms=(time.perf_counter() - t0_del) * 1000.0,
                        ok=ok,
                        error_type=err_type,
                        output_chars=len(res),
                        is_subagent=is_subagent,
                        phase=phase,
                    )
    elif len(delegate_jobs) == 1:
        call_id, task, raw_args = delegate_jobs[0]
        t0_del = time.perf_counter()
        res = run_subagent(
            client, workspace, undo, task, 1, tracer=tracer, model=model, router=router, quiet=quiet
        )
        results[call_id] = res
        if tracer is not None:
            ok, err_type = classify_tool_result("delegate", res)
            tracer.record_tool_call(
                step=step,
                tool_name="delegate",
                args_preview=raw_args,
                latency_ms=(time.perf_counter() - t0_del) * 1000.0,
                ok=ok,
                error_type=err_type,
                output_chars=len(res),
                is_subagent=is_subagent,
                phase=phase,
            )

    # 普通工具按顺序执行（避免多个交互确认同时抢占终端 input）
    for call_id, name, args, raw_args in normal_calls:
        t0 = time.perf_counter()
        if hooks is not None:
            blocked = hooks.run_pre(name, args)
            if blocked is not None:
                results[call_id] = blocked
                if tracer is not None:
                    tracer.record_tool_call(
                        step=step,
                        tool_name=name,
                        args_preview=raw_args,
                        latency_ms=(time.perf_counter() - t0) * 1000.0,
                        ok=False,
                        error_type="hook_blocked",
                        output_chars=len(blocked),
                        is_subagent=is_subagent,
                        phase=phase,
                    )
                continue

        if mcp is not None and mcp.has_tool(name):
            if allowed_tools is not None and name not in allowed_tools:
                res = f"Error: 当前为只读模式，禁止调用外部 MCP 工具 -> {name}"
            else:
                res = mcp.call_tool(name, args)
        else:
            res = execute(
                name,
                args,
                workspace,
                undo,
                allowed=allowed_tools,
                reviewer=reviewer,
                loaded_notes=loaded_notes,
                sandbox=sandbox,
            )

        if hooks is not None and not res.startswith(("Error:", "用户拒绝", "审核模型拒绝")):
            res += hooks.run_post(name, args, res)
        results[call_id] = res
        if tracer is not None:
            ok, err_type = classify_tool_result(name, res)
            truncated = len(res) > len(truncate_output(res))
            tracer.record_tool_call(
                step=step,
                tool_name=name,
                args_preview=raw_args,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                ok=ok,
                error_type=err_type,
                output_chars=len(res),
                truncated=truncated,
                is_subagent=is_subagent,
                phase=phase,
            )

    return results


def run_turn(
    client: OpenAI,
    messages: list[dict],
    workspace: Path,
    undo: UndoManager,
    allowed_tools: set[str] | None = None,
    max_steps: int = MAX_STEPS,
    log_prefix: str = "",
    track_undo: bool = True,
    token_state: dict[str, int] | None = None,
    mcp: MCPManager | None = None,
    stream: bool = False,
    stream_header: str = "\n助手> ",
    reviewer: ActionReviewer | None = None,
    loaded_notes: set[Path] | None = None,
    hooks: HookManager | None = None,
    sandbox: CommandSandbox | None = None,
    *,
    tracer: RunTracer | None = None,
    model: str | None = None,
    router: ModelRouter | None = None,
    role: str | None = None,
    is_subagent: bool = False,
    phase: str = "execute",
    quiet: bool = False,
    step_budget_warning: bool = False,
    preserve_tool_schemas: bool = False,
) -> str:
    """执行一轮任务；主 Agent 与只读子 Agent 共享同一套核心循环。"""
    active_model = model or (router.fast_model if router is not None else MODEL)
    effective_role = role or ("subagent" if is_subagent else phase)
    if track_undo:
        undo.begin_turn()
    if token_state is None:
        token_state = {"prompt_tokens": 0}
    extra_schemas = mcp.get_schemas() if mcp is not None else None
    # preserve_tool_schemas=True 时发给 API 的 tools 前缀保持固定（防击穿 Prompt Cache），
    # 写权限仍由 _execute_tool_calls + tools.execute 的 allowed_tools 物理硬拦截。
    schema_filter = None if preserve_tool_schemas else allowed_tools
    schemas = get_schemas(schema_filter, extra_schemas=extra_schemas)
    try:
        for step in range(1, max_steps + 1):
            if router is not None:
                router.check_budget(tracer)

            if token_state["prompt_tokens"] >= PRUNE_TOKEN_THRESHOLD:
                pruned = prune_old_tool_results(messages)
                if pruned:
                    token_state["prompt_tokens"] = 0
                    if tracer is not None:
                        tracer.record_context_event(
                            step=step, event_type="prune", detail=f"清理 {pruned} 条旧工具输出"
                        )
                    if not quiet:
                        print(f"{log_prefix}[上下文] 已清理 {pruned} 条较早的工具输出")
                elif token_state["prompt_tokens"] >= COMPACT_TOKEN_THRESHOLD:
                    compact_model = router.fast_model if router is not None else active_model
                    compacted_msgs, did_compact = compact_messages(
                        client, compact_model, messages, keep_recent_turns=2
                    )
                    if did_compact:
                        messages[:] = compacted_msgs
                        token_state["prompt_tokens"] = 0
                        if tracer is not None:
                            tracer.record_context_event(
                                step=step, event_type="compact", detail="自动摘要压缩较早对话"
                            )
                        if not quiet:
                            print(f"{log_prefix}[上下文] 旧工具输出已清无可清，已自动摘要压缩较早对话")

            t0_llm = time.perf_counter()
            assistant_msg, tool_calls, usage, actual_model = _call_model(
                client,
                messages,
                schemas,
                stream=stream,
                stream_header=stream_header,
                model=model,
                router=router,
                role=effective_role,
                tracer=tracer,
                quiet=quiet,
            )
            llm_ms = (time.perf_counter() - t0_llm) * 1000.0
            tc_names = [c.function.name for c in tool_calls]

            if tracer is not None:
                step_cost = tracer.record_llm_call(
                    step=step,
                    model=actual_model,
                    latency_ms=llm_ms,
                    usage=usage,
                    tool_call_names=tc_names,
                    is_subagent=is_subagent,
                    phase=phase,
                )
            else:
                step_cost = estimate_cost_cny(actual_model, usage)

            if usage is not None:
                token_state["prompt_tokens"] = usage.prompt_tokens
                if not quiet:
                    cache_part = (
                        f" (cache={usage.cached_tokens}, {usage.cache_hit_rate * 100:.0f}%)"
                        if usage.cached_tokens > 0
                        else ""
                    )
                    print(
                        f"{log_prefix}[Token:{actual_model}] prompt={usage.prompt_tokens}{cache_part}, "
                        f"completion={usage.completion_tokens}, 约 ¥{step_cost:.4f}"
                    )

            messages.append(assistant_msg)

            if not tool_calls:
                token_state["hit_max_steps"] = 0
                return assistant_msg.get("content") or ""

            if router is not None:
                router.check_budget(tracer)

            results = _execute_tool_calls(
                tool_calls,
                client,
                workspace,
                undo,
                allowed_tools,
                log_prefix,
                mcp=mcp,
                reviewer=reviewer,
                loaded_notes=loaded_notes,
                hooks=hooks,
                sandbox=sandbox,
                step=step,
                tracer=tracer,
                model=model,
                router=router,
                is_subagent=is_subagent,
                phase=phase,
                quiet=quiet,
            )
            remaining_steps = max_steps - step
            budget_note = (
                f"\n[系统提醒: 当前轮次仅剩 {remaining_steps} 步工具调用预算，请尽快完成验证并直接输出最终结论。]"
                if step_budget_warning and 0 < remaining_steps <= 2
                else ""
            )
            for idx, call in enumerate(tool_calls):
                body = truncate_output(results[call.id])
                if budget_note and idx == len(tool_calls) - 1:
                    body += budget_note
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": body,
                    }
                )
        token_state["hit_max_steps"] = 1
        return "（已达到最大工具调用步数，停止本轮执行。）"
    finally:
        if track_undo:
            undo.commit_turn()


def run_headless_task(
    workspace: Path,
    prompt: str,
    *,
    client: OpenAI | None = None,
    model: str | None = None,
    plan_model: str | None = None,
    fallback_model: str | None = None,
    router: ModelRouter | None = None,
    max_cost_cny: float | None = None,
    max_steps: int = MAX_STEPS,
    sandbox_mode: str = "off",
    plan_first: bool = False,
    allowed_tools: set[str] | None = None,
    system_prompt_extra: str = "",
    trace_path: Path | None = None,
    task_id: str = "",
    strategy: str = "baseline",
    quiet: bool = True,
    step_budget_warning: bool = False,
    preserve_plan_cache: bool = False,
    explicit_readonly_ban: bool = False,
) -> dict:
    """非交互单次任务入口（专供 Benchmark 自动化考场与 --prompt CLI 使用）。"""
    ws = workspace.resolve()
    active_model = model or MODEL
    active_client = client if client is not None else make_client()
    active_router = router
    if active_router is None and (plan_model is not None or fallback_model is not None or max_cost_cny is not None):
        active_router = ModelRouter.from_config_file(
            default_client=active_client,
            fast_model=active_model,
            strong_model=plan_model or STRONG_MODEL,
            fallback_model=fallback_model,
            max_cost_cny=max_cost_cny,
        )

    undo = UndoManager()
    sandbox = CommandSandbox(sandbox_mode)
    reviewer = AutoApproveReviewer()
    loaded_notes: set[Path] = set()
    token_state: dict[str, int] = {"prompt_tokens": 0, "hit_max_steps": 0}
    tracer = RunTracer(
        model=active_model,
        workspace=ws,
        task_id=task_id,
        strategy=strategy,
        trace_path=trace_path,
    )

    system_prompt = build_system_prompt(ws, sandbox=sandbox)
    if system_prompt_extra:
        system_prompt = f"{system_prompt}\n{system_prompt_extra.strip()}\n"

    messages: list[dict] = [{"role": "system", "content": system_prompt}]
    reply = ""
    error_msg = ""
    status = "completed"

    try:
        if plan_first:
            ban_note = (
                "本阶段仅允许调用只读工具（list_dir / read_file / search_text / git_status / git_diff / load_skill），"
                "严禁调用 write_file / edit_file / run_command / delegate。"
                if explicit_readonly_ban
                else "请先使用只读工具调研工作区代码，不要修改任何文件。"
            )
            plan_prompt = (
                f"【只读计划模式】{ban_note}"
                "针对以下任务输出简洁清晰的修改计划（涉及文件、根因、改动点、验证命令）：\n"
                f"{prompt}"
            )
            messages.append({"role": "user", "content": plan_prompt})
            run_turn(
                active_client,
                messages,
                ws,
                undo,
                allowed_tools=READ_ONLY_TOOLS,
                max_steps=min(8, max_steps),
                token_state=token_state,
                stream=False,
                loaded_notes=loaded_notes,
                tracer=tracer,
                model=None if active_router is not None else (plan_model or active_model),
                router=active_router,
                role="plan",
                phase="plan",
                quiet=quiet,
                preserve_tool_schemas=preserve_plan_cache,
            )
            messages.append(
                {
                    "role": "user",
                    "content": "请按上述计划开始修改文件，并务必运行相关测试验证所有改动后再结束。",
                }
            )
        else:
            messages.append({"role": "user", "content": prompt})

        reply = run_turn(
            active_client,
            messages,
            ws,
            undo,
            allowed_tools=allowed_tools,
            max_steps=max_steps,
            token_state=token_state,
            stream=False,
            reviewer=reviewer,
            loaded_notes=loaded_notes,
            sandbox=sandbox,
            tracer=tracer,
            model=None if active_router is not None else active_model,
            router=active_router,
            role="execute",
            phase="execute",
            quiet=quiet,
            step_budget_warning=step_budget_warning,
        )
        if token_state.get("hit_max_steps"):
            status = "max_steps"
    except BudgetExceededError as exc:
        status = "budget_exceeded"
        error_msg = str(exc)
    except Exception as exc:
        status = "error"
        error_msg = f"{type(exc).__name__}: {exc}"
    finally:
        sandbox.close()

    summary = tracer.finish(status=status, final_reply_preview=reply or error_msg)
    return {
        "status": status,
        "reply": reply,
        "error": error_msg,
        "summary": summary,
    }


def main() -> None:
    for stdio in (sys.stdout, sys.stderr):
        if hasattr(stdio, "reconfigure"):
            stdio.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="本地 Coding Agent（纯 OpenAI SDK + DeepSeek）")
    parser.add_argument("workspace", nargs="?", default=".", help="工作区目录，默认当前目录")
    parser.add_argument("--session", dest="session_name", help="会话名称，传入后自动保存/恢复历史对话")
    parser.add_argument(
        "--mcp-config",
        type=Path,
        default=DEFAULT_MCP_CONFIG,
        help=f"MCP 配置文件路径（默认 {DEFAULT_MCP_CONFIG}）",
    )
    parser.add_argument(
        "--no-auto-approve",
        action="store_true",
        help="关闭默认开启的 AI 审核官，改为所有写入和命令一律人工确认",
    )
    parser.add_argument(
        "--sandbox",
        nargs="?",
        const="auto",
        default="off",
        choices=["off", "auto", "docker", "bwrap", "seatbelt"],
        help="启用 OS 级命令沙箱（不传值默认 auto：Windows 走 Docker，Linux 走 bwrap，macOS 走 sandbox-exec）",
    )
    parser.add_argument("--prompt", help="非交互模式：直接执行单次任务并退出")
    parser.add_argument("--yes", action="store_true", help="配合 --prompt 自动放行写入与普通命令（仍保留高危硬拦截）")
    parser.add_argument("--plan-first", action="store_true", help="配合 --prompt 先只读调研规划再修改")
    parser.add_argument("--model", default=MODEL, help=f"常规执行快模型（默认 {MODEL}）")
    parser.add_argument("--plan-model", default=STRONG_MODEL, help=f"规划阶段强模型（默认 {STRONG_MODEL}）")
    parser.add_argument("--fallback-model", default=None, help="主模型失败时的备选降级模型（可选）")
    parser.add_argument("--max-cost", type=float, default=None, help="单次任务费用硬熔断上限（人民币元，默认不限）")
    parser.add_argument("--max-steps", type=int, default=MAX_STEPS, help=f"单轮最大工具步数（默认 {MAX_STEPS}）")
    parser.add_argument(
        "--trace",
        nargs="?",
        const="auto",
        default=None,
        help="开启 JSONL Trace 记录（不传路径则自动存到 ~/.my_coding_agent/traces/）",
    )
    args = parser.parse_args()

    workspace = Path(args.workspace).resolve()
    if not workspace.is_dir():
        raise SystemExit(f"工作区目录不存在: {workspace}")

    trace_path: Path | None = None
    if args.trace == "auto":
        trace_path = default_trace_path()
    elif args.trace:
        trace_path = Path(args.trace).resolve()

    if args.prompt:
        if not args.yes and args.sandbox == "off":
            raise SystemExit("安全提示：非交互 --prompt 模式请显式传 --yes（隔离目录）或 --sandbox。")
        outcome = run_headless_task(
            workspace,
            args.prompt,
            model=args.model,
            plan_model=args.plan_model,
            fallback_model=args.fallback_model,
            max_cost_cny=args.max_cost,
            max_steps=args.max_steps,
            sandbox_mode=args.sandbox,
            plan_first=args.plan_first,
            preserve_plan_cache=True,
            explicit_readonly_ban=True,
            trace_path=trace_path,
            quiet=False,
        )
        if outcome["reply"]:
            print(f"\n助手> {outcome['reply']}\n")
        if outcome["error"]:
            print(f"错误> {outcome['error']}\n", file=sys.stderr)
        print(format_summary_line(outcome["summary"]))
        if trace_path:
            print(f"[Trace 文件] {trace_path}")
        if outcome["status"] == "error":
            raise SystemExit(1)
        return

    client = make_client()
    router = ModelRouter.from_config_file(
        default_client=client,
        fast_model=args.model,
        strong_model=args.plan_model,
        fallback_model=args.fallback_model,
        max_cost_cny=args.max_cost,
    )
    undo = UndoManager()
    mcp = MCPManager()
    hooks = HookManager(workspace)
    sandbox = CommandSandbox(args.sandbox)
    reviewer = ActionReviewer(
        client, args.model, workspace, enabled=not args.no_auto_approve
    )
    tracer = (
        RunTracer(model=args.model, workspace=workspace, trace_path=trace_path)
        if (trace_path is not None or args.max_cost is not None)
        else None
    )
    token_state = {"prompt_tokens": 0}
    loaded_notes: set[Path] = set()
    system_prompt = build_system_prompt(workspace, sandbox=sandbox)

    if args.session_name:
        try:
            messages, loaded = load_session(args.session_name, system_prompt)
        except ValueError as exc:
            raise SystemExit(f"会话名无效: {exc}") from exc
    else:
        messages, loaded = [{"role": "system", "content": system_prompt}], False

    mcp_tools = mcp.load_config(args.mcp_config)
    hook_count = hooks.load()

    try:
        has_agents_md = (workspace / "AGENTS.md").is_file()
        auto_status = "开启（退回 2 次转人工）" if reviewer.enabled else "关闭（全人工确认）"
        print(f"Coding Agent 已启动 | 模型: {MODEL} | 工作区: {workspace}")
        print(f"AI 权限审核官：{auto_status}")
        if sandbox.active:
            print(f"OS 命令沙箱：已启用 ({sandbox.backend}，沙箱内普通命令免审放行)")
        elif sandbox.notice:
            print(f"OS 命令沙箱：{sandbox.notice}")
        if args.session_name:
            status = f"已恢复历史对话（共 {len(messages) - 1} 条消息）" if loaded else "新建持久化会话"
            print(f"会话 [{args.session_name}]：{status}")
        if mcp_tools:
            print(f"已接入 MCP 工具（{len(mcp_tools)} 个）: {', '.join(mcp_tools)}")
        if hook_count:
            print(f"已加载 Hooks（{hook_count} 条规则）")
        if has_agents_md:
            print("已自动加载工作区 AGENTS.md 规范。")
        print("命令：/plan <需求> | /auto（开关AI审核）| /undo | /compact | /clear | exit\n")

        while True:
            user_input = input("你> ").strip()
            if not user_input:
                continue
            if user_input in ("exit", "quit"):
                print("再见！")
                break
            if user_input == "/auto":
                reviewer.enabled = not reviewer.enabled
                state_text = "开启" if reviewer.enabled else "关闭（改为全人工确认）"
                print(f"\n系统> AI 权限审核官已{state_text}。\n")
                continue
            if user_input == "/undo":
                print(f"\n系统> {undo.undo()}\n")
                continue
            if user_input == "/compact":
                before = len(messages) - 1
                compacted_msgs, did_compact = compact_messages(
                    client, MODEL, messages, keep_recent_turns=0
                )
                if did_compact:
                    messages[:] = compacted_msgs
                    token_state["prompt_tokens"] = 0
                    loaded_notes.clear()
                    if args.session_name:
                        save_session(args.session_name, messages)
                    print(f"\n系统> 已将 {before} 条历史消息压缩为 1 条摘要。\n")
                else:
                    print("\n系统> 当前没有可压缩的历史对话。\n")
                continue
            if user_input == "/clear":
                messages = [{"role": "system", "content": build_system_prompt(workspace, sandbox=sandbox)}]
                token_state["prompt_tokens"] = 0
                loaded_notes.clear()
                if args.session_name:
                    clear_session(args.session_name)
                print("\n系统> 已清空当前对话历史。\n")
                continue

            if user_input.startswith("/plan "):
                goal = user_input[len("/plan ") :].strip()
                if not goal:
                    print("\n系统> 请在 /plan 后面输入具体需求。\n")
                    continue
                print("[模式] 进入只读计划模式（仅开放只读工具）")
                prompt = (
                    "【只读计划模式】本阶段仅允许调用只读工具（list_dir / read_file / search_text / git_status / git_diff / load_skill），"
                    "严禁调用 write_file / edit_file / run_command / delegate。"
                    f"针对以下需求输出清晰的修改计划（涉及文件、修改点、验证方式）：\n{goal}"
                )
                messages.append({"role": "user", "content": prompt})
                try:
                    run_turn(
                        client, messages, workspace, undo,
                        allowed_tools=READ_ONLY_TOOLS, token_state=token_state, mcp=mcp,
                        stream=True, stream_header="\n计划>\n", loaded_notes=loaded_notes,
                        tracer=tracer, router=router, role="plan", phase="plan",
                        preserve_tool_schemas=True,
                    )
                except BudgetExceededError as exc:
                    print(f"\n系统> {exc}\n")
                    continue
                if args.session_name:
                    save_session(args.session_name, messages)
                print("系统> 如认可上述计划，直接回复“按计划执行”即可开始修改。\n")
                continue

            # 由主程序直接记录用户终端原始输入，主模型无法篡改
            reviewer.begin_turn(user_input)
            messages.append({"role": "user", "content": user_input})
            try:
                run_turn(
                    client, messages, workspace, undo,
                    max_steps=args.max_steps,
                    token_state=token_state, mcp=mcp, stream=True,
                    reviewer=reviewer, loaded_notes=loaded_notes, hooks=hooks, sandbox=sandbox,
                    tracer=tracer, router=router, role="execute",
                )
            except BudgetExceededError as exc:
                print(f"\n系统> {exc}\n")
                continue
            if args.session_name:
                save_session(args.session_name, messages)
    finally:
        if tracer is not None:
            summary = tracer.finish(status="completed")
            print(format_summary_line(summary))
            print(f"[Trace 文件] {trace_path}")
        sandbox.close()
        mcp.close_all()


if __name__ == "__main__":
    main()
