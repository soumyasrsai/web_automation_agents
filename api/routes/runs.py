"""Bot run history REST API."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

router = APIRouter()


@router.get("")
async def list_runs(limit: int = 50, offset: int = 0, status: str = ""):
    from framework.output.run_store import RunStore
    runs = RunStore.list_all(limit=limit, offset=offset, status=status or None)
    stats = RunStore.stats()
    return {"runs": runs, "total": len(runs), "stats": stats}


@router.get("/stats")
async def run_stats():
    from framework.output.run_store import RunStore
    return RunStore.stats()


@router.get("/{run_id}")
async def get_run(run_id: str):
    from framework.output.run_store import RunStore
    run = RunStore.get(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    return run


@router.get("/{run_id}/screenshots")
async def list_screenshots(run_id: str):
    from framework.output.run_store import BASE_DIR, RunStore
    if not RunStore.get(run_id):
        raise HTTPException(status_code=404, detail="Run not found")
    screenshots_dir = BASE_DIR / run_id / "screenshots"
    if not screenshots_dir.exists():
        return {"screenshots": []}
    files = sorted(screenshots_dir.glob("*.png"), key=lambda p: p.name)
    return {
        "screenshots": [
            {
                "name": f.name,
                "url": f"/output/runs/{run_id}/screenshots/{f.name}",
                "size_kb": round(f.stat().st_size / 1024, 1),
            }
            for f in files
        ]
    }


@router.get("/{run_id}/logs")
async def get_run_logs(run_id: str, limit: int = 2000, after_seq: int = 0):
    from framework.output.run_store import RunStore
    if not RunStore.get(run_id):
        raise HTTPException(status_code=404, detail="Run not found")
    logs = RunStore.get_logs(run_id, limit=limit, after_seq=after_seq)
    return {"logs": logs}


@router.get("/{run_id}/workflow")
async def get_run_workflow(run_id: str):
    from framework.output.run_store import BASE_DIR, RunStore
    import json
    if not RunStore.get(run_id):
        raise HTTPException(status_code=404, detail="Run not found")
    wf_path = BASE_DIR / run_id / "workflow.json"
    if not wf_path.exists():
        raise HTTPException(status_code=404, detail="Workflow file not saved")
    return json.loads(wf_path.read_text(encoding="utf-8"))


@router.delete("")
async def delete_runs(status: str = ""):
    """Delete all runs, or only runs matching a specific status ('failed', 'running', 'success')."""
    from framework.output.run_store import RunStore
    runs = RunStore.list_all(limit=10000, status=status or None)
    deleted = 0
    for run in runs:
        if RunStore.delete(run["id"]):
            deleted += 1
    return {"success": True, "deleted": deleted}


@router.delete("/{run_id}")
async def delete_run(run_id: str):
    from framework.output.run_store import RunStore
    if not RunStore.delete(run_id):
        raise HTTPException(status_code=404, detail="Run not found")
    return {"success": True}
