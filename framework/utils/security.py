"""Security utilities: credential vaulting, PII redaction, SecureString."""
from __future__ import annotations
import re
import os
from typing import Optional, Tuple
from dataclasses import dataclass


# ── PII redaction patterns ────────────────────────────────────────────────────

_PII_PATTERNS = [
    (re.compile(r"\b(?:\d[ -]*?){13,16}\b"), "****-CARD-REDACTED"),           # credit cards
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "***-**-REDACTED"),                # US SSN
    (re.compile(r"\b[A-Z]{2}\d{6}[A-Z]\b"), "PASSPORT-REDACTED"),             # UK passport
    (re.compile(r"(?i)password\s*[=:]\s*\S+"), "password=REDACTED"),          # password= in text
    (re.compile(r"(?i)Bearer\s+[A-Za-z0-9\-._~+/]+=*"), "Bearer REDACTED"),   # bearer tokens
    (re.compile(r"(?i)api[_-]?key\s*[=:]\s*\S+"), "api_key=REDACTED"),        # API keys
]


def redact_pii(text: str) -> str:
    """Replace PII patterns in a string with safe placeholders."""
    for pattern, replacement in _PII_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


# ── SecureString ──────────────────────────────────────────────────────────────

class SecureString:
    """
    In-memory password holder.  Wiped after use.
    Never converts to str implicitly — must call .reveal() explicitly.
    """

    def __init__(self, value: str):
        self._chars = list(value)

    def reveal(self) -> str:
        return "".join(self._chars)

    def wipe(self) -> None:
        for i in range(len(self._chars)):
            self._chars[i] = "\x00"
        self._chars.clear()

    def __str__(self) -> str:
        return "***SECURE***"

    def __repr__(self) -> str:
        return "SecureString(***)"

    def __del__(self) -> None:
        self.wipe()


# ── Credential vault ──────────────────────────────────────────────────────────

@dataclass
class Credential:
    username: str
    password: SecureString
    extra: dict = None

    def __post_init__(self):
        if self.extra is None:
            self.extra = {}


class CredentialVault:
    """
    Abstraction over multiple credential backends.

    Backends:
        env      - read from environment variables (dev/test only)
        keyring  - OS keychain (Windows Credential Manager)
        hashicorp- HashiCorp Vault (production)
        azure    - Azure Key Vault (production)
    """

    def __init__(self, vault_type: str = "env", vault_url: str = "", vault_token: str = ""):
        self.vault_type = vault_type
        self.vault_url = vault_url
        self.vault_token = vault_token

    def get(self, name: str) -> Credential:
        if self.vault_type == "env":
            return self._from_env(name)
        elif self.vault_type == "keyring":
            return self._from_keyring(name)
        elif self.vault_type == "hashicorp":
            return self._from_hashicorp(name)
        elif self.vault_type == "azure":
            return self._from_azure(name)
        raise ValueError(f"Unknown vault type: {self.vault_type}")

    # ── Backends ──────────────────────────────────────────────────────────

    def _from_env(self, name: str) -> Credential:
        prefix = name.upper().replace("-", "_").replace(" ", "_")
        user = os.getenv(f"{prefix}_USERNAME", "")
        pwd = os.getenv(f"{prefix}_PASSWORD", "")
        if not pwd:
            raise RuntimeError(f"Credential '{name}' not found in environment (looked for {prefix}_PASSWORD)")
        return Credential(username=user, password=SecureString(pwd))

    def _from_keyring(self, name: str) -> Credential:
        try:
            import keyring
            entry = keyring.get_credential(name, None)
            if entry is None:
                raise RuntimeError(f"Credential '{name}' not found in OS keychain")
            return Credential(username=entry.username or "", password=SecureString(entry.password))
        except ImportError:
            raise ImportError("Install 'keyring' to use OS keychain vault: pip install keyring")

    def _from_hashicorp(self, name: str) -> Credential:
        try:
            import hvac
            client = hvac.Client(url=self.vault_url, token=self.vault_token)
            secret = client.secrets.kv.v2.read_secret_version(path=name)
            data = secret["data"]["data"]
            return Credential(
                username=data.get("username", ""),
                password=SecureString(data.get("password", "")),
                extra={k: v for k, v in data.items() if k not in ("username", "password")},
            )
        except ImportError:
            raise ImportError("Install 'hvac' to use HashiCorp Vault: pip install hvac")

    def _from_azure(self, name: str) -> Credential:
        try:
            from azure.keyvault.secrets import SecretClient
            from azure.identity import DefaultAzureCredential
            client = SecretClient(vault_url=self.vault_url, credential=DefaultAzureCredential())
            secret = client.get_secret(name)
            # convention: secret value is "username:password"
            parts = (secret.value or ":").split(":", 1)
            return Credential(username=parts[0], password=SecureString(parts[1] if len(parts) > 1 else ""))
        except ImportError:
            raise ImportError(
                "Install azure SDK: pip install azure-keyvault-secrets azure-identity"
            )

    def store(self, name: str, username: str, password: str) -> None:
        """Store a credential (dev/keyring only)."""
        if self.vault_type == "env":
            prefix = name.upper().replace("-", "_")
            os.environ[f"{prefix}_USERNAME"] = username
            os.environ[f"{prefix}_PASSWORD"] = password
        elif self.vault_type == "keyring":
            import keyring
            keyring.set_password(name, username, password)
        else:
            raise NotImplementedError(f"store() not implemented for vault type '{self.vault_type}'")


# ── Screenshot sanitiser ──────────────────────────────────────────────────────

def sanitize_screenshot(image_path: str) -> str:
    """
    Blur or black-out PII regions in a screenshot before storing/logging.
    Returns the path to the sanitized image (may be the same file).
    Requires Pillow + pytesseract — gracefully skips if unavailable.
    """
    try:
        from PIL import Image, ImageFilter, ImageDraw
        import pytesseract

        img = Image.open(image_path)
        draw = ImageDraw.Draw(img)
        data = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)

        for i, text in enumerate(data["text"]):
            if not text.strip():
                continue
            if re.search(r"\b(?:\d[ -]*?){12,}\b", text):   # potential card number
                x, y, w, h = data["left"][i], data["top"][i], data["width"][i], data["height"][i]
                draw.rectangle([x, y, x + w, y + h], fill="black")

        sanitized_path = image_path.replace(".", "_sanitized.", 1)
        img.save(sanitized_path)
        return sanitized_path

    except Exception:
        return image_path   # return original on any error
