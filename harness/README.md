# harness/ — 多 Agent 与 Harness 调度层

负责用一套统一协议连接并切换不同的本地模型、云端 API 与本地 Agent CLI（Harness），同时保持零第三方依赖（仅 Python 3.9+ 标准库）且不侵入 `memory/`。

## 当前已实现

- `protocol.py`：统一 `RunRequest` / `RunResult` / `UsageStats` / `HarnessError` 与上下文拼装器 `build_messages()` / `build_cli_prompt()`（按「全局规定 → 项目正式决定 → 历史记忆摘录 → 本轮勾选资料 → 近期会话历史 → 当前提问」组装）。
- `config.py`：本机配置读写（存放在 `.local-memory/harness_config.json`，受 `.gitignore` 忽略，永不进 Git），返回前端时自动对 API Key 打码脱敏，并支持环境变量回退（`DEEPSEEK_API_KEY` / `OPENAI_API_KEY` / `GEMINI_API_KEY` / `OPENROUTER_API_KEY` / `WEAVEDESK_API_KEY`）。
- `adapters/base.py`：定义统一 `BaseAdapter` 协议，提供同步 `run()` 与流式 `run_stream(req, cancel_event=None)`（默认等待完整结果后一次返回，供支持流式的适配器覆写）。
- `adapters/ollama.py`：本地 Ollama `/api/chat`（含 `stream: true` NDJSON 实时流式与中断取消）与 `/api/tags` 适配器（零 API 费用、支持精确 Token 统计）。
- `adapters/openai_compat.py`：OpenAI 兼容 `/chat/completions`（含 `stream: true` + `stream_options.include_usage` 实时 SSE 流式与中断取消）与 `/models` 适配器（一套覆盖 DeepSeek、OpenAI、Gemini 兼容端点、OpenRouter 与自定义端点）。
- `adapters/acp.py`：`agy acp` 双向 stdio JSON-RPC 桥接与本地权限审核策略（`evaluate_permission_policy`），默认采用 `cli.antigravity.approval_policy = "auto_read"`（工作区只读工具与白名单只读命令自动放行并发送 `permission_auto` 状态事件；写入/编辑/删除本地文件、工作区外路径、绕过沙箱及非只读命令必须挂起弹窗由用户确认，支持配置为 `manual` 或 `auto_all`）。
- `adapters/cli_runtime.py` 负责进程和探测，`cli_catalog.py` 负责模型目录，`cli_base.py` 统一执行流程，`cli_providers/` 负责各引擎协议。见[模块地图](../ARCHITECTURE.md)。
- `adapters/cli.py`：本地 CLI Harness 适配器，覆盖 **Antigravity / DeepSeek Harness (DSH) / Codex / Claude Code / Gemini CLI / OpenCode / Aider / 通用自定义 CLI (`Custom-CLI`)**，禁用 `shell=True`、支持超时强杀、支持自定义命令路径与 `{prompt}/{model}/{workspace}` 参数模板，为子进程注入 `WEAVEDESK_HARNESS_CHILD=1` 避免项目记忆钩子重复注入或重复归档，并在执行前后自动快照对比工作区，将真实改动的项目文件回传至 `RunResult.changed_files` 并同步写入 `memory.sqlite` 的 `turn_files`（供右侧「已交付文件」展示）。**`config.py` 同时内置 9 套主流 OpenAI 兼容 API 预设（DeepSeek / OpenAI / Gemini / OpenRouter / Kimi Moonshot / 智谱 GLM / 通义千问百炼 / 硅基流动 SiliconFlow / 自定义端点）。**
- `registry.py`：`HarnessManager` 统一路由（含 `run()` 与 `run_stream()`）、状态探测、连通性检测与真实执行自检 `self_check()`。

## 三端真机执行（V0.2）

每次调用都从 `RunRequest.model` / `RunRequest.reasoning_effort` 解析真实 CLI 参数。无法匹配的模型或推理强度会抛出 `HarnessError`（`unsupported_model` / `unsupported_effort` / `cli_probe_failed`），**不会静默回退到默认模型**。`RunResult.model` 是实际解析出的模型 id，`raw_meta` 同时记录 `requested_model`、`requested_effort`、`applied_model`、`applied_effort`。

