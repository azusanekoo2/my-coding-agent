"""Mini SWE-bench 考卷 Fail-to-Pass 双检器（验证初始态必红、标准解必绿，全程不调用 Agent）。"""

import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

EVALS_DIR = Path(__file__).resolve().parent
TASKS_DIR = EVALS_DIR / "tasks"


def run_hidden_tests(work_dir: Path, hidden_tests_dir: Path, timeout: int = 30) -> tuple[bool, str]:
    """将隐藏验收测试注入隔离工作区并运行 unittest，返回 (passed, output)。"""
    injected_dir = work_dir / "_eval_hidden_tests"
    if injected_dir.exists():
        shutil.rmtree(injected_dir)
    shutil.copytree(hidden_tests_dir, injected_dir)

    cmd = [
        sys.executable,
        "-m",
        "unittest",
        "discover",
        "-s",
        str(injected_dir),
        "-p",
        "test_*.py",
        "-v",
    ]
    try:
        res = subprocess.run(
            cmd,
            cwd=work_dir,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False, "Error: 隐藏测试运行超时"
    finally:
        if injected_dir.exists():
            shutil.rmtree(injected_dir, ignore_errors=True)

    output = ((res.stdout or "") + "\n" + (res.stderr or "")).strip()
    return res.returncode == 0, output


def _apply_solution(work_dir: Path, solution_path: Path) -> None:
    spec = importlib.util.spec_from_file_location("task_solution", solution_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载参考解脚本: {solution_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.apply_fix(work_dir)


def verify_single_task(task_dir: Path) -> tuple[bool, str]:
    meta_path = task_dir / "meta.json"
    repo_dir = task_dir / "repo"
    hidden_dir = task_dir / "hidden_tests"
    solution_path = task_dir / "solution.py"

    for p in (meta_path, repo_dir, hidden_dir, solution_path):
        if not p.exists():
            return False, f"缺少必需路径: {p.name}"

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    for key in ("id", "category", "title", "difficulty", "prompt"):
        if not meta.get(key):
            return False, f"meta.json 缺少字段: {key}"

    with tempfile.TemporaryDirectory(prefix=f"verify_{task_dir.name}_") as tmp:
        tmp_path = Path(tmp)

        # 1. 初始态必红（Fail）
        ws_fail = tmp_path / "before"
        shutil.copytree(repo_dir, ws_fail)
        passed_before, out_before = run_hidden_tests(ws_fail, hidden_dir)
        if passed_before:
            return False, f"初始态意外通过（应必红）!\n{out_before}"

        # 2. 应用参考解后必绿（Pass）
        ws_pass = tmp_path / "after"
        shutil.copytree(repo_dir, ws_pass)
        _apply_solution(ws_pass, solution_path)
        passed_after, out_after = run_hidden_tests(ws_pass, hidden_dir)
        if not passed_after:
            return False, f"参考解未通过隐藏测试（应必绿）!\n{out_after}"

    return True, f"OK ({meta['category']} | {meta['difficulty']} | {meta['title']})"


def verify_all_tasks(tasks_root: Path = TASKS_DIR) -> int:
    task_dirs = sorted(p for p in tasks_root.iterdir() if p.is_dir() and (p / "meta.json").is_file())
    if not task_dirs:
        print("未找到任何考题目录。")
        return 1

    all_ok = True
    print(f"开始 Fail-to-Pass 双检，共 {len(task_dirs)} 道题：\n")
    for tdir in task_dirs:
        ok, msg = verify_single_task(tdir)
        flag = "[PASS]" if ok else "[FAIL]"
        print(f"  {flag} {tdir.name}: {msg}")
        if not ok:
            all_ok = False

    print("\n双检结论：" + ("全部考题通过 Fail-to-Pass 验证！" if all_ok else "存在未通过校验的考题，请修复。"))
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(verify_all_tasks())
