# DSH 工作区归属、共享技能与环境边界

## 工作区先于会话

这里的工作区是用户在 DSH 侧栏看到的 Workspace 注册与会话归属，不只是文件夹或 ACP cwd。身份用工作区 ID 和规范路径判断，不能仅按同名标题匹配，也不能用目录的存在代替工作区注册。

1. 从当前用户任务/项目取得准确目标根目录，规范化绝对路径并核真实目录；子目录与父目录不能仅因包含关系视为同一 Workspace。若项目有多个根或路径不明确，先解析现有规则与任务，仍有实质歧义再问，不猜工作位置。
2. 在目标 DSH 实例/profile 的工作区目录中按规范路径查找。找到则复用；未找到则通过当前版本实际可用的工作区创建能力注册该项目目录，保存创建回执和 workspaceId。当前用户对在该项目创建执行会话的授权已涵盖必要的该工作区注册，不重复请求同意；它不授权创建无关目录、clone、worktree、数据库或整个新环境。
3. 注册要求目录存在。确需新建目录时，按用户任务已批准的明确路径创建；否则报告路径不存在，不擅自新建到默认目录。已删除/失效的工作区应核现场，不凭缓存 ID 运行。相同规范路径应复用，不为每个 agent/包重复创建工作区。
4. 通过目标 Host 实际公开的控制能力或 UI，在已确认的工作区内创建会话。已核的 Host session.create 类型使用 workspaceId，且与 cwd 二选一；这只是官方接口证据，不代表当前 Codex 已有同名工具。不要杜撰 HTTP 地址、CLI 命令或未开放的 attach 接口。
5. 创建响应可能返回不同于请求的实际 sessionId，须以响应为准。创建后从工作区投影/成员列表或可靠 UI 核会话确属目标 workspaceId，并核其持久 cwd 的规范路径相符，之后才派发执行任务。超时/归属失败先查是否已有会话，禁止反复新建孤儿会话。
6. 恢复已有会话同样核 Host/profile、workspaceId、path 与原 cwd。错工作区、默认区或未分组不能直接当作成功；使用已验证的受支持归属操作。无可用操作时报告缺口，不改写会话头、数据库或私有状态来搬迁，也不打断其他会话。

工作目录与侧栏成员关系是两件事：官方 registry 的归属依据是显式 sessionIds 记录，cwd 用于核合法性，并不持续按路径自动归组。首次历史启动归组也不能当作之后创建会话的自动归组保证。默认工作区只有在用户明确以其为目标、路径与需求吻合时才可使用；不能为方便回退。

## ACP 能力边界

纯 ACP session/new 只有 cwd 等标准能力，不提供 DSH Workspace CRUD/归属参数。独立 acp profile 也不保证与桌面实例共享同一工作区注册表或可见会话。优先使用具备目标 Host 工作区操作能力的已验证通道；若当前只有 ACP，应明确“可执行目录已指定，但侧栏归属未完成”，在派发依赖归属的任务前解决控制能力，不谎称工作区已建立。本机同 Desktop Host 通道已另行实施并核归属，见 [桌面 Host 适配器](desktop-host-adapter.md)；纯 ACP 的上述边界仍适用。

## 共享技能

DSH 本地技能 provider 支持 `<dshHome>/skills`（默认 `~/.dsh/skills`）、项目 `.dsh/skills`、`.agents/skills` 及自定义目录。按实际 DSH_HOME、profile 和 provider 配置核位置；不把默认路径当作全部实例的保证。正文按任务需要加载，不一次读全。

向 DSH 安装通用个人技能的完整目录与资源，保留许可。仅供 Codex 控制侧的 `sop-main`、`sop-coord`、`sop-sync`、`codex-claude-delegation` 和本控制方通信技能不分发给执行者；其余有界 SOP 使用 DSH 执行侧合同与相邻共享资源，不能通过引用把 Codex 主控内容间接带入。Codex 插件附带的 MCP、连接、图像生成或浏览器能力不会通过复制 SKILL.md 变成 DSH 工具；在目标环境实际发现所需工具，缺少就明确报告，不能杜撰调用或绕过认证。通用技能里的 Codex/Claude 工具名仅按其能力意图理解，使用 DSH 实际等价工具；无法等价时保留限制而不是执行错误命令。

DSH 按严格 YAML 解析 frontmatter；复制后需核格式、name、相邻资源和本机依赖。项目根的同名技能可能覆盖用户级版本，发现目录完整性与模型真正加载/成功使用也不同。安装后优先通过现有只读技能列表验证，不为“看到技能”启动收费模型任务。默认本地 provider 会观察目录，实际是否启用/生效以目标实例为准。

## 依据（接口研究，非本机联调结论）

官方固定提交 `fcc0ad462172522aaf5c93a7b2e01f6b9f0b0159`：

- [Workspaces](https://github.com/deepseek-ai/deepseek-harness/blob/fcc0ad462172522aaf5c93a7b2e01f6b9f0b0159/docs/subsystems/workspace.md)：规范路径、注册、成员记录、创建与 attach 校验。
- [Workspace Controller](https://github.com/deepseek-ai/deepseek-harness/blob/fcc0ad462172522aaf5c93a7b2e01f6b9f0b0159/packages/api/workspace-controller/README.md)：Host 工作区操作与投影。
- [SessionCreateRequest](https://github.com/deepseek-ai/deepseek-harness/blob/fcc0ad462172522aaf5c93a7b2e01f6b9f0b0159/packages/api/session-controller/src/types.ts)：workspaceId 与 cwd 二选一，响应实际 sessionId。
- [本地技能 provider](https://github.com/deepseek-ai/deepseek-harness/blob/fcc0ad462172522aaf5c93a7b2e01f6b9f0b0159/packages/skill/skill-filesystem/README.md)：发现目录、严格元数据解析与热更新。

不同安装版本需重新核实际接口，公开源代码中的方法不自动成为本会话可调用的 API。

DSH 另有独立 dsh-task-communication，专注执行侧主动回报、阻塞与接续；它不复制 Codex 控制端的线程启动/调度方法。原生 skills/list 可按已授权 sessionId 只读核目录，不需为查看技能重复调用模型。
