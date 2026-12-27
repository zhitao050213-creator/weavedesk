# WeaveDesk Memory V0.5 开发版 · 本地多 AI 跨端记忆与决定账本

一套**纯本地、零云端依赖、零第三方依赖（仅需 Python 3.9+（候选在 3.14 验证） 标准库）**的 AI 对话记忆框架，用于在 **Antigravity**、**Codex** 与 **DSH 工作区**之间共享上下文、以 **SQLite FTS5 两阶段漏斗**实现万轮毫秒级动态分层召回，并用本地硬核验机制管理用户的正式决定。

---

## 核心特性

1. **三端互通（Antigravity / Codex / DSH）**：
   - Antigravity（`PreInvocation` / `Stop`）与 Codex（`UserPromptSubmit` / `Stop`）支持原生本地钩子自动读存。
   - **DSH 工作区**通过 `src/dsh_adapter.py` 兼容导入 `对话工作档案/*.md` 与 JSON/JSONL 会话日志，支持定时增量同步与 `AGENTS.md` 回答前检索，也支持下文的官方 Codex 钩子桥接自动触发提问前检索与 Stop 归档；与 Codex / Antigravity 共享同一个 `memory.sqlite`。
2. **时期热 / 温 / 冷动态分层**：
   - **🔴 热记忆**：头名放宽至 2,500 字尽量全文（超长自动附 `原件定位` 指针提醒 AI 按需读全文），次名 950 字。
   - **🟡 温记忆**：仅注入 ~240 字精简摘要或摘录。
   - **🔵 冷记忆**：不注入，追问时按需读取原件。
   - 对话注入默认预算为 4,500 字，首条热记忆和置顶决定有独立处理。成本取决于客户端实际传入的上下文。
3. **主模型「正式决定账本」+ 本地硬核验（防误改、防幻觉）**：
   - 项目操作约定由主模型登记决定。程序过滤自报名，操作者身份由项目流程约束。
   - 本地代码强制校验：**证据文件存在 + 原始消息角色匹配 + 原话逐字包含**。
   - 自动维护 **现行 / 历史（可追溯）/ 待确认（AI 建议）/ 冲突待裁定** 状态，**置顶注入且永不截断**。
   - 遇到同号异文、多条并发替代同一旧决定、循环替代或目标缺失时自动拦截并置顶报警，交由用户裁定。
4. **实用止血、隐私保护与渐进式回读机制（V0.4.5 新增）**：
   - **SQLite FTS5 两阶段漏斗**：写时按中文双字切词建倒排索引、查时 C 内核毫秒级粗排 + Python 时期热/温/冷精排。10,000 轮实测耗时约 62 ms、峰值内存 < 1 MiB（相比全表扫提速约 43×、省内存 99%+），且词表更新时自动重建索引。
   - **三层渐进式只读回查（`search` → `timeline` → `get`）**：除钩子自动注入外，支持按需先查极短目录、再看某轮前后时间线、最后按 `turn_uid` 或 `原件定位` 精准拉取单条未截断原文。
   - **行内局部隐私标签 + 精准密钥脱敏**：支持 `<private>...</private>` 与 `【私密】...【/私密】` 局部隐藏敏感段落（不丢整轮记忆），同时将真实密钥（`sk-...`、`ghp_...`、`Bearer`、`?token=`、私钥块）就地打码为 `[已脱敏]`。
   - **平台文件锁实现**：macOS/Linux 使用 `fcntl`，Windows 路径使用 `msvcrt` 文件锁，真机并发验收待完成。
   - **噪声隔离与防串窗**：自动区分正常对话、联调测试、窗口模板与系统标签。按多窗角色优先续接同窗历史，短句主动拒答，语音同音纠偏仅作用于检索索引。

---

## V0.6.1～V0.6.4 动态调度与工作台对接

在 `src/config.py` 将 `DYNAMIC_CONTEXT_ENABLED` 设为 `True`，下一次启动钩子时生效。默认值 `False` 使用 V0.5。Python 调用可用 `store.query_memory(q, raw_dir, dynamic=True, max_chars=800)` 单次覆盖。诊断选项 `include_non_normal=True` 走旧路径。桌面分块搜索、整轮搜索及桌面端的旧召回模拟各自独立。

