# 测试

测试均使用虚构输入和临时目录，在仓库根目录运行：

```bash
# 1. 工作台 API 与 Harness 适配器回归（覆盖 app/ 与 harness/）
python3 -B -X utf8 -m unittest discover -s tests

# 2. 记忆引擎全量回归（覆盖基线、V0.5 决定/钩子/检索、V0.6 动态调度与多端同步）
python3 -I -B -X utf8 tests/test_memory.py

# 3. 前端脚本语法检查
node --check app/web/app.js
```

macOS 上的测试涵盖合成客户端事件、安装合并与 Windows 路径字符串。真实客户端、Windows 原生并发锁与长任务成本仍需按场景持续验收。可选 ONNX / 本地模型回退默认关闭，详见 [本地模型测试说明](../memory/README.md#可选语义回退)。
