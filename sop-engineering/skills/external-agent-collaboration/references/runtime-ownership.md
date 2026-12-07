# 后台执行、前端状态与中断恢复

## 统一执行所有者

桌面 Host 与通过 acpx 启动的独立 acp profile 不是同一内存执行实例，即使共享 DSH_HOME 和会话存储也不共享全部实时状态。冷历史能读到记录，不等于前端连上正在执行的 owner；工作区归属也不建立实时事件通道。

要求前端实时显示并操作任务时，优先让 Codex 的会话创建、prompt、观察和等待通过目标桌面 Host 实际可用且获授权的控制通道完成；UI 和执行使用同一 owner。只允许一个会话写入所有者。API Gateway 在源代码存在不代表当前桌面已经开放外部入口，不能杜撰调用。没有现成入口时可采用已有 UI 发起同 Host 任务，再按实际接口观察；自动接入需另行实现/验证小控制适配，不改写私有数据库。

若保留 acpx 独立执行，实际运行状态以该 queue owner/请求结果与原始事件为依据，不以桌面冷历史的忙碌图标判定完成或停止；status alive 只证明 owner 存活，不证明指定请求仍忙或已成功。沿原句柄 watch/等待指定请求，不重新 prompt 同一任务。此模式不能承诺桌面天然实时展示；需要同 Host 或可靠跨 Host 只读事件/存活适配。

## 遇到“任务已停止/进程退出”

1. 先只读核准确 session/request、ACP owner/进程、写入锁所有者、最后持久事件和真实终态。不要为刷新退出账号、重启 Host、kill 进程、关闭 acpx owner 或让另一实例强行 resume。
2. 官方恢复逻辑会为缺终态的日志补 interrupted 和未知工具结果；冷历史只读者也可能在内存中补同类闭合。因而单看提示不能区分真实退出、旧轮中断与另一个进程仍在执行的冷观察。保留原记录，以 owner 结果和精确轮次证据分清，不把所有 interrupted 都说成 UI 假警报。
3. 若 owner 仍活，继续观察并核请求状态，不能删除锁或由桌面再开写 owner。若最终正常完成，以真实结果与验收接收；UI 显示问题单独记录。
4. 若 owner 确已结束且未留下完整结果，先查实际文件、Git、外部副作用与最后工具结果，再在原 session/cwd/工作区按授权恢复并给具体继续指令。恢复历史不恢复原 shell/浏览器等外部资源，也不自动证明未知工具未执行。禁止无证据重复删除、提交或业务写入。
5. 用户主动退出账号/停止有独立取消语义，不能设计成自动绕过。重连前端视图与退出 Host/账号分开；需要后台长期持续运行时，采用已支持的持久 Host 与可重连 Client，不能靠重新登录修刷新。

## 如需修复应用或接入层

推荐优先验证同 Host 控制与订阅。若保留跨 Host，需只读展示外部 owner 存活/忙碌与事件、按实际 checkpoint 更新前端，冷读取在无法证明终止时显示“外部执行/状态未知”，而非把开放日志当作已死轮次；真实修复写入只发生于获得写 owner 后。不得取消必要的真实崩溃恢复或忽略 writer lease。具体补丁应以当前安装版代码为准，本机已另行安装同 Desktop Host 适配器，见 [已验证的新通道](desktop-host-adapter.md)；没有修改 DSH 应用或跨 Host 冷恢复逻辑。

验证至少覆盖：UI 连接/断开但 Host 存活、独立 ACP 存活、真实 owner 退出、历史开放 turn、用户停止/退出账号、未知工具副作用、单写入者与重连后工作区归属。只在获批的无重要副作用试点执行，保留未知与真实失败。

## 官方证据

- [Persistence](https://github.com/deepseek-ai/deepseek-harness/blob/fcc0ad462172522aaf5c93a7b2e01f6b9f0b0159/docs/subsystems/persistence.md)：跨进程写 owner、冷观察、interrupted 修复。
- [前端中断提示](https://github.com/deepseek-ai/deepseek-harness/blob/fcc0ad462172522aaf5c93a7b2e01f6b9f0b0159/packages/client/ui-chat/src/client/conversation-nodes/turn-error.ts)：interrupted 与账号退出取消分开。
- [Session Controller](https://github.com/deepseek-ai/deepseek-harness/blob/fcc0ad462172522aaf5c93a7b2e01f6b9f0b0159/packages/api/session-controller/README.md)：实时实例、冷列表与会话控制。
