# My Coding Agent — Mini SWE-bench 自动化评测与消融报告

- **生成时间**：2026-12-22 18:25:15
- **防作弊考场机制**：每题独立复制 `repo/` 到隔离临时目录，隐藏验收测试 `hidden_tests/` 锁在工作区外，待 Agent 结束后注入执行 `unittest` 盲测判分。
- **题库规模**：10 道全新原创纯 Python 零依赖工程题（已全量通过 Fail-to-Pass 双检）。

## 一、核心指标总览（策略对比）

| 策略 | 模型 | Pass@1 | 平均步数 | 撞上限率 | 工具报错数 | 缓存命中率 | 单题均耗 | 总费用 (约) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `baseline` | `deepseek-chat` | **100.0%** (10/10) | 11.5 | 10.0% | 12 | 92.0% | 15.24s | ¥0.2964 |
| `plan_first` | `deepseek-chat` | **100.0%** (10/10) | 11.9 | 0.0% | 7 | 87.0% | 20.06s | ¥0.3902 |
| `plan_cached` | `deepseek-chat` | **100.0%** (10/10) | 13.3 | 0.0% | 22 | 93.8% | 24.81s | ¥0.3856 |
| `trace_tuned` | `deepseek-chat` | **90.0%** (9/10) | 8.9 | 0.0% | 3 | 91.0% | 12.53s | ¥0.2193 |

## 二、分题明细矩阵

| 题号 | 类别 | 难度 | 题目 | `baseline` | `plan_first` | `plan_cached` | `trace_tuned` |
| :--- | :--- | :---: | :--- | :---: | :---: | :---: | :---: |
| `t01_money_split` | single_bug | easy | 财务分账浮点精度与最大余数法 | ✅<br>12步 / ¥0.0241 | ✅<br>8步 / ¥0.0281 | ✅<br>11步 / ¥0.0279 | ✅<br>10步 / ¥0.0207 |
| `t02_cron_window` | single_bug | medium | 跨午夜维护窗口与跨日星期归属判定 | ✅<br>9步 / ¥0.0209 | ✅<br>13步 / ¥0.0407 | ✅<br>10步 / ¥0.0250 | ✅<br>6步 / ¥0.0165 |
| `t03_kv_parser` | single_bug | medium | 支持引号、转义与续行的配置文件解析器 | ✅<br>10步 / ¥0.0217 | ✅<br>18步 / ¥0.0457 | ✅<br>14步 / ¥0.0379 | ❌(logic_or_edge_fail)<br>6步 / ¥0.0133 |
| `t04_rename_field` | multi_file | medium | 跨 4 文件字段重命名与旧数据向后兼容 | ✅<br>9步 / ¥0.0211 | ✅<br>13步 / ¥0.0330 | ✅<br>12步 / ¥0.0321 | ✅<br>10步 / ¥0.0225 |
| `t05_cache_invalidation` | multi_file | medium | 多租户缓存键冲突与写操作失效漏删 | ✅<br>12步 / ¥0.0402 | ✅<br>12步 / ¥0.0493 | ✅<br>15步 / ¥0.0507 | ✅<br>13步 / ¥0.0393 |
| `t06_event_bus_cycle` | multi_file | hard | 事件总线遍历解绑、一次性重入死循环与异常隔离 | ✅<br>14步 / ¥0.0313 | ✅<br>13步 / ¥0.0403 | ✅<br>11步 / ¥0.0283 | ✅<br>7步 / ¥0.0141 |
| `t07_rate_limiter` | feature_regression | medium | 升级精确滑动窗口限流器与多 Key 配额覆盖 | ✅<br>15步 / ¥0.0523 | ✅<br>12步 / ¥0.0411 | ✅<br>16步 / ¥0.0567 | ✅<br>12步 / ¥0.0353 |
| `t08_mini_query` | feature_regression | hard | 内存表查询引擎新增 group_by 聚合与 having | ✅<br>14步 / ¥0.0366 | ✅<br>11步 / ¥0.0414 | ✅<br>11步 / ¥0.0318 | ✅<br>7步 / ¥0.0182 |
| `t09_noisy_log_root_cause` | noisy_debug | hard | 2500 行噪声日志定位 BOM 与带逗号引号 CSV 故障 | ✅<br>8步 / ¥0.0163 | ✅<br>9步 / ¥0.0297 | ✅<br>20步 / ¥0.0564 | ✅<br>9步 / ¥0.0182 |
| `t10_retry_deadlock` | noisy_debug | hard | 任务队列指数退避与死信状态机死循环修复 | ✅<br>12步 / ¥0.0320 | ✅<br>10步 / ¥0.0409 | ✅<br>13步 / ¥0.0387 | ✅<br>9步 / ¥0.0212 |

