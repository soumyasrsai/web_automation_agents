"""Custom exception hierarchy for the AgentUI framework."""
from __future__ import annotations
from typing import Optional, Dict, Any


class AgentUIError(Exception):
    """Base exception for all framework errors."""

    def __init__(self, message: str, context: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.context = context or {}


class ElementNotFoundError(AgentUIError):
    """Raised when no detection layer can locate the target element."""

    def __init__(self, target: str, app: str = "", layers_tried: int = 0):
        super().__init__(
            f"Element '{target}' not found in '{app}' after {layers_tried} detection layers",
            {"target": target, "app": app, "layers_tried": layers_tried},
        )
        self.target = target
        self.app = app
        self.layers_tried = layers_tried


class ElementInteractionError(AgentUIError):
    """Raised when an element is found but an action on it fails."""

    def __init__(self, target: str, action: str, reason: str = ""):
        super().__init__(
            f"Action '{action}' on element '{target}' failed: {reason}",
            {"target": target, "action": action, "reason": reason},
        )


class AppConnectionError(AgentUIError):
    """Raised when a connection to an application cannot be established."""


class AppNotFoundError(AgentUIError):
    """Raised when the target application is not running or not found."""


class SelfHealingExhaustedError(AgentUIError):
    """Raised after all 7 self-healing stages fail — triggers human escalation."""

    def __init__(self, target: str, stages_tried: int = 7):
        super().__init__(
            f"Self-healing exhausted ({stages_tried} stages) for '{target}'",
            {"target": target, "stages_tried": stages_tried},
        )
        self.target = target


class HumanEscalationRequired(AgentUIError):
    """Signals that human-in-the-loop intervention is required."""

    def __init__(self, reason: str, task_id: str = "", screenshot_path: str = ""):
        super().__init__(
            f"Human review required: {reason}",
            {"reason": reason, "task_id": task_id, "screenshot_path": screenshot_path},
        )
        self.reason = reason
        self.task_id = task_id
        self.screenshot_path = screenshot_path


class PlanningError(AgentUIError):
    """Raised when the LLM planner cannot generate a valid step sequence."""


class VerificationError(AgentUIError):
    """Raised when post-action screenshot verification indicates the action failed."""

    def __init__(self, action: str, expected: str = "", actual: str = ""):
        super().__init__(
            f"Verification failed for action '{action}'. Expected: {expected}",
            {"action": action, "expected": expected, "actual": actual},
        )


class SAPConnectionError(AgentUIError):
    """Raised when the SAP GUI scripting interface is unavailable."""


class SAPSessionError(AgentUIError):
    """Raised when a SAP session operation fails."""


class DatabaseError(AgentUIError):
    """Raised for database operation failures."""


class CredentialNotFoundError(AgentUIError):
    """Raised when a required credential is not found in the vault."""

    def __init__(self, credential_name: str):
        super().__init__(f"Credential '{credential_name}' not found in vault")
        self.credential_name = credential_name


class ConfigurationError(AgentUIError):
    """Raised for invalid or missing configuration."""


class WorkerPoolExhaustedError(AgentUIError):
    """Raised when no workers are available in the pool."""


class TaskTimeoutError(AgentUIError):
    """Raised when a task exceeds its time limit."""

    def __init__(self, task_id: str, timeout_seconds: int):
        super().__init__(
            f"Task '{task_id}' timed out after {timeout_seconds}s",
            {"task_id": task_id, "timeout_seconds": timeout_seconds},
        )


class CaptchaDetectedError(AgentUIError):
    """Raised when a CAPTCHA is detected and cannot be auto-solved."""


class OTPRequiredError(AgentUIError):
    """Raised when OTP/2FA is required and no source is configured."""


class VideoAnalysisError(AgentUIError):
    """Raised when video learning extraction fails."""
