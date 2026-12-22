"""JSONL Trace 轨迹与 Benchmark 账单诊断分析工具。"""

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from tracer import format_summary_line, load_trace_events


def analyze_single_trace(trace_path: Path) -> None:
    events = load_trace_events(trace_path)
    summary = next((e for e in reversed(events) if e.get("type") == "run_summary"), None)
    tool_events = [e for e in events if e.get("type") == "tool_call"]
    llm_events = [e for e in events if e.get("type") == "llm_call"]

    print(f"\n=== Trace 诊断: {trace_path.name} ===")
    if summary:
        print(format_summary_line(summary))
        total_ms = summary.get("total_latency_ms") or 1.0
        llm_pct = (summary.get("llm_latency_ms", 0.0) / total_ms) * 100.0
        tool_pct = (summary.get("tool_latency_ms", 0.0) / total_ms) * 100.0
        print(f"耗时构成: LLM {llm_pct:.1f}% ({summary.get('llm_latency_ms', 0):.0f}ms) | 工具 {tool_pct:.1f}% ({summary.get('tool_latency_ms', 0):.0f}ms)")
    else:
        print("（未找到 run_summary，可能运行中途异常中断）")

    if tool_events:
        counts = Counter(e["tool"] for e in tool_events)
        errs = Counter(f"{e['tool']}:{e['error_type']}" for e in tool_events if not e.get("ok"))
        print("工具调用频次:", dict(counts.most_common()))
        if errs:
            print("工具报错排行:", dict(errs.most_common()))

    if llm_events:
        slowest = max(llm_events, key=lambda e: e.get("latency_ms", 0))
        print(
            f"最慢 LLM 步: phase={slowest.get('phase')} step={slowest.get('step')} "
            f"耗时={slowest.get('latency_ms')}ms prompt={slowest.get('prompt_tokens')} "
            f"tools={slowest.get('tool_calls')}"
        )

    if tool_events:
        print("最后 5 次工具调用:")
        for e in tool_events[-5:]:
            flag = "OK" if e.get("ok") else f"ERR:{e.get('error_type')}"
            print(
                f"  step={e.get('step')} [{flag}] {e.get('tool')}({e.get('args_preview', '')[:80]}) "
                f"{e.get('latency_ms')}ms chars={e.get('output_chars')}"
            )


def analyze_run_dir(run_dir: Path) -> None:
    results_file = run_dir / "results.json"
    if not results_file.is_file():
        print(f"未找到 results.json: {results_file}")
        return
    data = json.loads(results_file.read_text(encoding="utf-8"))
    print(f"=== Benchmark 汇总诊断: {run_dir.name} ===")
    print(
        f"策略: {data['strategy']} | 模型: {data['model']} | "
        f"Pass@1: {data['pass_at_1']*100:.1f}% ({data['passed_tasks']}/{data['total_tasks']}) | "
        f"均步数: {data['avg_steps']} | 缓存命中: {data['overall_cache_hit_rate']*100:.1f}% | "
        f"总费: 约 ¥{data['total_cost_cny']:.4f}"
    )
    print("归因分布:", data.get("failure_reasons"))

    err_counter: Counter[str] = Counter()
    for t in data.get("tasks", []):
        for k, v in (t.get("tool_error_by_type") or {}).items():
            err_counter[k] += v
    if err_counter:
        print("全局工具错误分布:", dict(err_counter.most_common()))

    for t in data.get("tasks", []):
        if not t.get("passed"):
            tp = Path(t["trace_file"])
            if tp.is_file():
                analyze_single_trace(tp)


def main() -> int:
    for stdio in (sys.stdout, sys.stderr):
        if hasattr(stdio, "reconfigure"):
            stdio.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="分析 JSONL Trace 文件或 Benchmark 运行目录")
    parser.add_argument("target", type=Path, help="单个 .jsonl Trace 文件或 evals/runs/<run_dir> 目录")
    args = parser.parse_args()

    if args.target.is_dir():
        analyze_run_dir(args.target)
    elif args.target.is_file():
        analyze_single_trace(args.target)
    else:
        print(f"路径不存在: {args.target}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
