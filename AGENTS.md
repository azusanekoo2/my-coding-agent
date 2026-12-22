# AGENTS.md

本地 Python Coding Agent（基于纯 `openai` SDK，默认接入 DeepSeek，零黑盒框架）。

## 核心路标
- 项目说明与交互命令：`README.md`
- 主循环与只读计划模式：`agent.py`
- 工具分发与只读白名单：`tools.py`
- 路径/命令安全、Diff 预览与撤销栈：`safety.py`
- OS 级命令沙箱：`sandbox.py`
- AI 权限审核官：`reviewer.py`
- 钩子 / 上下文 / 会话 / Skills / MCP：`hooks.py`、`context.py`、`session.py`、`skills.py`、`mcp_client.py`

## 常用验证命令
- 本地单元测试（零远程 API 依赖，必过）：
  `./.venv/Scripts/python.exe -m pytest -q`
- 重新绑定本地可编辑安装（移动目录后执行）：
  `pip install -e .`

## 项目特有红线
1. **私密配置放工作区外**：`DEEPSEEK_API_KEY` 只保存在 `~/.my_coding_agent/.env`，严禁提交到仓库或写入工作区。
2. **文件与命令安全门禁**：所有文件操作必须经过 `safety.py` 的 `safe_path` 防越界校验与敏感文件拦截；高危命令必须走硬拦截与审核官/人工确认。
3. **只读模式与 MCP 边界**：`/plan` 模式和并行子 Agent（`delegate`）仅允许调用只读工具白名单；外部 MCP 工具默认必须经人工确认，不得静默放行。
4. **保持轻量整洁**：新增规则先搜项目现有模块，同一条安全/路由规则只保留一处；单文件尽量控制在 20 KB 以内。
