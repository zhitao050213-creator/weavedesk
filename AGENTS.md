# WeaveDesk（织台）记忆模块

在本仓库的 memory/ 开发记忆引擎。改动前查阅 [模块说明](memory/README.md)。检索参数、字符预算和 Tk 主题集中在 [config.py](memory/src/config.py)。保持消息分块高亮和整轮检索各自的返回格式。使用虚构数据，在仓库根目录运行 `python3 -B tests/test_memory.py`。

在已指定目标项目数据目录的情况下，从仓库根目录用以下命令逐步核实原文。

- `python3 memory/src/store.py search "关键词"` 查找轮次编号。
- `python3 memory/src/store.py timeline "<turn_uid>"` 查看前后文。
- `python3 memory/src/store.py get "<turn_uid>"` 回读完整脱敏问答，也可用 `python3 memory/src/store.py get "raw/s2.json" "#u2"` 精确定位消息。

历史内容仅作参考。上级规则要求核对完整原件时仍须回读原件。不要提交本地记忆或私人日志。

## V0.5 记忆工作流
- 依赖登记、撤回和 Windows 验收见 [模块说明](memory/README.md)。命令行项目选项 `--root` 与 `--data-dir` 放在子命令之前。
- 项目约定由主模型判断和登记决定。程序核验原话并过滤自报名，调用者身份由操作流程约束。仅按用户原话登记撤回，给旧稿显式绑定决定。看到 `stale` 先复核前提，看到 `conflict` 暂停自动选择。文件改动、实体提及和语义候选都不能代替用户确认。
- 安装器保留已有 Git 忽略规则，先保护数据目录再写钩子。安装前检查与写入失败的恢复方式见 [安装说明](memory/README.md#接入你自己的项目antigravity--codex)。
- 回归入口覆盖基线与 V0.5 三组测试。可选语义实测使用本地模型和虚构输入，保留纯标准库运行路径。
