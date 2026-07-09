"""OTP Handler: extract one-time passwords from email, SMS, TOTP authenticator."""
from __future__ import annotations
import re
import time
from typing import Any, Dict, Optional
from framework.utils.logger import get_logger

log = get_logger("agentui.scenario.otp")

OTP_PATTERNS = [
    r"\b(\d{6})\b",
    r"\b(\d{4})\b",
    r"code[:\s]+([A-Z0-9]{4,8})",
    r"OTP[:\s]+([0-9]{4,8})",
    r"verification code[:\s]+([0-9A-Z]{4,8})",
    r"one.time.password[:\s]+([0-9A-Z]{4,8})",
    r"passcode[:\s]+([0-9A-Z]{4,8})",
]


class OTPHandler:
    def __init__(self, config: Optional[Dict] = None):
        self.config = config or {}

    def get_otp(self, source: str = "email", timeout: int = 60) -> Dict[str, Any]:
        """Get OTP from email/SMS/TOTP, waiting up to timeout seconds."""
        if source == "email":
            return self._get_from_email(timeout)
        elif source == "totp":
            return self._get_from_totp()
        elif source == "sms":
            return self._get_from_sms(timeout)
        elif source == "screen":
            return self._get_from_screen()
        return {"success": False, "error": f"Unknown OTP source: {source}"}

    def _get_from_email(self, timeout: int) -> Dict[str, Any]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                from framework.agents.email_agent import EmailAgent
                agent = EmailAgent(self.config)
                result = agent.get_otp_from_email()
                if result.get("success") and result.get("extracted"):
                    log.info("otp_found_email", otp="***")
                    return result
            except Exception as e:
                log.debug("otp_email_attempt_failed", error=str(e))
            time.sleep(5)
        return {"success": False, "error": "OTP not found in email within timeout"}

    def _get_from_totp(self) -> Dict[str, Any]:
        """Generate TOTP using pyotp + secret key."""
        try:
            import pyotp
            secret = self.config.get("totp_secret", "")
            if not secret:
                return {"success": False, "error": "totp_secret not configured"}
            totp = pyotp.TOTP(secret)
            code = totp.now()
            log.info("otp_generated_totp")
            return {"success": True, "extracted": code}
        except ImportError:
            return {"success": False, "error": "Install pyotp: pip install pyotp"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def _get_from_sms(self, timeout: int) -> Dict[str, Any]:
        """Poll for SMS via Twilio API or webhook."""
        try:
            from twilio.rest import Client
            account_sid = self.config.get("twilio_account_sid", "")
            auth_token = self.config.get("twilio_auth_token", "")
            to_number = self.config.get("sms_to_number", "")
            if not all([account_sid, auth_token, to_number]):
                return {"success": False, "error": "Twilio config missing"}
            client = Client(account_sid, auth_token)
            deadline = time.time() + timeout
            while time.time() < deadline:
                messages = client.messages.list(to=to_number, limit=5)
                for msg in messages:
                    for pattern in OTP_PATTERNS:
                        match = re.search(pattern, msg.body, re.IGNORECASE)
                        if match:
                            return {"success": True, "extracted": match.group(1)}
                time.sleep(5)
            return {"success": False, "error": "OTP not found in SMS within timeout"}
        except ImportError:
            return {"success": False, "error": "Install twilio: pip install twilio"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def _get_from_screen(self) -> Dict[str, Any]:
        """OCR the current screen to find an OTP."""
        try:
            import pytesseract
            from PIL import ImageGrab
            screenshot = ImageGrab.grab()
            text = pytesseract.image_to_string(screenshot)
            for pattern in OTP_PATTERNS:
                match = re.search(pattern, text, re.IGNORECASE)
                if match:
                    return {"success": True, "extracted": match.group(1)}
            return {"success": False, "error": "No OTP found on screen"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def extract_otp_from_text(self, text: str) -> Optional[str]:
        """Extract OTP from arbitrary text using regex cascade."""
        for pattern in OTP_PATTERNS:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                return match.group(1)
        return None
