"""Microsoft 365 Agent: Teams, Outlook, OneDrive, Calendar via Graph API."""
from __future__ import annotations
import json
from typing import Any, Dict, List, Optional
from framework.utils.logger import get_logger

log = get_logger("agentui.agent.m365")

GRAPH_BASE = "https://graph.microsoft.com/v1.0"


class M365Agent:
    def __init__(self, config: Optional[Dict] = None):
        self.config = config or {}
        self._token: Optional[str] = None

    def execute(self, action: str, target: str, value: str = "") -> Dict[str, Any]:
        dispatch = {
            # Teams
            "teams_send_message":   self.teams_send_message,
            "teams_list_channels":  self.teams_list_channels,
            "teams_create_channel": self.teams_create_channel,
            "teams_get_messages":   self.teams_get_messages,
            # Outlook
            "outlook_send":         self.outlook_send_email,
            "outlook_read":         self.outlook_read_emails,
            "outlook_reply":        self.outlook_reply,
            "outlook_move":         self.outlook_move_email,
            "outlook_flag":         self.outlook_flag_email,
            # Calendar
            "calendar_get_events":  self.calendar_get_events,
            "calendar_create":      self.calendar_create_event,
            "calendar_delete":      self.calendar_delete_event,
            "calendar_update":      self.calendar_update_event,
            # OneDrive
            "onedrive_upload":      self.onedrive_upload,
            "onedrive_download":    self.onedrive_download,
            "onedrive_list":        self.onedrive_list,
            "onedrive_delete":      self.onedrive_delete,
            # Users
            "get_user":             self.get_user,
            "list_users":           self.list_users,
        }
        handler = dispatch.get(action)
        if handler:
            return handler(target, value)
        return {"success": False, "error": f"Unknown M365 action: {action}"}

    # ── Teams ──────────────────────────────────────────────────────────────────

    def teams_send_message(self, channel_ref: str, message: str) -> Dict[str, Any]:
        """channel_ref: 'team_id/channel_id'"""
        try:
            team_id, channel_id = channel_ref.split("/", 1)
            payload = {"body": {"content": message}}
            resp = self._post(f"{GRAPH_BASE}/teams/{team_id}/channels/{channel_id}/messages", payload)
            return {"success": resp.get("id") is not None, "extracted": resp.get("id")}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def teams_list_channels(self, team_id: str, _="") -> Dict[str, Any]:
        try:
            data = self._get(f"{GRAPH_BASE}/teams/{team_id}/channels")
            channels = [{"id": c["id"], "name": c["displayName"]} for c in data.get("value", [])]
            return {"success": True, "extracted": channels}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def teams_create_channel(self, team_id: str, channel_name: str) -> Dict[str, Any]:
        try:
            payload = {"displayName": channel_name, "membershipType": "standard"}
            resp = self._post(f"{GRAPH_BASE}/teams/{team_id}/channels", payload)
            return {"success": resp.get("id") is not None, "extracted": resp}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def teams_get_messages(self, channel_ref: str, _="") -> Dict[str, Any]:
        try:
            team_id, channel_id = channel_ref.split("/", 1)
            data = self._get(f"{GRAPH_BASE}/teams/{team_id}/channels/{channel_id}/messages")
            messages = [{"id": m["id"], "from": m.get("from", {}).get("user", {}).get("displayName"),
                         "content": m.get("body", {}).get("content"), "created": m.get("createdDateTime")}
                        for m in data.get("value", [])]
            return {"success": True, "extracted": messages}
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ── Outlook ────────────────────────────────────────────────────────────────

    def outlook_send_email(self, to: str, subject_body: str = "") -> Dict[str, Any]:
        try:
            parts = subject_body.split("|", 1)
            subject = parts[0].strip()
            body = parts[1].strip() if len(parts) > 1 else ""
            user = self.config.get("user_id", "me")
            payload = {
                "message": {
                    "subject": subject,
                    "body": {"contentType": "HTML" if "<" in body else "Text", "content": body},
                    "toRecipients": [{"emailAddress": {"address": addr.strip()}} for addr in to.split(",")],
                },
                "saveToSentItems": "true",
            }
            self._post(f"{GRAPH_BASE}/users/{user}/sendMail", payload)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def outlook_read_emails(self, folder: str = "inbox", filters: str = "") -> Dict[str, Any]:
        try:
            user = self.config.get("user_id", "me")
            url = f"{GRAPH_BASE}/users/{user}/mailFolders/{folder}/messages?$top=50&$orderby=receivedDateTime desc"
            if filters:
                url += f"&$filter={filters}"
            data = self._get(url)
            msgs = [{"id": m["id"], "subject": m.get("subject"), "from": m.get("from", {}).get("emailAddress", {}).get("address"),
                     "received": m.get("receivedDateTime"), "is_read": m.get("isRead"),
                     "body": m.get("bodyPreview", "")} for m in data.get("value", [])]
            return {"success": True, "extracted": msgs}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": []}

    def outlook_reply(self, message_id: str, reply_body: str) -> Dict[str, Any]:
        try:
            user = self.config.get("user_id", "me")
            payload = {"comment": reply_body}
            self._post(f"{GRAPH_BASE}/users/{user}/messages/{message_id}/reply", payload)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def outlook_move_email(self, message_id: str, destination_folder: str) -> Dict[str, Any]:
        try:
            user = self.config.get("user_id", "me")
            payload = {"destinationId": destination_folder}
            resp = self._post(f"{GRAPH_BASE}/users/{user}/messages/{message_id}/move", payload)
            return {"success": resp.get("id") is not None}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def outlook_flag_email(self, message_id: str, flag_status: str = "flagged") -> Dict[str, Any]:
        try:
            user = self.config.get("user_id", "me")
            payload = {"flag": {"flagStatus": flag_status}}
            self._patch(f"{GRAPH_BASE}/users/{user}/messages/{message_id}", payload)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ── Calendar ───────────────────────────────────────────────────────────────

    def calendar_get_events(self, date_range: str = "", _="") -> Dict[str, Any]:
        try:
            user = self.config.get("user_id", "me")
            url = f"{GRAPH_BASE}/users/{user}/calendar/events?$top=50&$orderby=start/dateTime"
            if date_range:
                start, end = date_range.split("/")
                url += f"&$filter=start/dateTime ge '{start}' and end/dateTime le '{end}'"
            data = self._get(url)
            events = [{"id": e["id"], "subject": e.get("subject"), "start": e.get("start", {}).get("dateTime"),
                       "end": e.get("end", {}).get("dateTime"), "location": e.get("location", {}).get("displayName")}
                      for e in data.get("value", [])]
            return {"success": True, "extracted": events}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def calendar_create_event(self, title: str, details_json: str = "") -> Dict[str, Any]:
        try:
            user = self.config.get("user_id", "me")
            details = json.loads(details_json) if details_json else {}
            payload = {
                "subject": title,
                "start": {"dateTime": details.get("start", ""), "timeZone": details.get("timezone", "UTC")},
                "end": {"dateTime": details.get("end", ""), "timeZone": details.get("timezone", "UTC")},
                "body": {"content": details.get("body", ""), "contentType": "HTML"},
                "attendees": [{"emailAddress": {"address": a}, "type": "required"}
                              for a in details.get("attendees", [])],
            }
            resp = self._post(f"{GRAPH_BASE}/users/{user}/calendar/events", payload)
            return {"success": resp.get("id") is not None, "extracted": resp.get("id")}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def calendar_delete_event(self, event_id: str, _="") -> Dict[str, Any]:
        try:
            user = self.config.get("user_id", "me")
            self._delete(f"{GRAPH_BASE}/users/{user}/calendar/events/{event_id}")
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def calendar_update_event(self, event_id: str, updates_json: str = "") -> Dict[str, Any]:
        try:
            user = self.config.get("user_id", "me")
            updates = json.loads(updates_json) if updates_json else {}
            self._patch(f"{GRAPH_BASE}/users/{user}/calendar/events/{event_id}", updates)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ── OneDrive ───────────────────────────────────────────────────────────────

    def onedrive_upload(self, local_path: str, remote_path: str = "") -> Dict[str, Any]:
        try:
            from pathlib import Path
            user = self.config.get("user_id", "me")
            remote = remote_path or Path(local_path).name
            with open(local_path, "rb") as f:
                content = f.read()
            headers = {**self._headers(), "Content-Type": "application/octet-stream"}
            import requests
            resp = requests.put(
                f"{GRAPH_BASE}/users/{user}/drive/root:/{remote}:/content",
                data=content, headers=headers, timeout=60
            )
            return {"success": resp.status_code in (200, 201), "extracted": resp.json()}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def onedrive_download(self, remote_path: str, local_path: str = "") -> Dict[str, Any]:
        try:
            from pathlib import Path
            import requests
            user = self.config.get("user_id", "me")
            meta = self._get(f"{GRAPH_BASE}/users/{user}/drive/root:/{remote_path}")
            url = meta.get("@microsoft.graph.downloadUrl", "")
            save_path = local_path or Path(remote_path).name
            resp = requests.get(url, timeout=60)
            Path(save_path).write_bytes(resp.content)
            return {"success": True, "extracted": save_path}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def onedrive_list(self, folder_path: str = "", _="") -> Dict[str, Any]:
        try:
            user = self.config.get("user_id", "me")
            if folder_path:
                url = f"{GRAPH_BASE}/users/{user}/drive/root:/{folder_path}:/children"
            else:
                url = f"{GRAPH_BASE}/users/{user}/drive/root/children"
            data = self._get(url)
            items = [{"name": i["name"], "size": i.get("size"), "type": "folder" if "folder" in i else "file"}
                     for i in data.get("value", [])]
            return {"success": True, "extracted": items}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def onedrive_delete(self, remote_path: str, _="") -> Dict[str, Any]:
        try:
            user = self.config.get("user_id", "me")
            self._delete(f"{GRAPH_BASE}/users/{user}/drive/root:/{remote_path}")
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ── Users ──────────────────────────────────────────────────────────────────

    def get_user(self, user_id: str = "me", _="") -> Dict[str, Any]:
        try:
            data = self._get(f"{GRAPH_BASE}/users/{user_id}")
            return {"success": True, "extracted": data}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def list_users(self, filter_expr: str = "", _="") -> Dict[str, Any]:
        try:
            url = f"{GRAPH_BASE}/users"
            if filter_expr:
                url += f"?$filter={filter_expr}"
            data = self._get(url)
            return {"success": True, "extracted": data.get("value", [])}
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ── Internal ───────────────────────────────────────────────────────────────

    def _ensure_token(self) -> str:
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

    def _delete(self, url: str) -> None:
        import requests
        requests.delete(url, headers=self._headers(), timeout=30).raise_for_status()
