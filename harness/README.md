# harness/ — 多 Agent 与 Harness 调度层

负责用一套统一协议连接并切换不同的 AI 客户端（Harness，如 Antigravity、Codex、DSH）或底层模型：
- 统一任务委派、进度回传、上下文重置与结果验收协议
- 按客户端拆分独立 Adapter（适配器），避免把软件绑死在某一家 AI 工具上
- 结合 `memory/` 模块在每次子任务切换时自动装配最小有效上下文
