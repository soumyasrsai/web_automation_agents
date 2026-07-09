"""HealResult dataclass: records what the self-healer tried and found."""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Dict, Optional


@dataclass
class HealResult:
    stage: int                    # 1–7
    strategy: str                 # description of what was tried
    success: bool
    selector: str = ""            # winning selector/coordinate if success
    detection_layer: str = ""     # layer that finally worked
    error_message: str = ""       # what failed (if not success)
    requires_human: bool = False
    plan_update: Optional[Dict[str, Any]] = None   # stage 6: structured {action, target, value} override
    skip_validation: bool = False                  # True for results that aren't a selector/coord (e.g. plain wait)

    @property
    def escalate(self) -> bool:
        return self.stage >= 7 or self.requires_human
