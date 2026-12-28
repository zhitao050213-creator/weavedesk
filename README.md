# WeaveDesk（织台）

> 一款本地多智能体协作软件：支持切换与协同多个 Agent / Harness（如 Antigravity、Codex、DSH 等），底层内置可插拔的本地可审计记忆引擎（SQLite FTS5 + 动态热温冷分层 + 正式决定账本）。

## Alpha 0.2 首次试用

拿到 Windows 试用压缩包（`WeaveDesk-Alpha-0.2-Windows-x64.zip`）后，先完整解压，再打开文件夹中的 `WeaveDesk.exe`。请保留旁边的 `_internal` 目录。程序使用系统 WebView2，日常对话无需另装 Python。

拿到 macOS 本地试用压缩包（`WeaveDesk-Alpha-0.2-macOS-Local.zip`，适用于 M1/Apple Silicon 与 Intel Mac，零第三方依赖）后，先完整解压，双击文件夹中的 `启动织台-Mac.command` 即可自动在默认浏览器打开本地工作台（需本机已装 Python 3.10+，未安装时会给出中文指引）。若 macOS 提示“无法验证开发者”，请右键点击 `启动织台-Mac.command` 选择「打开」，或在终端进入解压目录执行 `xattr -dr com.apple.quarantine .` 后重试。如需生成新的 macOS 试用包，可在仓库根目录运行 `python -B scripts/build_mac_package.py`。

1. 在首页点「新手接入向导」，选择自己已有账号的引擎，完成登录和连接测试。模型调用使用自己的额度。首次体验可跳过跨端钩子。
2. 从想法创建项目，例如「给周末读书会拟一份议程，代号青松」。确认草稿后，在项目里发送「把议程缩短到 30 分钟」，再追问「活动代号是什么」。
3. 关闭程序后重新打开，检查项目和历史消息。想开始独立任务时点「＋ 新建对话」。项目记忆由「带记忆」单独控制。

从 GitHub 下载的是源码。已装 Python 的用户可在解压后的仓库根目录运行 `python -B -X utf8 app/server.py --port 0`，打开终端显示的本机网址。桌面打包和数据位置见 [工作台说明](app/README.md)。

## 三栏核心架构

```text
+--------------------+----------------------------------+------------------------+
|  左侧：资料与来源   |      中间：统一对话与协作流        |   右侧：记忆与工作台    |
|  (Sources)         |  (Multi-Agent / Harness Switch)  |   (Studio & Memory)    |
|                    |                                  |                        |
| - 文献 / 实验数据  | - 顶部切换 Agent / Harness       | - 正式决定账本（置顶）  |
| - 文档 / 图示      | - 项目对话按时间展开，向上翻阅历史 | - 热/温/冷记忆检视      |
| - 勾选本次引用范围 | - 原生会话续聊与手动新建对话       | - 召回依据和原文回读   |
+--------------------+----------------------------------+------------------------+
                                      │
                  ┌───────────────────┴───────────────────┐
                  ▼                                       ▼
         harness/ 适配与调度层                     memory/ 可插拔记忆引擎
  （统一协议接入多家 Agent / Harness）     （SQLite FTS5 + 渐进式回读 + 原话硬核验）
```

## 目录结构

开发前可查阅[模块地图与接口约定](ARCHITECTURE.md)和[本轮验收记录](tests/REFACTOR.md)。

| 目录 | 职责说明 |
|---|---|
| `app/` | 三栏工作台，提供主子项目、全局规定、可编辑立项草稿、资料原地阅读、召回预览和真实执行。见 [工作台说明](app/README.md) |
| `harness/` | 统一接入 Ollama、OpenAI 兼容 API 和本地 Agent CLI。见 [Harness 说明](harness/README.md) |
| `memory/` | 本地长时记忆、动态召回实验和正式决定账本。见 [记忆模块及平台验收说明](memory/README.md) |
| `tests/` | 自动化回归测试与验收门禁（验证跨端交接、防旧决定误用、防隐私泄露等） |

## 启动与验证

Alpha 0.2 支持在工作台切换 Codex、DSH 和 Antigravity，按各端能力选择模型与推理强度。同一项目、对话、模型及规则配置下的连续消息会自动复用本地 CLI 原生会话（命中客户端缓存并省略重复的静态规定与资料），切换模型/推理强度、变更规定/决定/勾选资料或点击「＋ 新建对话」时自动开启新上下文。首次接入请按 [Harness 配置说明](harness/README.md) 完成登录并自检。项目目录失效时，工作台会阻止本地 CLI 执行。Ollama 和 OpenAI 兼容接口在收到完成标记前断流时，该轮不写入正式记忆。

工作台提供可选的「自主回读」实验。本机 Ollama 模型可以在紧凑记忆目录上自主搜索、查看时间线和回读脱敏原文。详见 [工作台说明](app/README.md)。

从仓库根目录运行 `python app/desktop.py` 直接以系统原生窗口启动独立桌面软件，或运行 `python scripts/build_desktop.py` 打包为可双击运行的 `dist/WeaveDesk/WeaveDesk.exe`（macOS 为 `.app`）；跨平台生成零第三方依赖的 macOS 双击即用包可运行 `python -B scripts/build_mac_package.py`（产出 `dist/WeaveDesk-Alpha-0.2-macOS-Local.zip`，内含可直接双击启动的 `WeaveDesk.app` 应用包、自动单实例唤醒与首次隔离解除脚本）；也保留零依赖网页入口 `python3 app/server.py`（打开 [本地工作台](http://127.0.0.1:8787)）。用 `python3 -B -X utf8 -m unittest discover -s tests` 验证工作台 API、桌面启动器与 Harness，用 `python3 -B tests/test_memory.py` 验证记忆引擎。

## 安装社区仓推送保护

开发者在每份完整克隆中安装一次。需要 Git 2.36+、Python 3.10+，Windows 使用 Git for Windows。确认 `origin` 的唯一推送地址指向 `zhitao050213-creator/weavedesk`。使用便携包时，将整个 `push-guard` 文件夹放到克隆的 `scripts/` 下。

- macOS 双击 [install-mac.command](scripts/push-guard/install-mac.command)。若解压后执行位丢失，可在仓库根目录运行 `sh scripts/push-guard/install-mac.command`。
- Windows 完整解压后双击 [install-windows.cmd](scripts/push-guard/install-windows.cmd)，入口优先使用 `py -3`，也支持 `python`。

看到“安装验证通过”后即可关闭窗口。自检仅调用本地 Git。相同版本可重复运行，安装器可升级已识别的原始本机钩子，其他冲突需人工核对。钩子绑定安装时的 Python，变更解释器后需复核。安装只保护当前克隆及共用钩子目录的工作树。推送前按[审核规则](AGENTS.md#本地-git-推送检查)确认完整历史与目标。

## 分支约定

- `main`：稳定主线，始终保持完整可运行的 WeaveDesk 结构。
- `feat/memory`：记忆模块开发分支（V0.5 已完成 macOS 回归与双端真实 CLI 验证，已合入 `main`；后续记忆升级继续在此分支迭代）。
- 界面（`feat/ui-*`）与多 Harness 调度（`feat/harness-*`）从 `main` 拉取独立开发分支，测试通过后合回 `main`。
