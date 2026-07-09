"""WebSocket Manager: broadcasts real-time logs and task updates to connected clients."""
from __future__ import annotations
import json
from typing import Any, Dict, Set
from fastapi import WebSocket
from framework.utils.logger import get_logger

log = get_logger("agentui.api.ws")


class WebSocketManager:
    def __init__(self):
        self._connections: Dict[str, WebSocket] = {}
        self._subscriptions: Dict[str, Set[str]] = {}  # client_id -> set of task_ids

    async def connect(self, websocket: WebSocket, client_id: str) -> None:
        await websocket.accept()
        self._connections[client_id] = websocket
        self._subscriptions[client_id] = set()
        log.info("ws_connected", client_id=client_id, total=len(self._connections))
        await self.send_to(client_id, {"type": "connected", "client_id": client_id})

    def disconnect(self, client_id: str) -> None:
        self._connections.pop(client_id, None)
        self._subscriptions.pop(client_id, None)
        log.info("ws_disconnected", client_id=client_id, total=len(self._connections))

    async def send_to(self, client_id: str, message: Dict[str, Any]) -> bool:
        ws = self._connections.get(client_id)
        if not ws:
            return False
        try:
            await ws.send_text(json.dumps(message, default=str))
            return True
        except Exception:
            self.disconnect(client_id)
            return False

    async def broadcast(self, message: Dict[str, Any]) -> None:
        """Send to all connected clients."""
        dead = []
        for client_id, ws in list(self._connections.items()):
            try:
                await ws.send_text(json.dumps(message, default=str))
            except Exception:
                dead.append(client_id)
        for c in dead:
            self.disconnect(c)

    async def broadcast_to_task_subscribers(self, task_id: str, message: Dict[str, Any]) -> None:
        """Send only to clients subscribed to this task_id."""
        for client_id, subscriptions in list(self._subscriptions.items()):
            if task_id in subscriptions or "*" in subscriptions:
                await self.send_to(client_id, message)

    async def handle_client_message(self, client_id: str, raw: str) -> None:
        """Handle incoming client messages (subscribe/unsubscribe requests)."""
        try:
            msg = json.loads(raw)
            action = msg.get("type")
            if action == "subscribe":
                task_id = msg.get("task_id", "*")
                self._subscriptions.setdefault(client_id, set()).add(task_id)
                await self.send_to(client_id, {"type": "subscribed", "task_id": task_id})
            elif action == "unsubscribe":
                task_id = msg.get("task_id", "*")
                self._subscriptions.get(client_id, set()).discard(task_id)
            elif action == "ping":
                await self.send_to(client_id, {"type": "pong"})
        except Exception as e:
            await self.send_to(client_id, {"type": "error", "message": str(e)})

    async def emit_log(self, task_id: str, level: str, message: str, **kwargs) -> None:
        """Emit a log line for a specific task to subscribed clients."""
        payload = {"type": "log", "task_id": task_id, "level": level,
                   "message": message, **kwargs}
        await self.broadcast_to_task_subscribers(task_id, payload)

    async def emit_step(self, task_id: str, step: int, total: int,
                        action: str, status: str, **kwargs) -> None:
        """Emit step progress for a task."""
        payload = {"type": "step", "task_id": task_id, "step": step,
                   "total": total, "action": action, "status": status, **kwargs}
        await self.broadcast_to_task_subscribers(task_id, payload)

    @property
    def connection_count(self) -> int:
        return len(self._connections)
