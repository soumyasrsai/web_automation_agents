"""FastAPI application: REST API + WebSocket streaming for AgentUI Framework."""
from __future__ import annotations
import asyncio
import os
import threading
import time
import uuid
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse

from api.routes import task as task_router
from api.routes import human as human_router
from api.routes import reports as reports_router
from api.routes import workflow as workflow_router
from api.routes import runs as runs_router
from api.routes import schedules as schedules_router
from api.websocket import WebSocketManager
from framework.queue.queue_manager import QueueManager, QueuedTask, Priority
from framework.queue.worker_pool import WorkerPool
from framework.utils.config import get_config
from framework.utils.logger import configure_logging, get_logger

log = get_logger("agentui.api")
ws_manager = WebSocketManager()
queue_manager: Optional[QueueManager] = None
worker_pool: Optional[WorkerPool] = None
bot_scheduler = None  # BotScheduler; lazily imported to avoid circular deps at module load


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup / shutdown lifecycle."""
    global queue_manager, worker_pool, bot_scheduler
    configure_logging(log_file="debug.log")
    cfg = get_config()

    queue_manager = QueueManager(redis_url=cfg.redis.url)

    async def task_runner(task: QueuedTask):
        idata = task.input_data or {}
        if idata.get("execution_mode") == "workflow":
            from framework.workflow.executor import WorkflowExecutor
            executor = WorkflowExecutor(ws_broadcast=ws_manager.broadcast)
            result = await executor.run(
                workflow=idata["workflow"],
                runtime_vars=dict(idata.get("variables", {})),
                task_id=task.task_id,
            )
        else:
            from framework.orchestrator.graph import arun_task, run_task
            from framework.orchestrator.nodes.goal_parser import _detect_app_type
            from framework.output.run_store import RunStore
            from framework.browser.session import BrowserSession

            app_type = task.app_type or _detect_app_type(task.goal, {}, idata)
            run_ctx = RunStore.create(
                workflow_name=task.goal[:80] or "Goal task",
                trigger_type=idata.get("__trigger_type__", "manual"),
                pages_total=1,
            )
            run_config: dict = {
                "_step_logger": lambda level, msg, **extra: run_ctx.log(level, msg, **extra),
                "_screenshot_saver": lambda data, name: run_ctx.save_screenshot(data, name),
                "_run_dir": str(run_ctx.run_dir),
            }
            session: Optional[BrowserSession] = None

            try:
                if app_type == "browser":
                    # Goal-based tasks reach the same Playwright-dependent
                    # browser_agent dispatch the JSON-workflow path uses, but
                    # previously got no live page at all here — every
                    # navigate/click failed before any automation ran.
                    session = BrowserSession(name_hint=task.task_id[:8], run_dir=str(run_ctx.run_dir))
                    run_config.update(await session.ensure())
                    loop = asyncio.get_running_loop()
                    result = await loop.run_in_executor(
                        session.executor,
                        partial(
                            run_task,
                            goal=task.goal,
                            input_data=idata,
                            config=run_config,
                            task_id=task.task_id,
                            run_id=run_ctx.run_id,
                        ),
                    )
                else:
                    result = await arun_task(
                        goal=task.goal,
                        input_data=idata,
                        config=run_config,
                        task_id=task.task_id,
                        run_id=run_ctx.run_id,
                    )

                # Close (flushes the Playwright video to disk) BEFORE complete():
                # complete() globs run_dir for *.webm/*.mp4 to record on the
                # run's metadata, and Playwright only finalizes the video file
                # once its context/browser closes — completing first would
                # always see an empty/missing video. session.close() is
                # idempotent, so the finally block's call below is a no-op.
                if session is not None:
                    session.close()
                    session = None
                run_ctx.complete(success=result.get("status") not in ("error", "failed"))
            except Exception as exc:
                if session is not None:
                    session.close()
                    session = None
                run_ctx.fail(error=str(exc))
                raise
            finally:
                if session is not None:
                    session.close()

        await ws_manager.broadcast({"type": "task_complete", "task_id": task.task_id, "result": result})
        return result

    # ── Scheduler ──────────────────────────────────────────────────────────
    async def schedule_enqueue(workflow, variables, trigger_type="scheduled", schedule_id=None):
        vars_with_meta = dict(variables or {})
        vars_with_meta["__trigger_type__"] = trigger_type
        vars_with_meta["__schedule_id__"] = schedule_id or ""
        task = QueuedTask(
            task_id=str(uuid.uuid4()),
            goal=f"Execute workflow: {workflow.get('name', 'Unnamed')}",
            app_type="browser",
            input_data={
                "workflow": workflow,
                "variables": vars_with_meta,
                "execution_mode": "workflow",
            },
            priority=Priority.NORMAL,
        )
        return await queue_manager.enqueue(task)

    from framework.scheduler.scheduler import BotScheduler
    bot_scheduler = BotScheduler(enqueue_fn=schedule_enqueue)
    await bot_scheduler.start()

    # Recover runs left in "running" state by a previous server crash.
    # Those runs will never complete on their own, so mark them failed now.
    try:
        from framework.output.run_store import RunStore, BASE_DIR, RunContext
        for _stuck in RunStore.list_all(status="running"):
            try:
                _rc = RunContext(_stuck["id"], BASE_DIR / _stuck["id"], _stuck)
                _rc.fail("Run interrupted: server restarted before this run completed")
                log.info("recovered_stuck_run", run_id=_stuck["id"])
            except Exception as _e:
                log.warning("stuck_run_recovery_failed", run_id=_stuck.get("id"), error=str(_e))
    except Exception:
        pass

    worker_pool = WorkerPool(
        queue_manager=queue_manager,
        task_runner=task_runner,
        num_workers=cfg.worker.count,
    )
    await worker_pool.start()
    log.info("agentui_api_started", workers=cfg.worker.count)

    app.state.queue = queue_manager
    app.state.workers = worker_pool
    app.state.ws = ws_manager
    app.state.scheduler = bot_scheduler

    yield

    # An in-flight goal-based task runs synchronously inside a pinned
    # single-thread ThreadPoolExecutor (BrowserSession.executor /
    # WorkflowExecutor._browser_executor). Once that thread's work item has
    # started, concurrent.futures.Future.cancel() is a no-op, so
    # worker_pool.stop()'s task.cancel() below cannot interrupt it — the
    # awaiting gather() just blocks until the automation finishes on its
    # own. Even past that, CPython's concurrent.futures.thread module
    # registers a process-wide atexit hook that unconditionally joins every
    # thread any ThreadPoolExecutor ever spawned, so the interpreter itself
    # won't exit either. Net effect: Ctrl+C silently waits for the run to
    # finish instead of stopping it. This watchdog guarantees the process
    # actually dies within a bounded time no matter where it's stuck.
    def _force_exit_watchdog():
        time.sleep(8)
        log.warning("shutdown_watchdog_force_exit", reason="graceful shutdown exceeded 8s, likely an in-flight automation thread with no cancellation hook")
        os._exit(1)
    threading.Thread(target=_force_exit_watchdog, daemon=True).start()

    await bot_scheduler.stop()
    await worker_pool.stop()
    log.info("agentui_api_shutdown")


def create_app() -> FastAPI:
    app = FastAPI(
        title="AgentUI Framework API",
        description="Enterprise UI Automation Platform — UiPath Replacement",
        version="1.0.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(task_router.router,      prefix="/api/tasks",     tags=["Tasks"])
    app.include_router(human_router.router,     prefix="/api/human",     tags=["Human Review"])
    app.include_router(reports_router.router,   prefix="/api/reports",   tags=["Reports"])
    app.include_router(workflow_router.router,  prefix="/api/workflow",  tags=["Workflow"])
    app.include_router(runs_router.router,      prefix="/api/runs",      tags=["Bot Runs"])
    app.include_router(schedules_router.router, prefix="/api/schedules", tags=["Schedules"])

    # WebSocket endpoint for real-time log streaming
    @app.websocket("/ws/{client_id}")
    async def websocket_endpoint(websocket: WebSocket, client_id: str):
        await ws_manager.connect(websocket, client_id)
        try:
            while True:
                data = await websocket.receive_text()
                await ws_manager.handle_client_message(client_id, data)
        except WebSocketDisconnect:
            ws_manager.disconnect(client_id)

    # Health check
    @app.get("/health", tags=["System"])
    async def health():
        stats = await queue_manager.get_queue_stats() if queue_manager else {}
        pool_stats = worker_pool.get_pool_stats() if worker_pool else {}
        return {
            "status": "healthy",
            "timestamp": time.time(),
            "queue": stats,
            "workers": pool_stats,
        }

    # Serve output artifacts (run screenshots, videos) as static files
    output_dir = Path(os.path.dirname(__file__)).parent / "output"
    output_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/output", StaticFiles(directory=str(output_dir)), name="output")

    # Serve UI
    ui_dir = os.path.join(os.path.dirname(__file__), "..", "ui")
    if os.path.isdir(ui_dir):
        app.mount("/ui", StaticFiles(directory=ui_dir, html=True), name="ui")

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def root():
        return "<script>window.location='/ui/index.html'</script>"

    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("api.main:app", host="0.0.0.0", port=8000, reload=True, log_level="info")