| 端 | 非交互单轮调用 | 模型 / 推理强度校验 | 最小权限 |
|---|---|---|---|
| Antigravity (`agy`) | `agy -p <prompt> --output-format stream-json --model <family> --effort <level> --settings <临时JSON>` | `agy models` 列出的变体（如 `claude-sonnet-5-5-low`）归并成模型族（`claude-sonnet-5-5`）交给界面；`--effort` 解析成真实变体 id 并写入 `RunResult.model`。`agy models` 的显示名也可映射（如 `Claude Sonnet 5.5 (High)` → `claude-sonnet-5-5-high`）。 | 只通过会话级 `--settings` 写 `permissions.allow: ["read_file(<当前工作区绝对路径>)"]`，解决 headless 无法应答权限询问（如 `.git/HEAD` 被自动拒绝）的问题；不授予写文件/命令/网络权限，**不传 `--dangerously-skip-permissions`**。读取 `--output-format json` 的 `status=SUCCESS`、`response` 与实测 `usage`。 |
| Codex (`codex`) | `codex exec --json --skip-git-repo-check --color never --sandbox workspace-write -o <file> -c approval_policy="never" -m <slug> -c model_reasoning_effort="<level>" -` | 以 `codex debug models` 的真实目录校验 slug / 显示名和该模型声明的 `supported_reasoning_levels`；未知模型或 effort 直接报错。 | 显式 `--sandbox workspace-write` + `approval_policy="never"`；不继承用户可能设置的 danger-full-access，不使用各类 `--dangerously-*`。 |
| DSH (`dsh`) | `dsh --profile headless --patch <每次生成的overlay.yml> --permission-mode workspace-write --approval-policy never --json -` | 临时 overlay 覆盖 `agent-default-model`：`provider: deepseek-official`、`model`、`reasoningEffort`。模型：默认 `deepseek-flash`、`deepseek-v4-pro`（目录在售）以及已验证仍可用的 `deepseek-chat` / `deepseek-reasoner`。effort 仅 `off/low/high/max`；**`medium` 会被 CLI 拒绝为 `UNSUPPORTED_REASONING_EFFORT`，适配器与界面均不会发送**。 | **不使用 `desktop` profile**（Electron 独占），改用官方自带 `headless` 非交互 profile；每次 overlay 按官方文档恢复已保存的 DSH 凭据存储（`credentials` / `authorization` / `deepseek-account` 三行）并设置模型。不写入 API Key、不改 `desktop` 配置与已有会话。权限为 `workspace-write` + `approval-policy never`。解析 `--json` 事件流的 `final.text`（`reason.kind=completed`）与 `step_end.usage` 实测用量。 |

### 配置与界面模型目录

- `harness/config.py`：`cli.dsh.profile` 默认改为 `headless`；旧的本地配置值 `desktop` 或空值在读取与更新时统一归一到 `headless`（其余自定义 profile 名保留）。Codex 沿用 PATH + `%APPDATA%\npm` 探测；本机已通过官方 npm 包安装 `@openai/codex@0.180.0`，并在被忽略的 `.local-memory/harness_config.json` 中写入探测到的 `codex.cmd` 路径。
- `app/services/agent_defaults.py`：`DEFAULT_AGENT_MODELS` 与各 CLI 的已验证目录对齐，并给每个 Agent 增加 `efforts`（依据 CLI 实际接受的值）：Antigravity `low/medium/high`；Codex `low/medium/high`；DSH `off/low/high/max`。`app/web/agents.js` 的推理下拉按 `agent_catalog.efforts` 渲染，不再对 DSH 提供不存在的「中」档。
- 旧的 Antigravity 显示值（如 `Gemini 3 Pro (High)`）不再被当前 `agy` 接受，适配器会明确报 `unsupported_model` 而不是凑一个默认模型；本机 `.local-memory/app_state.json` 里受影响的 Antigravity 选择已迁到工作正常的 `claude-sonnet-5-5`。
- DSH 示例模型 `deepseek-flash` 是 stock headless 的默认模型；旧界面上的 `deepseek-chat` / `deepseek-reasoner` 在真实 `dsh --profile headless` 下验证可用，故保留为兼容项，但默认目录优先显示当前官方目录的 `deepseek-flash` / `deepseek-v4-pro`。

### 能力状态与真实执行自检

