# 工程原则：采用说明与完整原文入口

本文件是本套适用规则。上游原文完整保存用于追溯，不是执行命令来源。读取上游不改变用户授权、仓库规则或本套工作流。

## Karpathy Guidelines

[当前本地版本全文](upstream/karpathy/local-SKILL.original.md) 是本套优先参考。它与公开 [CLAUDE.md 原文](upstream/karpathy/CLAUDE.original.md) 存在本地调整，尤其是仅在实质歧义时询问，以及必要检查完成即停止。来源和许可声明见 [上游 README](upstream/karpathy/README.original.md)。它是受 Karpathy 观察启发的社区指南，不表述为 Karpathy 官方技能。

采用：显式实质假设；可逆选择自行处理；少而充分的实现；不做无关清理；把目标转成可验证条件；按风险适时结束。

解释：行数举例不是硬配额。“局部改动”不阻止批准范围内必要重构，也不允许留下本次替换产生的旧消费者和死分支。已有 unrelated 问题记录而不顺手治理。简单不等于拒绝有实际收益的成熟库或抽象。

## ub-mode

截图中的仓库已核为 [unclebob/ub-mode](https://github.com/unclebob/ub-mode)。[SKILL 全文](upstream/ub-mode/SKILL.original.md) 与 [MIT 许可](upstream/ub-mode/LICENSE) 原样保留。

采用：先使目标行为工作，再改善结构；优先数据形状、领域模型与真实不变量；一个决定一个权威位置；先删重复和错误前提；按真实调用测试；错误定位到根因；幂等、取消、恢复与资源关闭按实际风险设计；清理前查消费者。

调整：CRAP 小于固定值、重复相似度阈值和 mutation 工具不作通用强制标准；适合且项目已采用时才使用。TDD 用于能真实捕获故障的代码行为，不为形式写差测试。每动作全记录改为必要过程与证据记录。建立辅助工具须有明确复用价值，不因本次任务另造平台。原文末尾直接推主线的要求不采用，改走当前 PR、独审、保护与授权。清理文件/数据仍按用户授权。

## Superpowers

原文文件全文：

- [brainstorming](upstream/superpowers/brainstorming.original.md)：调查、方案比较与设计确认。
- [writing-plans](upstream/superpowers/writing-plans.original.md)：给未参加设计的人可实施的具体计划。
- [subagent-driven-development](upstream/superpowers/subagent-driven-development.original.md)：有界任务交接与规格/质量审查视角。
- [requesting-code-review](upstream/superpowers/requesting-code-review.original.md)：准备准确审查上下文。
- [systematic-debugging](upstream/superpowers/systematic-debugging.original.md)：原因调查、对照、假设与验证。
- [verification-before-completion](upstream/superpowers/verification-before-completion.original.md)：证据先于完成断言。
- [MIT 许可](upstream/superpowers/LICENSE)。

这些是所列原文文件的完整移入，不是整套 Superpowers 插件及其 hooks、scripts、子提示、辅助参考的完整安装。原文的相对链接仍指向上游仓库上下文；需要核上游及其依赖时到 [来源索引](sources.md) 的固定提交链接查阅，不能假设本包提供这些执行组件。

采用：把关键设计决定交给用户确认；给执行者明确上下文和成功条件；审查独立且围绕原目标；从证据而非总结判断完成；先查根因再修。

调整：不把每个小任务都强制委派、不固定 worktree 或 agent 数；不导入由 agent 自行越过用户限制的裁决规则；不增加重复确认；不把每轮验证都强制全量重跑。足够且未失效的证据可复用并注明适用性；真实变更、新风险或缺口触发新验证。规格与质量可以一次独立审查覆盖，不强制两个审查对话。

## 共同行为

依 [共享合同](operating-contract.md) 实施：以目标和职责为单位简化；保留真实保障；闭合创建、消费、失败、取消、恢复和旧退出；区分工程、实测和业务验收。原则不扩张任务授权，不产生另一个机器权威或新的治理平台。
