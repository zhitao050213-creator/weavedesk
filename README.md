# WeaveDesk（织台）

**一个运行在你自己电脑上的本地多 AI 协作工作台。**

把分散在不同客户端里的 AI 助手（Antigravity、Codex、DeepSeek Harness、Claude Code、Ollama、云端 API 等）收进同一个项目空间：**随时换 AI 不丢进度、上下文透明可控、所有对话与记忆默认留在你本地。**

> 当前版本：**Alpha 0.2（社区版）** · [MIT 许可证](LICENSE) · 本地优先、零云端账号绑定、使用你自己的模型额度或本地 Ollama。

---

## 我们在解决什么问题？

用 AI 做稍微复杂一点的项目（写代码、写论文、做调研、长期推进一个产品）时，通常很快会撞上三堵墙：

1. **换个 AI 或开个新窗口，就要把背景重讲一遍**
   —— 织台把对话记录、参考资料和「正式决定」存在你本机的项目库里，切换不同 Agent / 模型、重开窗口甚至换另一台电脑都能直接接上。
2. **聊得越长越慢、Token 越烧越贵，还不知道 AI 到底看了什么**
   —— 织台用「热 / 温 / 冷」分层与粒度预算按需注入历史，右侧白盒面板直接告诉你：**本轮喂了哪几条记忆、为什么选它们、省了多少上下文**，你也可以随时手动放大细节或移出无关条。
3. **AI 容易把过期的讨论当成现行方案**
   —— 织台把“随口讨论”和“正式拍板”分开：只有经过确认并附带逐字原话依据的结论才会置顶进入**正式决定账本**，前提改变时自动标记旧稿预警。

---

## 长什么样？（三栏工作台）

```text
+-----------------------+-----------------------------------+-------------------------+
|   左栏：项目与资料      |        中栏：连续对话与多 AI 切换   |   右栏：白盒记忆与交付    |
|   (Projects & Docs)   |       (Multi-Agent Workspace)     |   (Memory & Studio)     |
|                       |                                   |                         |
| · 主项目与 01–07 子项  | · 顶部一键切换不同 Agent / 模型    | · 本轮已注入记忆（可缩放） |
| · 勾选本轮参考资料     | · 对话流按时间展开，向上翻看历史   | · 正式决定账本（原话核验） |
| · 侧栏原地阅读文件     | · 续聊复用原生会话，减少重复开销   | · 召回依据与已交付文件    |
+-----------------------+-----------------------------------+-------------------------+
                                         │
                   ┌─────────────────────┴─────────────────────┐
                   ▼                                           ▼
          harness/ 多引擎适配层                        memory/ 本地可审计记忆引擎
  （统一接入本地 CLI、Ollama 与云端 API）      （SQLite FTS5 + 热温冷分层 + 决定账本）
```

---

## 现在能做什么？（Alpha 0.2 已实现）

- **统一调度多家 AI**：内置 **3 步新手接入向导**，支持 DeepSeek Harness (`DSH`)、Antigravity、Codex、Claude Code、Gemini CLI、OpenCode、Aider、自定义 CLI、本地 Ollama 及常见 OpenAI 兼容 API。
- **白盒记忆与正式决定账本**：纯本地 SQLite FTS5 检索 + 动态时间权重与粒度缩放；重要决定绑定原文逐字核验；支持本机 Ollama 可选「自主回读」（由模型按需 `search` / `timeline` / `get` 查阅原文）。
- **省流续聊与项目管理**：同项目、同模型及规则未变时自动复用原生 CLI 会话，避免反复发送长说明书；支持「一句话想法自动立项」、全局规定跨项目置顶、本地挂载文件夹与资料原地预览。
- **隐私与跨设备自托管**：私人记忆库与配置默认存放在本地 `.local-memory/`（不进 Git、不上传第三方服务器）；支持通过 Tailscale 在自己的多台电脑间点对点同步记忆库。

---

## 3 分钟快速上手

### 方式 1：使用现成试用包（适合普通用户）

- **Windows**：完整解压 `WeaveDesk-Alpha-0.2-Windows-x64.zip`（保留旁边的 `_internal` 目录），双击 `WeaveDesk.exe`（使用系统 WebView2，无需另装 Python）。
- **macOS（Apple Silicon / Intel）**：完整解压 `WeaveDesk-Alpha-0.2-macOS-Local.zip`（需本机 Python 3.10+），双击 `WeaveDesk.app` 即可在默认浏览器打开。
  - 若最新 macOS 提示“无法验证开发者”：先关闭弹窗，打开 **系统设置 → 隐私与安全性**，滑到底部点击 **「仍要打开」**；或在终端进入解压目录执行 `xattr -dr com.apple.quarantine .` 后重试。