- V0.6.1 复用 FTS5 和全表精排、同窗接续、实体过滤与可选语义补充，推迟字符筛选，候选上限 16。
- V0.6.2 在脱敏轮次上即时生成 V0 索引、V1 短摘录、V2 摘要或摘录和 V3 证据。V1 是原文片段。V4 用 `python3 memory/src/store.py get "<turn_uid>"` 回读。涉及精确参数、表格或结论时，先按“原件定位”回读完整原件。无须迁移本地库。
- V0.6.3 根据任务类型限制主次视图，按合并排名、归一化词法分数和新增查询词分配预算。同内容问答及后续反馈去重，最多 8 条。普通历史按 `json.dumps(picks, ensure_ascii=False)` 的字符数计费，含标签、定位和转义。置顶决定和固定注入提示另计。跨任务状态与项目知识节点属于后续阶段。
- V0.6.4 在 `src/config.py` 集中维护三档弹性预算预设（`BUDGET_PRESETS`：`compact=1600` / `standard=4500` / `detailed=8000`）、意图中文标签（`TASK_INTENT_LABELS`）与清晰度标签（`VIEW_LEVEL_LABELS`）。`scheduler.plan_context` 与 `store.explain_recall` / `store.query_memory` 支持可选 `task_override`（手动指定意图）、`view_overrides`（单条记忆按 V0–V3 放大或缩小并受总预算约束）与 `seen_turn_levels`（同会话已读去重，未升级且未显式覆写时跳过并计入 `skipped_seen_count`）。路径与数值证据提取扩展覆盖前 3 条入选候选并输出去重的 `evidence_badges`（每条最多 4 枚）。工作台后端 API（`/api/recall`、`/api/chat/run`、`/api/chat/stream`、`GET /api/projects/<id>`）默认使用 `memory_mode='dynamic'` 与 `budget_preset='standard'`（与三端钩子默认的 4,500 字上限一致），同时保留 `memory_mode='classic'` 兼容路径。
- **意图感知动态时间权重与自动近因目录**（`TIME_DECAY_ENABLED = True`、`AUTO_RECENT_ENABLED = True`）：
  - 以当前记忆库最新正常轮次时间戳为基准，按任务意图在 `TASK_TIME_WEIGHTS` 中动态分配时间影响占比 $\alpha$ 与半衰期 $H$（`w_time = (1 - α) + α · 0.5^(Δt / H)`）：`接续` `(0.90, 6h)`、现状词 `PRESENT_TIME_BOOST` `(0.88, 12h)`、`通用/开发` `(0.82, 12h/18h)`、`设计/调试` `(0.78, 24h)`、`概览` `(0.60, 48h)`；`追溯`（$\alpha=0$）与 `核验`（$\alpha=0.10, H=336\text{h}$）保持低衰减保护历史原件。正式决定账本不受时间衰减影响。
  - **最近 5 条最小权重自动目录**：非 `追溯/核验` 意图下，自动把最近 `AUTO_RECENT_WINDOW_HOURS = 12` 小时内、最多 `AUTO_RECENT_COUNT = 5` 条跨会话最新轮次（跳过当前同一会话及已入选词法命中）以最低权重（`AUTO_RECENT_PRIORITY = 0.05`）和最精简的 `V0` 仅目录视图（含 `原件定位`）附在召回结果末尾，不抢占词法命中预算，由大模型自主判断是否需要调用 `get` 回读原文。

在仓库根目录运行 `python3 -B tests/test_memory.py` 做回归，运行 `python3 -B -X utf8 memory/tests/benchmark_context.py` 做配对回放。后者创建临时虚构项目，禁用可选语义模型，每个预算各预热一遍再交替计时五遍。输出依次包含普通历史字符数、含提示的总字符数、命中证据数和预期证据数。命中按注入文字包含指定答案片段统计，未调用主模型。若问题与答案措辞不同且关键内容在长文中间，首尾摘录可能漏掉答案。

V0.6.3.1 在词法定位缺乏有效锚点时扫描完整脱敏回答，用数量、原因和位置等答案线索定位中段原文。多个同等线索仍保留渐进式回读。使用 `python3 -B -X utf8 memory/tests/benchmark_context.py --compare-evidence` 对比 V0.6.3 与该增强版本。

