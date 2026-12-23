# 测试

在仓库根目录运行 `python3 -I -B -X utf8 tests/test_memory.py`。入口覆盖基线及 V0.5 决定、钩子和检索回归。测试使用虚构输入和临时目录。

macOS 上的测试涵盖合成客户端事件、安装合并与 Windows 路径字符串。真实客户端、Windows 原生执行与并发锁及长任务成本待验收。可选 ONNX 回退保持默认关闭，可通过 [本地模型测试说明](../memory/README.md#可选语义回退) 显式测试。
