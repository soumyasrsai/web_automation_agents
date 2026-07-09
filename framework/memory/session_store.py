"""Session store: persists AgentState to Redis for crash-resumable execution."""
from __future__ import annotations
import json
import asyncio
from typing import Optional, Dict, Any
from datetime import datetime, timedelta


class SessionStore:
    """
    Stores serialised AgentState snapshots in Redis so that a crashed
    worker can resume from the last checkpoint rather than starting over.

    Falls back gracefully to an in-memory dict when Redis is unavailable.
    """

    def __init__(self, redis_url: str = "redis://localhost:6379/0", ttl_hours: int = 24):
        self.redis_url = redis_url
        self.ttl = int(timedelta(hours=ttl_hours).total_seconds())
        self._redis = None
        self._memory: Dict[str, str] = {}  # fallback store

    async def _get_redis(self):
        if self._redis is not None:
            return self._redis
        try:
            import redis.asyncio as aioredis
            self._redis = aioredis.from_url(self.redis_url, decode_responses=True)
            await self._redis.ping()
        except Exception:
            self._redis = None  # use memory fallback
        return self._redis

    async def save(self, session_id: str, state: Dict[str, Any]) -> None:
        key = f"agentui:session:{session_id}"
        payload = json.dumps(state, default=str)
        r = await self._get_redis()
        if r:
            await r.setex(key, self.ttl, payload)
        else:
            self._memory[key] = payload

    async def load(self, session_id: str) -> Optional[Dict[str, Any]]:
        key = f"agentui:session:{session_id}"
        r = await self._get_redis()
        if r:
            raw = await r.get(key)
        else:
            raw = self._memory.get(key)
        if raw:
            return json.loads(raw)
        return None

    async def delete(self, session_id: str) -> None:
        key = f"agentui:session:{session_id}"
        r = await self._get_redis()
        if r:
            await r.delete(key)
        else:
            self._memory.pop(key, None)

    async def list_active(self) -> list:
        r = await self._get_redis()
        if r:
            keys = await r.keys("agentui:session:*")
            return [k.replace("agentui:session:", "") for k in keys]
        return list(self._memory.keys())

    async def save_checkpoint(self, task_id: str, step_index: int, state: Dict[str, Any]) -> None:
        """Save a mid-run checkpoint (overwritten each step — not a history)."""
        key = f"agentui:checkpoint:{task_id}"
        payload = json.dumps({"step_index": step_index, "state": state, "ts": datetime.utcnow().isoformat()},
                             default=str)
        r = await self._get_redis()
        if r:
            await r.setex(key, self.ttl, payload)
        else:
            self._memory[key] = payload

    async def load_checkpoint(self, task_id: str) -> Optional[Dict[str, Any]]:
        key = f"agentui:checkpoint:{task_id}"
        r = await self._get_redis()
        raw = (await r.get(key)) if r else self._memory.get(key)
        return json.loads(raw) if raw else None
