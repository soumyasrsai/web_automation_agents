"""Terminal Agent: local shell + SSH remote execution."""
from __future__ import annotations
import subprocess
from typing import Any, Dict, List, Optional
from framework.utils.logger import get_logger

log = get_logger("agentui.agent.terminal")


class TerminalAgent:
    def __init__(self, ssh_config: Optional[Dict] = None, working_dir: str = ""):
        self.ssh_config = ssh_config  # {host, port, user, password|key_path}
        self.working_dir = working_dir
        self._ssh_client = None

    def execute(self, action: str, target: str, value: str = "") -> Dict[str, Any]:
        dispatch = {
            "run":              self.run_command,
            "run_ssh":          self.run_ssh,
            "run_powershell":   self.run_powershell,
            "run_script":       self.run_script,
            "run_python":       self.run_python,
            "upload_ssh":       self.upload_sftp,
            "download_ssh":     self.download_sftp,
            "interactive":      self.run_interactive,
            "kill_process":     self.kill_process,
            "list_processes":   self.list_processes,
            "get_output":       self.get_last_output,
        }
        handler = dispatch.get(action)
        if handler:
            return handler(target, value)
        return {"success": False, "error": f"Unknown terminal action: {action}"}

    def run_command(self, command: str, timeout: str = "60") -> Dict[str, Any]:
        """Execute a shell command locally."""
        try:
            result = subprocess.run(
                command,
                shell=True,
                capture_output=True,
                text=True,
                timeout=int(timeout),
                cwd=self.working_dir or None,
            )
            self._last_output = result.stdout + result.stderr
            return {
                "success": result.returncode == 0,
                "extracted": result.stdout,
                "stderr": result.stderr,
                "return_code": result.returncode,
            }
        except subprocess.TimeoutExpired:
            return {"success": False, "error": f"Command timed out after {timeout}s"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def run_powershell(self, command: str, timeout: str = "60") -> Dict[str, Any]:
        return self.run_command(f"powershell -NonInteractive -Command \"{command}\"", timeout)

    def run_script(self, script_path: str, args: str = "") -> Dict[str, Any]:
        """Execute a script file (bat/ps1/sh/py)."""
        from pathlib import Path
        ext = Path(script_path).suffix.lower()
        if ext == ".ps1":
            cmd = f"powershell -NonInteractive -File \"{script_path}\" {args}"
        elif ext == ".bat" or ext == ".cmd":
            cmd = f"\"{script_path}\" {args}"
        elif ext == ".sh":
            cmd = f"bash \"{script_path}\" {args}"
        elif ext == ".py":
            cmd = f"python \"{script_path}\" {args}"
        else:
            cmd = f"\"{script_path}\" {args}"
        return self.run_command(cmd)

    def run_python(self, code: str, _="") -> Dict[str, Any]:
        """Execute inline Python code in subprocess."""
        import tempfile, os
        with tempfile.NamedTemporaryFile(suffix=".py", mode="w", delete=False, encoding="utf-8") as f:
            f.write(code)
            tmp = f.name
        try:
            result = self.run_script(tmp)
        finally:
            os.unlink(tmp)
        return result

    def run_ssh(self, command: str, timeout: str = "60") -> Dict[str, Any]:
        """Execute command on remote host via SSH."""
        try:
            client = self._get_ssh()
            _, stdout, stderr = client.exec_command(command, timeout=int(timeout))
            out = stdout.read().decode(errors="replace")
            err = stderr.read().decode(errors="replace")
            rc = stdout.channel.recv_exit_status()
            return {
                "success": rc == 0,
                "extracted": out,
                "stderr": err,
                "return_code": rc,
            }
        except Exception as e:
            return {"success": False, "error": str(e)}

    def upload_sftp(self, local_path: str, remote_path: str) -> Dict[str, Any]:
        try:
            sftp = self._get_ssh().open_sftp()
            sftp.put(local_path, remote_path)
            sftp.close()
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def download_sftp(self, remote_path: str, local_path: str) -> Dict[str, Any]:
        try:
            sftp = self._get_ssh().open_sftp()
            sftp.get(remote_path, local_path)
            sftp.close()
            return {"success": True, "extracted": local_path}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def run_interactive(self, command: str, inputs: str = "") -> Dict[str, Any]:
        """Run an interactive command, feeding lines from inputs (pipe-separated)."""
        try:
            proc = subprocess.Popen(
                command, shell=True,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True,
            )
            stdin_data = "\n".join(inputs.split("|")) + "\n" if inputs else ""
            out, err = proc.communicate(input=stdin_data, timeout=60)
            return {
                "success": proc.returncode == 0,
                "extracted": out,
                "stderr": err,
                "return_code": proc.returncode,
            }
        except Exception as e:
            return {"success": False, "error": str(e)}

    def kill_process(self, name_or_pid: str, _="") -> Dict[str, Any]:
        try:
            import psutil
            killed = []
            for proc in psutil.process_iter(["pid", "name"]):
                if str(proc.pid) == name_or_pid or proc.name() == name_or_pid:
                    proc.kill()
                    killed.append(proc.pid)
            return {"success": bool(killed), "extracted": killed}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def list_processes(self, filter_name: str = "", _="") -> Dict[str, Any]:
        try:
            import psutil
            procs = []
            for p in psutil.process_iter(["pid", "name", "status", "cpu_percent"]):
                if not filter_name or filter_name.lower() in p.name().lower():
                    procs.append({"pid": p.pid, "name": p.name(), "status": p.status()})
            return {"success": True, "extracted": procs}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def get_last_output(self, _="", __="") -> Dict[str, Any]:
        return {"success": True, "extracted": getattr(self, "_last_output", "")}

    def _get_ssh(self):
        if self._ssh_client is None:
            import paramiko
            cfg = self.ssh_config or {}
            client = paramiko.SSHClient()
            client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            connect_kwargs = {
                "hostname": cfg.get("host", ""),
                "port": int(cfg.get("port", 22)),
                "username": cfg.get("user", ""),
            }
            if cfg.get("key_path"):
                connect_kwargs["key_filename"] = cfg["key_path"]
            else:
                connect_kwargs["password"] = cfg.get("password", "")
            client.connect(**connect_kwargs)
            self._ssh_client = client
        return self._ssh_client
