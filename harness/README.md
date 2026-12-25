# harness/ — 多 Agent 与 Harness 调度层

负责用一套统一协议连接并切换不同的本地模型、云端 API 与本地 Agent CLI（Harness），同时保持零第三方依赖（仅 Python 3.9+ 标准库）且不侵入 `memory/` 与 `app/`。

## 当前已实现（V0.1 第 1～3 步全链路）

- `protocol.py`：统一 `RunRequest` / `RunResult` / `UsageStats` / `HarnessError` 与上下文拼装器 `build_messages()` / `build_cli_prompt()`（按「全局规定 → 项目正式决定 → 历史记忆摘录 → 本轮勾选资料 → 近期会话历史 → 当前提问」组装）。
- `config.py`：本机配置读写（存放在 `.local-memory/harness_config.json`，受 `.gitignore` 忽略，永不进 Git），返回前端时自动对 API Key 打码脱敏，并支持环境变量回退（`DEEPSEEK_API_KEY` / `OPENAI_API_KEY` / `GEMINI_API_KEY` / `OPENROUTER_API_KEY` / `WEAVEDESK_API_KEY`）。
- `adapters/base.py`：定义统一 `BaseAdapter` 协议，提供同步 `run()` 与流式 `run_stream(req, cancel_event=None)`（默认按块回落，供支持流式的适配器覆写）。
- `adapters/ollama.py`：本地 Ollama `/api/chat`（含 `stream: true` NDJSON 实时流式与中断取消）与 `/api/tags` 适配器（零 API 费用、支持精确 Token 统计）。
- `adapters/openai_compat.py`：OpenAI 兼容 `/chat/completions`（含 `stream: true` + `stream_options.include_usage` 实时 SSE 流式与中断取消）与 `/models` 适配器（一套覆盖 DeepSeek、OpenAI、Gemini 兼容端点、OpenRouter 与自定义端点）。
- `adapters/cli.py`：本地 CLI Harness 适配器（**Codex / DSH / Antigravity**），禁用 `shell=True`、支持超时强杀、支持自定义命令路径与参数模板（Antigravity 默认走官方 `-p` 非交互调用并支持扫描 Windows 用户 `PATH` 注册表），并在执行前后自动快照对比工作区，将真实改动的项目文件回传至 `RunResult.changed_files` 并同步写入 `memory.sqlite` 的 `turn_files`（供右侧「已交付文件」展示）。
- `registry.py`：`HarnessManager` 统一路由（含 `run()` 与 `run_stream()`）、状态探测与连通性检测。