段落语义回退可选启用。动态调度开启后，将 `MEMORY_PASSAGE_MODEL` 设置为已安装在本机 Ollama 的嵌入模型（实测用 `bge-m3`）。服务地址固定为回环地址，`MEMORY_PASSAGE_PORT` 默认 11434。每次查询最多对首条长回答调用一次，条件是词法与答案线索均未定位到证据。重复片段去重，最多提交 24 个片段，低分、分差不足、超时或模型不可用时沿用规则摘录。输出仍为脱敏原文摘录和轮次定位。运行 `python3 -B -X utf8 memory/tests/benchmark_context.py --compare-model` 比较开启前后的表现。

语义摘录只使用规则调度完成后的剩余预算，作为单独字段附在原文定位之前。预算不足时保留规则调度结果。规则已经选中的文本和来源会原样保留。

查询涉及文件路径时，动态调度会在已召回的脱敏长回答中按文件名、路径词和附近文字排序，必要时在「文件路径摘录」中保留完整路径。路径与正文摘录共用视图预算，原件定位仍可用于核实路径的上下文和当前适用性。

查询涉及耗时、数量或版本时，动态调度会从同一轮脱敏答复中提取候选值及附近原文，按查询线索排序，必要时补入「数值与版本摘录」。单位、版本前缀和原件定位一起保留，摘录与正文共用视图预算。

本机安装 Ollama 的 `qwen3:4b` 后可设 `MEMORY_QWEN_DECOMPOSE=1` 启用拆题补查。动态调度在首条保留的截取回答仍有歧义、且预算有余量时，最多调用一次回环服务（端口沿用 `MEMORY_PASSAGE_PORT`）。Qwen 返回证据需求和候选编号，调度器只追加原文片段。模型漏选时，显式线索唯一匹配的原文也可补入。超时、无效输出或预算不足时保留原有规则摘录。

## 目录结构

```text
memory/
├── demo.py            # 30 秒一键演示（纯虚构毕业论文 A→B 替代 + C 待确认 + 安全拦截）
├── setup_hooks.py     # 一键为你的目标项目生成 Antigravity / Codex 钩子配置
├── src/
│   ├── config.py      # 检索阈值、字符预算、重试间隔及 Tk 主题
│   ├── paths.py       # 跨平台路径与文件锁（支持 macOS / Linux / Windows）
│   ├── links.py       # 提问 ↔ 回复 ↔ 后续反馈双向关联链
│   ├── store.py       # 兼容导出与 search / timeline / get 命令行入口
│   ├── memory_text.py  # 脱敏、归一化与窗口标签
│   ├── memory_index.py # SQLite 连接、FTS 与增量同步
│   ├── memory_time.py  # 任务意图与时间衰减
│   ├── memory_ranking.py # 打分与分层
│   ├── memory_retrieval.py # 整轮召回与解释
│   ├── memory_chunks.py # 消息分块、定位与高亮
│   ├── associations.py # 实体与证据轮次的直接关联
│   ├── semantic.py    # 可选本地 BGE 和 RRF 融合
│   ├── decisions.py   # 主模型决定账本、原文核验、状态机与冲突拦截
│   ├── bridge.py      # Antigravity / Codex 自动钩子桥接入口
│   ├── desktop.py     # Codex 桌面端后台监听与备用读取入口
│   ├── dsh_adapter.py # DSH 工作区 Markdown 档案 & 会话日志适配、定时同步与 CLI 检索
│   ├── enrich.py      # 可选：用本地 MLX 小模型（如 Qwen 1.5B）离线补线索与摘要
│   └── memory_ui.py   # 本地 Tkinter 桌面搜索与决定账本查看界面
└── tests/
    ├── test_all.py    # 基线回归测试
    └── test_*_v05.py  # 决定、钩子和检索验收
```

---

## V0.5 使用与验证

工作台的「自主回读」试验复用 `search_index`、`get_timeline` 和 `get_entry`。首轮采用紧凑档，后续由本机 Ollama 模型按需读取当前项目。工具只能打开目录中已有的轮次编号，长答复按 `next_offset` 分页。回读调用和内容上限见 `src/config.py`。模型可直接结束，无须用满额度。

长回答的首次 `get` 可省略偏移量。它会先对齐查询中的原文线索，再复用路径、数值和词法摘录。若仍需原文，显式传入偏移量即可分页，包括从 0 读起。