## 三、失败案例归因摘要

### 策略 `trace_tuned` 失败题（1 题）
- **`t03_kv_parser`**（logic_or_edge_fail，6 步，工具错误 `{}`）：隐藏测试在**连续 3 行续行**（`alpha,\` -> `    beta,\` -> `    gamma`）时抓出真实边界 Bug——Agent 在 `_join_continuations()` 中仅对最后一行做了 `lstrip()`，中间续行漏掉了 `lstrip()`，导致拼出 `'alpha,    beta,gamma'`；而 Agent 自写单测只测了 2 行续行未能暴露该缺陷。

## 四、深度 Trace 诊断与四大工程结论

### 1. Baseline 看似 100% 通过，但 Trace 暴露了两大隐性浪费
- **12 次工具报错 100% 来自 `command_nonzero`**：Agent 多次盲猜不存在的 `.venv\Scripts\python.exe` 或给 `unittest discover` 误加 `-t .` / `-t "%CD%"`，每次失败白烧 1~2 步与上千 Token。
- **`t07_rate_limiter` 撞满 15 步上限被强杀（花费 ¥0.0523，是简单题的 3 倍）**：Trace 显示第 4 步就已修对业务代码，但随后反复重读刚写的文件并编写多轮冗长压测脚本直到触发 `MAX_STEPS` 强停。

### 2. 为什么 `plan_first` 反而贵了 31.7%（¥0.2964 → ¥0.3902）？
- 第 1 阶段只读计划模式只传 `READ_ONLY_TOOLS`（6 个工具 Schema），第 2 阶段切换为全量 `SCHEMAS`（10 个工具 Schema）。由于模型端 Prompt Cache 按「tools + system + messages」前缀哈希命中，**中途变更 `tools` 列表直接击穿前缀缓存**（命中率从 `92.0%` 跌到 `87.0%`）。

### 3. `plan_cached` 验证成功：缓存命中率飙到全场最高 `93.8%`（同时发现新副作用！）
- **缓存保活完全应验**：固定全量 `tools` 前缀、改在本地执行层用 `allowed_tools=READ_ONLY_TOOLS` 物理拦截写操作后，**缓存命中率从 `87.0%` 飙升至 `93.8%`（+6.8%，反超 `baseline`）**，且 `t02`（-38.6%）、`t06`（-29.8%）、`t08`（-23.2%）等单题费用明显下降，Pass@1 稳守 `100.0%`、撞上限率 `0.0%`。
- **Trace 揭示的真实副作用（工具可供性冲动）**：把 `run_command`/`delegate` 留在 Schema 中时，模型在只读阶段偶尔仍会尝试调用它们（均被本地安全拦截，共触发 `tool_error` 累计推高工具报错至 22 次、平均步数升至 13.3），几乎抵消了缓存省下的费用（¥0.3902 → ¥0.3856）。这也说明：**固定 `tools` 前缀保缓存 + 在只读提示中显式点名禁用工具名**，才能同时拿满缓存收益与低步数。

### 4. `trace_tuned` 验证了“降本提速 vs 边界深度”的真实权衡
- 明确测试命令 + 禁止冗余重复验证 + 剩 2 步软刹车后：**工具报错暴降 75%（12 → 3 次）、平均步数下降 22.6%（11.5 → 8.9 步）、撞上限率归零（10% → 0%）、总费用直降 26.0%（¥0.2964 → ¥0.2193）**。
- 但过度催促“1 次验证后立即收敛”，导致在 `t03_kv_parser` 上漏测 3 行连续续行边界，被锁在工作区外的 `hidden_tests` 精准抓出。

### 5. 可直接复现命令（Git Bash）
```bash
# 1. 考卷 Fail-to-Pass 双检（零 API 费用）
./.venv/Scripts/python.exe evals/verify_tasks.py

# 2. 跑单策略评测（支持 baseline | plan_first | plan_cached | trace_tuned，可加 --sandbox docker）
./.venv/Scripts/python.exe evals/run_benchmark.py --strategy plan_cached

# 3. 诊断单份 Trace 或整轮运行目录
./.venv/Scripts/python.exe evals/analyze_trace.py evals/runs/<运行目录>
```

