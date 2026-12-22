"""Mini SWE-bench 自动化评测跑分器（支持策略消融对比与 Markdown 报告生成）。"""

import argparse
from datetime import datetime
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from agent import MAX_STEPS, MODEL, STRONG_MODEL, make_client, run_headless_task
from evals.verify_tasks import TASKS_DIR, run_hidden_tests

RUNS_DIR = Path(__file__).resolve().parent / "runs"

# 预置实验策略（方便直接做 A/B 工程消融对比）
STRATEGIES: dict[str, dict] = {
    "baseline": {
        "desc": "原生默认配置（直接执行）",
        "plan_first": False,
        "system_prompt_extra": "",
    },
    "v4_flash": {
        "desc": "全程 DeepSeek-V4.1-Flash（快模型直出基线）",
        "model": "deepseek-flash",
        "plan_first": False,
        "step_budget_warning": True,
        "system_prompt_extra": "",
    },
    "v4_routed": {
        "desc": "V4 分层路由（plan=deepseek-v4-pro 旗舰规划 + execute=deepseek-flash 快执行 + 固定 tools 缓存保活 + 点名禁调）",
        "model": "deepseek-flash",
        "plan_model": "deepseek-v4-pro",
        "plan_first": True,
        "preserve_plan_cache": True,
        "explicit_readonly_ban": True,
        "step_budget_warning": True,
        "system_prompt_extra": "",
    },
    "v4_pro": {
        "desc": "全程 DeepSeek-V4-Pro 旗舰强推理模型",
        "model": "deepseek-v4-pro",
        "plan_first": False,
        "step_budget_warning": True,
        "system_prompt_extra": "",
    },
    "plan_first": {
        "desc": "先只读调研输出修改计划，再执行修改与验证（传统切 tools 列表）",
        "plan_first": True,
        "preserve_plan_cache": False,
        "system_prompt_extra": "",
    },
    "plan_cached": {
        "desc": "缓存保活版 Plan-First（固定全量 tools 前缀不击穿 Prompt Cache，执行层物理拦截写操作）",
        "plan_first": True,
        "preserve_plan_cache": True,
        "system_prompt_extra": "",
    },
    "strict_verify": {
        "desc": "强化工程约束（边界自查 + 写完必跑自编边界验证脚本）",
        "plan_first": False,
        "step_budget_warning": False,
        "system_prompt_extra": (
            "额外工程纪律：\n"
            "1. 遇到大日志文件或跨多文件问题时，先用 search_text 精准检索关键错误/符号，不要盲目整段 read_file。\n"
            "2. 修改代码后，除运行项目已有测试外，务必用 python -c 或临时单元测试覆盖题目提到的每一个边界条件与异常分支，确认全部通过后再清理临时文件并结束。"
        ),
    },
    "trace_tuned": {
        "desc": "基于 Baseline Trace 诊断定向优化（明确测试命令 + 禁止冗余重复验证 + 剩余步数软刹车）",
        "plan_first": False,
        "step_budget_warning": True,
        "system_prompt_extra": (
            "高效执行纪律（基于 Trace 优化）：\n"
            "1. 运行测试时直接使用系统提示中给出的 Python 解释器路径执行 `unittest`（例如 `<python> -m unittest discover -s tests -v`，不要猜测 `.venv` 或多传 `-t` 参数）。\n"
            "2. 同一轮尽量合并读取相关文件；改完代码后无需重复 read_file 重读刚写完的文件。\n"
            "3. 运行测试并通过 1 次针对性的边界检查验证无误后，立即清理临时文件并收敛汇报，避免无休止追加随机压测脚本浪费步数与 Token。"
        ),
    },
}


def _init_temp_git(work_dir: Path) -> bool:
    """给临时考场副本初始化本地 Git 基线，方便考后精准采集 Agent 的完整 diff。"""
    try:
        subprocess.run(["git", "init"], cwd=work_dir, capture_output=True, check=True)
        subprocess.run(["git", "config", "user.email", "bench@local"], cwd=work_dir, capture_output=True, check=True)
        subprocess.run(["git", "config", "user.name", "Bench"], cwd=work_dir, capture_output=True, check=True)
        subprocess.run(["git", "add", "."], cwd=work_dir, capture_output=True, check=True)
        subprocess.run(["git", "commit", "-m", "baseline"], cwd=work_dir, capture_output=True, check=True)
        return True
    except Exception:
        return False