在 WeaveDesk 根目录运行下列命令。测试使用临时目录和虚构资料。第二条命令进入模块目录，后文命令从该目录运行。

```bash
python3 -B tests/test_memory.py
cd memory
python3 -B demo.py
```

### 追踪决定与受影响的稿件

首次访问现有 V0.4.5 库时，程序补建三张表，按脱敏问答回填关联索引。历史文件改动无法倒推。以下示例假设数据目录中已有经核验的决定 A，且用户确实在对应消息中逐字撤回了它。

```bash
python3 src/decisions.py --data-dir .local-memory depend --id A --type draft --ref docs/method.md --by GPT
python3 src/decisions.py --data-dir .local-memory add --id R --topic 实验方案 --kind retracted --actor user --replaces A --summary 撤回方案A --source raw/paper.json --msg S --quote "撤回方案A，暂不设替代" --by GPT
python3 src/decisions.py --data-dir .local-memory list
python3 src/decisions.py --data-dir .local-memory validate
```

- 主模型负责判断原话含义。程序检查消息角色、引用、登记者名称和替代关系，无法仅凭名称认证调用者身份。
- `decision_deps` 需要显式绑定。替代或撤回会在同一事务内将已绑定的旧稿标为 `stale`，并发替代会标为 `conflict`。提醒显示在账本与相关检索结果中，原稿保持原样。撤回不会恢复更早的决定。
- `turn_files` 保存 Stop 事件中可核实的项目相对路径。支持客户端报告的改动列表、Codex 成功的 FileChange 和 Antigravity 带成功回执的 write_file/edit_file。没有结构化证据的 shell 写入可能漏记。用 `python3 src/store.py --data-dir .local-memory get "会话编号#轮次编号"` 查看 files。文件改动不会自动认定为决定依赖。
- `entity_edges` 从脱敏文本提取“方案 B”或显式标记 `[[论文方法]]`，只追踪一跳到提及该实体的原始问答。仅询问“运作原理”等泛词时保留决定提示，省略猜测性对话。

### 可选语义回退

默认关闭。若 Python 环境有 numpy 和 onnxruntime，可将环境变量 `MEMORY_BGE_DIR` 指向可信的本地中文 BGE 目录（含 model.onnx、vocab.txt）。运行 `python3 -B tests/test_recall_v05.py` 可额外验证本机模型。钩子进程需要继承该变量，不自动下载模型。

没有热命中且非续接、非显式实体时，在词法候选和最近 32 个有效轮次范围内做向量比较。分数和领先幅度均达到配置阈值才用 RRF 合并排名。缺少插件或模型异常时沿用词法结果。语义候选只作线索。

### Windows 验收边界

生成的命令用前置 `--root` 和 `--data-dir` 覆盖同名用途的环境变量。Windows 面向 cmd.exe，含 % 或 ! 的路径会被拒绝。macOS 已完成四组回归、演示、安全安装与真实 Codex CLI 0.180.0 ↔ Antigravity CLI 1.6.3 双向接续实测，并在 macOS 上回放了 Windows 盘符、空格、中文和 file URI。Windows 真机仍需在含中文和空格的临时项目运行 `py -3 -B tests/test_memory.py`，再验证 cmd.exe 原生命令、文件锁竞争、两个客户端的信任流程、提问、Stop 与跨端回读。真实 GUI、跨机迁移、旧库大样本恢复和长任务 Token 成本仍待验收。

### V1 Tailscale 多端同步

让 Mac 和 Windows 加入同一个 tailnet。两端各开两个终端，一个运行只读服务，一个定时拉取对端。将示例 IP 换成各自的 Tailscale IP，将同一个随机 Token 在**每个**终端设为 `MEMORY_SYNC_TOKEN`（也可使用 `--token`）。从各自的仓库根目录运行，`--data-dir` 指向现有钩子使用的数据目录。

Mac（示例本机 `100.101.102.10`，对端 `100.101.102.20`）：

```bash
export MEMORY_SYNC_TOKEN='替换为随机共享令牌'
python3 -B memory/src/sync.py --data-dir .local-memory serve --host 100.101.102.10 --port 8765
python3 -B memory/src/sync.py --data-dir .local-memory watch --peer http://100.101.102.20:8765 --interval 20
```

Windows PowerShell（反向拉取）：

