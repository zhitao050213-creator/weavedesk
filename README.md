# WeaveDesk（织台）

> 一款本地多智能体协作软件：支持切换与协同多个 Agent / Harness（如 Antigravity、Codex、DSH 等），底层内置可插拔的本地可审计记忆引擎（SQLite FTS5 + 动态热温冷分层 + 正式决定账本）。

## 三栏核心架构

```text
+--------------------+----------------------------------+------------------------+
|  左侧：资料与来源   |      中间：统一对话与协作流        |   右侧：记忆与工作台    |
|  (Sources)         |  (Multi-Agent / Harness Switch)  |   (Studio & Memory)    |
|                    |                                  |                        |
| - 文献 / 实验数据  | - 顶部切换 Agent / Harness       | - 正式决定账本（置顶）  |
| - 文档 / 图示      | - 单一连续对话界面               | - 热/温/冷记忆检视      |
| - 勾选本次引用范围 | - 后台按子任务自动换新上下文省Token| - 大纲 / 修订预览 / PPT |
+--------------------+----------------------------------+------------------------+
                                      │
                  ┌───────────────────┴───────────────────┐
                  ▼                                       ▼
         harness/ 适配与调度层                     memory/ 可插拔记忆引擎
  （统一协议接入多家 Agent / Harness）     （SQLite FTS5 + 渐进式回读 + 原话硬核验）
```

## 目录结构

| 目录 | 职责说明 |
|---|---|
| `app/` | 三栏工作台，提供主子项目、全局规定、可编辑立项草稿、资料原地阅读、召回预览和真实执行。见 [工作台说明](app/README.md) |
| `harness/` | 统一接入 Ollama、OpenAI 兼容 API 和本地 Agent CLI。见 [Harness 说明](harness/README.md) |
| `memory/` | 本地长时记忆、动态召回实验和正式决定账本。见 [记忆模块及平台验收说明](memory/README.md) |
| `tests/` | 自动化回归测试与验收门禁（验证跨端交接、防旧决定误用、防隐私泄露等） |

## 启动与验证

Alpha 0.2 支持在工作台切换 Codex、DSH 和 Antigravity，按各端能力选择模型与推理强度。首次接入请按 [Harness 配置说明](harness/README.md) 完成登录并自检。项目目录失效时，工作台会阻止本地 CLI 执行。Ollama 和 OpenAI 兼容接口在收到完成标记前断流时，该轮不写入正式记忆。

从仓库根目录运行 `python3 app/server.py`，打开 [本地工作台](http://127.0.0.1:8787)。用 `python3 -B -X utf8 -m unittest discover -s tests` 验证工作台 API 和 Harness，用 `python3 -B tests/test_memory.py` 验证记忆引擎。

## 分支约定

- `main`：稳定主线，始终保持完整可运行的 WeaveDesk 结构。
- `feat/memory`：记忆模块开发分支（V0.5 已完成 macOS 回归与双端真实 CLI 验证，已合入 `main`；后续记忆升级继续在此分支迭代）。
- 界面（`feat/ui-*`）与多 Harness 调度（`feat/harness-*`）从 `main` 拉取独立开发分支，测试通过后合回 `main`。
