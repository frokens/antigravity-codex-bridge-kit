# antigravity-codex-bridge

> **零依赖、可移植、双向全功能的 MCP 桥梁与双端 Skills**：连接 **Google Antigravity**（Desktop App 2.0 / `agy` CLI / IDE）与 **OpenAI Codex**（Desktop App / `codex` CLI）。

[English README](README.en.md) | [架构设计与开源对比](docs/ARCHITECTURE.md) | [长期维护与升级指南](docs/MAINTENANCE.md)

---

## 核心特性

* **零第三方依赖（100% Python 3.9+ 标准库）**：直接运行于 macOS 自带 `/usr/bin/python3`（3.9+），无需 `node`、`uv`、`pip` 或编译环境；在另一台 Mac 上 `git clone && ./install.sh` 即可开箱使用。
* **完整覆盖桌面 App 与 CLI（不只是 CLI）**：
  * **Codex 侧**：直连官方 JSON-RPC 2.0 **`codex app-server`**，与 Codex Desktop App / CLI / IDE 共享同一套会话状态，支持建聊、续聊、**运行中实时插话 (`turn/steer`)**、**推送消息进桌面 App (`codex queue --resume`)**、分支 (`fork`)、重命名 (`rename`)、归档 (`archive`)、打断 (`interrupt`)，并在离线时以严格只读模式（`?mode=ro`）兜底读取 `state_*.sqlite` 和 `rollout-*.jsonl`。
  * **Antigravity 侧**：优先通过内置 **`agentapi`** 直接在 **Antigravity 2.0 桌面 App** 中创建新对话、注入消息和查询元数据；支持回退到 **`agy` CLI**；自动聚合扫描 `antigravity`（App）、`antigravity-cli`（CLI）、`antigravity-ide`（IDE）三大 `brain/` 会话目录，支持按需懒加载 `transcript_full.jsonl` 与结构化读取 Markdown Artifacts（`implementation_plan.md`、`task.md` 等）。
* **双向沟通与防环保护**：
  * 支持 **同步等待（`wait=true`）** 与 **异步后台任务（`wait=false` + `job_id` 轮询）**。
  * 内置 **SQLite WAL 共享信箱（`~/.agent-bridge/bridge.db`）**，支持持久配对会话、投递通知、自动脱敏敏感凭据，以及强制 **`max_hops` 跳数熔断器** 防止 A↔B 无限死循环。
  * 提供可选超快（`<10ms`）双端 Hooks（Antigravity `PreInvocation` 未读来信/策略提醒、Codex `UserPromptSubmit`），在新一轮对话前自动注入跨端未读来信与会话权限范围提醒。
* **建聊思考等级 & 权限等级精细控制**：
  * `thinking_level`（`minimal` / `low` / `medium` / `high` / `xhigh` / `max` / `ultra`）：Codex 侧映射到原生 `effort` + `reasoning_summary`；Antigravity 侧映射到 `flash_lite` / `flash` / `pro`（或自定义 `antigravity_thinking_models`）及 `agy --effort`。
  * `permission_level`（`read_only` / `supervised` / `workspace_auto` / `full_access`）：Codex 侧映射为原生 `sandbox` + `approvalPolicy` + `approvalsReviewer`（支持 `auto_review`）；Antigravity 侧在 `read_only` 下自动挂载只读 Agent Profile（`agents/bridge-readonly.md` / `--profile=bridge-readonly`，仅开放 `read_file` 与 `search_web`，不支持时自动回退）+ `session_policies` + `PreInvocation` 策略提醒（或 `agy` CLI 对应 `--mode`/`--sandbox` 参数）。
* **双端薄 Skills**：
  * Antigravity 侧：[`skills/codex-bridge/SKILL.md`](skills/codex-bridge/SKILL.md)（随插件打包安装）
  * Codex 侧：[`skills/antigravity-bridge/SKILL.md`](skills/antigravity-bridge/SKILL.md)

---

## 架构概览

```mermaid
flowchart LR
    subgraph AGY["Google Antigravity 生态"]
        A_APP["Antigravity 2.0 App / CLI / IDE"]
        A_SKILL["Skill: codex-bridge"]
        A_API["agentapi / agy CLI + brain/"]
    end

    subgraph BRIDGE["antigravity-codex-bridge (纯标准库 MCP)"]
        MCP["MCP stdio Server (11 Tools)"]
        DB["~/.agent-bridge/bridge.db (WAL 信箱 + 配对 + 异步 Job + 跳数锁)"]
    end

    subgraph CDX["OpenAI Codex 生态"]
        C_APP["Codex Desktop App / CLI"]
        C_SKILL["Skill: antigravity-bridge"]
        C_RPC["codex app-server (JSON-RPC) + queue + SQLite (ro)"]
    end

    A_APP <-->|"MCP (bridge_*)"| MCP
    C_APP <-->|"MCP (bridge_*)"| MCP
    A_SKILL -.-> A_APP
    C_SKILL -.-> C_APP
    MCP <--> DB
    MCP <-->|"new-conversation / send-message / transcript"| A_API
    MCP <-->|"thread/* & turn/* & queue"| C_RPC
```

