# 测试

测试均使用虚构输入和临时目录，在仓库根目录运行：

```bash
# 1. 工作台 API 与 Harness 适配器回归（覆盖 app/ 与 harness/）
python3 -B -X utf8 -m unittest discover -s tests

# 2. 记忆引擎全量回归（覆盖基线、V0.5 决定/钩子/检索、V0.6 动态调度与多端同步）
python3 -B tests/test_memory.py

# 3. 前端模块链接、循环引用与过期响应检查（Node 24）
node --experimental-vm-modules tests/test_web_modules.mjs
```

## 流式完成与中断

在仓库根目录运行 `python3 -B -X utf8 -m unittest tests.test_harness_v01`。本机模拟服务覆盖 Ollama 的 `done: true` 和 OpenAI 兼容接口的 `[DONE]` 或非空 `finish_reason`，包括结束原因之后单独返回的实测用量。缺少完成标记就提前 EOF 时，工作台发送 `incomplete_stream` 错误，跳过成功事件、归档和用量写入。EOF 时已取消的请求返回 `cancelled` 和已生成的片段。

## Windows 离线验收

Alpha 0.2 在 Windows、Python 3.14 下运行上述三条命令，应用与 Harness 67 项通过，记忆 7 组通过，前端脚本语法通过。覆盖同名新项目目录隔离、引擎继承和跨来源请求拒绝。使用 `python3 -B scripts/build_desktop.py --distpath dist/alpha02-final` 生成文件夹版，执行包内 `WeaveDesk.exe --check-gui --root <空测试目录> --check-file <报告路径>` 验证 WebView2 窗口和首页初始化。此项需要可用的 Windows 用户缓存目录。

在 Windows、Python 3.14.6 上运行上面前两条命令。工作台测试通过本机 HTTP 连接读取 SSE 首段后断开，检查静默中的模拟适配器能收到 `cancel_event`。另覆盖启动前取消、取消后迟到的 `done` 和模拟等待归档锁期间取消。写入前收到取消时，跳过问答、文件关联和实测用量。原件开始写入后，继续完成该轮归档。

Windows 临时路径含 `!` 或 `%` 时，钩子测试在仓库根目录创建带忽略规则的随机临时目录，结束后清理。记忆回归子进程和工作台安装测试用 `GIT_CONFIG_COUNT=0` 隔离宿主注入的编号配置，避免空值恢复时丢失。安装器仍检查路径、Git 跟踪项和忽略规则。

macOS 上的测试涵盖合成客户端事件、安装合并与 Windows 路径字符串。真实客户端、Windows 原生并发锁与长任务成本仍需按场景持续验收。可选 ONNX / 本地模型回退默认关闭，详见 [本地模型测试说明](../memory/README.md#可选语义回退)。
