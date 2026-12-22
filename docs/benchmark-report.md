# My Coding Agent — Mini SWE-bench 自动化评测与消融报告

- **生成时间**：2026-12-22 18:57:30
- **防作弊考场机制**：每题独立复制 `repo/` 到隔离临时目录，隐藏验收测试 `hidden_tests/` 锁在工作区外，待 Agent 结束后注入执行 `unittest` 盲测判分。
- **题库规模**：10 道全新原创纯 Python 零依赖工程题（已全量通过 Fail-to-Pass 双检）。

## 一、核心指标总览（策略对比）

| 策略 | 模型 | Pass@1 | 平均步数 | 撞上限率 | 工具报错数 | 缓存命中率 | 单题均耗 | 总费用 (约) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `v4_flash` | `deepseek-flash` | **100.0%** (10/10) | 10.5 | 0.0% | 17 | 93.3% | 23.8s | ¥0.2868 |
| `v4_routed` | `deepseek-v4-pro->deepseek-flash` | **100.0%** (10/10) | 10.6 | 0.0% | 7 | 87.2% | 65.14s | ¥0.9203 |
| `baseline` | `deepseek-chat` | **100.0%** (10/10) | 11.5 | 10.0% | 12 | 92.0% | 15.24s | ¥0.2964 |
| `plan_cached` | `deepseek-chat` | **100.0%** (10/10) | 13.3 | 0.0% | 22 | 93.8% | 24.81s | ¥0.3856 |
| `trace_tuned` | `deepseek-chat` | **90.0%** (9/10) | 8.9 | 0.0% | 3 | 91.0% | 12.53s | ¥0.2193 |

## 二、分题明细矩阵

| 题号 | 类别 | 难度 | 题目 | `v4_flash` | `v4_routed` | `baseline` | `plan_cached` | `trace_tuned` |
| :--- | :--- | :---: | :--- | :---: | :---: | :---: | :---: | :---: |
| `t01_money_split` | single_bug | easy | 财务分账浮点精度与最大余数法 | ✅<br>15步 / ¥0.0272 | ✅<br>13步 / ¥0.1073 | ✅<br>12步 / ¥0.0241 | ✅<br>11步 / ¥0.0279 | ✅<br>10步 / ¥0.0207 |
| `t02_cron_window` | single_bug | medium | 跨午夜维护窗口与跨日星期归属判定 | ✅<br>8步 / ¥0.0207 | ✅<br>8步 / ¥0.0629 | ✅<br>9步 / ¥0.0209 | ✅<br>10步 / ¥0.0250 | ✅<br>6步 / ¥0.0165 |
| `t03_kv_parser` | single_bug | medium | 支持引号、转义与续行的配置文件解析器 | ✅<br>7步 / ¥0.0237 | ✅<br>7步 / ¥0.1031 | ✅<br>10步 / ¥0.0217 | ✅<br>14步 / ¥0.0379 | ❌(logic_or_edge_fail)<br>6步 / ¥0.0133 |
| `t04_rename_field` | multi_file | medium | 跨 4 文件字段重命名与旧数据向后兼容 | ✅<br>12步 / ¥0.0237 | ✅<br>10步 / ¥0.0475 | ✅<br>9步 / ¥0.0211 | ✅<br>12步 / ¥0.0321 | ✅<br>10步 / ¥0.0225 |
| `t05_cache_invalidation` | multi_file | medium | 多租户缓存键冲突与写操作失效漏删 | ✅<br>14步 / ¥0.0349 | ✅<br>10步 / ¥0.1108 | ✅<br>12步 / ¥0.0402 | ✅<br>15步 / ¥0.0507 | ✅<br>13步 / ¥0.0393 |
| `t06_event_bus_cycle` | multi_file | hard | 事件总线遍历解绑、一次性重入死循环与异常隔离 | ✅<br>12步 / ¥0.0329 | ✅<br>19步 / ¥0.1283 | ✅<br>14步 / ¥0.0313 | ✅<br>11步 / ¥0.0283 | ✅<br>7步 / ¥0.0141 |
| `t07_rate_limiter` | feature_regression | medium | 升级精确滑动窗口限流器与多 Key 配额覆盖 | ✅<br>9步 / ¥0.0434 | ✅<br>9步 / ¥0.0852 | ✅<br>15步 / ¥0.0523 | ✅<br>16步 / ¥0.0567 | ✅<br>12步 / ¥0.0353 |
| `t08_mini_query` | feature_regression | hard | 内存表查询引擎新增 group_by 聚合与 having | ✅<br>6步 / ¥0.0338 | ✅<br>9步 / ¥0.0677 | ✅<br>14步 / ¥0.0366 | ✅<br>11步 / ¥0.0318 | ✅<br>7步 / ¥0.0182 |
| `t09_noisy_log_root_cause` | noisy_debug | hard | 2500 行噪声日志定位 BOM 与带逗号引号 CSV 故障 | ✅<br>11步 / ¥0.0223 | ✅<br>10步 / ¥0.1203 | ✅<br>8步 / ¥0.0163 | ✅<br>20步 / ¥0.0564 | ✅<br>9步 / ¥0.0182 |
| `t10_retry_deadlock` | noisy_debug | hard | 任务队列指数退避与死信状态机死循环修复 | ✅<br>11步 / ¥0.0241 | ✅<br>11步 / ¥0.0873 | ✅<br>12步 / ¥0.0320 | ✅<br>13步 / ¥0.0387 | ✅<br>9步 / ¥0.0212 |