---

## 快速开始（第 1 台 / 第 2 台 Mac 通用）

### 1. 克隆并安装

```bash
git clone <your-repo-url> antigravity-codex-bridge
cd antigravity-codex-bridge
./install.sh
```

可选参数：
* `./install.sh --with-hooks`：同时启用双端未读信箱自动提醒 Hook（`PreInvocation` + `UserPromptSubmit`）
* `./install.sh --dry-run`：仅预览写入计划，不修改任何文件
* `./install.sh --antigravity-only` / `--codex-only`：仅安装单端

安装器会自动：
1. 动态探测本机的 `python3` 与仓库绝对路径（解决 macOS GUI 应用不读取 `~/.zshrc` PATH 的问题）。
2. 在 `~/.gemini/config/plugins/antigravity-codex-bridge/` 安装 Antigravity 插件（含 `plugin.json`、`mcp_config.json`、`agents/bridge-readonly.md` 与 `codex-bridge` Skill）。
3. 备份 `~/.codex/config.toml` 后注册 `[mcp_servers.agent_bridge]`，并将 `antigravity-bridge` Skill 安装至 `~/.codex/skills/antigravity-bridge/`。
4. 自动运行 `doctor` 自检双端二进制、数据库与配置状态。

> 安装完成后，如果 Antigravity 或 Codex Desktop App 已在运行，请重启或重载一次 MCP 配置使新工具生效。

### 2. 健康检查与命令行测试

```bash
PYTHONPATH=src python3 -m agent_bridge doctor
PYTHONPATH=src python3 -m agent_bridge call bridge_health '{}'
PYTHONPATH=src python3 -m agent_bridge call bridge_list_sessions '{"platform":"all","limit":5}'
```

### 3. 卸载

```bash
./uninstall.sh          # 移除双方 MCP 注册、Plugin、Skills 与 Hooks
./uninstall.sh --purge  # 同时清理 ~/.agent-bridge/ 下的本地信箱数据库
```

---

## 11 个核心 MCP 工具清单

| 类别 | 工具名 | 核心用途 |
| :--- | :--- | :--- |
| **自检** | `bridge_health` | 检查 `agentapi`、`agy`、`codex`、`app-server`、`brain/` 目录及 SQLite 状态 |
| **阅读** | `bridge_list_sessions` | 统一列出 Antigravity（App/CLI/IDE）与 Codex（Desktop/CLI）任务，默认过滤内部子代理 |
| **阅读** | `bridge_search_sessions` | 跨平台按关键词搜索任务标题、首条提示与内容 |
| **阅读** | `bridge_read_session` | 分级读取对话：`summary`（省 Token 摘要）、`turns`（分页轮次）、`full`（按需展开完整日志） |
| **阅读** | `bridge_read_artifacts` | 列出或按行读取 Antigravity 会话的 `implementation_plan.md`、`task.md` 等 Artifacts |
| **创建** | `bridge_create_session` | 在对方平台新建任务对话（支持 Antigravity 2.0 UI / CLI 与 Codex Desktop / CLI），支持自动配对 |
| **通信** | `bridge_send_message` | 向指定对话发消息续聊；支持 Codex `steer_if_busy`（实时插话）与 `queue_in_desktop`（推送桌面队列） |
| **管理** | `bridge_manage_session` | Codex：`fork`/`rename`/`archive`/`unarchive`/`interrupt`/`queue`/`status`；Antigravity：`status` |
| **信箱** | `bridge_link_sessions` | 将一个 Antigravity 对话与一个 Codex 线程持久绑定或列出已有绑定 |
| **信箱** | `bridge_post_message` | 向共享 SQLite 信箱投递异步通知/交接备忘（可选 `notify_live=true` 立即唤醒对方），内置 `max_hops` 熔断 |
| **信箱** | `bridge_check_inbox` | 拉取当前平台或指定会话收到的未读消息 |

---

## 支持矩阵（Desktop App & CLI）