- `health_check()` 不再只检查文件存在：Antigravity 执行 `agy login --status`；Codex 执行 `codex login status`；DSH 执行 `dsh --profile headless --help` 并检查可用凭据（环境变量 / `.env` / DSH 已保存凭据）。结果在进程内缓存 20 秒避免每次 `/api/home` 都启动探测；模型目录探测缓存 300 秒。`can_execute` 取自该就绪探测：不可登录、无凭据或不可启动的 CLI 不会显示 `True`；Ollama 离线、OpenAI-API 未配置 Key 时也不再显示 `can_execute=True`。
- `CLIAdapter.self_check(model, reasoning_effort)` / `HarnessManager.self_check(provider, ...)`：在专用临时工作区写入随机 nonce 探针文件，真实发一条「读取探针文件并只返回原文」的单轮提示，要求返回正文包含该 nonce；覆盖 argv/stdin、模型/effort、权限、正文解析与 `RunResult.model`，结束后清理探针。首次使用时会额外创建临时目录，不触碰项目文件。
- HTTP：`POST /api/harness/test` 原有 `{provider}` 仍做轻量就绪探测；传入 `{"provider":"antigravity|codex|dsh", "live": true, "model":"...", "reasoning_effort":"...", "workspace_root": "可选"}` 会执行真实 `self_check` 并返回 `ok/model/applied_effort/latency_ms/answer_excerpt/detail`。`app/server.py` 已透传请求体。

## 本机安装与配置（2026-12-26 验收环境）

- Windows，Python 3.14.6，Node v24.22.1；测试时设置 `PYTHONUTF8=1` / `PYTHONIOENCODING=utf-8`。
- Antigravity CLI `1.6.4`：已在 `%LOCALAPPDATA%\agy\bin\agy.exe`，`agy login --status` 返回已登录（Google OAuth）；本地配置已记录该路径。
- Codex CLI：官方 npm 包 `@openai/codex@0.180.0`，安装命令 `npm install -g @openai/codex@0.180.0`；安装到 `%APPDATA%\npm\codex.cmd`，登录状态为 ChatGPT（`codex login status`）。本机 Codex 用户配置中的 `model = "gpt-6.2-sol"`、`model_reasoning_effort = "medium"` 被沿用；上游桌面配置里有一个 Codex CLI 不识别的 `computer_use.windows.always_allowed_app_ids` 警告（非本项目配置，不影响执行）。
- DSH CLI `0.3.0-rc.5`：自带 `headless` profile；`dsh --profile headless --help` 正常。本机没有导出 `DEEPSEEK_API_KEY`，DSH 的已保存凭据存储中有 `DEEPSEEK_API_KEY` 引用/账号登录；headless 默认会忽略存储凭据，适配器通过每次的 `--patch` overlay 按官方文档恢复，未写入任何 API Key。
- 以上本机路径与 harness config 位于 `.local-memory/`，已被 `.gitignore` 忽略，不应提交。

## 验收记录

### 自动化测试

CLI 管道固定使用 UTF-8：适配器为每次探测和执行的子进程显式设置 `PYTHONIOENCODING=utf-8`，避免 Windows CP936 下 Python CLI 包装器出现中文问答乱码。该设置仅影响 CLI 子进程，不修改系统环境。

```powershell
$env:PYTHONUTF8='1'; $env:PYTHONIOENCODING='utf-8'
python3 -B tests/test_harness_cli_v02.py   # 10 tests OK（新增）
python3 -B tests/test_harness_v01.py       # 7 tests OK（既有回归）
python3 -B tests/test_app_v01.py           # 12 tests OK（相关 app 回归）
```

新测试离线覆盖：模型/effort 解析与显式报错、三端 argv / 权限参数、DSH overlay 与 `desktop` 归一、Antigravity/DSH JSON 事件实测用量解析、mock CLI 的 nonce 读文件自检，以及「未传 `{model}` 时 `RunResult.model` 不得冒充请求模型」。

### 真机 smoke（`POST /api/chat/run`，`use_memory=false, persist=false`，让三端读取随机 nonce 文件并只回原文）

环境：`http://127.0.0.1:8787` 已重启加载新代码，`/api/home` 中 Antigravity / Codex / DSH 的 `can_execute=true`；非空 Key 的 OpenAI-API 未配置时为 false。