```powershell
$env:MEMORY_SYNC_TOKEN = '替换为同一个随机共享令牌'
py -3 -B memory/src/sync.py --data-dir .local-memory serve --host 100.101.102.20 --port 8765
py -3 -B memory/src/sync.py --data-dir .local-memory watch --peer http://100.101.102.10:8765 --interval 20
```

- 首次接入时，建议从已有记忆的一端向空目录拉取。两端各自使用本机库和独立的 `sync_meta.json`。换机前可用 `pull --peer http://对端IP:8765` 立即更新，也可用 `status` 查看本机指纹和最近结果。
- 自动接力会转移新增、修改和删除。离线时本机钩子照常写入，轮询在网络恢复后重试。同步范围只有 `raw/*.json`、`links/*.json`、`decisions_ledger.md` 和 SQLite 快照。
- 拉取遇到分叉时会备份有差异的本机文件，输出 `.sync-backup/` 中的目录并返回退出码 2。轮询继续检查，同一分叉复用已有备份。确认要以对端为准后，执行 `pull --peer http://对端IP:8765 --force-remote`。强制拉取会覆盖同名内容并删除对端没有的白名单文件。
- 使用 Tailscale 地址绑定服务，并仅把 Token 交给需要访问此记忆库的设备。端口需要在本机防火墙和 tailnet 访问规则中允许预期对端访问。

## 接入你自己的项目（Antigravity / Codex）

安装器把 WeaveDesk 钩子追加到现有配置，保留其他项目、事件、匹配器和字段。下面用一个示例项目路径说明。

```bash
# 预览将要生成的钩子配置（不写入文件）
python3 setup_hooks.py /path/to/your-project --dry-run

# 正式写入 .agents/hooks.json 与 .codex/hooks.json
python3 setup_hooks.py /path/to/your-project
```

- 安装前检查两份钩子配置。JSON 无效、目标事件结构错误或发现指向当前桥接脚本的冲突命令时，先在报告所列文件中手动修复或合并，再重试。
- `--dry-run` 运行同一套检查并预览修改计划。参数相同的重装保留已有配置字节和修改时间。
- 数据目录默认是 `.local-memory/`。目录缺少 `.gitignore` 时创建默认忽略规则。已有 `.gitignore` 保留原字节，嵌套白名单继续按 Git 原有规则生效。在 Git 工作区内，含自定义规则的数据目录须已被上级规则整体忽略。也可通过 `--data-dir` 使用仓库外的专用目录。安装前会检查数据目录中的 Git 跟踪项，目录自身的 `.gitignore` 可跟踪。其他跟踪项会阻止安装。
- 安装先写数据目录的忽略规则，再逐份替换钩子配置。捕获写入失败时，保留已落盘的忽略规则，并尝试恢复本次已替换且仍匹配安装内容的钩子。出现外部修改或回滚失败时，错误消息会列出需人工核对的文件。
- 进程被强制终止或断电时，可能留下部分已安装的钩子和临时文件。核对两份钩子与数据目录的保护状态后，用相同参数重跑 `--dry-run` 和安装即可补齐缺失项。先停止其他编辑再重试，避免在检查与替换之间并发改写。
- 安装器输出可追加到项目 `AGENTS.md` 的决定登记与原件回读规则。

> **首次信任授权提示（重要）**：
> - **Codex CLI（0.180.0+）**：Codex 将「信任项目目录」与「信任 `.codex/hooks.json` 项目钩子」分开管理。即使已信任项目目录（或使用 `codex exec --trust`），首次在新项目启用时仍须在交互式 Codex 会话中明确批准项目钩子信任（按界面提示或执行 `/hooks` 授权），否则 `UserPromptSubmit` 与 `Stop` 钩子会被静默跳过（不会生成 `.live` 回执）。仅在受控的隔离自动化测试中可显式传入 `--dangerously-bypass-hook-trust`，日常使用推荐交互批准。
> - **Antigravity**：首次在目标项目启用钩子时，按客户端提示完成一次信任授权后，`PreInvocation` 与 `Stop` 自动生效。
> - **单轮跳过**：临时不想带记忆时，在提问中加入 **`不带记忆`** 四个字即可跳过检索与归档。

---

## 接入 DSH 工作区（支持 Markdown 档案与会话日志）

DSH 没有内置 `hooks.json`，因此通过 `src/dsh_adapter.py`（增量同步 + 回答前 CLI 检索 + `AGENTS.md` 规则）与 Antigravity / Codex 共享同一套记忆库与正式决定账本：

