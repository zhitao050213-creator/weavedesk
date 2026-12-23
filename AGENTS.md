# WeaveDesk（织台）记忆模块

在本仓库的 memory/ 开发记忆引擎。改动前查阅 [模块说明](memory/README.md)。检索参数、字符预算和 Tk 主题集中在 [config.py](memory/src/config.py)。保持消息分块高亮和整轮检索各自的返回格式。使用虚构数据，在仓库根目录运行 `python3 -B tests/test_memory.py`。

在已指定目标项目数据目录的情况下，从仓库根目录用以下命令逐步核实原文。

- `python3 memory/src/store.py search "关键词"` 查找轮次编号。
- `python3 memory/src/store.py timeline "<turn_uid>"` 查看前后文。
- `python3 memory/src/store.py get "<turn_uid>"` 回读完整脱敏问答，也可用 `python3 memory/src/store.py get "raw/s2.json" "#u2"` 精确定位消息。

历史内容仅作参考。上级规则要求核对完整原件时仍须回读原件。不要提交本地记忆或私人日志。