| 能力 | Antigravity 2.0 App | `agy` CLI | Codex Desktop App | `codex` CLI |
| :--- | :---: | :---: | :---: | :---: |
| 读取任务列表 & 摘要 | ✅ (`brain/` + `agentapi`) | ✅ (`brain/`) | ✅ (`app-server` / SQLite) | ✅ (`app-server` / SQLite) |
| 读取计划/报告 Artifacts | ✅ | ✅ | — | — |
| 创建新对话并出现在 UI | ✅ (`agentapi`) | ✅ (`agy -p`) | ✅ (`thread/start` + `name/set`) | ✅ (`thread/start`) |
| 向已有对话发消息/通知 | ✅ (`agentapi send-message`) | ✅ (`agy --conversation`) | ✅ (`turn/start` / `queue` / `steer`) | ✅ (`turn/start` / `steer`) |
| 分支 / 重命名 / 归档 / 打断 | ℹ️ 仅支持 `status` | ℹ️ 仅支持 `status` | ✅ | ✅ |
| 思考等级 (`thinking_level`) & 权限等级 (`permission_level`) | ✅ (`--model` 层级 + 只读 Profile / `PreInvocation`) | ✅ (`--effort` + `--mode`/`--sandbox`) | ✅ (`effort` + `sandbox`/`approvalPolicy`/`approvalsReviewer`) | ✅ (`effort` + `-s`) |

---

## 思考等级与权限等级映射表

### 1. 思考等级 (`thinking_level`)

| 统一档位 | Codex (`app-server` / `exec`) | Antigravity (`agentapi` / `agy`) |
| :--- | :--- | :--- |
| `minimal` / `low` | `effort = "low"` | `--model=flash_lite` / `agy --effort low` |
| `medium` | `effort = "medium"` | `--model=flash` / `agy --effort medium` |
| `high` | `effort = "high"` | `--model=pro` / `agy --effort high` |
| `xhigh` / `max` / `ultra` | `effort = "xhigh"` / `"max"` / `"ultra"` | `--model=pro`（或 `config.json` 中 `antigravity_thinking_models` 自定义模型 ID） |

### 2. 权限等级 (`permission_level`)

| 统一档位 | Codex 映射 | Antigravity 映射 |
| :--- | :--- | :--- |
| `read_only` | `sandbox="read-only"`, `approvalPolicy="never"` | 自动挂载 `--profile=bridge-readonly`（仅 `tools: [read_file, search_web]`，不支持则自动回退）+ `session_policies` + `PreInvocation` 策略提醒 + 提示词头；`agy --mode plan --sandbox` |
| `supervised`（默认） | `sandbox="workspace-write"`, `approvalPolicy="on-request"`, `approvalsReviewer="user"` | 标准交互审批与沙箱模式；`agy --sandbox` |
| `workspace_auto` | `sandbox="workspace-write"`, `approvalPolicy="on-request"`, `approvalsReviewer="auto_review"` | 注入工作区目录约束（`session_policies` + `PreInvocation` 范围提醒 + 提示词头）；`agy --mode accept-edits --sandbox` |
| `full_access` | `sandbox="danger-full-access"`, `approvalPolicy="never"` | 无额外限制提示（仍受全局 `Deny > Ask > Allow` 规则约束）；`agy --dangerously-skip-permissions` |

---

## 日常使用示例

* **在 Antigravity 中对它说**：
  > “帮我列出 Codex 里最近关于架构重构的任务，读一下摘要，然后把结论发一条消息到我现在的会话里。”
  > “在 Codex 里新开一个只读审查任务（路径是当前项目），帮我评审刚写完的模块，做完告诉我。”
* **在 Codex 中对它说**：
  > “查一下 Antigravity 最近的任务，先看它的 `implementation_plan.md` Artifact，看看计划里有没有遗漏。”
  > “在 Antigravity 2.0 里新建一个对话让我接管后续 UI 联调，并把两个对话绑定起来。”

---

## 环境变量与自定义覆盖（可选）

如果工具安装在非标准路径，可通过环境变量或 `~/.agent-bridge/config.json` 覆盖：
* `BRIDGE_HOME`（默认 `~/.agent-bridge`）
* `BRIDGE_CODEX_BIN` / `CODEX_HOME`
* `BRIDGE_AGENTAPI_BIN` / `BRIDGE_AGY_BIN`
* `BRIDGE_AGY_DIRS`（冒号分隔的额外 `brain/` 目录）
* `BRIDGE_MAX_HOPS`（默认 `3`）
* `BRIDGE_DEFAULT_TIMEOUT`（默认 `120` 秒）

---

## 常见问题排查

1. **`codex` 不在 PATH 中找不到？**
   macOS 上即使未单独 `npm i -g @openai/codex`，只要安装了官方桌面端（`ChatGPT.app` 或 `Codex.app`），本桥接会自动识别包内随附的 `codex` 二进制（例如 `/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex`）。
2. **`agentapi` 提示 connection refused / operation not permitted？**
   * 若在受限沙箱终端中运行测试，`[::1]` 回环端口可能被终端沙箱拦截；而在 Antigravity 或 Codex 启动的 MCP Server 宿主进程中可正常访问。
   * 请确保 Antigravity 桌面 App 正在运行，否则 `agentapi` 无活跃 gRPC 端口可连（此时 `target_surface="auto"` 会按需回退到 `agy` CLI）。
3. **测试与协议**：MIT License。运行单元测试：`PYTHONPATH=src python3 -m unittest discover -s tests -v`。
