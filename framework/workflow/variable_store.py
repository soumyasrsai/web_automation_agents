"""Thread-safe variable store for a single workflow run."""
from __future__ import annotations
import re
from typing import Any, Dict, List, Optional


class VariableStore:
    """
    Holds all runtime variables for one workflow execution.
    Supports {var_name} substitution in strings and dicts.
    """

    def __init__(self, initial: Optional[Dict[str, Any]] = None) -> None:
        self._store: Dict[str, Any] = {}
        if initial:
            self._store.update({k: v for k, v in initial.items() if v is not None})

    # ── Primitives ─────────────────────────────────────────────────────────

    def set(self, name: str, value: Any) -> None:
        self._store[name] = value

    def get(self, name: str, default: Any = None) -> Any:
        return self._store.get(name, default)

    def update(self, data: Dict[str, Any]) -> None:
        self._store.update({k: v for k, v in data.items() if v is not None})

    def as_dict(self) -> Dict[str, Any]:
        return dict(self._store)

    # ── Substitution ───────────────────────────────────────────────────────

    def substitute(self, text: str) -> str:
        """Replace {var_name} tokens with their current values."""
        if not isinstance(text, str):
            return text

        def _replace(m: re.Match) -> str:
            key = m.group(1).strip()
            val = self._store.get(key)
            return str(val) if val is not None else m.group(0)

        return re.sub(r"\{(\w+)\}", _replace, text)

    def substitute_dict(self, d: Dict[str, Any]) -> Dict[str, Any]:
        """Recursively substitute variables in every string value of a dict."""
        result: Dict[str, Any] = {}
        for k, v in d.items():
            if isinstance(v, str):
                result[k] = self.substitute(v)
            elif isinstance(v, dict):
                result[k] = self.substitute_dict(v)
            elif isinstance(v, list):
                result[k] = [
                    self.substitute(item) if isinstance(item, str) else item
                    for item in v
                ]
            else:
                result[k] = v
        return result

    def substitute_list(self, items: List[str]) -> List[str]:
        return [self.substitute(s) for s in items]
