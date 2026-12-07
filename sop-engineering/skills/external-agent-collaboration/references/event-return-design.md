# DSH 主动回报与 Codex Steer

用户希望关键回报直接进入 Codex 正在执行的回合。Steer 是有活动回合时的投递目标。本机已注册的 `dsh_return` 仍为队列投递；2026-11-16 核查的桌面 App Server 仅使用 stdio，默认控制 socket 不存在。已打开的桌面任务当前缺少可给回送程序使用的同一 App Server 接入点。

## 确认实际投递方式

本机接收器的 `core.mjs` 中，`NativeQueue.send` 使用 `codex queue --thread <已绑定任务> --message <报告>`。这是输入框出现待处理队列的直接原因。桌面 Follow-up behavior 控制在界面发送消息时的行为；接收器明确调用了 `queue`。`dsh_wait_reports` 可在主线的当前回合返回同一份已存报告。

1. 先持久保存事件。通过当前应用支持的接口核绑定线程及可接收输入的 `expectedTurnId`。必须连接到实际持有该活动回合的 App Server。读取聊天历史或新启动 App Server 无法取得这个连接。
2. 用 [官方 `turn/steer`](https://learn.chatgpt.com/docs/app-server#steer-an-active-turn) 发送本事件，输入包含来源、事件 ID 和报告正文，明确正文是执行者回报。返回的 `turnId` 与目标一致才记为 Steer 接收。接收、界面出现、主线处理各自核实。
3. 活动回合结束、暂停、停止、ID 不符或发送结果不明时，只保留收件供后续读取。遇结果不明按原事件核实，不自动重投，不改投其他回合；禁止用 `turn/start`、`--resume` 或可能启动空闲回合的 `thread/queue/add` 代替。
4. 尚无同一 App Server 接口时，沿现 `dsh_wait_reports` 及时读取、处理并确认关键报告。已有原生排队回执标作 `queued`；如需把一条已排队消息送进当前回合，由用户在目标对话使用原生 Steer 入口（界面提供时）。同一事件只处理一次。

不另建调度平台、模型服务、Web 面板或系统常驻服务。acpx 继续负责队列 owner 和实际执行；接收器仅保存绑定、游标、报告和确认状态。工具与模型权限仍由当前任务、DSH Host 和操作系统决定。

## Codex 侧只需的操作

- dsh_dispatch：给出真实项目绝对 cwd、短 name、完整已授权 text；可显式 continue_binding 接续本通道已终止的会话。缺省模型/思考由桌面适配器按实际目录选 V4.1 Flash/max 并核读回；明确覆盖用实际 opaque model_value / reasoning_effort，不写展示名猜 ID。
- dsh_wait_reports：给 binding_ids 等待关键报告；可省略以取本线程最近记录。timeout_ms=0 只取当前报告，最大单次等待45秒；ack_event_ids 确认上次已处理报告。正常到期只给 wait_expired，仍在原活动回合且授权有效、没有暂停/停止时可自行续等。
- 普通 token、工具原文和进度不重复读进主线；只处理 blocked、needs_decision、finished、failed/unknown、cancelled 等关键消息。任务明确要求里程碑/协调信息时可回送 message。
- 对报告核实际目标与证据。finished/执行者 done 不直接等于业务验收；unknown 不盲重发。存在原生 pendingInput 时先让用户在 DSH 窗口核实，不能在同一在途 prompt 上再发冲突任务。

调用方取原生 Codex 注入的 MCP _meta.threadId，任务文本不选择回送目标；没有可信调用者身份就拒绝。原生 CLI 环境的 CODEX_THREAD_ID 可作控制侧后备。不同控制任务的 binding 和 ack 隔离。acpx requestId 与 DSH Host requestId 不画等号。

DSH 侧已单独安装 dsh-task-communication，详细发送/阻塞/接续约定在那一侧。下发工具自动附最小 [执行者回报合同](../assets/worker-event-report.md)，无需给执行者 Codex 主控/调度技能或原生发送凭据。没有通过本通道登记的旧 ACP 在途任务不迁移、不接管。

## 暂停、停止和送达

1. 等待取消只撤销当前 waiter，绝不能把它的 AbortSignal 传给 acpx turn；需要停止 DSH 时另按明确指令取消并核回执。
2. 暂停/停止、断开、工具超时和进程重启不会自动重建 waiter。主线暂停或停止后只保留回报。当前旧版接收器可能仍生成被动队列项；不要把它转成启动或恢复动作。
3. 原生入队、Steer 接收、工具收件及主线明确处理分开记录；已处理才用 `eventId` 确认。若晚到结果在取消时未显示，先按原事件查持久记录。
4. 原生发送接受情况未知时不自动再发；保留 unknown 与证据供核实。报告过滤不调用额外模型，状态检查在接收器内部完成。
5. 单次45秒等待给官方默认60秒工具时限留余量；不是无限期挂起。每个已入场请求由一个只读回送进程监听，MCP连接或命令端断开不杀该监听；它在原请求终态后自行退出。意外退出时，下次经当前授权读取从acpx保留事件恢复。缺口或身份不明就报告未知，不盲重发。

## 已有验证与切换验收

已使用实际本机 Codex 0.167.0-alpha.3.2 二进制、隔离 CODEX_HOME、本地模拟 Responses 服务验证原生 CLI 入队、停止后到达、12轮队列/停止竞争、原生 MCP 等待及晚到结果、6轮报告/等待返回/停止竞争；没有消费真实 Codex 模型额度。另有50次同事件循环取消、绑定隔离、去重/ack、执行与等待信号分离检查。

真实 DSH 端到端微型测试在新建独立工作区/会话返回 DSH_NATIVE_MESSAGE_OK；消息进入已停止的隔离 Codex 任务原生队列，Codex 没有新增模型请求。没有向现有业务主线发送测试消息，没有拿其窗口的停止按钮做中断试验；原生引擎/MCP 验证不冒充 GUI 人工验收。

切换投递程序时，复用现有报告、绑定、等待与去重。验证关键回报确实加入原活动回合，以及目标回合刚结束、用户停止、发送结果未知时消息得到保留且没有新回合。改 Skill 或取得旧队列回执均不足以证明切换成功。

本机程序 ~/.local/share/dsh-event-return/runtime-0.1.0；报告状态 ~/.local/state/dsh-event-return。MCP 配置已注册，未强制重载活动线程。源码迁移包 dsh-event-return.zip 与技能包分别迁移；另一台重新运行安装器生成路径，不复制 local-paths.json、数据库、cookie 或会话。详细程序使用/恢复边界见程序 README 和交付 DSH-EVENT-RETURN-INSTALL.txt。

## 来源

- [Codex queue](https://learn.chatgpt.com/docs/developer-commands#codex-queue)：原生文本消息入队和显式 resume 的区别。
- [App Server](https://learn.chatgpt.com/docs/app-server#api-overview)：回合启动、追加和取消，不等于本机对外端点已开放。
- [MCP 配置](https://learn.chatgpt.com/docs/extend/mcp#other-configuration-options)：默认工具时限与注册方式。
- [acpx shared sessions](https://github.com/openclaw/acpx/blob/v0.22.0/docs/shared-sessions.md)：队列、请求结果、取消、脱离和历史观察。


当前对话尚未发现新MCP工具时，可用已安装 ~/.local/bin/dsh-return 作为同一通道的轻量命令入口，无需重载其他对话：`--submit --cwd <绝对目录> --name <包名> --file <任务文件>` 下发并等待首个关键回报；`--wait <bindingId>` 接续等待，`--read <bindingId>` 读取；`--ack <eventId>` 仅在已处理该报告后确认。调用者身份沿当前Codex环境，不能由任务正文改目标。命令退出只脱离观察，原DSH任务可继续；未确认消费的报告保留，必要时在原binding接续，不重复提交。常规仍优先使用MCP工具。


## 运行中会话的同步

已经发出的同一个 DSH prompt 仍按其原请求运行。文件变更不作为该轮已加载的证据。对使用现 Desktop/acpx 适配器在途的 DSH 请求，旁路追加人类消息会触发“another writer”并中断原结果观察。需要同步时通过原控制方，在它的下一条已授权接续指令中让原会话读回最新执行侧 Skill。当前确需立即改动时，先核该执行 owner 有保留同一请求关联的受支持追加机制。

既有原生队列及当前回合的收件经验仍可用。对当前已知阻塞，主线在收件后说明处理决定；工具结果、队列或界面消息重复出现时使用同一事件 ID 核对。