| 端 | 选择的 model / effort | 实际返回与用量 | 真实模型日志证据 |
|---|---|---|---|
| Antigravity | `claude-sonnet-5-5` / `low` | 正文完全等于随机 nonce；`result.model=claude-sonnet-5-5-low`；实测 `usage.exact=True`，`input=17199 output=95 total=17294`；耗时 ~10.4s | `transcript_full.jsonl` 的 `PLANNER_RESPONSE.model=claude-sonnet-5-5-low`，工具调用 `read_file` 读取探针文件成功 |
| Codex | `gpt-6.2-sol` / `medium` | 正文完全等于随机 nonce；`result.model=gpt-6.2-sol`、`applied_effort=medium`；估计 `usage.exact=False`；耗时 ~26.2s | 会话 rollout 的 `thread_settings`：`model=gpt-6.2-sol`、`reasoning_effort=medium`、`approval_policy=never`，cwd 为临时自检目录 |
| DSH | `deepseek-flash` / `low` | 正文完全等于随机 nonce；`result.model=deepseek-flash`、`applied_effort=low`；实测 `usage.exact=True`，`input=5905 output=144 total=24097`；耗时 ~3.8s | 会话日志 `request/header.config={provider: deepseek-official, model: deepseek-flash, reasoningEffort: low}`，`tool/call name=read` 读取探针文件成功 |

同一轮还通过 `POST /api/harness/test`（`live:true`）走 HTTP 真实执行自检，三端均 `ok:true`：Antigravity model=`claude-sonnet-5-5-low` effort=`low`（16.2s）；Codex model=`gpt-6.2-sol` effort=`medium`（30.0s）；DSH model=`deepseek-flash` effort=`low`（3.4s）；均返回随机 `WD_SELFCHECK_…` nonce。

### 仍受什么限制

- **Antigravity 账号配额**：本机账号的 Gemini 系列（`gemini-4-neon-*`、`gemini-4-carbon-*`、`gemini-4-hydrogen-*`）当前返回 `RESOURCE_EXHAUSTED 429: Individual quota reached. Please upgrade… Resets in ~3h`；Claude 系列（本次 `claude-sonnet-5-5`）正常。`agy models` 仍会列出耗尽的模型，配额是账号/时间相关的限制，适配器会把 CLI 的 429/ERROR 原样报出，不重试到别的模型。`agy models` 目录会随账号变化，适配器每次都按当前会话缓存后的真实目录校验并显式报错。
- **DSH 认证**：headless 只认启动环境/项目 `.env`/`$DSH_HOME/.env` 和工程化的凭据存储恢复；若凭据不存在或失效，`health_check` 会返回 ok=false，运行时报 `MISSING_CREDENTIAL` 等错误。本轮没有向任何 `.env` 写 Key；DSH 账号配额仍由 DeepSeek 账号决定。
- **Codex 认证**：依赖本机已有 ChatGPT 登录（`codex login status`）；没有改用 API Key。第一次启动或加载大量插件会比后续慢。
- **用量精度**：Antigravity 与 DSH 的 `usage.exact=True` 来自 CLI 官方 JSON；该次 Codex 验收使用本地估算 `usage.exact=False`。
- **旧本地模型值**：旧界面值 `Gemini 3 Pro (High)` 等已不存在于 `agy models`，会直接 `unsupported_model`；如从旧备份恢复，需要重新在模型下拉选择当前目录中的模型族。


## Alpha 0.2 三端 CLI 增量执行

Codex、DSH 和 Antigravity 的 `run()` 与 `run_stream()` 都要求 `workspace_root` 指向现有目录。适配器在 CLI 探测前校验路径，使用解析后的绝对路径执行，并在启动前复查。目录为空、失效、不可访问或指向文件时返回 `invalid_config`，提示检查项目路径。仅在自检省略工作目录时创建独立临时目录，显式指定的自检目录也须通过校验。

Windows、Python 3.14.6 下运行 `python3 -B tests/test_harness_cli_v02.py`，18 项通过。假 CLI 覆盖三端同步与流式入口，验证无效目录下进程启动次数为零、合法中文含空格路径下的实际工作目录、发出状态后目录被移除，以及临时目录和指定目录自检。

同步 `run()` 和 `run_stream(req, cancel_event=None)` 共用执行与解析路径。流式调用先发 `status.message`，按 CLI 实际输出发送 `delta.text`，以 `done.result` 中的最终正文、模型、推理强度、用量和文件变更为准。多步任务的中间消息可能与最终正文不同。

