"""SharePoint Agent: Office365 SharePoint via Microsoft Graph API."""
from __future__ import annotations
import json
from pathlib import Path
from typing import Any, Dict, List, Optional
from framework.utils.logger import get_logger

log = get_logger("agentui.agent.sharepoint")

GRAPH_BASE = "https://graph.microsoft.com/v1.0"


class SharePointAgent:
    def __init__(self, config: Optional[Dict] = None):
        self.config = config or {}
        self._token: Optional[str] = None
        self._session = None

    def execute(self, action: str, target: str, value: str = "") -> Dict[str, Any]:
        dispatch = {
            "upload":           self.upload_file,
            "download":         self.download_file,
            "list":             self.list_files,
            "delete":           self.delete_file,
            "create_folder":    self.create_folder,
            "read_list":        self.read_list_items,
            "create_list_item": self.create_list_item,
            "update_list_item": self.update_list_item,
            "delete_list_item": self.delete_list_item,
            "get_site":         self.get_site,
            "search":           self.search_files,
            "share":            self.share_file,
            "get_permissions":  self.get_permissions,
            "check_out":        self.check_out,
            "check_in":         self.check_in,
        }
        handler = dispatch.get(action)
        if handler:
            return handler(target, value)
        return {"success": False, "error": f"Unknown SharePoint action: {action}"}

    def upload_file(self, local_path: str, remote_path: str = "") -> Dict[str, Any]:
        try:
            site_id = self._site_id()
            file_name = Path(local_path).name if not remote_path else Path(remote_path).name
            drive_path = remote_path or file_name
            with open(local_path, "rb") as f:
                content = f.read()
            resp = self._put(
                f"{GRAPH_BASE}/sites/{site_id}/drive/root:/{drive_path}:/content",
                data=content, content_type="application/octet-stream"
            )
            return {"success": resp.get("id") is not None, "extracted": resp}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def download_file(self, remote_path: str, local_path: str = "") -> Dict[str, Any]:
        try:
            site_id = self._site_id()
            meta = self._get(f"{GRAPH_BASE}/sites/{site_id}/drive/root:/{remote_path}")
            download_url = meta.get("@microsoft.graph.downloadUrl", "")
            if not download_url:
                return {"success": False, "error": "No download URL in response"}
            import requests
            resp = requests.get(download_url, timeout=60)
            save_path = local_path or Path(remote_path).name
            Path(save_path).write_bytes(resp.content)
            return {"success": True, "extracted": save_path}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def list_files(self, folder_path: str = "", _="") -> Dict[str, Any]:
        try:
            site_id = self._site_id()
            if folder_path:
                url = f"{GRAPH_BASE}/sites/{site_id}/drive/root:/{folder_path}:/children"
            else:
                url = f"{GRAPH_BASE}/sites/{site_id}/drive/root/children"
            data = self._get(url)
            items = [{"name": i["name"], "size": i.get("size"), "type": "folder" if "folder" in i else "file"}
                     for i in data.get("value", [])]
            return {"success": True, "extracted": items}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": []}

    def delete_file(self, remote_path: str, _="") -> Dict[str, Any]:
        try:
            site_id = self._site_id()
            self._delete(f"{GRAPH_BASE}/sites/{site_id}/drive/root:/{remote_path}")
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def create_folder(self, parent_path: str, folder_name: str) -> Dict[str, Any]:
        try:
            site_id = self._site_id()
            payload = {"name": folder_name, "folder": {}, "@microsoft.graph.conflictBehavior": "rename"}
            if parent_path:
                url = f"{GRAPH_BASE}/sites/{site_id}/drive/root:/{parent_path}:/children"
            else:
                url = f"{GRAPH_BASE}/sites/{site_id}/drive/root/children"
            resp = self._post(url, payload)
            return {"success": resp.get("id") is not None, "extracted": resp}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def read_list_items(self, list_name: str, filter_expr: str = "") -> Dict[str, Any]:
        try:
            site_id = self._site_id()
            url = f"{GRAPH_BASE}/sites/{site_id}/lists/{list_name}/items?expand=fields"
            if filter_expr:
                url += f"&$filter={filter_expr}"
            data = self._get(url)
            items = [item.get("fields", {}) for item in data.get("value", [])]
            return {"success": True, "extracted": items}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": []}

    def create_list_item(self, list_name: str, fields_json: str = "") -> Dict[str, Any]:
        try:
            site_id = self._site_id()
            fields = json.loads(fields_json) if fields_json else {}
            payload = {"fields": fields}
            resp = self._post(f"{GRAPH_BASE}/sites/{site_id}/lists/{list_name}/items", payload)
            return {"success": resp.get("id") is not None, "extracted": resp}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def update_list_item(self, item_ref: str, fields_json: str = "") -> Dict[str, Any]:
        """item_ref: 'list_name/item_id'"""
        try:
            site_id = self._site_id()
            list_name, item_id = item_ref.split("/", 1)
            fields = json.loads(fields_json) if fields_json else {}
            self._patch(f"{GRAPH_BASE}/sites/{site_id}/lists/{list_name}/items/{item_id}/fields", fields)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def delete_list_item(self, item_ref: str, _="") -> Dict[str, Any]:
        """item_ref: 'list_name/item_id'"""
        try:
            site_id = self._site_id()
            list_name, item_id = item_ref.split("/", 1)
            self._delete(f"{GRAPH_BASE}/sites/{site_id}/lists/{list_name}/items/{item_id}")
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def get_site(self, _="", __="") -> Dict[str, Any]:
        try:
            site_url = self.config.get("site_url", "")
            hostname = site_url.split("/")[2] if "/" in site_url else site_url
            site_path = "/".join(site_url.split("/")[3:]) if "/" in site_url else ""
            resp = self._get(f"{GRAPH_BASE}/sites/{hostname}:/{site_path}")
            return {"success": True, "extracted": resp}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def search_files(self, query: str, _="") -> Dict[str, Any]:
        try:
            site_id = self._site_id()
            url = f"{GRAPH_BASE}/sites/{site_id}/drive/root/search(q='{query}')"
            data = self._get(url)
            return {"success": True, "extracted": data.get("value", [])}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": []}

    def share_file(self, remote_path: str, share_type: str = "view") -> Dict[str, Any]:
        try:
            site_id = self._site_id()
            meta = self._get(f"{GRAPH_BASE}/sites/{site_id}/drive/root:/{remote_path}")
            item_id = meta.get("id", "")
            payload = {"type": share_type, "scope": "organization"}
            resp = self._post(f"{GRAPH_BASE}/sites/{site_id}/drive/items/{item_id}/createLink", payload)
            return {"success": True, "extracted": resp.get("link", {}).get("webUrl", "")}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def get_permissions(self, remote_path: str, _="") -> Dict[str, Any]:
        try:
            site_id = self._site_id()
            meta = self._get(f"{GRAPH_BASE}/sites/{site_id}/drive/root:/{remote_path}")
            item_id = meta.get("id", "")
            resp = self._get(f"{GRAPH_BASE}/sites/{site_id}/drive/items/{item_id}/permissions")
            return {"success": True, "extracted": resp.get("value", [])}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def check_out(self, remote_path: str, _="") -> Dict[str, Any]:
        try:
            site_id = self._site_id()
            meta = self._get(f"{GRAPH_BASE}/sites/{site_id}/drive/root:/{remote_path}")
            item_id = meta.get("id", "")
            self._post(f"{GRAPH_BASE}/sites/{site_id}/drive/items/{item_id}/checkout", {})
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def check_in(self, remote_path: str, comment: str = "") -> Dict[str, Any]:
        try:
            site_id = self._site_id()
            meta = self._get(f"{GRAPH_BASE}/sites/{site_id}/drive/root:/{remote_path}")
            item_id = meta.get("id", "")
            self._post(f"{GRAPH_BASE}/sites/{site_id}/drive/items/{item_id}/checkin",
                       {"comment": comment, "checkInAs": "published"})
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def _site_id(self) -> str:
        site_url = self.config.get("site_url", "")
        if "sharepoint.com" in site_url:
            parts = site_url.split("/")
            hostname = parts[2]
            site_path = "/".join(parts[3:])
            return f"{hostname}:/{site_path}"
        return self.config.get("site_id", "root")

    def _ensure_token(self):
        if not self._token:
            import requests
            cfg = self.config
            resp = requests.post(
                f"https://login.microsoftonline.com/{cfg.get('tenant_id', '')}/oauth2/v2.0/token",
                data={
                    "client_id": cfg.get("client_id", ""),
                    "client_secret": cfg.get("client_secret", ""),
                    "scope": "https://graph.microsoft.com/.default",
                    "grant_type": "client_credentials",
                },
            )
            self._token = resp.json().get("access_token", "")
        return self._token

    def _headers(self) -> Dict[str, str]:
        return {"Authorization": f"Bearer {self._ensure_token()}", "Content-Type": "application/json"}

    def _get(self, url: str) -> Dict:
        import requests
        resp = requests.get(url, headers=self._headers(), timeout=30)
        resp.raise_for_status()
        return resp.json()

    def _post(self, url: str, payload: Dict) -> Dict:
        import requests
        resp = requests.post(url, json=payload, headers=self._headers(), timeout=30)
        return resp.json() if resp.content else {}

    def _patch(self, url: str, payload: Dict) -> None:
        import requests
        requests.patch(url, json=payload, headers=self._headers(), timeout=30).raise_for_status()

    def _put(self, url: str, data: bytes, content_type: str = "application/json") -> Dict:
        import requests
        headers = {**self._headers(), "Content-Type": content_type}
        resp = requests.put(url, data=data, headers=headers, timeout=60)
        return resp.json()

    def _delete(self, url: str) -> None:
        import requests
        requests.delete(url, headers=self._headers(), timeout=30).raise_for_status()