## 三、失败案例归因摘要

### 策略 `trace_tuned` 失败题（1 题）
- **`t03_kv_parser`**（logic_or_edge_fail，6 步，工具错误 `{}`）：隐藏测试在**连续 3 行续行**（`alpha,\` -> `    beta,\` -> `    gamma`）时抓出真实边界 Bug——Agent 在 `_join_continuations()` 中仅对最后一行做了 `lstrip()`，中间续行漏掉了 `lstrip()`；而 Agent 自写单测只测了 2 行续行未能暴露该缺陷。

## 四、深度 Trace 诊断与五大核心工程结论

### 1. V4 实测对比：`deepseek-flash` 是日常性价比王者，`v4_routed` 验证了“点名禁调”与“跨模型缓存税”
- **`v4_flash`（全程 `deepseek-flash` + 剩步软刹车）**：**10/10 满分（Pass@1 100.0%）**、平均 **10.5 步**、**0.0% 撞上限**、缓存命中 **93.3%**，10 题总花费仅 **¥0.2868**（空闲半价时段，单题不到 3 分钱），性价比全面胜出。
- **`v4_routed`（`deepseek-v4-pro` 规划 → `deepseek-flash` 执行 + 固定 `tools` 缓存保活 + 点名禁调）**：
  - **点名禁调立竿见影**：加上 `explicit_readonly_ban=True` 后，彻底根治了旧版 `plan_cached` 的“手痒误调写工具”问题，全局工具报错从 **22 次暴降到 7 次（-68%）**，10 题里有 **7 题实现 0 报错一次过**。
  - **发现“跨模型 KV Cache 不共享”的隐性缓存税**：即便固定了 `tools` 前缀，不同模型（`deepseek-v4-pro` 切换到 `deepseek-flash`）在服务端物理上无法共享 KV Cache，导致缓存命中率回落到 `87.2%`；叠加旗舰模型长思考链（`reasoning_content`）与 3.4 倍输出单价，10 题总花费 ¥0.9203（约为全程 `v4_flash` 的 3.2 倍）。
- **最佳实践路由原则（按需升级，而非逢题必用旗舰）**：日常编码/单点修复默认直接用 `deepseek-flash`；仅在复杂架构重构、显式 `/plan` 攻坚或连续排错受阻时升级到 `deepseek-v4-pro`。

### 2. 同模型内固定 `tools` 前缀确实能保住 Prompt Cache（`87.0%` → `93.8%`）
- 对比传统切 `tools` 列表的 `plan_first`（87.0%）与固定全量 `tools` 前缀的 `plan_cached`（93.8%），证实**同一模型内保持 `tools` 前缀不变可将缓存命中率拉升 +6.8%**；配合点名禁调提示词，可在物理只读安全的前提下吃满缓存红利。

### 3. `trace_tuned` 揭示了“激进降本 vs 边界深度”的帕累托权衡
- 激进催促“1 次验证即收敛”可将工具报错压到 3 次、平均步数降到 8.9 步、费用降到 ¥0.2193，但在 `t03_kv_parser` 上漏测 3 行连续续行边界，被隐藏测试精准抓出。

### 4. 可直接复现命令（Git Bash）
```bash
# 1. 考卷 Fail-to-Pass 双检（零 API 费用）
./.venv/Scripts/python.exe evals/verify_tasks.py

# 2. 运行 V4 快模型或分层路由评测（每题默认 ¥0.50 费用硬熔断保护）
./.venv/Scripts/python.exe evals/run_benchmark.py --strategy v4_flash
./.venv/Scripts/python.exe evals/run_benchmark.py --strategy v4_routed --max-cost 0.50

# 3. 诊断单份 Trace 或整轮运行目录
./.venv/Scripts/python.exe evals/analyze_trace.py evals/runs/<运行目录>
```