### 方式 2：从源码直接运行（适合开发者）

克隆或下载仓库后，在仓库根目录运行（零第三方依赖，仅需 Python 3.10+）：

```bash
python3 -B -X utf8 app/server.py
```

打开终端显示的本机地址（默认 `http://127.0.0.1:8787`），也可使用 `--port 0` 自动选空闲端口。

### 首次打开建议这样体验

1. 点右上角 **「新手接入向导」**，连接你电脑里已经装好的任意一个引擎（如 Ollama / DSH / Codex / Antigravity 或云端 API）并测通。
2. 在首页输入一个想法（例如：`给周末读书会拟一份议程，代号青松`），确认草稿进入项目。
3. 发一句追问（例如：`把议程缩短到 30 分钟`），再问 `活动代号是什么`，观察右侧记忆面板如何展示命中依据；关闭重启后历史与项目仍在。

---

## 仓库结构与深入文档

开发前可先看 [模块地图与接口约定](ARCHITECTURE.md) 和 [重构与验收记录](tests/REFACTOR.md)。

| 目录 | 说明 | 详细文档 |
|---|---|---|
| `app/` | 三栏图形工作台、项目管理、原生文件夹选择、资料阅读与回放 | [工作台说明](app/README.md) |
| `harness/` | 多 Agent / CLI / Ollama / OpenAI 兼容 API 适配与权限审核层 | [Harness 说明](harness/README.md) |
| `memory/` | 本地长时记忆引擎、热温冷动态调度、自主回读、决定账本与点对点同步 | [记忆模块说明](memory/README.md) |
| `scripts/` | 独立桌面打包（`build_desktop.py`）、macOS 零依赖包（`build_mac_package.py`）与推送保护 | — |
| `tests/` | 工作台 API、Harness、记忆引擎与前端模块自动化回归测试 | [测试说明](tests/README.md) |

### 常用开发与验证命令

```bash
# 运行工作台、桌面启动器与 Harness 单元测试
python3 -B -X utf8 -m unittest discover -s tests

# 运行记忆引擎与跨端同步全套回归
python3 -B tests/test_memory.py

# 校验前端 ES 模块链接与状态隔离
node --experimental-vm-modules tests/test_web_modules.mjs

# 打包原生桌面窗口（需安装 pywebview / pyinstaller）
python3 scripts/build_desktop.py

# 打包零依赖 macOS 双击即用包（产出 dist/WeaveDesk-Alpha-0.2-macOS-Local.zip）
python3 -B scripts/build_mac_package.py
```

---

## 安装社区仓推送保护

开发者在每份完整克隆中安装一次。需要 Git 2.36+、Python 3.10+，Windows 使用 Git for Windows。确认 `origin` 的唯一推送地址指向 `zhitao050213-creator/weavedesk`。使用便携包时，将整个 `push-guard` 文件夹放到克隆的 `scripts/` 下。

- macOS 双击 [install-mac.command](scripts/push-guard/install-mac.command)。若解压后执行位丢失，可在仓库根目录运行 `sh scripts/push-guard/install-mac.command`。
- Windows 完整解压后双击 [install-windows.cmd](scripts/push-guard/install-windows.cmd)，入口优先使用 `py -3`，也支持 `python`。

看到“安装验证通过”后即可关闭窗口。自检仅调用本地 Git。相同版本可重复运行，安装器可升级已识别的原始本机钩子，其他冲突需人工核对。钩子绑定安装时的 Python，变更解释器后需复核。安装只保护当前克隆及共用钩子目录的工作树。推送前按 [审核规则](AGENTS.md#本地-git-推送检查) 确认完整历史与目标。

## 分支约定

- `main`：稳定主线，始终保持完整可运行的社区版结构。
- `feat/memory`：记忆模块开发分支。
- `feat/ui-*` / `feat/harness-*`：界面与多 Harness 调度独立开发分支，测试通过后合回 `main`。

## 许可证

织台社区版采用 [MIT 许可证](LICENSE)。个人和企业均可使用、修改、分发和销售社区版代码，也可以将其用于闭源商业产品。请在软件的所有副本或包含其实质性部分的副本中保留版权声明和 MIT 许可声明。

WeaveDesk Pro 的专有代码保持闭源，不在本仓库的 MIT 授权范围内。第三方组件遵循各自的许可条款。

联系作者 [zengzhitao](mailto:hikariyyy213@gmail.com)