```bash
# 1. 一键导入 DSH 工作区里的「对话工作档案/*.md」（可额外用 --sessions 指定 DSH JSON/JSONL 会话目录）
MEMORY_PROJECT_ROOT=/path/to/your-dsh-workspace \
MEMORY_DATA_DIR=/path/to/your-dsh-workspace/.local-memory \
python3 src/dsh_adapter.py sync --workspace /path/to/your-dsh-workspace

# 2. 按需启动后台每 20 秒增量同步（只扫修改过的文件，不改动原始档案）
MEMORY_PROJECT_ROOT=/path/to/your-dsh-workspace \
MEMORY_DATA_DIR=/path/to/your-dsh-workspace/.local-memory \
python3 src/dsh_adapter.py watch --workspace /path/to/your-dsh-workspace --interval 20

# 3. 回答前按当前问题检索热/温记忆与置顶决定（可写入 DSH 工作区的 AGENTS.md 让主模型自动调用）
MEMORY_DATA_DIR=/path/to/your-dsh-workspace/.local-memory \
python3 src/dsh_adapter.py recall "你的问题关键词"
```

### DSH 自动钩子（可选，官方 Codex 钩子桥接）

DSH 0.3.0-rc.5 的官方桥接包 `@deepseek-ai/dsh-hooks-codex` 可以在 DSH 运行时读取现有的 Codex `hooks.json`，并在 `UserPromptSubmit` 与 `Stop` 等时刻运行其中的同步 command 钩子。包版本应与当前 DSH 一致；当前 desktop profile 可按下面的命令安装（profile 禁用自动 peer 安装，因此同时显式安装协议包）：

```powershell
dsh plugin --profile desktop add @deepseek-ai/dsh-hooks-codex@0.3.0-rc.5 @deepseek-ai/dsh-hook-protocol@0.3.0-rc.5
```

该包不是 bundle，安装后还需在 profile 的 `cordis.patch.yml` 追加挂载行（`configPath` 用绝对路径；桥接进程启动时只读取一次）：

```yaml
- insert:
    - id: hooks-codex
      name: '@deepseek-ai/dsh-hooks-codex'
      config:
        configPath: 'D:/weavedesk/.codex/hooks.json'
```

钩子命令由官方桥接直接通过 `ctx.shell` 运行，调用没有附带会话级策略，只回落到 profile 的部署默认模式（DSH 的 schema 默认是 `read-only`）。只读检索可以运行，但要让钩子自动写入记忆库，还需给这个回退模式一个范围最小的写权限——把 `agentless` 钩子的 `workspace-write` 限定到当前项目的记忆目录即可（会话自己的 `sandbox/mode` 事件仍优先）：

```yaml
- id: sandbox-policy
  name: '@deepseek-ai/dsh-sandbox-policy'
  config:
    mode: workspace-write
    workspaceRoot: 'D:/weavedesk/.local-memory'
```

重启 DSH 后，`UserPromptSubmit` 会调用现有 `bridge.py` 注入热/温记忆（回执为 `DshPrompt.live`）。桥接给 Stop 的 Codex 兼容载荷中 `transcript_path` 与 `last_assistant_message` 恒为 `null`，因此 `bridge.py` 对 DSH 会话改读其自己的 `~/.dsh/sessions/<工作区>/<会话>/session.v4.jsonl.zstd`（测试或定制目录可用 `DSH_SESSIONS_DIR` 覆盖），核验会话头的工作区与非子代理标记后再通过 `dsh_adapter` 导入，回执为 `DshStop.live`。它只归档真实用户输入和助手文本回复，不记录 DSH 注入的运行时上下文、推理块或纯工具调用；其他工作区与子代理会话会被忽略。

---

## 三层渐进式只读回查 CLI（按需深挖原件）

当自动注入的热记忆被截断（附带 `原件定位`）或需要追溯旧方案的来龙去脉时，可直接按“目录 → 时间线 → 单条原文”三步精准读取：

