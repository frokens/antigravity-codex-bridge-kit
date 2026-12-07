# Maintenance & Upgrade Guide

Both Antigravity and OpenAI Codex evolve rapidly. This project is structured so upstream updates require minimal or zero code changes.

## 1. Built-in Future-Proofing

1. **Dynamic Binary & Path Discovery (`config.py`)**:
   * Resolves `codex` from PATH, Homebrew, npm/nvm, `/Applications/Codex.app`, and `/Applications/ChatGPT.app`.
   * Discovers `state_*.sqlite` and `thread_history_*.sqlite` by scanning for the highest numeric suffix (e.g., `state_6.sqlite` automatically overrides `state_5.sqlite`).
   * Discovers all `~/.gemini/antigravity*/brain` directories automatically.
2. **Defensive SQLite Introspection (`adapters/codex.py`)**:
   * Fallback queries run `PRAGMA table_info(threads)` before selecting columns so extra or renamed columns do not crash older/newer versions.
3. **Resilient Output Parsing**:
   * `CodexAdapter` extracts replies from `thread/read` after `turn/completed` rather than hardcoding fragile streaming delta concatenation formats.

## 2. When Codex Updates Its App-Server Protocol

Codex bundles an official schema generator inside the CLI binary. Run this command to inspect any new or changed JSON-RPC methods and parameter shapes:

```bash
CODEX_BIN="$(PYTHONPATH=src python3 -c 'from agent_bridge.config import discover_config; print(discover_config().codex_bin)')"
"$CODEX_BIN" app-server generate-json-schema --out /tmp/codex-schema
```

Check `ClientRequest.json`, `ServerRequest.json`, `ServerNotification.json`, `ThreadListParams.json`, `ThreadStartParams.json`, and `TurnStartParams.json` for breaking changes, then update only `src/agent_bridge/adapters/codex.py`.

## 3. When Antigravity Updates `agentapi` or `agy`

Run `agentapi --help` and `agy --help` to inspect new subcommands or flags. All Antigravity-specific process invocations and `transcript.jsonl` parsing live exclusively inside `src/agent_bridge/adapters/antigravity.py`.

## 4. Porting to a Second Mac

1. `git clone <repo-url>` on the second Mac.
2. `cd antigravity-codex-bridge && ./install.sh` (add `--with-hooks` if desired).
3. Run `PYTHONPATH=src python3 -m agent_bridge doctor` to verify both platforms.
4. Note: `~/.agent-bridge/bridge.db` is intentionally machine-local and is not synced via git.
