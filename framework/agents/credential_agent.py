"""Credential Agent: enterprise secret management (Vault, Azure KV, keyring, env)."""
from __future__ import annotations
import os
from typing import Any, Dict, Optional
from framework.utils.logger import get_logger
from framework.utils.security import SecureString

log = get_logger("agentui.agent.credential")


class CredentialAgent:
    """Unified credential facade — delegates to the CredentialVault."""

    def __init__(self, vault_config: Optional[Dict] = None):
        self.vault_config = vault_config or {}
        self._vault = None

    def execute(self, action: str, target: str, value: str = "") -> Dict[str, Any]:
        dispatch = {
            "get":          self.get_credential,
            "set":          self.set_credential,
            "delete":       self.delete_credential,
            "list":         self.list_credentials,
            "rotate":       self.rotate_credential,
            "validate":     self.validate_credential,
            "get_username": self.get_username,
            "get_password": self.get_password,
            "get_token":    self.get_token,
            "get_key":      self.get_api_key,
        }
        handler = dispatch.get(action)
        if handler:
            return handler(target, value)
        return {"success": False, "error": f"Unknown credential action: {action}"}

    def get_credential(self, name: str, field: str = "") -> Dict[str, Any]:
        try:
            vault = self._get_vault()
            secret = vault.get(name)
            if not secret:
                return {"success": False, "error": f"Credential '{name}' not found", "extracted": None}
            if field:
                if isinstance(secret, dict):
                    return {"success": True, "extracted": secret.get(field)}
                return {"success": True, "extracted": secret if field in ("password", "value", "secret") else None}
            return {"success": True, "extracted": secret}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": None}

    def get_username(self, credential_name: str, _="") -> Dict[str, Any]:
        result = self.get_credential(credential_name)
        val = result.get("extracted")
        if isinstance(val, dict):
            username = val.get("username") or val.get("user") or val.get("login") or val.get("email")
            return {"success": bool(username), "extracted": username}
        return result

    def get_password(self, credential_name: str, _="") -> Dict[str, Any]:
        result = self.get_credential(credential_name)
        val = result.get("extracted")
        if isinstance(val, dict):
            password = val.get("password") or val.get("secret") or val.get("pass")
            return {"success": bool(password), "extracted": password}
        return result

    def get_token(self, credential_name: str, _="") -> Dict[str, Any]:
        result = self.get_credential(credential_name)
        val = result.get("extracted")
        if isinstance(val, dict):
            token = val.get("token") or val.get("access_token") or val.get("api_token")
            return {"success": bool(token), "extracted": token}
        return result

    def get_api_key(self, credential_name: str, _="") -> Dict[str, Any]:
        result = self.get_credential(credential_name)
        val = result.get("extracted")
        if isinstance(val, dict):
            key = val.get("api_key") or val.get("key") or val.get("apikey")
            return {"success": bool(key), "extracted": key}
        return result

    def set_credential(self, name: str, value_json: str = "") -> Dict[str, Any]:
        try:
            import json
            value = json.loads(value_json) if value_json.startswith("{") else value_json
            vault = self._get_vault()
            vault.set(name, value)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def delete_credential(self, name: str, _="") -> Dict[str, Any]:
        try:
            vault = self._get_vault()
            vault.delete(name)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def list_credentials(self, prefix: str = "", _="") -> Dict[str, Any]:
        try:
            vault = self._get_vault()
            names = vault.list(prefix)
            return {"success": True, "extracted": names}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": []}

    def rotate_credential(self, name: str, new_value: str = "") -> Dict[str, Any]:
        """Update a credential to a new value, archiving the old one."""
        try:
            old = self.get_credential(name).get("extracted")
            self.set_credential(f"{name}_previous", str(old) if old else "")
            self.set_credential(name, new_value)
            log.info(f"Credential '{name}' rotated")
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def validate_credential(self, name: str, _="") -> Dict[str, Any]:
        """Check that a credential exists and is non-empty."""
        result = self.get_credential(name)
        val = result.get("extracted")
        valid = bool(val) and val != "None"
        return {"success": valid, "extracted": valid, "error": None if valid else f"Credential '{name}' missing or empty"}

    def _get_vault(self):
        if self._vault is None:
            from framework.utils.security import CredentialVault
            self._vault = CredentialVault(self.vault_config)
        return self._vault
