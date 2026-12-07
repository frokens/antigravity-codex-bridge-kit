# DSH 通信：独立技能参考

完整指导由独立通信技能维护，见 [DSH ACP＋acpx 操作与通信](../../external-agent-collaboration/references/dsh-acpx.md)。仅当前任务需要时读取，不加载整套 SOP。该技能可以单独安装，总控在已批准的项目范围内也可以调用。

需要阻塞/完成回送及主线等待时，按需读 [独立通信技能的事件等待设计](../../external-agent-collaboration/references/event-return-design.md)。本机已安装主动入队/原回合等待通道，外部报告不授权暂停后自动恢复，也不因使用 SOP 自动接管旧任务。
