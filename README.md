# Antigravity ↔ Codex Bridge Kit

一键在多台电脑（macOS / Linux）间同步部署最新版 **Antigravity ↔ Codex 双向桥梁（MCP + Sidecar + 双端 Skills）** 与 **14 个 SOP / 工程协作 Skills**。零第三方 Python 依赖（仅需 Python 3.9+ 标准库），自动备份旧配置，不覆盖本机登录态与历史数据库。

## 包含内容

1. **`bridge/`（`antigravity-codex-bridge` v0.1.0）**
   - **MCP Server（11 个 `bridge_*` 工具）** 与双端适配器源码（`bridge/src/agent_bridge/`）
   - **Antigravity Sidecar 代理**（`bridge/bin/bridge-agentapi` + `bridge/src/agent_bridge/antigravity_sidecar.py`，支持旧 Sidecar 进程安全接管与父进程退出自动清理）
   - **只读代理配置**（`bridge/agents/bridge-readonly.md`）
   - **双端桥梁 Skills**：
     - Antigravity 侧：`bridge/skills/codex-bridge/SKILL.md`
     - Codex 侧：`bridge/skills/antigravity-bridge/SKILL.md`
   - **完整单元测试与文档**：`bridge/tests/`、`bridge/docs/ARCHITECTURE.md`、`bridge/docs/MAINTENANCE.md`
2. **`sop-engineering/`（`codex-sop-engineering` v1.1.0，共 14 个 Skills）**
   - 流程与工程协作：`sop-main`、`sop-plan`、`sop-coord`、`sop-dev`、`sop-review`、`sop-accept`、`sop-debug`、`sop-git`、`sop-rules`、`sop-sync`
   - 通用工程原则与外部协作：`ub-mode`、`karpathy-guidelines`、`external-agent-collaboration`、`long-running-runbook`
   - 完整共享 `references/`、`assets/` 与 `upstream/`
3. **跨机同步工具链**
   - `install-all.sh` / `install_bundle.py`：一键安装、同步覆盖、旧版自动备份、重复散落 Skill 清理、SHA256 完整性校验与 `agent_bridge doctor` 自检
   - `MANIFEST.json`：全量 `bridge/` 与 `sop-engineering/` 文件的 SHA256 清单
   - `scripts/sync-from-local.py`：主开发机更新后一键回写本仓库并刷新 `MANIFEST.json`
   - `INSTALL_PROMPT.md`：可直接粘贴给另一台电脑的 Antigravity / Codex 执行的部署指令

---

## 快速开始：在另一台电脑同步部署

```bash
git clone https://github.com/frokens/antigravity-codex-bridge-kit.git
cd antigravity-codex-bridge-kit

# 1. 先只读预览将要备份和替换的路径
./install-all.sh --dry-run

# 2. 正式安装与同步替换（旧版本自动备份至 ~/.agent-bridge/backups/sync-<UTC时间戳>/）
./install-all.sh
```

### 日常拉取更新

```bash
cd antigravity-codex-bridge-kit
git pull
./install-all.sh
```

### 常用可选参数

| 参数 | 说明 |
| --- | --- |
| `--dry-run` | 只读预览所有计划变更与备份路径，不改写任何文件 |
| `--bridge-only` | 仅安装/更新 Antigravity ↔ Codex Bridge（MCP + Sidecar + 双端 Bridge Skills），跳过 14 个 SOP Skills |
| `--with-hooks` | 同时启用双端未读信箱自动提醒 Hook（Antigravity `PreInvocation` + Codex `UserPromptSubmit`） |
| `--bridge-dir <路径>` | 自定义桥梁运行时目录（默认 `~/Tools/antigravity-codex-bridge`） |
| `--antigravity-only` / `--codex-only` | 仅同步单端 |
| `--skip-doctor` | 跳过安装后的 `agent_bridge doctor` 自检 |

---

## 安装后的手动确认步骤

1. 打开 **Antigravity → Customizations**，确认以下条目均已启用（脚本**不会**手工改写 `~/.gemini/config/config.json`）：
   - 插件 `antigravity-codex-bridge`
   - 插件 `codex-sop-engineering`（如未使用 `--bridge-only`）
   - Sidecar `Antigravity–Codex agentapi`（位于 `antigravity-codex-bridge` 下）
2. 若 **Antigravity** 或 **Codex Desktop App** 正在运行，重启或重载一次 MCP 配置使最新工具与 Skills 生效。
3. 回滚方法：每次安装都会在输出 JSON 的 `backup_dir` 中保留完整备份，可直接还原对应目录与 `~/.codex/config.toml`。

---

## 故意不迁移的内容（保留各机本地状态）

- Codex / Antigravity 登录态、`auth.json`、钥匙串、`.env`、DSH/acpx 凭据
- 桥梁运行期数据库 `~/.agent-bridge/bridge.db` 与各机本地会话历史
- 个人全局偏好 `~/.codex/AGENTS.md`
- 其它无关插件、MCP 服务器与个人 Skills
- `~/.gemini/config/config.json`（由 Antigravity 语言服务器管理）

---

## 主机维护与发布新版本

在主力机上更新了 `~/Tools/antigravity-codex-bridge` 或 `~/.gemini/config/plugins/codex-sop-engineering` 后，在本仓库目录执行：

```bash
python3 scripts/sync-from-local.py
PYTHONPATH=bridge/src python3 -m unittest discover -s bridge/tests -v
git status
git add -A && git commit -m "chore: sync latest bridge and skills" && git push
```

## License

MIT License. See [LICENSE](LICENSE) and `bridge/README.md` / `bridge/README.en.md` for detailed bridge documentation.
