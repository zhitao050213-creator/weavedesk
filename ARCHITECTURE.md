# 织台模块地图

从用户操作定位代码。浏览器通过本地 HTTP 调用工作台，工作台协调 Harness 和记忆引擎。四个原入口保留，新增功能优先放进负责该行为的模块。

## 入口与职责

| 要修改的行为 | 先读这些文件 | 协作窗口 |
|---|---|---|
| 启动、桌面打包、HTTP 路由 | `app/desktop.py`、`scripts/build_desktop.py`、`app/server.py` | 06 |
| 页面启动、状态、请求和刷新 | `app/web/app.js`、`state.js`、`api.js`、`views.js` | 08 |
| 首页、立项、项目切换和对话 | `app/web/home.js`、`projects.js`、`chat.js`、`voice.js` | 08、01 |
| 模型设置、接入向导和召回面板 | `app/web/agents.js`、`onboarding.js`、`memory.js` | 08、04、03 |
| 布局、阅读器、渲染、资料和决定 | `app/web/layout.js`、`readers.js`、`markdown.js`、`resources.js`、`decisions.js` | 08 |
| 工作台状态、项目与概览 | `app/workspace.py`、`app/services/projects.py`、`overview.py`、`detail.py` | 02、06 |
| 会话续接、执行、归档与用量 | `app/services/conversations.py`、`archive.py` | 04、06 |
| 引擎探测、安装、默认目录 | `app/services/agents.py`、`agent_defaults.py` | 04 |
| 资料、决定、记忆预览 | `app/services/resources.py`、`decisions.py`、`recall.py` | 03、05 |
| CLI 进程、探测、流式执行 | `harness/adapters/cli.py`、`cli_runtime.py`、`cli_catalog.py`、`cli_base.py` | 04 |
| CLI 参数和输出解析 | `harness/adapters/cli_providers/` 下的 codex、antigravity、dsh、other，ACP 单独见 `acp.py` | 04 |
| 记忆文本、索引、排序与召回 | `memory/src/store.py` 和 [记忆模块目录](memory/README.md#目录结构) | 03 |

## 接口与验证

- 前端使用原生 ES 模块。由 `app.js` 绑定视图和事件，`views.js` 负责加载数据、阻止旧会话响应覆盖当前项目。模板继续由 `STARTER_TEMPLATES` 渲染，公共样式只放在 `styles.css`。运行 `node --experimental-vm-modules tests/test_web_modules.mjs` 检查模块链接和循环依赖。
- 服务端继续通过 `AppWorkspace` 调用业务方法。各服务类共用同一工作台实例的状态、缓存和锁，不单独实例化。跨业务的 JSON 文件工具在 `shared.py`。新增方法先检查其他服务类的同名定义，避免继承顺序掩盖冲突。
- CLI 适配器通过 `cli.py` 导出。公共进程终止、工作目录检查与快照由运行时复用。离线测试在实际使用探测函数的提供方模块中替换依赖，避免真实调用。
- 记忆入口继续使用 `store`。整轮检索和解释走 `memory_retrieval.py`，分块高亮走 `memory_chunks.py`，共享文本和索引逻辑。算法参数从 `config.py` 读取。修改召回时比较同输入的预览和实际请求。
- 00 负责集成验收，01 与 07 核对新用户路径和文档，05 验证长任务。运行[回归命令](tests/README.md)并记录未覆盖项。文件长度仅提示审查职责，不按固定行数切分。
