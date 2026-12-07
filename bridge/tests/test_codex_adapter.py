"""Unit tests for CodexAdapter (app-server JSON-RPC + SQLite fallback)."""

from __future__ import annotations

import json
import os
import sqlite3
import stat
import sys
import tempfile
import unittest
from pathlib import Path

from agent_bridge.adapters.codex import CodexAdapter
from agent_bridge.config import BridgeConfig
from agent_bridge.store import BridgeStore

MOCK_CODEX_SCRIPT = f"""#!{sys.executable}
import json, os, sys
from pathlib import Path

state_file = Path(os.environ["MOCK_CODEX_STATE"])

def load_state():
    if state_file.is_file():
        return json.loads(state_file.read_text(encoding="utf-8"))
    return {{"threads": {{}}, "queued": []}}

def save_state(st):
    state_file.write_text(json.dumps(st), encoding="utf-8")

args = sys.argv[1:]
if args == ["--version"]:
    print("codex-cli 0.169.1-mock")
    raise SystemExit(0)

if args and args[0] == "queue":
    st = load_state()
    st["queued"].append(args)
    save_state(st)
    print("queued")
    raise SystemExit(0)

if args and args[0] == "exec":
    st = load_state()
    st.setdefault("exec_cmds", []).append(args)
    save_state(st)
    print(json.dumps({{"type": "thread.started", "thread_id": "thr_exec_1"}}))
    print(json.dumps({{"type": "item.completed", "item": {{"type": "agent_message", "text": "Echo from exec"}}}}))
    raise SystemExit(0)

if args and args[0] == "app-server":
    while True:
        raw = sys.stdin.readline()
        if not raw:
            break
        raw = raw.strip()
        if not raw:
            continue
        msg = json.loads(raw)
        mid = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or {{}}
        if method == "initialize":
            print(json.dumps({{"id": mid, "result": {{"codexHome": os.environ.get("CODEX_HOME", "")}}}}), flush=True)
        elif method == "initialized":
            continue
        elif method == "model/list":
            print(json.dumps({{"id": mid, "result": {{"data": [{{"id": "gpt-6.1-sol", "defaultReasoningEffort": "low", "supportedReasoningEfforts": [{{"reasoningEffort": "low"}}, {{"reasoningEffort": "high"}}, {{"reasoningEffort": "xhigh"}}]}}]}}}}), flush=True)
        elif method == "thread/list":
            st = load_state()
            kinds = params.get("sourceKinds")
            items = list(st["threads"].values())
            if kinds:
                items = [t for t in items if "subagent" not in str(t.get("source", ""))]
            q = (params.get("searchTerm") or "").lower()
            if q:
                items = [t for t in items if q in (t.get("name", "") + t.get("preview", "")).lower()]
            print(json.dumps({{"id": mid, "result": {{"data": items, "nextCursor": None}}}}), flush=True)
        elif method == "thread/start":
            st = load_state()
            tid = "thr_new_1"
            st["threads"][tid] = {{
                "id": tid,
                "name": "",
                "preview": "",
                "cwd": params.get("cwd", "/tmp"),
                "model": params.get("model", "gpt-5-codex"),
                "sandbox": params.get("sandbox"),
                "approvalPolicy": params.get("approvalPolicy"),
                "approvalsReviewer": params.get("approvalsReviewer"),
                "config": params.get("config"),
                "hasServiceTier": "serviceTier" in params,
                "serviceTier": params.get("serviceTier"),
                "source": "appServer",
                "status": {{"type": "idle"}},
                "createdAt": 1760000000,
                "updatedAt": 1760000000,
                "turns": [],
            }}
            save_state(st)
            print(json.dumps({{"id": mid, "result": {{"thread": st["threads"][tid]}}}}), flush=True)
        elif method == "thread/name/set":
            st = load_state()
            tid = params["threadId"]
            st["threads"][tid]["name"] = params["name"]
            save_state(st)
            print(json.dumps({{"id": mid, "result": {{}}}}), flush=True)
        elif method == "thread/resume":
            st = load_state()
            st.setdefault("resumes", []).append({{
                "threadId": params["threadId"],
                "model": params.get("model"),
                "hasServiceTier": "serviceTier" in params,
                "serviceTier": params.get("serviceTier"),
            }})
            save_state(st)
            print(json.dumps({{"id": mid, "result": {{"thread": {{"id": params["threadId"]}}}}}}), flush=True)
        elif method == "turn/start":
            st = load_state()
            tid = params["threadId"]
            prompt = params["input"][0]["text"]
            turn_id = f"turn_{{len(st['threads'][tid]['turns']) + 1}}"
            print(json.dumps({{"id": mid, "result": {{"turn": {{"id": turn_id, "status": "inProgress"}}}}}}), flush=True)
            print(json.dumps({{"method": "turn/started", "params": {{"threadId": tid, "turn": {{"id": turn_id}}}}}}), flush=True)
            # Trigger a server approval request to verify bridge replies without deadlocking
            if "TRIGGER_APPROVAL" in prompt:
                print(json.dumps({{"id": 999, "method": "item/commandExecution/requestApproval", "params": {{"threadId": tid, "turnId": turn_id}}}}), flush=True)
                approval_reply = json.loads(sys.stdin.readline())
                assert approval_reply["id"] == 999
                assert approval_reply["result"]["decision"] == "decline"
            st["threads"][tid]["turns"].append({{
                "id": turn_id,
                "status": "completed",
                "startedAt": 1760000001,
                "completedAt": 1760000002,
                "effort": params.get("effort"),
                "summary": params.get("summary"),
                "hasServiceTier": "serviceTier" in params,
                "serviceTier": params.get("serviceTier"),
                "items": [
                    {{"type": "userMessage", "content": [{{"type": "text", "text": prompt}}]}},
                    {{"type": "agentMessage", "text": f"Echo: {{prompt}} [effort={{params.get('effort')}}]", "phase": "final_answer"}},
                ],
            }})
            st["threads"][tid]["preview"] = prompt
            save_state(st)
            print(json.dumps({{"method": "turn/completed", "params": {{"threadId": tid, "turn": {{"id": turn_id, "status": "completed"}}}}}}), flush=True)
        elif method == "turn/steer":
            print(json.dumps({{"id": mid, "result": {{"turnId": params["expectedTurnId"]}}}}), flush=True)
        elif method == "thread/read":
            st = load_state()
            tid = params["threadId"]
            th = st["threads"].get(tid)
            if not th:
                print(json.dumps({{"id": mid, "error": {{"code": -32000, "message": "not found"}}}}), flush=True)
            else:
                print(json.dumps({{"id": mid, "result": {{"thread": th}}}}), flush=True)
        elif method == "thread/fork":
            st = load_state()
            src = st["threads"][params["threadId"]]
            new_tid = "thr_fork_1"
            copy_th = json.loads(json.dumps(src))
            copy_th["id"] = new_tid
            st["threads"][new_tid] = copy_th
            save_state(st)
            print(json.dumps({{"id": mid, "result": {{"thread": copy_th}}}}), flush=True)
        elif method in ("thread/archive", "thread/unarchive", "turn/interrupt"):
            print(json.dumps({{"id": mid, "result": {{}}}}), flush=True)
    raise SystemExit(0)
"""


