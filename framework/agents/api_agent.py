"""API Agent: REST, SOAP, GraphQL, OAuth2, webhook management."""
from __future__ import annotations
import json
import time
from typing import Any, Dict, List, Optional
from framework.utils.logger import get_logger

log = get_logger("agentui.agent.api")


class APIAgent:
    def __init__(self, base_url: str = "", headers: Optional[Dict] = None, timeout: int = 30):
        self.base_url = base_url.rstrip("/")
        self.default_headers = headers or {}
        self.timeout = timeout
        self._session = None
        self._token: Optional[str] = None

    def execute(self, action: str, target: str, value: str = "") -> Dict[str, Any]:
        dispatch = {
            "get":          self.get,
            "post":         self.post,
            "put":          self.put,
            "patch":        self.patch,
            "delete":       self.delete,
            "soap":         self.soap_call,
            "graphql":      self.graphql,
            "auth_oauth2":  self.auth_oauth2,
            "auth_basic":   self.auth_basic,
            "auth_bearer":  self.set_bearer,
            "poll":         self.poll_until,
            "upload":       self.upload_file,
            "download":     self.download_file,
            "set_header":   self.set_header,
            "webhook_send": self.send_webhook,
        }
        handler = dispatch.get(action)
        if handler:
            return handler(target, value)
        return {"success": False, "error": f"Unknown API action: {action}"}

    @staticmethod
    def _parse_body(raw) -> Any:
        # executor.py's "$ref:varname" dispatch syntax hands bulk data
        # through as a live dict/list (e.g. a batch of records to POST) —
        # only fall back to json.loads for the plain-string case.
        if isinstance(raw, (dict, list)):
            return raw
        return json.loads(raw) if raw else {}

    def get(self, path: str, params="") -> Dict[str, Any]:
        try:
            import requests
            param_dict = self._parse_body(params) if (isinstance(params, (dict, list)) or
                                                        (isinstance(params, str) and params.startswith("{"))) else {}
            resp = self._session_get().get(
                self._url(path), params=param_dict,
                headers=self.default_headers, timeout=self.timeout
            )
            return self._parse_response(resp)
        except Exception as e:
            return {"success": False, "error": str(e)}

    def post(self, path: str, body="") -> Dict[str, Any]:
        try:
            import requests
            payload = self._parse_body(body)
            resp = self._session_get().post(
                self._url(path), json=payload,
                headers=self.default_headers, timeout=self.timeout
            )
            return self._parse_response(resp)
        except Exception as e:
            return {"success": False, "error": str(e)}

    def put(self, path: str, body="") -> Dict[str, Any]:
        try:
            payload = self._parse_body(body)
            resp = self._session_get().put(
                self._url(path), json=payload,
                headers=self.default_headers, timeout=self.timeout
            )
            return self._parse_response(resp)
        except Exception as e:
            return {"success": False, "error": str(e)}

    def patch(self, path: str, body="") -> Dict[str, Any]:
        try:
            payload = self._parse_body(body)
            resp = self._session_get().patch(
                self._url(path), json=payload,
                headers=self.default_headers, timeout=self.timeout
            )
            return self._parse_response(resp)
        except Exception as e:
            return {"success": False, "error": str(e)}

    def delete(self, path: str, _="") -> Dict[str, Any]:
        try:
            resp = self._session_get().delete(
                self._url(path), headers=self.default_headers, timeout=self.timeout
            )
            return self._parse_response(resp)
        except Exception as e:
            return {"success": False, "error": str(e)}

    def soap_call(self, endpoint: str, soap_body: str = "") -> Dict[str, Any]:
        """SOAP/XML web service call."""
        try:
            import requests
            headers = {**self.default_headers, "Content-Type": "text/xml; charset=utf-8"}
            resp = requests.post(self._url(endpoint), data=soap_body, headers=headers, timeout=self.timeout)
            return {"success": resp.status_code < 400, "extracted": resp.text, "status_code": resp.status_code}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def graphql(self, query: str, variables: str = "") -> Dict[str, Any]:
        """Execute a GraphQL query/mutation."""
        try:
            payload = {"query": query}
            if variables:
                payload["variables"] = json.loads(variables)
            return self.post("/graphql", json.dumps(payload))
        except Exception as e:
            return {"success": False, "error": str(e)}

    def auth_oauth2(self, token_url: str, credentials: str = "") -> Dict[str, Any]:
        """OAuth2 client_credentials flow."""
        try:
            import requests
            creds = json.loads(credentials)
            resp = requests.post(token_url, data={
                "grant_type": "client_credentials",
                "client_id": creds.get("client_id", ""),
                "client_secret": creds.get("client_secret", ""),
                "scope": creds.get("scope", ""),
            }, timeout=self.timeout)
            data = resp.json()
            token = data.get("access_token", "")
            self._token = token
            self.default_headers["Authorization"] = f"Bearer {token}"
            return {"success": bool(token), "extracted": token}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def auth_basic(self, username: str, password: str = "") -> Dict[str, Any]:
        import base64
        encoded = base64.b64encode(f"{username}:{password}".encode()).decode()
        self.default_headers["Authorization"] = f"Basic {encoded}"
        return {"success": True}

    def set_bearer(self, token: str, _="") -> Dict[str, Any]:
        self._token = token
        self.default_headers["Authorization"] = f"Bearer {token}"
        return {"success": True}

    def set_header(self, name: str, value: str) -> Dict[str, Any]:
        self.default_headers[name] = value
        return {"success": True}

    def poll_until(self, path: str, condition: str = "") -> Dict[str, Any]:
        """Poll a GET endpoint until a JSON condition is met (max 60s)."""
        deadline = time.time() + 60
        key, expected = condition.split("=", 1) if "=" in condition else ("status", "completed")
        while time.time() < deadline:
            result = self.get(path)
            if result.get("success"):
                data = result.get("extracted", {})
                if isinstance(data, dict) and str(data.get(key)) == expected:
                    return {"success": True, "extracted": data}
            time.sleep(2)
        return {"success": False, "error": f"Condition '{condition}' not met within 60s"}

    def upload_file(self, path: str, file_path: str = "") -> Dict[str, Any]:
        try:
            import requests
            with open(file_path, "rb") as f:
                resp = requests.post(
                    self._url(path),
                    files={"file": f},
                    headers={k: v for k, v in self.default_headers.items() if k != "Content-Type"},
                    timeout=self.timeout * 3,
                )
            return self._parse_response(resp)
        except Exception as e:
            return {"success": False, "error": str(e)}

    def download_file(self, path: str, save_path: str = "download") -> Dict[str, Any]:
        try:
            import requests
            resp = requests.get(self._url(path), headers=self.default_headers, timeout=self.timeout * 3, stream=True)
            with open(save_path, "wb") as f:
                for chunk in resp.iter_content(chunk_size=8192):
                    f.write(chunk)
            return {"success": True, "extracted": save_path}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def send_webhook(self, url: str, payload="") -> Dict[str, Any]:
        try:
            import requests
            data = self._parse_body(payload)
            resp = requests.post(url, json=data, timeout=self.timeout)
            return {"success": resp.status_code < 400}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def _url(self, path: str) -> str:
        if path.startswith("http"):
            return path
        return f"{self.base_url}/{path.lstrip('/')}"

    def _session_get(self):
        if self._session is None:
            import requests
            self._session = requests.Session()
        return self._session

    @staticmethod
    def _parse_response(resp) -> Dict[str, Any]:
        ct = resp.headers.get("Content-Type", "")
        try:
            data = resp.json() if "application/json" in ct else resp.text
        except Exception:
            data = resp.text
        return {
            "success": resp.status_code < 400,
            "status_code": resp.status_code,
            "extracted": data,
            "headers": dict(resp.headers),
        }
