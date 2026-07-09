"""FTP/SFTP Agent: file transfer and directory management."""
from __future__ import annotations
import ftplib
import os
from pathlib import Path
from typing import Any, Dict, List, Optional
from framework.utils.logger import get_logger

log = get_logger("agentui.agent.ftp")


class FTPAgent:
    def __init__(self, config: Optional[Dict] = None):
        self.config = config or {}
        self._ftp: Optional[ftplib.FTP] = None
        self._sftp_client = None
        self._ssh_client = None

    def execute(self, action: str, target: str, value: str = "") -> Dict[str, Any]:
        dispatch = {
            "upload":       self.upload,
            "download":     self.download,
            "list":         self.list_files,
            "delete":       self.delete_file,
            "rename":       self.rename,
            "mkdir":        self.mkdir,
            "rmdir":        self.rmdir,
            "exists":       self.file_exists,
            "get_size":     self.get_size,
            "sync":         self.sync_folder,
            "connect":      self.connect,
            "disconnect":   self.disconnect,
        }
        handler = dispatch.get(action)
        if handler:
            return handler(target, value)
        return {"success": False, "error": f"Unknown FTP action: {action}"}

    def connect(self, _="", __="") -> Dict[str, Any]:
        try:
            if self.config.get("protocol", "ftp").lower() == "sftp":
                self._connect_sftp()
            else:
                self._connect_ftp()
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def disconnect(self, _="", __="") -> Dict[str, Any]:
        try:
            if self._ftp:
                self._ftp.quit()
                self._ftp = None
            if self._sftp_client:
                self._sftp_client.close()
                self._sftp_client = None
            if self._ssh_client:
                self._ssh_client.close()
                self._ssh_client = None
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def upload(self, local_path: str, remote_path: str = "") -> Dict[str, Any]:
        try:
            if not remote_path:
                remote_path = Path(local_path).name
            if self.config.get("protocol", "ftp").lower() == "sftp":
                sftp = self._get_sftp()
                sftp.put(local_path, remote_path)
            else:
                ftp = self._get_ftp()
                with open(local_path, "rb") as f:
                    ftp.storbinary(f"STOR {remote_path}", f)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def download(self, remote_path: str, local_path: str = "") -> Dict[str, Any]:
        try:
            if not local_path:
                local_path = Path(remote_path).name
            if self.config.get("protocol", "ftp").lower() == "sftp":
                sftp = self._get_sftp()
                sftp.get(remote_path, local_path)
            else:
                ftp = self._get_ftp()
                with open(local_path, "wb") as f:
                    ftp.retrbinary(f"RETR {remote_path}", f.write)
            return {"success": True, "extracted": local_path}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def list_files(self, remote_dir: str = ".", _="") -> Dict[str, Any]:
        try:
            if self.config.get("protocol", "ftp").lower() == "sftp":
                sftp = self._get_sftp()
                items = sftp.listdir_attr(remote_dir)
                files = [{"name": item.filename, "size": item.st_size,
                          "is_dir": hasattr(item, "st_mode") and bool(item.st_mode & 0o40000)}
                         for item in items]
            else:
                ftp = self._get_ftp()
                files = []
                ftp.retrlines(f"LIST {remote_dir}", lambda line: files.append({"name": line.split()[-1], "raw": line}))
            return {"success": True, "extracted": files}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": []}

    def delete_file(self, remote_path: str, _="") -> Dict[str, Any]:
        try:
            if self.config.get("protocol", "ftp").lower() == "sftp":
                self._get_sftp().remove(remote_path)
            else:
                self._get_ftp().delete(remote_path)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def rename(self, old_path: str, new_path: str) -> Dict[str, Any]:
        try:
            if self.config.get("protocol", "ftp").lower() == "sftp":
                self._get_sftp().rename(old_path, new_path)
            else:
                self._get_ftp().rename(old_path, new_path)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def mkdir(self, remote_path: str, _="") -> Dict[str, Any]:
        try:
            if self.config.get("protocol", "ftp").lower() == "sftp":
                self._get_sftp().mkdir(remote_path)
            else:
                self._get_ftp().mkd(remote_path)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def rmdir(self, remote_path: str, _="") -> Dict[str, Any]:
        try:
            if self.config.get("protocol", "ftp").lower() == "sftp":
                self._get_sftp().rmdir(remote_path)
            else:
                self._get_ftp().rmd(remote_path)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def file_exists(self, remote_path: str, _="") -> Dict[str, Any]:
        try:
            if self.config.get("protocol", "ftp").lower() == "sftp":
                try:
                    self._get_sftp().stat(remote_path)
                    return {"success": True, "extracted": True}
                except FileNotFoundError:
                    return {"success": True, "extracted": False}
            else:
                ftp = self._get_ftp()
                try:
                    ftp.size(remote_path)
                    return {"success": True, "extracted": True}
                except ftplib.error_perm:
                    return {"success": True, "extracted": False}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def get_size(self, remote_path: str, _="") -> Dict[str, Any]:
        try:
            if self.config.get("protocol", "ftp").lower() == "sftp":
                size = self._get_sftp().stat(remote_path).st_size
            else:
                size = self._get_ftp().size(remote_path)
            return {"success": True, "extracted": size}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def sync_folder(self, local_dir: str, remote_dir: str) -> Dict[str, Any]:
        """Upload all files from local_dir to remote_dir if newer."""
        uploaded = []
        failed = []
        for f in Path(local_dir).rglob("*"):
            if f.is_file():
                rel = f.relative_to(local_dir)
                remote_path = f"{remote_dir}/{str(rel).replace(os.sep, '/')}"
                result = self.upload(str(f), remote_path)
                if result.get("success"):
                    uploaded.append(str(rel))
                else:
                    failed.append(str(rel))
        return {"success": not failed, "extracted": uploaded, "errors": failed}

    def _connect_ftp(self):
        cfg = self.config
        self._ftp = ftplib.FTP()
        self._ftp.connect(cfg.get("host", ""), int(cfg.get("port", 21)))
        self._ftp.login(cfg.get("user", ""), cfg.get("password", ""))
        if cfg.get("passive", True):
            self._ftp.set_pasv(True)

    def _connect_sftp(self):
        import paramiko
        cfg = self.config
        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        connect_kwargs: Dict[str, Any] = {
            "hostname": cfg.get("host", ""),
            "port": int(cfg.get("port", 22)),
            "username": cfg.get("user", ""),
        }
        if cfg.get("key_path"):
            connect_kwargs["key_filename"] = cfg["key_path"]
        else:
            connect_kwargs["password"] = cfg.get("password", "")
        ssh.connect(**connect_kwargs)
        self._ssh_client = ssh
        self._sftp_client = ssh.open_sftp()

    def _get_ftp(self) -> ftplib.FTP:
        if not self._ftp:
            self._connect_ftp()
        return self._ftp

    def _get_sftp(self):
        if not self._sftp_client:
            self._connect_sftp()
        return self._sftp_client
