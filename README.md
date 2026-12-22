# My Coding Agent

从零搭建、无黑盒框架的本地 Python Coding Agent（基于纯 `openai` SDK，默认接入 DeepSeek V4：`deepseek-flash` + `deepseek-v4-pro` 分层路由）。

## 模块结构

| 文件 | 职责 |
|---|---|
| `agent.py` | 主循环、`AGENTS.md` 加载、`/plan` 只读计划模式、并行只读子 Agent（`delegate`）、`/undo`、非交互 `run_headless_task` 入口 |
| `llm_router.py` | 多模型分层路由（支持 DeepSeek V4 与可选 Gemini OpenAI 兼容通道）、指数退避重试、主备降级与费用硬熔断 |
| `tracer.py` | 线程安全 JSONL Trace 黑匣子、DeepSeek V4 峰谷动态计费与前缀缓存命中率统计 |
| `tools.py` | 本地工具（含 `git_status` / `git_diff` / `load_skill` / `delegate`）与只读白名单 |
| `safety.py` | 路径越界拦截 `safe_path`、敏感文件拦截、高危命令硬拦截、彩色 Diff 预览、原子写入、`UndoManager` 撤销栈 |
| `sandbox.py` | 跨平台 OS 级命令沙箱（Docker / Linux `bwrap` / macOS `sandbox-exec`，开启 `--sandbox` 后沙箱内免审放行） |
| `reviewer.py` | 独立 AI 权限审核官（默认开启，审核写文件与命令；连续退回 2 次强制转人工） |
| `hooks.py` | 生命周期钩子（加载全局 `~/.my_coding_agent/hooks.json` 与工作区 `.hooks.json`，支持 `pre_tool` 阻断与 `post_tool` 联动） |
| `context.py` | 工具输出截断与旧轮次工具结果清理 |
| `session.py` | 会话持久化（保存到 `~/.my_coding_agent/sessions/`） |
| `skills.py` | Skills 按需加载（扫描 `~/.my_coding_agent/skills/` 与工作区 `.skills/` 下的 `SKILL.md`） |
| `mcp_client.py` | 纯标准库 stdio MCP 客户端（默认全部工具需人工确认，不进入只读模式） |
| `demo_mcp_server.py` | 本地示例 MCP Server（提供 `get_time` / `word_count` 用于体验与测试） |
| `evals/` | 10 道原创纯 Python Mini SWE-bench 考题（Fail-to-Pass 双检 + 防作弊隐藏测试 + A/B 评测与 Trace 分析工具） |
| `tests/` | 核心模块、Trace/Headless/Benchmark 与路由/重试/预算熔断单元测试（46 项，零 API 费用） |

## 快速开始（Git Bash）

```bash
# 1. 本地可编辑安装为全局命令 myagent（修改源码实时生效）
pip install -e .

# 2. 将 DeepSeek API Key 写入工作区外的私密配置 ~/.my_coding_agent/.env
mkdir -p ~/.my_coding_agent
read -rsp '粘贴 DeepSeek API Key 后按回车: ' KEY
printf '\n'
printf 'DEEPSEEK_API_KEY=%s\n' "$KEY" > ~/.my_coding_agent/.env

# 3. 之后在电脑任意项目目录里直接启动：
myagent                    # 默认当前目录
myagent --session work     # 开启持久化会话
myagent --trace            # 自动记录 JSONL Trace 与峰谷缓存/费用账单
myagent --model deepseek-flash --plan-model deepseek-v4-pro --max-cost 1.00
myagent . --prompt "修复报错" --yes --trace --max-cost 0.50   # 非交互 Headless 单次执行（含费用硬熔断）
```

## 常用交互命令

- `/plan <需求>`：进入**只读计划模式**（代码层强制只开放 `list_dir` / `read_file` / `search_text`），先调研出计划，确认后再执行。
- `/undo`：撤销最近一轮的文件修改（新建文件会删除，已有文件会恢复原状）。
- `/compact`：手动将当前对话历史压缩成 1 条摘要（对话达到 48k token 硬水位时也会自动触发）。
- `/clear`：清空当前对话历史（并删除对应的持久化会话文件）。
- `exit` / `quit`：退出程序。

## 运行单元测试

```bash
./.venv/Scripts/python.exe -m pytest -q
```

## Mini SWE-bench 自动化评测与 Trace 诊断

基于 10 道全新原创、零外部依赖的纯 Python 工程题（防作弊隔离考场 + 隐藏黄金验收测试，完整消融分析见 [docs/benchmark-report.md](docs/benchmark-report.md)）：

| 策略 | 模型 | Pass@1 | 平均步数 | 撞上限率 | 工具报错 | 缓存命中率 | 10 题总费用 |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **`v4_flash`**（推荐默认） | `deepseek-flash` | **100.0%** (10/10) | **10.5** | **0.0%** | 17 | **93.3%** | **¥0.2868** |
| **`v4_routed`**（V4 分层路由） | `deepseek-v4-pro → flash` | **100.0%** (10/10) | 10.6 | **0.0%** | **7** | 87.2% | ¥0.9203 |
| `baseline` | `deepseek-chat` | **100.0%** (10/10) | 11.5 | 10.0% | 12 | 92.0% | ¥0.2964 |
| `plan_cached`（同模型保缓存） | `deepseek-chat` | **100.0%** (10/10) | 13.3 | **0.0%** | 22 | **93.8%** | ¥0.3856 |
| `trace_tuned` | `deepseek-chat` | 90.0% (9/10) | 8.9 | **0.0%** | 3 | 91.0% | ¥0.2193 |

```bash
# 校验全部考题满足“初始态必红 + 参考解必绿”
./.venv/Scripts/python.exe evals/verify_tasks.py

# 运行全量 10 题盲考（支持 baseline / plan_first / trace_tuned，及 --sandbox docker）
./.venv/Scripts/python.exe evals/run_benchmark.py --strategy baseline

# 剖析 Trace 耗时热点与工具报错分布
./.venv/Scripts/python.exe evals/analyze_trace.py evals/runs/<运行目录>
```
