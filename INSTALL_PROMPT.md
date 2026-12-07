# 另一台电脑同步部署 Prompt

复制下方完整 Prompt，粘贴到另一台电脑的 **Antigravity** 或 **Codex** 对话中执行即可：

````markdown
请帮我从 GitHub 仓库 `https://github.com/frokens/antigravity-codex-bridge-kit` 拉取最新的 Antigravity ↔ Codex Bridge 与 SOP 工程技能套件，并同步部署到这台电脑的 Antigravity 和 Codex 中。请严格按以下步骤执行：

1. **只读核查现状与拉取仓库**
   - 检查本机是否已克隆过 `antigravity-codex-bridge-kit`；如未克隆，克隆到一个与 `~/Tools/antigravity-codex-bridge` 独立的目录（例如 `~/Tools/antigravity-codex-bridge-kit` 或 `/tmp/antigravity-codex-bridge-kit`）；如已克隆，执行 `git pull --ff-only`。
   - 只读核查本机现有安装状态：
     - `~/Tools/antigravity-codex-bridge`
     - `~/.gemini/config/plugins/antigravity-codex-bridge` 与 `~/.gemini/config/plugins/codex-sop-engineering`
     - `~/.gemini/config/skills/`、`~/.gemini/antigravity/skills/`、`~/.agents/skills/` 中的同名散落副本
     - `~/.codex/config.toml`（检查 `[mcp_servers.agent_bridge]`）及 `~/.codex/skills/`
     - `~/.agent-bridge/config.json` 与 `~/.agent-bridge/bridge.db`（仅确认存在性，不要改动 `bridge.db`）

2. **先执行 `--dry-run` 预览**
   - 在仓库目录运行 `./install-all.sh --dry-run`，确认将备份、清理重复副本和替换的路径。
   - 先询问我：
     - 是否全套安装（默认含 14 个 SOP Skills；如仅需 Bridge 可加 `--bridge-only`）；
     - 是否启用未读信箱提醒 Hook（`--with-hooks`，默认不启用）。

3. **执行正式同步安装**
   - 在仓库目录运行 `./install-all.sh`（按我确认的参数决定是否加 `--bridge-only` / `--with-hooks`）。
   - 安装器会自动完成：
     - 备份并替换 `~/Tools/antigravity-codex-bridge`（若 `/usr/bin/python3` 不可用则自动适配 `bin/bridge-agentapi`）；
     - 备份并重装 Antigravity 插件 `antigravity-codex-bridge`（含 `mcp_config.json`、`agents/bridge-readonly.md`、`skills/codex-bridge` 与 `sidecars/agentapi/sidecar.json`）；
     - 备份并更新 `~/.agent-bridge/config.json` 中的 `agentapi_bin`（保留其它自定义键，不动 `bridge.db`）；
     - 备份并替换 Antigravity 插件 `codex-sop-engineering` 以及 `~/.codex/skills/` 下的 `antigravity-bridge` 和同名 14 个 SOP Skills；
     - 备份并清理散落在 `~/.gemini/config/skills/`、`~/.gemini/antigravity/skills/`、`~/.agents/skills/` 下的同名旧副本；
     - 执行全部文件的 SHA256 校验与 `agent_bridge doctor` 自检。
   - 严禁手工修改 `~/.gemini/config/config.json` 或删除 `~/.agent-bridge/bridge.db`。

4. **安装后启用与冒烟验证**
   - 如果运行在 **Antigravity** 中，提供 `[antigravity-codex-bridge](customization://antigravity-codex-bridge)` 与 `[codex-sop-engineering](customization://codex-sop-engineering)` 快捷入口；如果运行在 **Codex** 中，引导我在 Antigravity 的 Customizations 页面确认以下三项已开启：
     1. `antigravity-codex-bridge` 插件
     2. `codex-sop-engineering` 插件
     3. `Antigravity–Codex agentapi` sidecar
   - 提醒我重启或重载 Antigravity 与 Codex Desktop App 的 MCP 配置；待我确认重载后，调用 `bridge_health` 与 `bridge_list_sessions(platform="all", limit=5)` 做一次只读冒烟测试。

5. **最终汇报**
   - 汇报：安装/替换的目录、备份目录（便于回滚）、清理的重复副本、SHA256 校验与 `doctor` 结果，以及未迁移项（登录态、`.env`、`bridge.db`、`~/.codex/AGENTS.md`）。
````
