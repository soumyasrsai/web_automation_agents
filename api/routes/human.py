"""Human Review routes: HITL decision webhooks and escalation inbox."""
from __future__ import annotations
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

router = APIRouter()


class HumanDecisionRequest(BaseModel):
    action: str  # "retry" | "skip" | "stop" | "provide_selector"
    note: Optional[str] = None
    selector: Optional[str] = None
    value: Optional[str] = None


class HumanDecisionResponse(BaseModel):
    task_id: str
    decision_id: str
    accepted: bool
    message: str = ""


@router.post("/decision/{decision_id}", response_model=HumanDecisionResponse)
async def submit_human_decision(decision_id: str, req: HumanDecisionRequest, request: Request):
    """
    Called by Slack/Teams/email webhook callback after a human makes a decision.
    Stores decision in Redis so the waiting human_escalator node can pick it up.
    """
    try:
        cfg_module = request.app.state.queue
        import json
        payload = {
            "action": req.action,
            "note": req.note or "",
            "selector": req.selector or "",
            "value": req.value or "",
        }
        # Store in Redis under the decision_id key
        try:
            import aioredis
            from framework.utils.config import get_config
            cfg = get_config()
            r = await aioredis.from_url(cfg.redis.url, decode_responses=True)
            await r.set(f"hitl:{decision_id}", json.dumps(payload), ex=3600)
        except Exception:
            # Fallback: store in app state memory
            if not hasattr(request.app.state, "_hitl_decisions"):
                request.app.state._hitl_decisions = {}
            request.app.state._hitl_decisions[decision_id] = payload

        return HumanDecisionResponse(
            task_id="",
            decision_id=decision_id,
            accepted=True,
            message=f"Decision '{req.action}' recorded",
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/pending", response_model=list)
async def list_pending_escalations(request: Request):
    """List all tasks currently waiting for human review."""
    try:
        import aioredis, json
        from framework.utils.config import get_config
        cfg = get_config()
        r = await aioredis.from_url(cfg.redis.url, decode_responses=True)
        keys = await r.keys("hitl_request:*")
        escalations = []
        for key in keys:
            raw = await r.get(key)
            if raw:
                escalations.append(json.loads(raw))
        return escalations
    except Exception:
        return []


@router.get("/decision/{decision_id}", response_model=Dict[str, Any])
async def get_decision_status(decision_id: str, request: Request):
    """Poll for whether a human decision has been submitted."""
    try:
        import aioredis, json
        from framework.utils.config import get_config
        cfg = get_config()
        r = await aioredis.from_url(cfg.redis.url, decode_responses=True)
        raw = await r.get(f"hitl:{decision_id}")
        if raw:
            return {"decision_id": decision_id, "resolved": True, "decision": json.loads(raw)}
        return {"decision_id": decision_id, "resolved": False}
    except Exception:
        mem = getattr(request.app.state, "_hitl_decisions", {})
        if decision_id in mem:
            return {"decision_id": decision_id, "resolved": True, "decision": mem[decision_id]}
        return {"decision_id": decision_id, "resolved": False}