def _capture_git_diff(work_dir: Path) -> str:
    try:
        res = subprocess.run(
            ["git", "diff"],
            cwd=work_dir,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        return res.stdout or ""
    except Exception:
        return ""


def _classify_failure(passed: bool, status: str, summary: dict, diff_text: str) -> str:
    """结合运行状态、Trace 工具错误与 Diff 给出直观的失败归因分类。"""
    if passed:
        return "passed"
    if status == "budget_exceeded":
        return "budget_exceeded"
    if status == "error":
        return "runtime_error"
    if status == "max_steps":
        return "max_steps_loop"
    if not diff_text.strip():
        return "no_code_change"
    err_map = summary.get("tool_error_by_type") or {}
    if err_map.get("edit_mismatch", 0) >= 3:
        return "edit_mismatch_heavy"
    return "logic_or_edge_fail"


def run_single_task(
    task_dir: Path,
    *,
    client,
    model: str,
    strategy_name: str,
    max_steps: int,
    sandbox_mode: str,
    run_out_dir: Path,
    verbose: bool = False,
    max_cost_cny: float | None = 0.50,
) -> dict:
    meta = json.loads((task_dir / "meta.json").read_text(encoding="utf-8"))
    task_id = meta["id"]
    cfg = STRATEGIES[strategy_name]
    exec_model = cfg.get("model") or model
    plan_model = cfg.get("plan_model")

    trace_path = run_out_dir / "traces" / f"{task_id}.jsonl"
    diff_path = run_out_dir / "diffs" / f"{task_id}.diff"
    diff_path.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix=f"bench_{task_id}_") as tmp:
        ws = Path(tmp) / "workspace"
        # 严格只复制 repo/，隐藏验收测试 hidden_tests/ 与 solution.py 绝不进入工作区
        shutil.copytree(task_dir / "repo", ws)
        has_git = _init_temp_git(ws)

        outcome = run_headless_task(
            ws,
            meta["prompt"],
            client=client,
            model=exec_model,
            plan_model=plan_model,
            max_cost_cny=max_cost_cny,
            max_steps=max_steps,
            sandbox_mode=sandbox_mode,
            plan_first=cfg["plan_first"],
            system_prompt_extra=cfg["system_prompt_extra"],
            trace_path=trace_path,
            task_id=task_id,
            strategy=strategy_name,
            quiet=not verbose,
            step_budget_warning=bool(cfg.get("step_budget_warning", False)),
            preserve_plan_cache=bool(cfg.get("preserve_plan_cache", False)),
            explicit_readonly_ban=bool(cfg.get("explicit_readonly_ban", False)),
        )

        diff_text = _capture_git_diff(ws) if has_git else ""
        diff_path.write_text(diff_text, encoding="utf-8")

        # Agent 下场后，再注入隐藏验收测试进行盲测判分
        passed, eval_output = run_hidden_tests(ws, task_dir / "hidden_tests")

    summary = outcome["summary"]
    reason = _classify_failure(passed, outcome["status"], summary, diff_text)

    return {
        "task_id": task_id,
        "category": meta["category"],
        "difficulty": meta["difficulty"],
        "title": meta["title"],
        "passed": passed,
        "status": outcome["status"],
        "failure_reason": reason,
        "error": outcome["error"],
        "steps": summary["steps"],
        "llm_calls": summary["llm_calls"],
        "subagent_llm_calls": summary["subagent_llm_calls"],
        "tool_calls": summary["tool_calls"],
        "tool_errors": summary["tool_errors"],
        "tool_error_by_type": summary["tool_error_by_type"],
        "prompt_tokens": summary["prompt_tokens"],
        "cached_tokens": summary["cached_tokens"],
        "completion_tokens": summary["completion_tokens"],
        "cache_hit_rate": summary["cache_hit_rate"],
        "cost_cny": summary["cost_cny"],
        "total_latency_ms": summary["total_latency_ms"],
        "llm_latency_ms": summary["llm_latency_ms"],
        "tool_latency_ms": summary["tool_latency_ms"],
        "diff_lines": len(diff_text.splitlines()),
        "trace_file": str(trace_path),
        "diff_file": str(diff_path),
        "eval_output_tail": eval_output[-1200:] if not passed else "OK",
    }