```bash
# 第 1 层：FTS5 目录检索（极省 Token）
MEMORY_DATA_DIR=/path/to/your-project/.local-memory \
python3 src/store.py search "实验方案 样本量" --limit 8

# 第 2 层：查看某条记忆前后 2 轮的时间线上下文
MEMORY_DATA_DIR=/path/to/your-project/.local-memory \
python3 src/store.py timeline "<turn_uid>" --window 2

# 第 3 层：按 turn_uid 或 原件定位 精准拉取单条未截断原文（自动保留隐私与密钥脱敏）
MEMORY_DATA_DIR=/path/to/your-project/.local-memory \
python3 src/store.py get "raw/s2.json" "#u2"
```

---

## 打开本地桌面查看器（可选）

```bash
MEMORY_PROJECT_ROOT=/path/to/your-project \
MEMORY_DATA_DIR=/path/to/your-project/.local-memory \
python3 src/memory_ui.py
```

V0.4.5 界面支持关键词/同义词检索、勾选显示测试与初始化记录、点击 **「查看决定账本」** 核对正式决定，以及手动复制高亮片段。

桌面与命令行共用 `store.search_for_ui()`。桌面先筛选消息，再用 `build_chunks()` 生成带原文位置的分块索引，通过 `chunk_index` 传入，保留高亮和复制范围。命令行默认按完整问答检索，两种排序可能不同。自动召回的 FTS5 与全表路径共用 `_score_and_stratify()`，各自保留原有候选范围与词频统计。

---

## 选配本地小模型：离线补线索与摘要（可选）

> **先说明**：本仓库**不会**自动下载任何模型，**不装小模型也能 100% 正常使用**全部核心能力（热/温/冷时期分层、主模型决定账本与自动读存均零依赖。未启用小模型时，温记忆会自动回退为围绕命中词截取的 240 字原文）。

如果你希望在闲时用本机小模型离线给历史对话补全「指代线索」（把“它/这个”还原成明确名词）和「80 字温记忆摘要」，可按电脑平台参考以下方式：

### 1. Apple Silicon Mac（M1 / M2 / M3 / M4，支持 MLX）

```bash
# 安装 MLX 推理框架与下载工具
pip3 install mlx-lm huggingface_hub

# 下载 4-bit 量化千问 1.5B 到本地文件夹（约 839 MB，仅需下载一次）
huggingface-cli download mlx-community/Qwen2.5-1.5B-Instruct-4bit \
  --local-dir ./models/qwen2.5-1.5b-4bit

# 对目标项目的本地记忆库增量补全线索与摘要（仅处理新增轮次，不改动原话）
MEMORY_PROJECT_ROOT=/path/to/your-project \
MEMORY_DATA_DIR=/path/to/your-project/.local-memory \
python3 src/enrich.py --run --model ./models/qwen2.5-1.5b-4bit
```

查看索引与补全覆盖进度：

```bash
MEMORY_DATA_DIR=/path/to/your-project/.local-memory python3 src/enrich.py --status
```

### 2. Windows / Intel Mac / Linux

- `mlx-lm` 仅支持苹果 M 系列芯片。可在其他平台尝试默认标准库路径。候选的双端合成回放在 macOS 完成。
- 如需在 Windows 上扩展本地小模型离线整理，安装 [Ollama](https://ollama.com/) 并拉取 `ollama pull qwen2.5:1.5b` 后，`src/enrich.py` 已内置对接本机 `http://127.0.0.1:11434/api/generate`（纯标准库，无需额外依赖），可直接运行：

```bash
# 使用默认模型 qwen2.5:1.5b 增量补全线索与摘要
python memory/src/enrich.py --data-dir .local-memory --run --backend ollama

# 查看补全覆盖进度
python memory/src/enrich.py --data-dir .local-memory --status
```

> 也可通过环境变量 `MEMORY_OLLAMA_MODEL`、`MEMORY_OLLAMA_URL` 或 `--model` 切换其他非思考型本地 Ollama 模型（如 `qwen2.5:3b-instruct`；不建议选用默认强制长思考的推理版模型做短摘要）。

> **权限边界**：项目约定由本地小模型生成线索和摘要，由主模型判定并登记决定。`src/decisions.py` 检查自报名、角色和原话，调用者身份由本地操作流程约束。

---

## 隐私与安全约定

- 所有对话原件与 `memory.sqlite` 均保存在本地被 `.gitignore` 忽略的数据目录中，**请勿将私人原话提交到公开仓库**。
- 本仓库代码本身不包含任何个人对话、本机绝对路径或凭据。
