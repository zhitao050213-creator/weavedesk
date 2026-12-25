# harness/ — 多 Agent 与 Harness 调度层

负责用一套统一协议连接并切换不同的本地模型、云端 API 与 AI 客户端（Harness），同时保持零第三方依赖（仅 Python 3.9+ 标准库）且不侵入 `memory/` 与 `app/`。

## 当前已实现（V0.1 第 1～2 步）

- `protocol.py`：统一 `RunRequest` / `RunResult` / `UsageStats` / `HarnessError` 与上下文拼装器 `build_messages()`（按「全局规定 → 项目正式决定 → 历史记忆摘录 → 本轮勾选资料 → 近期会话历史 → 当前提问」组装）。
- `config.py`：本机配置读写（存放在 `.local-memory/harness_config.json`，受 `.gitignore` 忽略，永不进 Git），返回前端时自动对 API Key 打码脱敏，并支持环境变量回退（`DEEPSEEK_API_KEY` / `OPENAI_API_KEY` / `GEMINI_API_KEY` / `OPENROUTER_API_KEY` / `WEAVEDESK_API_KEY`）。
- `adapters/ollama.py`：本地 Ollama `/api/chat` 与 `/api/tags` 适配器（零 API 费用、支持精确 Token 统计）。
- `adapters/openai_compat.py`：OpenAI 兼容 `/chat/completions` 与 `/models` 适配器（一套覆盖 DeepSeek、OpenAI、Gemini 兼容端点、OpenRouter 与自定义端点）。
- `registry.py`：`HarnessManager` 统一路由与连通性检测。

## 后续规划（第 3 步）

- 新增本地 CLI Harness 适配器（`codex_cli.py`、`dsh_cli.py`、`antigravity_cli.py`），将子任务派发、文件改动回传（`turn_files`）与白盒记忆闭环打通。