def aggregate_results(strategy: str, model: str, max_steps: int, sandbox_mode: str, items: list[dict]) -> dict:
    n = len(items)
    passed_count = sum(1 for x in items if x["passed"])
    max_steps_count = sum(1 for x in items if x["status"] == "max_steps")
    total_prompt = sum(x["prompt_tokens"] for x in items)
    total_cached = sum(x["cached_tokens"] for x in items)
    total_completion = sum(x["completion_tokens"] for x in items)
    total_cost = sum(x["cost_cny"] for x in items)
    total_latency_ms = sum(x["total_latency_ms"] for x in items)

    reason_counts: dict[str, int] = {}
    by_cat: dict[str, dict[str, int]] = {}
    for x in items:
        r = x["failure_reason"]
        reason_counts[r] = reason_counts.get(r, 0) + 1
        cat = by_cat.setdefault(x["category"], {"passed": 0, "total": 0})
        cat["total"] += 1
        if x["passed"]:
            cat["passed"] += 1

    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "strategy": strategy,
        "strategy_desc": STRATEGIES.get(strategy, {}).get("desc", ""),
        "model": model,
        "max_steps": max_steps,
        "sandbox_mode": sandbox_mode,
        "total_tasks": n,
        "passed_tasks": passed_count,
        "pass_at_1": round(passed_count / n, 4) if n else 0.0,
        "max_steps_rate": round(max_steps_count / n, 4) if n else 0.0,
        "avg_steps": round(sum(x["steps"] for x in items) / n, 2) if n else 0.0,
        "avg_tool_calls": round(sum(x["tool_calls"] for x in items) / n, 2) if n else 0.0,
        "total_tool_errors": sum(x["tool_errors"] for x in items),
        "total_prompt_tokens": total_prompt,
        "total_cached_tokens": total_cached,
        "total_completion_tokens": total_completion,
        "overall_cache_hit_rate": round(total_cached / total_prompt, 4) if total_prompt else 0.0,
        "total_cost_cny": round(total_cost, 6),
        "avg_cost_cny": round(total_cost / n, 6) if n else 0.0,
        "avg_latency_sec": round((total_latency_ms / n) / 1000.0, 2) if n else 0.0,
        "failure_reasons": reason_counts,
        "by_category": by_cat,
        "tasks": items,
    }


