"""Run agentapi in Antigravity's Sidecar environment over a private Unix socket."""

import fcntl
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path


COMMANDS = {"--help", "get-conversation-metadata", "new-conversation", "send-message"}
MAX_LINE = 1024 * 1024
SOCKET_NAME = "antigravity-agentapi.sock"
ACCEPT_POLL_SEC = 1.0
TAKEOVER_TIMEOUT_SEC = 3.0


def socket_path():
    return Path.home() / ".agent-bridge" / SOCKET_NAME


def pid_path():
    return socket_path().with_suffix(".pid")


def _is_sidecar_process(pid):
    if pid <= 1 or pid == os.getpid():
        return False
    try:
        result = subprocess.run(
            ["/bin/ps", "-p", str(pid), "-o", "command="],
            capture_output=True,
            text=True,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    cmd = (result.stdout or "").strip()
    return (
        result.returncode == 0
        and "agent_bridge.antigravity_sidecar" in cmd
        and "serve" in cmd
    )


def _find_other_sidecar_pids():
    pids = set()
    pfile = pid_path()
    try:
        raw = pfile.read_text(encoding="utf-8").strip()
        if raw.isdigit():
            pid = int(raw)
            if _is_sidecar_process(pid):
                pids.add(pid)
    except OSError:
        pass
    try:
        result = subprocess.run(
            ["/bin/ps", "-eo", "pid=,command="],
            capture_output=True,
            text=True,
            timeout=2,
        )
        if result.returncode == 0:
            for line in result.stdout.splitlines():
                parts = line.strip().split(None, 1)
                if len(parts) != 2 or not parts[0].isdigit():
                    continue
                pid = int(parts[0])
                cmd = parts[1]
                if (
                    pid != os.getpid()
                    and "agent_bridge.antigravity_sidecar" in cmd
                    and "serve" in cmd
                ):
                    pids.add(pid)
    except (OSError, subprocess.SubprocessError):
        pass
    return sorted(pids)


def _acquire_lock_or_takeover(lock):
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return
    except BlockingIOError:
        pass

    stale_pids = _find_other_sidecar_pids()
    for pid in stale_pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass

    deadline = time.monotonic() + TAKEOVER_TIMEOUT_SEC
    escalated = False
    while time.monotonic() < deadline:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if not escalated and (deadline - time.monotonic()) < 1.0:
                escalated = True
                for pid in stale_pids:
                    if _is_sidecar_process(pid):
                        try:
                            os.kill(pid, signal.SIGKILL)
                        except OSError:
                            pass
            time.sleep(0.1)

    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)


def run_agentapi(stream, agentapi):
    args = json.loads(stream.readline(MAX_LINE))
    if (
        not isinstance(args, list)
        or not args
        or not all(isinstance(arg, str) for arg in args)
        or args[0] not in COMMANDS
    ):
        raise ValueError("Unsupported agentapi arguments")
    result = subprocess.run([agentapi, *args], capture_output=True, text=True, timeout=17)
    return [result.returncode, result.stdout, result.stderr]


def serve():
    agentapi = shutil.which("agentapi")
    if not agentapi or not os.environ.get("ANTIGRAVITY_LS_ADDRESS"):
        raise RuntimeError("Start this service as an Antigravity Sidecar")
    initial_ppid = os.getppid()
    stop_requested = [False]

    def _handle_stop(_signum, _frame):
        stop_requested[0] = True

    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)

    address = socket_path()
    pfile = pid_path()
    address.parent.mkdir(mode=0o700, exist_ok=True)
    os.umask(0o077)
    with address.with_suffix(".lock").open("a") as lock:
        _acquire_lock_or_takeover(lock)
        pfile.write_text(f"{os.getpid()}\n", encoding="utf-8")
        pfile.chmod(0o600)
        if address.is_socket() or address.exists():
            address.unlink()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            server.bind(str(address))
            address.chmod(0o600)
            bound_ino = address.stat().st_ino
            server.settimeout(ACCEPT_POLL_SEC)
            try:
                server.listen()
                while not stop_requested[0]:
                    if os.getppid() != initial_ppid or os.getppid() <= 1:
                        break
                    try:
                        client, _ = server.accept()
                    except socket.timeout:
                        continue
                    except OSError:
                        if stop_requested[0]:
                            break
                        raise
                    with client, client.makefile("rwb") as stream:
                        client.settimeout(3)
                        try:
                            result = run_agentapi(stream, agentapi)
                        except (OSError, ValueError, subprocess.SubprocessError) as exc:
                            result = [1, "", str(exc)]
                        try:
                            stream.write(json.dumps(result).encode() + b"\n")
                            stream.flush()
                        except OSError:
                            continue
            finally:
                try:
                    if address.exists() and address.stat().st_ino == bound_ino:
                        address.unlink(missing_ok=True)
                except OSError:
                    pass
                try:
                    if pfile.exists() and pfile.read_text(encoding="utf-8").strip() == str(os.getpid()):
                        pfile.unlink(missing_ok=True)
                except OSError:
                    pass


def call(args):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(18)
        client.connect(str(socket_path()))
        with client.makefile("rwb") as stream:
            stream.write(json.dumps(args).encode() + b"\n")
            stream.flush()
            status, stdout, stderr = json.loads(stream.readline())
    sys.stdout.write(stdout)
    sys.stderr.write(stderr)
    return status


if __name__ == "__main__":
    if sys.argv[1:] == ["serve"]:
        serve()
    else:
        try:
            sys.exit(call(sys.argv[1:]))
        except OSError as exc:
            print(f"Antigravity Sidecar is unavailable: {exc}", file=sys.stderr)
            sys.exit(1)