class TestCodexAdapter(unittest.TestCase):
    def test_app_server_lifecycle_steer_queue_and_approval(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mock_bin = root / "codex"
            mock_state = root / "mock_state.json"
            mock_state.write_text(
                json.dumps(
                    {
                        "threads": {
                            "thr_sub": {
                                "id": "thr_sub",
                                "name": "Guardian",
                                "source": '{"subagent":{"other":"guardian"}}',
                                "turns": [],
                            },
                            "thr_busy": {
                                "id": "thr_busy",
                                "name": "Busy Thread",
                                "source": "vscode",
                                "turns": [
                                    {"id": "turn_active", "status": "inProgress", "items": []}
                                ],
                            },
                        },
                        "queued": [],
                    }
                ),
                encoding="utf-8",
            )
            mock_bin.write_text(MOCK_CODEX_SCRIPT, encoding="utf-8")
            mock_bin.chmod(mock_bin.stat().st_mode | stat.S_IXUSR)

            old_env = os.environ.get("MOCK_CODEX_STATE")
            os.environ["MOCK_CODEX_STATE"] = str(mock_state)
            try:
                cfg = BridgeConfig(
                    bridge_home=root / "bridge",
                    db_path=root / "bridge" / "bridge.db",
                    config_file=root / "bridge" / "config.json",
                    codex_home=root / "codex_home",
                    codex_bin=str(mock_bin),
                )
                store = BridgeStore(cfg.db_path)
                adapter = CodexAdapter(cfg, store)
                try:
                    health = adapter.health()
                    self.assertTrue(health["app_server_ok"])
                    self.assertEqual(health["models"][0]["id"], "gpt-6.1-sol")

                    listed = adapter.list_sessions(include_subagents=False)
                    ids = [s["session_id"] for s in listed["sessions"]]
                    self.assertIn("thr_busy", ids)
                    self.assertNotIn("thr_sub", ids)

                    created = adapter.create_session(
                        prompt="TRIGGER_APPROVAL run check",
                        cwd="/tmp/repo",
                        title="Check Title",
                        thinking_level="xhigh",
                        reasoning_summary="concise",
                        permission_level="workspace_auto",
                        wait=True,
                        timeout_sec=10,
                    )
                    self.assertTrue(created.ok)
                    self.assertEqual(created.session_id, "thr_new_1")
                    self.assertIn("Echo: TRIGGER_APPROVAL run check", created.reply_text)
                    self.assertIn("effort=xhigh", created.reply_text)
                    settings = created.data["applied_settings"]
                    self.assertEqual(settings["permission_level"], "workspace_auto")
                    self.assertEqual(settings["sandbox"], "workspace-write")
                    self.assertEqual(settings["approvals_reviewer"], "auto_review")
                    self.assertEqual(settings["effort"], "xhigh")
                    self.assertIsNone(settings["service_tier"])
                    st_disk = json.loads(mock_state.read_text(encoding="utf-8"))
                    self.assertEqual(
                        st_disk["threads"]["thr_new_1"]["approvalsReviewer"],
                        "auto_review",
                    )
                    self.assertFalse(st_disk["threads"]["thr_new_1"]["hasServiceTier"])
                    self.assertFalse(
                        st_disk["threads"]["thr_new_1"]["turns"][0]["hasServiceTier"]
                    )
                    self.assertIsNotNone(store.get_session_policy("codex", "thr_new_1"))

                    steered = adapter.send_message(
                        session_id="thr_busy",
                        message="Focus on tests",
                        steer_if_busy=True,
                    )
                    self.assertTrue(steered.ok)
                    self.assertEqual(steered.action, "steer")
                    self.assertEqual(steered.turn_id, "turn_active")

                    queued = adapter.send_message(
                        session_id="thr_new_1",
                        message="Desktop ping",
                        queue_in_desktop=True,
                    )
                    self.assertTrue(queued.ok)
                    self.assertEqual(queued.status, "queued")

                    forked = adapter.manage_session("thr_new_1", "fork", title="Forked")
                    self.assertTrue(forked.ok)
                    self.assertEqual(forked.session_id, "thr_fork_1")

                    detail = adapter.read_session("thr_new_1", mode="full")
                    self.assertTrue(detail["ok"])
                    self.assertEqual(detail["title"], "Check Title")
                    self.assertEqual(detail["total_turns"], 1)
                finally:
                    adapter.close()
            finally:
                if old_env is None:
                    os.environ.pop("MOCK_CODEX_STATE", None)
                else:
                    os.environ["MOCK_CODEX_STATE"] = old_env

    def test_sqlite_readonly_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            codex_home = root / "codex_home"
            codex_home.mkdir()
            state_db = codex_home / "state_5.sqlite"
            hist_db = codex_home / "thread_history_1.sqlite"

            c1 = sqlite3.connect(str(state_db))
            c1.execute(
                """
                CREATE TABLE threads (
                    id TEXT PRIMARY KEY,
                    rollout_path TEXT,
                    created_at INTEGER,
                    updated_at INTEGER,
                    source TEXT,
                    cwd TEXT,
                    title TEXT,
                    archived INTEGER,
                    first_user_message TEXT,
                    model TEXT,
                    preview TEXT,
                    name TEXT
                )
                """
            )
            c1.execute(
                "INSERT INTO threads VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "thr_sql_1",
                    "",
                    1760000000,
                    1760000100,
                    "vscode",
                    "/tmp/work",
                    "SQL Title",
                    0,
                    "Hello SQL",
                    "gpt-5-codex",
                    "Hello SQL",
                    "SQL Thread",
                ),
            )
            c1.commit()
            c1.close()

            c2 = sqlite3.connect(str(hist_db))
            c2.execute(
                """
                CREATE TABLE thread_turns (
                    thread_id TEXT, turn_id TEXT, rollout_ordinal INTEGER,
                    status TEXT, started_at INTEGER, completed_at INTEGER
                )
                """
            )
            c2.execute(
                """
                CREATE TABLE thread_items (
                    thread_id TEXT, turn_id TEXT, item_id TEXT,
                    rollout_ordinal INTEGER, item_json TEXT
                )
                """
            )
            c2.execute(
                "INSERT INTO thread_turns VALUES ('thr_sql_1', 't1', 0, 'completed', 1760000000, 1760000010)"
            )
            c2.execute(
                "INSERT INTO thread_items VALUES (?, ?, ?, ?, ?)",
                (
                    "thr_sql_1",
                    "t1",
                    "i1",
                    0,
                    json.dumps(
                        {"type": "userMessage", "content": [{"type": "text", "text": "Hi Codex"}]}
                    ),
                ),
            )
            c2.execute(
                "INSERT INTO thread_items VALUES (?, ?, ?, ?, ?)",
                (
                    "thr_sql_1",
                    "t1",
                    "i2",
                    1,
                    json.dumps({"type": "agentMessage", "text": "Hi from SQLite"}),
                ),
            )
            c2.commit()
            c2.close()

            cfg = BridgeConfig(
                bridge_home=root / "bridge",
                db_path=root / "bridge" / "bridge.db",
                config_file=root / "bridge" / "config.json",
                codex_home=codex_home,
                codex_bin=None,
            )
            adapter = CodexAdapter(cfg, BridgeStore(cfg.db_path))
            listed = adapter.list_sessions()
            self.assertEqual(listed["via"], "sqlite")
            self.assertEqual(listed["sessions"][0]["session_id"], "thr_sql_1")

            detail = adapter.read_session("thr_sql_1", mode="summary")
            self.assertTrue(detail["ok"])
            self.assertEqual(detail["turns"][0]["assistant_text"], "Hi from SQLite")

    def test_service_tier_mapping_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mock_bin = root / "codex"
            mock_state = root / "mock_state.json"
            mock_state.write_text(
                json.dumps({"threads": {}, "queued": [], "resumes": [], "exec_cmds": []}),
                encoding="utf-8",
            )
            mock_bin.write_text(MOCK_CODEX_SCRIPT, encoding="utf-8")
            mock_bin.chmod(mock_bin.stat().st_mode | stat.S_IXUSR)

            old_env = os.environ.get("MOCK_CODEX_STATE")
            os.environ["MOCK_CODEX_STATE"] = str(mock_state)
            try:
                cfg = BridgeConfig(
                    bridge_home=root / "bridge",
                    db_path=root / "bridge" / "bridge.db",
                    config_file=root / "bridge" / "config.json",
                    codex_home=root / "codex_home",
                    codex_bin=str(mock_bin),
                )
                store = BridgeStore(cfg.db_path)
                adapter = CodexAdapter(cfg, store)
                try:
                    created = adapter.create_session(
                        prompt="Run fast check",
                        cwd="/tmp/repo",
                        model="gpt-6.2-sol",
                        thinking_level="max",
                        service_tier="fast",
                        wait=True,
                        timeout_sec=10,
                    )
                    self.assertTrue(created.ok)
                    self.assertEqual(
                        created.data["applied_settings"]["service_tier"],
                        "priority",
                    )
                    st_disk = json.loads(mock_state.read_text(encoding="utf-8"))
                    th = st_disk["threads"]["thr_new_1"]
                    self.assertTrue(th["hasServiceTier"])
                    self.assertEqual(th["serviceTier"], "priority")
                    self.assertTrue(th["turns"][0]["hasServiceTier"])
                    self.assertEqual(th["turns"][0]["serviceTier"], "priority")

                    omitted = adapter.send_message(
                        session_id="thr_new_1",
                        message="Keep tier",
                        wait=True,
                        timeout_sec=10,
                    )
                    self.assertTrue(omitted.ok)
                    self.assertNotIn(
                        "service_tier",
                        (omitted.data.get("applied_settings") or {}),
                    )
                    st_disk = json.loads(mock_state.read_text(encoding="utf-8"))
                    self.assertFalse(st_disk["resumes"][-1]["hasServiceTier"])
                    self.assertFalse(
                        st_disk["threads"]["thr_new_1"]["turns"][-1]["hasServiceTier"]
                    )

                    fast_msg = adapter.send_message(
                        session_id="thr_new_1",
                        message="Enable fast",
                        model="gpt-6.2-sol",
                        service_tier=" Fast ",
                        wait=True,
                        timeout_sec=10,
                    )
                    self.assertTrue(fast_msg.ok)
                    self.assertEqual(
                        fast_msg.data["applied_settings"]["service_tier"],
                        "priority",
                    )
                    st_disk = json.loads(mock_state.read_text(encoding="utf-8"))
                    self.assertTrue(st_disk["resumes"][-1]["hasServiceTier"])
                    self.assertEqual(st_disk["resumes"][-1]["serviceTier"], "priority")
                    self.assertEqual(st_disk["resumes"][-1]["model"], "gpt-6.2-sol")
                    self.assertTrue(
                        st_disk["threads"]["thr_new_1"]["turns"][-1]["hasServiceTier"]
                    )
                    self.assertEqual(
                        st_disk["threads"]["thr_new_1"]["turns"][-1]["serviceTier"],
                        "priority",
                    )

                    with self.assertRaisesRegex(ValueError, "Unsupported service_tier"):
                        adapter.create_session(
                            prompt="Invalid tier",
                            service_tier="turbo",
                        )
                    with self.assertRaisesRegex(ValueError, "Unsupported service_tier"):
                        adapter.send_message(
                            session_id="thr_new_1",
                            message="Invalid tier",
                            service_tier="turbo",
                        )

                    fallback_res = adapter._exec_fallback(
                        action="create_session",
                        prompt="Fallback fast",
                        cwd="/tmp/repo",
                        model="gpt-6.2-sol",
                        sandbox="workspace-write",
                        session_id=None,
                        timeout=10.0,
                        effort="max",
                        service_tier="priority",
                    )
                    self.assertTrue(fallback_res.ok)
                    st_disk = json.loads(mock_state.read_text(encoding="utf-8"))
                    self.assertIn('service_tier="priority"', st_disk["exec_cmds"][-1])
                finally:
                    adapter.close()
            finally:
                if old_env is None:
                    os.environ.pop("MOCK_CODEX_STATE", None)
                else:
                    os.environ["MOCK_CODEX_STATE"] = old_env


if __name__ == "__main__":
    unittest.main()
