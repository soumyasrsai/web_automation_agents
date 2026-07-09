"""Email Agent: IMAP/SMTP with Gmail OAuth2, OR-filter, and attachment support."""
from __future__ import annotations
import base64
import email
import imaplib
import smtplib
import re
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any, Dict, List, Optional
from framework.utils.logger import get_logger

log = get_logger("agentui.agent.email")


class EmailAgent:
    """Enterprise email automation — covers all major providers."""

    def __init__(self, config: Dict[str, Any]):
        self.config = config

    def execute(self, action: str, target: str, value: str = "") -> Dict[str, Any]:
        dispatch = {
            "read":              self.read_emails,
            "send":              self.send_email,
            "reply":             self.reply_to,
            "forward":           self.forward,
            "move":              self.move_email,
            "delete":            self.delete_email,
            "mark_read":         self.mark_read,
            "get_otp":           self.get_otp_from_email,
            "list_folders":      self.list_folders,
            "search":            self.search_emails,
            "download_attachments": self.download_attachments,
        }
        handler = dispatch.get(action)
        if handler:
            return handler(target, value)
        return {"success": False, "error": f"Unknown email action: {action}"}

    def read_emails(self, folder: str = "INBOX", filters: str = "") -> Dict[str, Any]:
        """Read emails via IMAP. Supports OR filter syntax: 'subject:CCR OR subject:NFID'."""
        # ── OR filter: split and merge two independent calls ─────────────────
        if " OR " in (filters or "").upper():
            left, right = [p.strip() for p in filters.split(" OR ", 1)]
            r1 = self.read_emails(folder, left)
            r2 = self.read_emails(folder, right)
            e1 = r1.get("extracted", []) if r1.get("success") else []
            e2 = r2.get("extracted", []) if r2.get("success") else []
            seen: set = set()
            merged: List[Dict] = []
            for em in e1 + e2:
                uid = em.get("uid", "")
                if uid not in seen:
                    seen.add(uid)
                    merged.append(em)
            return {"success": True, "extracted": merged}

        try:
            imap = self._imap_connect()
            imap.select(f'"{folder}"' if " " in folder else folder)

            # Build IMAP SEARCH criteria from filter string
            criteria = self._build_imap_criteria(filters)

            _, message_ids = imap.search(None, criteria)
            ids = message_ids[0].split()[-50:]  # max 50

            emails: List[Dict] = []
            for mid in ids:
                _, msg_data = imap.fetch(mid, "(RFC822)")
                msg = email.message_from_bytes(msg_data[0][1])
                parsed = self._parse_message(msg, mid)
                emails.append(parsed)

            imap.close()
            imap.logout()
            return {"success": True, "extracted": emails}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": []}

    @staticmethod
    def _build_imap_criteria(filters: str) -> str:
        """Convert a human-readable filter string to an IMAP SEARCH criterion."""
        f = (filters or "").lower().strip()
        if not f:
            return "ALL"
        if f == "unread":
            return "UNSEEN"
        if f == "today":
            from datetime import date
            return f"SINCE {date.today().strftime('%d-%b-%Y')}"
        if f.startswith("subject:"):
            kw = filters.split(":", 1)[1].strip()
            return f'SUBJECT "{kw}"'
        if f.startswith("from:"):
            kw = filters.split(":", 1)[1].strip()
            return f'FROM "{kw}"'
        if f.startswith("body:"):
            kw = filters.split(":", 1)[1].strip()
            return f'BODY "{kw}"'
        # Pass raw filter through for advanced IMAP SEARCH syntax
        return filters

    def send_email(self, to: str, subject_body: str = "") -> Dict[str, Any]:
        """Send email. Format: 'Subject | Body text\nATTACHMENT:/path/to/file'"""
        parts = subject_body.split("|", 1)
        subject = parts[0].strip()
        body_raw = parts[1].strip() if len(parts) > 1 else ""

        # Parse ATTACHMENT: directives (one per line) out of the body
        attachment_paths: List[str] = []
        body_lines: List[str] = []
        for line in body_raw.split("\n"):
            stripped = line.strip()
            if stripped.upper().startswith("ATTACHMENT:"):
                attachment_paths.append(stripped[len("ATTACHMENT:"):].strip())
            else:
                body_lines.append(line)
        body = "\n".join(body_lines).strip()

        try:
            cfg = self.config
            # Use "mixed" when attachments are present, "alternative" otherwise
            msg = MIMEMultipart("mixed" if attachment_paths else "alternative")
            msg["Subject"] = subject
            msg["From"] = cfg.get("smtp_from", cfg.get("email_address", ""))
            msg["To"] = to
            msg.attach(MIMEText(body, "html" if "<" in body else "plain"))

            for file_path in attachment_paths:
                fp = Path(file_path)
                if not fp.exists():
                    log.warning(f"send_email: attachment not found: '{file_path}' — skipped")
                    continue
                part = MIMEBase("application", "octet-stream")
                part.set_payload(fp.read_bytes())
                encoders.encode_base64(part)
                part.add_header("Content-Disposition", f'attachment; filename="{fp.name}"')
                msg.attach(part)

            smtp_host = cfg.get("smtp_host", "smtp.gmail.com")
            smtp_port = int(cfg.get("smtp_port", 587))
            smtp_user = cfg.get("smtp_user", cfg.get("email_address", ""))
            smtp_pass = cfg.get("smtp_password", cfg.get("email_password", ""))

            with smtplib.SMTP(smtp_host, smtp_port) as server:
                server.ehlo()
                server.starttls()
                server.ehlo()
                server.login(smtp_user, smtp_pass)
                server.send_message(msg)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def reply_to(self, message_id: str, body: str) -> Dict[str, Any]:
        try:
            imap = self._imap_connect()
            imap.select("INBOX")
            _, msg_data = imap.fetch(message_id.encode(), "(RFC822)")
            original = email.message_from_bytes(msg_data[0][1])

            reply = MIMEMultipart()
            reply["To"] = original["From"]
            reply["Subject"] = f"Re: {original['Subject']}"
            reply["In-Reply-To"] = original["Message-ID"]
            reply.attach(MIMEText(body, "plain"))

            imap.close()
            imap.logout()
            return self.send_email(original["From"], f"{reply['Subject']}|{body}")
        except Exception as e:
            return {"success": False, "error": str(e)}

    def forward(self, message_id: str, to: str) -> Dict[str, Any]:
        return {"success": False, "error": "Forward not implemented in this version"}

    def move_email(self, uid: str, target_folder: str) -> Dict[str, Any]:
        try:
            imap = self._imap_connect()
            imap.select("INBOX")
            imap.uid("COPY", uid.encode(), target_folder)
            imap.uid("STORE", uid.encode(), "+FLAGS", "\\Deleted")
            imap.expunge()
            imap.close()
            imap.logout()
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def delete_email(self, uid: str, _="") -> Dict[str, Any]:
        try:
            imap = self._imap_connect()
            imap.select("INBOX")
            imap.uid("STORE", uid.encode(), "+FLAGS", "\\Deleted")
            imap.expunge()
            imap.close()
            imap.logout()
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def mark_read(self, uid: str, _="") -> Dict[str, Any]:
        try:
            imap = self._imap_connect()
            imap.select("INBOX")
            imap.uid("STORE", uid.encode(), "+FLAGS", "\\Seen")
            imap.close()
            imap.logout()
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def get_otp_from_email(self, _="", __="") -> Dict[str, Any]:
        """Extract OTP/verification code from the most recent email."""
        result = self.read_emails("INBOX", "unread")
        if not result.get("success"):
            return {"success": False, "extracted": None}

        emails = result.get("extracted", [])
        otp_patterns = [
            r"\b(\d{6})\b",           # 6-digit OTP
            r"\b(\d{4})\b",           # 4-digit OTP
            r"code[:\s]+([A-Z0-9]{4,8})",
            r"OTP[:\s]+([0-9]{4,8})",
            r"verification code[:\s]+([0-9A-Z]{4,8})",
        ]
        for em in emails[:5]:  # check last 5 emails
            body = em.get("body", "")
            for pattern in otp_patterns:
                match = re.search(pattern, body, re.IGNORECASE)
                if match:
                    return {"success": True, "extracted": match.group(1)}

        return {"success": False, "extracted": None, "error": "No OTP found in recent emails"}

    def list_folders(self, _="", __="") -> Dict[str, Any]:
        try:
            imap = self._imap_connect()
            folders = [f.decode().split('"/"')[-1].strip() for _, _, f in imap.list()[1]]
            imap.logout()
            return {"success": True, "extracted": folders}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": []}

    def search_emails(self, query: str, _="") -> Dict[str, Any]:
        return self.read_emails("INBOX", query)

    def download_attachments(self, uid: str, save_dir: str = ".") -> Dict[str, Any]:
        try:
            from pathlib import Path
            imap = self._imap_connect()
            imap.select("INBOX")
            _, msg_data = imap.fetch(uid.encode(), "(RFC822)")
            msg = email.message_from_bytes(msg_data[0][1])
            saved = []
            for part in msg.walk():
                if part.get_content_disposition() == "attachment":
                    filename = part.get_filename()
                    if filename:
                        path = Path(save_dir) / filename
                        path.write_bytes(part.get_payload(decode=True))
                        saved.append(str(path))
            imap.close()
            imap.logout()
            return {"success": True, "extracted": saved}
        except Exception as e:
            return {"success": False, "error": str(e), "extracted": []}

    def _imap_connect(self):
        """Connect to IMAP server.

        auth_type in config selects the authentication method:
          "plain"          — username + password / App Password (default)
          "oauth2_gmail"   — Gmail XOAUTH2 via Google service account or refresh token
          "oauth2_outlook" — Outlook/O365 XOAUTH2 via MSAL client credentials
        """
        cfg = self.config
        host = cfg.get("imap_host", "imap.gmail.com")
        port = int(cfg.get("imap_port", 993))
        user = cfg.get("email_address", cfg.get("imap_user", ""))
        auth_type = cfg.get("auth_type", "plain").lower()

        imap = imaplib.IMAP4_SSL(host, port)

        if auth_type in ("oauth2_gmail", "oauth2"):
            token = self._get_gmail_oauth2_token(user)
            auth_string = f"user={user}\x01auth=Bearer {token}\x01\x01"
            encoded = base64.b64encode(auth_string.encode())
            imap.authenticate("XOAUTH2", lambda _: encoded)

        elif auth_type == "oauth2_outlook":
            token = self._get_outlook_oauth2_token()
            auth_string = f"user={user}\x01auth=Bearer {token}\x01\x01"
            encoded = base64.b64encode(auth_string.encode())
            imap.authenticate("XOAUTH2", lambda _: encoded)

        else:
            password = cfg.get("email_password", cfg.get("imap_password", ""))
            imap.login(user, password)

        return imap

    def _get_gmail_oauth2_token(self, user: str) -> str:
        """Return a valid Gmail access token.

        Priority order (all values read from self.config — nothing hardcoded):
          1. oauth2_access_token  — pre-generated short-lived token, ready to use
          2. oauth2_service_account_json  — inline service-account key JSON string
          3. oauth2_service_account_file  — path to service-account key .json file
          4. oauth2_refresh_token + oauth2_client_id + oauth2_client_secret  — user OAuth2
        """
        import json as _json
        cfg = self.config

        # Pre-generated token (e.g. generated by a separate auth workflow step)
        if cfg.get("oauth2_access_token"):
            return cfg["oauth2_access_token"]

        try:
            from google.oauth2.service_account import Credentials
            from google.auth.transport.requests import Request as _GRequest

            scopes = ["https://mail.google.com/"]
            inline = cfg.get("oauth2_service_account_json", "")
            fpath  = cfg.get("oauth2_service_account_file", "")

            if inline:
                creds = Credentials.from_service_account_info(
                    _json.loads(inline), scopes=scopes, subject=user)
            elif fpath:
                creds = Credentials.from_service_account_file(
                    fpath, scopes=scopes, subject=user)
            else:
                # Refresh-token (user OAuth2 — Desktop/Web app credentials)
                from google.oauth2.credentials import Credentials as _UCreds
                creds = _UCreds(
                    token=None,
                    refresh_token=cfg.get("oauth2_refresh_token", ""),
                    token_uri="https://oauth2.googleapis.com/token",
                    client_id=cfg.get("oauth2_client_id", ""),
                    client_secret=cfg.get("oauth2_client_secret", ""),
                )

            creds.refresh(_GRequest())
            return creds.token

        except ImportError:
            raise RuntimeError(
                "Gmail OAuth2 requires 'google-auth' — install with: "
                "pip install google-auth google-auth-oauthlib"
            )

    def _get_outlook_oauth2_token(self) -> str:
        """Return an Outlook/O365 access token via MSAL client credentials.

        Reads from config: oauth2_tenant_id, oauth2_client_id, oauth2_client_secret.
        All values come from the workflow's input_data variables — nothing hardcoded.
        """
        cfg = self.config
        try:
            import msal
        except ImportError:
            raise RuntimeError(
                "Outlook OAuth2 requires 'msal' — install with: pip install msal"
            )

        app = msal.ConfidentialClientApplication(
            client_id=cfg.get("oauth2_client_id", ""),
            client_credential=cfg.get("oauth2_client_secret", ""),
            authority=f"https://login.microsoftonline.com/{cfg.get('oauth2_tenant_id', '')}",
        )
        result = app.acquire_token_for_client(
            scopes=["https://outlook.office365.com/.default"]
        )
        if "access_token" not in result:
            raise RuntimeError(f"MSAL token error: {result.get('error_description', result)}")
        return result["access_token"]

    @staticmethod
    def _parse_message(msg, uid) -> Dict[str, Any]:
        body = ""
        for part in msg.walk():
            ct = part.get_content_type()
            if ct == "text/plain":
                body = part.get_payload(decode=True).decode(errors="replace")
                break
            elif ct == "text/html" and not body:
                body = part.get_payload(decode=True).decode(errors="replace")
        return {
            "uid": uid.decode() if isinstance(uid, bytes) else uid,
            "subject": msg.get("Subject", ""),
            "from": msg.get("From", ""),
            "to": msg.get("To", ""),
            "date": msg.get("Date", ""),
            "body": body[:5000],
            "has_attachments": any(p.get_content_disposition() == "attachment" for p in msg.walk()),
        }