def render_markdown_report(runs: list[dict]) -> str:
    """将单组或多组实验结果渲染为清晰的 Markdown 对比评测报告。"""
    lines: list[str] = [
        "# My Coding Agent — Mini SWE-bench 自动化评测与消融报告",
        "",
        f"- **生成时间**：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        "- **防作弊考场机制**：每题独立复制 `repo/` 到隔离临时目录，隐藏验收测试 `hidden_tests/` 锁在工作区外，待 Agent 结束后注入执行 `unittest` 盲测判分。",
        "- **题库规模**：10 道全新原创纯 Python 零依赖工程题（已全量通过 Fail-to-Pass 双检）。",
        "",
        "## 一、核心指标总览（策略对比）",
        "",
        "| 策略 | 模型 | Pass@1 | 平均步数 | 撞上限率 | 工具报错数 | 缓存命中率 | 单题均耗 | 总费用 (约) |",
        "| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for r in runs:
        pass_str = f"**{r['pass_at_1']*100:.1f}%** ({r['passed_tasks']}/{r['total_tasks']})"
        lines.append(
            f"| `{r['strategy']}` | `{r['model']}` | {pass_str} | {r['avg_steps']} | "
            f"{r['max_steps_rate']*100:.1f}% | {r['total_tool_errors']} | "
            f"{r['overall_cache_hit_rate']*100:.1f}% | {r['avg_latency_sec']}s | ¥{r['total_cost_cny']:.4f} |"
        )

    lines.extend(["", "## 二、分题明细矩阵", ""])
    header = "| 题号 | 类别 | 难度 | 题目 |" + "".join(f" `{r['strategy']}` |" for r in runs)
    sep = "| :--- | :--- | :---: | :--- |" + "".join(" :---: |" for _ in runs)
    lines.extend([header, sep])

    task_ids = [t["task_id"] for t in runs[0]["tasks"]]
    by_run_map = [{t["task_id"]: t for t in r["tasks"]} for r in runs]
    for tid in task_ids:
        t0 = by_run_map[0][tid]
        row = f"| `{tid}` | {t0['category']} | {t0['difficulty']} | {t0['title']} |"
        for rmap in by_run_map:
            t = rmap.get(tid)
            if t is None:
                row += " - |"
            else:
                icon = "✅" if t["passed"] else f"❌({t['failure_reason']})"
                row += f" {icon}<br>{t['steps']}步 / ¥{t['cost_cny']:.4f} |"
        lines.append(row)

    # 失败案例诊断摘录
    any_failed = any(not t["passed"] for r in runs for t in r["tasks"])
    if any_failed:
        lines.extend(["", "## 三、失败案例归因摘要", ""])
        for r in runs:
            fails = [t for t in r["tasks"] if not t["passed"]]
            if not fails:
                continue
            lines.append(f"### 策略 `{r['strategy']}` 失败题（{len(fails)} 题）")
            for t in fails:
                lines.append(
                    f"- **`{t['task_id']}`**（{t['failure_reason']}，{t['steps']} 步，工具错误 `{t['tool_error_by_type']}`）"
                )
            lines.append("")

    return "\n".join(lines).strip() + "\n"


def main() -> int:
    for stdio in (sys.stdout, sys.stderr):
        if hasattr(stdio, "reconfigure"):
            stdio.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="Mini SWE-bench 自动化评测与 A/B 对比工具")
    parser.add_argument(
        "--strategy",
        default="baseline",
        choices=sorted(STRATEGIES.keys()),
        help="评测策略（默认 baseline）",
    )
    parser.add_argument("--tasks", default="", help="可选，逗号分隔指定题号，留空跑全部 10 题")
    parser.add_argument("--model", default=MODEL, help=f"覆盖执行模型名（默认 {MODEL}）")
    parser.add_argument("--max-cost", type=float, default=0.50, help="单题费用硬熔断上限（元，默认 0.50；传 0 不限）")
    parser.add_argument("--max-steps", type=int, default=MAX_STEPS, help=f"每题最大工具步数（默认 {MAX_STEPS}）")
    parser.add_argument(
        "--sandbox",
        default="off",
        choices=["off", "auto", "docker", "bwrap", "seatbelt"],
        help="命令执行沙箱模式（默认 off 宿主机临时目录隔离）",
    )
    parser.add_argument("--verbose", action="store_true", help="打印每步工具调用日志")
    parser.add_argument(
        "--report-from",
        nargs="+",
        type=Path,
        help="不重跑模型，直接基于给定的一个或多个 results.json 生成 docs/benchmark-report.md",
    )
    parser.add_argument(
        "--report-out",
        type=Path,
        default=ROOT_DIR / "docs" / "benchmark-report.md",
        help="Markdown 报告输出路径",
    )
    args = parser.parse_args()

    if args.report_from:
        loaded_runs = [json.loads(p.read_text(encoding="utf-8")) for p in args.report_from]
        md = render_markdown_report(loaded_runs)
        args.report_out.parent.mkdir(parents=True, exist_ok=True)
        args.report_out.write_text(md, encoding="utf-8")
        print(f"已生成对比报告: {args.report_out}")
        return 0

    all_task_dirs = sorted(
        p for p in TASKS_DIR.iterdir() if p.is_dir() and (p / "meta.json").is_file()
    )
    if args.tasks.strip():
        wanted = {t.strip() for t in args.tasks.split(",") if t.strip()}
        task_dirs = [p for p in all_task_dirs if p.name in wanted]
    else:
        task_dirs = all_task_dirs

    if not task_dirs:
        print("未匹配到任何考题。")
        return 1

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_out_dir = RUNS_DIR / f"{ts}_{args.strategy}"
    run_out_dir.mkdir(parents=True, exist_ok=True)

    client = make_client()
    effective_max_cost = None if args.max_cost <= 0 else args.max_cost
    cfg_strategy = STRATEGIES[args.strategy]
    display_model = (
        f"{cfg_strategy['plan_model']}->{cfg_strategy['model']}"
        if cfg_strategy.get("plan_model")
        else (cfg_strategy.get("model") or args.model)
    )
    print(
        f"=== Mini SWE-bench 启动 | strategy={args.strategy} | model={display_model} | "
        f"tasks={len(task_dirs)} | sandbox={args.sandbox} | max_steps={args.max_steps} | "
        f"max_cost={'不限' if effective_max_cost is None else f'¥{effective_max_cost:.2f}'} ==="
    )

    items: list[dict] = []
    for idx, tdir in enumerate(task_dirs, start=1):
        print(f"[{idx}/{len(task_dirs)}] 正在盲考 {tdir.name} ...", flush=True)
        res = run_single_task(
            tdir,
            client=client,
            model=args.model,
            strategy_name=args.strategy,
            max_steps=args.max_steps,
            sandbox_mode=args.sandbox,
            run_out_dir=run_out_dir,
            verbose=args.verbose,
            max_cost_cny=effective_max_cost,
        )
        items.append(res)
        flag = "PASS" if res["passed"] else f"FAIL({res['failure_reason']})"
        print(
            f"    -> {flag} | steps={res['steps']} | tools={res['tool_calls']}(err={res['tool_errors']}) | "
            f"cache={res['cache_hit_rate']*100:.1f}% | {res['total_latency_ms']/1000:.1f}s | ¥{res['cost_cny']:.4f}",
            flush=True,
        )

    agg = aggregate_results(args.strategy, display_model, args.max_steps, args.sandbox, items)
    results_json = run_out_dir / "results.json"
    results_json.write_text(json.dumps(agg, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== 评测汇总 ===")
    print(
        f"Pass@1: {agg['pass_at_1']*100:.1f}% ({agg['passed_tasks']}/{agg['total_tasks']}) | "
        f"平均步数: {agg['avg_steps']} | 撞上限率: {agg['max_steps_rate']*100:.1f}% | "
        f"缓存命中: {agg['overall_cache_hit_rate']*100:.1f}% | 总花费: 约 ¥{agg['total_cost_cny']:.4f}"
    )
    print(f"完整结果已保存: {results_json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
