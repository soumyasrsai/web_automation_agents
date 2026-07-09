"""CAPTCHA Handler: detection + 2captcha/AntiCaptcha solver integration."""
from __future__ import annotations
import base64
import time
from typing import Any, Dict, Optional
from framework.utils.logger import get_logger

log = get_logger("agentui.scenario.captcha")


class CaptchaHandler:
    """Detects and solves CAPTCHAs using cloud solver services."""

    def __init__(self, api_key: str = "", service: str = "2captcha"):
        self.api_key = api_key
        self.service = service  # "2captcha" | "anticaptcha" | "manual"

    def detect_captcha(self, screenshot_path: str) -> Dict[str, Any]:
        """Detect CAPTCHA type from screenshot using Vision LLM."""
        try:
            from framework.vision.vision_llm import extract_data_from_screen
            result = extract_data_from_screen(screenshot_path, ["captcha_type", "captcha_site_key"])
            captcha_type = result.get("captcha_type", "none")
            if captcha_type and captcha_type.lower() not in ("none", "null", ""):
                log.warning("captcha_detected", type=captcha_type)
                return {"detected": True, "type": captcha_type, "site_key": result.get("captcha_site_key", "")}
            # Text-based detection
            keywords = ["captcha", "recaptcha", "hcaptcha", "verify you're human",
                        "i'm not a robot", "prove you are human", "security check"]
            from framework.vision.vision_llm import plan_next_action
            import base64
            return {"detected": False}
        except Exception as e:
            return {"detected": False, "error": str(e)}

    def solve_image_captcha(self, image_path: str) -> Dict[str, Any]:
        """Solve image CAPTCHA by sending to 2captcha."""
        if not self.api_key:
            return {"success": False, "error": "No CAPTCHA solver API key configured"}
        try:
            import requests
            with open(image_path, "rb") as f:
                img_b64 = base64.b64encode(f.read()).decode()
            if self.service == "2captcha":
                return self._solve_2captcha_image(img_b64)
            elif self.service == "anticaptcha":
                return self._solve_anticaptcha_image(img_b64)
            return {"success": False, "error": f"Unknown service: {self.service}"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def solve_recaptcha_v2(self, site_key: str, page_url: str) -> Dict[str, Any]:
        """Solve reCAPTCHA v2 via token-based solver."""
        if not self.api_key:
            return {"success": False, "error": "No solver API key"}
        try:
            if self.service == "2captcha":
                return self._solve_2captcha_recaptcha(site_key, page_url)
            return {"success": False, "error": f"Service {self.service} not supported for reCAPTCHA"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def solve_hcaptcha(self, site_key: str, page_url: str) -> Dict[str, Any]:
        if not self.api_key:
            return {"success": False, "error": "No solver API key"}
        try:
            import requests
            resp = requests.post("https://2captcha.com/in.php", data={
                "key": self.api_key, "method": "hcaptcha",
                "sitekey": site_key, "pageurl": page_url, "json": 1,
            }).json()
            if resp.get("status") != 1:
                return {"success": False, "error": resp.get("request")}
            task_id = resp["request"]
            return self._poll_2captcha(task_id)
        except Exception as e:
            return {"success": False, "error": str(e)}

    def _solve_2captcha_image(self, img_b64: str) -> Dict[str, Any]:
        import requests
        resp = requests.post("https://2captcha.com/in.php", data={
            "key": self.api_key, "method": "base64",
            "body": img_b64, "json": 1,
        }).json()
        if resp.get("status") != 1:
            return {"success": False, "error": resp.get("request")}
        return self._poll_2captcha(resp["request"])

    def _solve_2captcha_recaptcha(self, site_key: str, page_url: str) -> Dict[str, Any]:
        import requests
        resp = requests.post("https://2captcha.com/in.php", data={
            "key": self.api_key, "method": "userrecaptcha",
            "googlekey": site_key, "pageurl": page_url, "json": 1,
        }).json()
        if resp.get("status") != 1:
            return {"success": False, "error": resp.get("request")}
        return self._poll_2captcha(resp["request"])

    def _poll_2captcha(self, task_id: str, max_wait: int = 120) -> Dict[str, Any]:
        import requests
        deadline = time.time() + max_wait
        while time.time() < deadline:
            time.sleep(5)
            resp = requests.get(f"https://2captcha.com/res.php?key={self.api_key}&action=get&id={task_id}&json=1").json()
            if resp.get("status") == 1:
                return {"success": True, "extracted": resp["request"]}
            if resp.get("request") != "CAPCHA_NOT_READY":
                return {"success": False, "error": resp.get("request")}
        return {"success": False, "error": "CAPTCHA solve timeout"}

    def _solve_anticaptcha_image(self, img_b64: str) -> Dict[str, Any]:
        import requests
        payload = {
            "clientKey": self.api_key,
            "task": {"type": "ImageToTextTask", "body": img_b64},
        }
        resp = requests.post("https://api.anti-captcha.com/createTask", json=payload).json()
        task_id = resp.get("taskId")
        if not task_id:
            return {"success": False, "error": resp.get("errorDescription")}
        deadline = time.time() + 120
        while time.time() < deadline:
            time.sleep(5)
            result = requests.post("https://api.anti-captcha.com/getTaskResult",
                                   json={"clientKey": self.api_key, "taskId": task_id}).json()
            if result.get("status") == "ready":
                return {"success": True, "extracted": result["solution"]["text"]}
        return {"success": False, "error": "AntiCaptcha timeout"}
