"""Process launch runtime (launch_mode is process-only) and task log helpers."""

from __future__ import annotations

import json
import os
import subprocess
import threading
import tempfile
from contextlib import ExitStack
from ucagent.util.log import warning

from ucagent.interfaces.server.api_master.common import (
    _LOCAL_HOSTS,
    _CONTAINER_LAUNCH_MODES,
    _LAUNCH_MODE_LABELS,
    _normalize_cluster_master_ip_config,
    _normalize_launch_mode,
    _normalize_launch_mode_list,
    _plain_config_value,
)


class LaunchRuntimeMixin:
    """Process launch runtime (launch_mode is process-only) and task log helpers."""

    def _start_task_process(self, task: Dict[str, Any], env: Dict[str, str]) -> subprocess.Popen:
        """Keep local process output available independently of the Master process lifetime."""
        super_task = task.get("agent_role") == "super"
        with ExitStack() as resources:
            descriptors = ()
            if super_task:
                context = task["cli_args_structured"]["launch_config"]
                stream = resources.enter_context(tempfile.TemporaryFile(mode="w+b"))
                stream.write(json.dumps(context).encode("utf-8"))
                stream.seek(0)
                descriptors = (stream.fileno(),)
                env = {**env, "UCAGENT_LAUNCH_CONFIG_FD": str(stream.fileno())}
                stdout = stderr = subprocess.PIPE
            else:
                # The child inherits the files, so its next write survives a Master restart.
                stdout = resources.enter_context(open(task["stdout_log_path"], "ab"))
                stderr = resources.enter_context(open(task["stderr_log_path"], "ab"))
            proc = subprocess.Popen(
                task["resolved_command"],
                cwd=task["workspace_dir"],
                stdin=subprocess.DEVNULL if os.name == "nt" and not super_task else None,
                stdout=stdout,
                stderr=stderr,
                text=True,
                bufsize=1,
                env=env,
                pass_fds=descriptors,
                start_new_session=True,
            )
        if not super_task:
            self._task_runtime[task["task_id"]] = {"process": proc}
            return proc
        from ucagent.util.log_files import DiagnosticTail
        stdout_log, stderr_log = DiagnosticTail(), DiagnosticTail()
        runtime = {
            "process": proc,
            "stdout_log": stdout_log,
            "stderr_log": stderr_log,
            "stdout_thread": threading.Thread(
                target=self._pipe_task_log,
                args=(task["task_id"], proc.stdout, stdout_log, "stdout"),
                daemon=True,
                name=f"task-{task['task_id']}-stdout",
            ),
            "stderr_thread": threading.Thread(
                target=self._pipe_task_log,
                args=(task["task_id"], proc.stderr, stderr_log, "stderr"),
                daemon=True,
                name=f"task-{task['task_id']}-stderr",
            ),
        }
        self._task_runtime[task["task_id"]] = runtime
        runtime["stdout_thread"].start()
        runtime["stderr_thread"].start()
        return proc

    def _run_control_command(self, cmd: List[str], timeout: float = 10.0) -> Tuple[int, str, str]:
        try:
            proc = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=timeout,
            )
            return proc.returncode, proc.stdout or "", proc.stderr or ""
        except subprocess.TimeoutExpired as exc:
            stdout = exc.stdout if isinstance(exc.stdout, str) else ""
            stderr = exc.stderr if isinstance(exc.stderr, str) else ""
            return 124, stdout, stderr or f"Command timed out after {timeout}s"
        except OSError as exc:
            return 127, "", str(exc)

    def _append_task_log(self, path: str, message: str) -> None:
        if not path:
            return
        try:
            with open(path, "a", encoding="utf-8", errors="replace") as fh:
                fh.write(message)
                if message and not message.endswith("\n"):
                    fh.write("\n")
        except OSError as exc:
            warning(f"Failed to append task log '{path}': {exc}")

    def _launch_cluster_config(self) -> Dict[str, Any]:
        """Cluster launch modes are process-only: only the master address setting remains."""
        cfg = _plain_config_value(self.cfg.get_value("launch.cluster", {}) or {})
        if not isinstance(cfg, dict):
            cfg = {}
        return {"master_ip": _normalize_cluster_master_ip_config(cfg.get("master_ip"))}

    def _launch_mode_options(self) -> List[Dict[str, Any]]:
        """Only the local process mode is supported; cluster modes are not offered."""
        option = {
            "value": "process",
            "name": _LAUNCH_MODE_LABELS["process"],
            "enabled": True,
            "reason": "Always available",
            "configured": "process" in self._enabled_launch_modes(),
        }
        if not option["configured"]:
            option["enabled"] = False
            option["reason"] = "Not enabled by launch.default_args.launch_mode"
        return [option]

    def _enabled_launch_modes(self) -> List[str]:
        default_args = _plain_config_value(self.cfg.get_value("launch.default_args", {}) or {})
        raw_modes: Any = ["process"]
        if isinstance(default_args, dict):
            raw_modes = default_args.get("launch_mode", ["process"])
        return _normalize_launch_mode_list(raw_modes)

    def _ensure_launch_mode_supported(self, launch_mode: str) -> None:
        """Only the local process mode is supported; reject every other executor."""
        _normalize_launch_mode(launch_mode)

    def _cluster_master_ip(self, launch_mode: str) -> str:
        master_ip = self._launch_cluster_config().get("master_ip") or "127.0.0.1"
        if isinstance(master_ip, dict):
            mode = _normalize_launch_mode(launch_mode)
            master_ip = master_ip.get(mode) or master_ip.get("process") or "127.0.0.1"
        if str(master_ip).strip().lower() in {"0.0.0.0", "::", "[::]"}:
            return "127.0.0.1"
        return str(master_ip).strip() or "127.0.0.1"

    def _launch_bind_host(self, launch_mode: str, host: str) -> str:
        raw = str(host or "").strip() or "127.0.0.1"
        if launch_mode in _CONTAINER_LAUNCH_MODES and raw.lower() in _LOCAL_HOSTS:
            return "0.0.0.0"
        return raw

    def _service_base_url(self, launch_mode: str, bind_host: str, port: int) -> str:
        host = bind_host
        if str(host).strip().lower() in {"0.0.0.0", "::", "[::]", ""}:
            host = "127.0.0.1"
        return f"http://{host}:{port}"

    def _master_source_host_path(self) -> str:
        raw = str(os.environ.get("UCAGENT_MASTER_SOURCE", "") or "").strip()
        if not raw:
            return ""
        return os.path.abspath(raw)

    def _master_source_cli_path(self) -> str:
        source_host_path = self._master_source_host_path()
        if not source_host_path:
            return ""
        return os.path.join(source_host_path, "ucagent", "__main__.py")