- Codex 读取 `exec --json` 的 `item.completed` 助手消息和 `turn.completed.usage`，最终答案优先取 `-o` 文件。消息级输出有时只包含一条完整回答。
- DSH 读取 headless 的 `text`、`thinking` 和步骤状态，分别发送正文、`reasoning` 和进度。以成功的 `final` 收尾，汇总各步用量。
- Antigravity 按 [Headless 输出协议](https://antigravity.google/docs/cli/headless/) 读取 `agent_response` 的 `text_delta` 和最终 `result`。
- Codex 和 Antigravity 通过缓存的帮助信息探测参数。未探测到支持时沿用原有最终文件或单次 JSON，发出等待提示。仅有最终答案时整段发送一次。自定义参数按显式格式处理，纯文本按 stdout 实际刷出的 UTF-8 内容转发。缺少用量时调用统一估算函数并标记 `exact=False`。

设置 `cancel_event` 后继续消费事件，直到收到 `cancelled.partial`。执行阶段即使没有输出也会检查取消和超时。关闭迭代器也触发清理。Windows 优先用 Job Object，受限时回退到 `taskkill /T /F`，POSIX 使用独立进程组。启动前的目录和能力探测有独立超时。非零退出、协议失败和超时抛出 `HarnessError`。

Windows、Python 3.14.6，仓库根目录离线验收使用 `python3 -B tests/test_harness_cli_v02.py`、`python3 -B tests/test_harness_v01.py`、`python3 -B tests/test_memory.py`。临时 Python 进程模拟三端，覆盖首段与退出时序、静默和大输入取消、后代进程、失败、超时、降级与实测用量字段。本轮未调用付费模型。

## 原生会话续聊与 Token 缓存优化

为避免在同一对话中每发一句都重新冷启动 CLI、重复预填充系统说明书与静态项目资料，Harness 与工作台协同支持受控的原生会话续聊：

- **续聊参数与元数据**：`RunRequest.native_session_id` 非空（且未启用自定义 `args` 模板）时，Codex 追加 `resume <thread_id> -`（从 `thread.started` 与 `turn.completed.usage.cached_input_tokens` 提取会话 ID 和缓存命中量），Antigravity 追加 `--conversation <conversation_id>`，DSH 追加 `--session-id <session_id> -`（汇总 `step_end.usage` 缓存读取量）。`RunResult.raw_meta` 统一回传 `resumed`、`native_session_id` 与 `cache_read_tokens`。
- **精简续聊提示词**：`build_cli_prompt()` 在首轮发送完整上下文（角色说明、全局规定、现行决定、历史记忆摘录、勾选资料全文、近期历史与当前任务）；命中同一配置作用域的原生续聊轮次时，仅发送本轮新召回的跨会话历史记忆（若有）与当前提问，不再重复拼接静态规定、决定、资料全文和本会话历史。
- **Windows 稳定性与错误提取**：临时运行目录清理采用短退避重试与兜底忽略（`_cleanup_temp_dir`），消除 Windows 下取消任务或进程退出瞬间句柄未释放导致的 `WinError 32`；Codex 失败详情优先解析 stdout JSONL 中的 `turn.failed` / `error` 消息，不被 stderr 的弃用警告掩盖。

### 续聊实测与回归记录（2026-12-26，Windows / Python 3.14.6）

1. **离线全量回归**：运行 `node --experimental-vm-modules tests/test_web_modules.mjs`、`python -B tests/test_memory.py` 及 `python -B -X utf8 -m unittest discover -s tests`（45 项全部通过），覆盖三端续聊参数、精简提示词、推理强度/外部原件变更自动失效、同步与 SSE 流式续聊绑定及 Windows `PermissionError(32)` 临时目录退避清理。
2. **隔离临时项目真机两轮续聊对比**（挂载约 1,200 字虚构参考说明书，第 1 轮记随机口令、第 2 轮同会话续聊回读口令）：
   - **DSH (`deepseek-flash` / `low`)**：第 2 轮 `resumed=True` 且准确返回口令；未缓存新输入 `input_tokens` 从第 1 轮的 **2,180** 降至 **139**（降低 **93.6%**），`cache_read_tokens` 从 **6,272** 升至 **8,448**。
   - **Antigravity (`claude-sonnet-5-5-low`)**：第 2 轮 `resumed=True` 且准确返回口令；`cache_read_tokens` 从第 1 轮的 **0**（首轮加载 `input_tokens=19,941`）升至第 2 轮的 **17,984**，系统说明书与首轮资料上下文绝大部分直接命中缓存读取。
   - **Codex (`gpt-6.2-sol` / `medium`)**：Windows 下用 `CodexCLIAdapter.run` 在临时项目发送两轮虚构标识问答。第二轮传回首轮线程 ID，实际返回同一线程 ID 和正确标识。两轮报告总量分别为 17,362 和 34,752 Token，缓存读取分别为 13,312 和 30,663 Token。缓存读取、总量与实际计费需分别核对。
