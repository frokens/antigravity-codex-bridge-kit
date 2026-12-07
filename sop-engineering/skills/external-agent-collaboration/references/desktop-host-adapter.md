# 已安装的 DSH Desktop Host 通道

用于用户要求 acpx 发起的**后续新任务**在 DSH App 中实时显示。先运行 `~/.local/bin/dsh-desktop-acp check` 核现有桌面和目录；使用 `~/.local/bin/dsh-acpx --cwd '<项目规范绝对目录>' ...`，命令后半部与 acpx 一致。完整运行说明见本机 `~/.local/share/dsh-desktop-acp/runtime-0.1.0/README.md`；可迁移源码包是交付目录的 `dsh-desktop-acp.zip`。

## 创建、下发和等待

```text
~/.local/bin/dsh-acpx --cwd '<项目绝对目录>' sessions new --name '<会话名>'
~/.local/bin/dsh-acpx --cwd '<项目绝对目录>' sessions show '<会话名>'
~/.local/bin/dsh-acpx --cwd '<项目绝对目录>' --format json prompt -s '<会话名>' --file '<任务文件>'
~/.local/bin/dsh-acpx --cwd '<项目绝对目录>' sessions watch -s '<会话名>'
~/.local/bin/dsh-acpx --cwd '<项目绝对目录>' cancel -s '<会话名>'
```

保持原进程句柄等待指定 prompt 终态；不要收到部分文字就结束。原生实时观测可用 `~/.local/bin/dsh-desktop-acp inspect <agentSessionId>` / `watch <agentSessionId>`，退出 watch 只停止观察。DSH UI 长期处于后台时可能在重新显示窗口后补上侧栏投影，不用登出刷新。

适配器在 Host 上按真实 cwd 复用/创建 Workspace、显式注册 session 成员，再核归属。新目录必须按当前任务授权先创建；不自动建 clone/worktree。只管理自身新建登记的会话；不能把旧独立 ACP profile 的运行中会话移过来。原来的 agentCommand/cwd/name 映射与在途任务保持原样，沿原句柄观察。

每次创建、恢复、新 prompt 前用真实模型目录及正式选择接口核读回；默认 V4.1 Flash/max。用户指定可通过 acpx set 使用实际 opaque 值，空闲时才改变。DSH 官方 selectModel 同时保存未来会话默认选择，现有 Agent 的模型不因此替换。acpx 对 raw --agent 命令可能显示 agent: codex，这是 CLI 标签；以真实 agentCommand、Host 的 model/selection 和 request/header 判断模型。

## 权限与恢复

这是**本地定制适配器**，复用当前已运行桌面的官方 Host RPC/事件接口；不是官方现成 ACP 桌面开关。当前仅验证 macOS DSH 0.2.2-rc.1、acpx 0.22.0。升级后重新 check/核接口；失败不自动启动第二 Host、不改 profile、不重启 App。

工具与技能沿用 Desktop Host 实际配置，审批在 DSH 原生窗口。acpx approve/deny、allowed-tools、文件/终端能力不等于这条通道的权限限制；任务权限仍由 Host 与操作系统执行。需要控制端代答审批或定制 MCP/额外根目录时，这个适配器目前不支持，不可虚报具备。

同一会话只允许一个控制方写入；适配器跨进程锁防重入，不能防用户在 UI 同时追加任务。DSH 取消接口没有原子的 expected-request/turn 参数，运行期间不在同一会话另下任务。检测到其他真实用户消息就停止转接并报告，不能据此取消别人的消息。

断线/观察超时不等于执行结束；不自动重发 prompt。先 inspect/watch 核请求及副作用。准确 requestId 的终态与空闲状态确认后才恢复新任务；不确定就保留保护记录。异常退出的适配器锁需核 PID 已死、Host 原请求结果后再清理；不碰 DSH 原生写锁，也不删除 activeRequest 来重试。close 只结束空闲 ACP 句柄，保留 Desktop Agent 和历史；有在途任务先取消并等终态。

认证只读当前 authority 对应的既有桌面本地明文登录 cookie，内存中使用；不复制或导出模型 API Key、不解密、不伪造、不将 cookie 写入日志/状态。只连接 127.0.0.1。此复用方式有版本依赖，不能据此承诺官方长期兼容。

## 本机验证边界

13 项自动检查通过，覆盖 ACP SDK、HTTP/WS、归属、并发锁、取消、断线未知和历史恢复。真实 acpx 新建、resume、V4.1 Flash/max 核读回、短文本模型返回与 end_turn 均已通过；DSH 侧栏已看到新工作区，原生事件订阅亦通过。实际请求目录含 ub-mode、Karpathy 和执行侧 SOP，只有目录进入上下文，不代表所有正文加载或 SOP 获准启动。

第一次真实短文本调用中，模型正常完成但转接曾把运行环境/技能目录消息误判为另一个用户；已修正为仅识别人类 source.kind=user，核原终态后复测通过，没有盲重发原请求。取消/断线故障主要由隔离夹具验证；未拿现有任务做中断试验，未验证所有原生卡片、业务验收或跨回合唤醒 Codex。ACP 输出持久化的文字/思考与工具进度；完整原生流式 UI 由 DSH 自己维护。

原理与接口来源见 [官方 Desktop](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.2.2-rc.1/apps/desktop/README.md)、[Session Controller](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.2.2-rc.1/packages/api/session-controller/src/types.ts)、[命令行为](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.2.2-rc.1/packages/api/session-controller/src/commands.ts)。

## 与关键事件回送的区别

此处已安装的是桌面执行适配器；[关键事件回送/等待](event-return-design.md) 已另行安装并验证原生队列和原回合等待；方法见该约定。单独 inspect/watch 仍不主动唤醒主线；主动投递需本任务通过 dsh_return 登记，不能把旧桌面适配器本身当作新回送通道。
