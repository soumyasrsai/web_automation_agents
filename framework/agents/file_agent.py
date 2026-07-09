"""File Agent: comprehensive file system operations + watchdog monitoring."""
from __future__ import annotations
import json
import shutil
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional
from framework.utils.logger import get_logger

log = get_logger("agentui.agent.file")


class FileAgent:
    def execute(self, action: str, target: str, value: str = "") -> Dict[str, Any]:
        dispatch = {
            "copy":              self.copy,
            "move":              self.move,
            "delete":            self.delete,
            "rename":            self.rename,
            "read_text":         self.read_text,
            "write_text":        self.write_text,
            "append":            self.append_text,
            "read_json":         self.read_json,
            "write_json":        self.write_json,
            "exists":            self.exists,
            "list":              self.list_files,
            "mkdir":             self.mkdir,
            "rmdir":             self.rmdir,
            "zip":               self.compress,
            "unzip":             self.extract,
            "get_info":          self.get_info,
            "watch":             self.watch_folder,
            "get_env":           self.get_env,
            "set_env":           self.set_env,
            "copy_to_downloads": self.copy_to_downloads,
        }
        handler = dispatch.get(action)
        if handler:
            return handler(target, value)
        return {"success": False, "error": f"Unknown file action: {action}"}

    def copy(self, src: str, dest: str) -> Dict[str, Any]:
        try:
            shutil.copy2(src, dest)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def move(self, src: str, dest: str) -> Dict[str, Any]:
        try:
            shutil.move(src, dest)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def delete(self, path: str, _="") -> Dict[str, Any]:
        try:
            p = Path(path)
            if p.is_dir():
                shutil.rmtree(path)
            else:
                p.unlink(missing_ok=True)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def rename(self, old: str, new: str) -> Dict[str, Any]:
        try:
            Path(old).rename(new)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def read_text(self, path: str, encoding: str = "utf-8") -> Dict[str, Any]:
        try:
            text = Path(path).read_text(encoding=encoding or "utf-8")
            return {"success": True, "extracted": text}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": ""}

    def write_text(self, path: str, content: str) -> Dict[str, Any]:
        try:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_text(content, encoding="utf-8")
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def append_text(self, path: str, content: str) -> Dict[str, Any]:
        try:
            with open(path, "a", encoding="utf-8") as f:
                f.write(content + "\n")
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def read_json(self, path: str, _="") -> Dict[str, Any]:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            return {"success": True, "extracted": data}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": None}

    def write_json(self, path: str, data: str) -> Dict[str, Any]:
        try:
            obj = json.loads(data) if isinstance(data, str) else data
            Path(path).write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def exists(self, path: str, _="") -> Dict[str, Any]:
        return {"success": True, "extracted": Path(path).exists()}

    def list_files(self, directory: str, pattern: str = "*") -> Dict[str, Any]:
        try:
            files = [str(p) for p in Path(directory).glob(pattern)]
            return {"success": True, "extracted": files}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": []}

    def mkdir(self, path: str, _="") -> Dict[str, Any]:
        try:
            Path(path).mkdir(parents=True, exist_ok=True)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def rmdir(self, path: str, _="") -> Dict[str, Any]:
        try:
            shutil.rmtree(path, ignore_errors=True)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def compress(self, paths_str: str, output: str) -> Dict[str, Any]:
        try:
            paths = [p.strip() for p in paths_str.split(",")]
            with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as zf:
                for p in paths:
                    if Path(p).is_dir():
                        for f in Path(p).rglob("*"):
                            zf.write(f, f.relative_to(Path(p).parent))
                    else:
                        zf.write(p, Path(p).name)
            return {"success": True, "extracted": output}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def extract(self, zip_path: str, output_dir: str = ".") -> Dict[str, Any]:
        try:
            with zipfile.ZipFile(zip_path) as zf:
                zf.extractall(output_dir)
            return {"success": True, "extracted": output_dir}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def get_info(self, path: str, _="") -> Dict[str, Any]:
        try:
            p = Path(path)
            stat = p.stat()
            import datetime
            return {
                "success": True,
                "extracted": {
                    "name": p.name,
                    "size_bytes": stat.st_size,
                    "created": datetime.datetime.fromtimestamp(stat.st_ctime).isoformat(),
                    "modified": datetime.datetime.fromtimestamp(stat.st_mtime).isoformat(),
                    "is_dir": p.is_dir(),
                    "extension": p.suffix,
                },
            }
        except Exception as e:
            return {"success": False, "error": str(e)}

    def watch_folder(self, directory: str, timeout: str = "60") -> Dict[str, Any]:
        """Watch a folder for new/changed files for up to timeout seconds."""
        import time
        from pathlib import Path
        deadline = time.time() + int(timeout)
        known = set(Path(directory).glob("*"))
        while time.time() < deadline:
            time.sleep(1)
            current = set(Path(directory).glob("*"))
            new_files = current - known
            if new_files:
                return {"success": True, "extracted": [str(f) for f in new_files]}
        return {"success": False, "error": "No new files appeared within timeout"}

    def copy_to_downloads(self, src: str, dest_name: str = "") -> Dict[str, Any]:
        """Copy an artifact (e.g. a generated Excel/report file) into the
        current OS user's real Downloads folder — resolved per-machine, never
        a hardcoded path, so this works unchanged across dev/CI/prod hosts."""
        try:
            from framework.utils.downloads import resolve_downloads_dir
            downloads_dir = Path(resolve_downloads_dir())
            downloads_dir.mkdir(parents=True, exist_ok=True)
            dest = downloads_dir / (dest_name or Path(src).name)
            shutil.copy2(src, dest)
            return {"success": True, "extracted": str(dest)}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def get_env(self, name: str, _="") -> Dict[str, Any]:
        import os
        return {"success": True, "extracted": os.getenv(name, "")}

    def set_env(self, name: str, value: str) -> Dict[str, Any]:
        import os
        os.environ[name] = value
        return {"success": True}
