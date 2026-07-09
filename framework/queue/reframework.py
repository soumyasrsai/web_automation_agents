"""REFramework: UiPath-equivalent Robotic Enterprise Framework for queue-based processing."""
from __future__ import annotations
import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Dict, List, Optional
from framework.queue.queue_manager import QueueManager, QueuedTask, Priority
from framework.utils.logger import get_logger

log = get_logger("agentui.queue.reframework")


class REState(str, Enum):
    INIT = "Init"
    GET_TRANSACTION_DATA = "GetTransactionData"
    PROCESS = "Process"
    END_PROCESS = "EndProcess"
    END = "End"


@dataclass
class TransactionItem:
    item_id: str
    data: Dict[str, Any]
    attempts: int = 0
    max_attempts: int = 3
    exception: Optional[str] = None
    output: Optional[Dict] = None
    status: str = "New"


@dataclass
class REContext:
    """Shared context passed through all REFramework phases."""
    config: Dict[str, Any] = field(default_factory=dict)
    transaction_number: int = 0
    retry_number: int = 0
    consecutive_system_exceptions: int = 0
    items_processed: int = 0
    items_succeeded: int = 0
    items_failed: int = 0
    system_exception_limit: int = 3
    current_item: Optional[TransactionItem] = None
    is_initialized: bool = False
    start_time: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class REFramework:
    """
    State machine matching UiPath REFramework phases:
      Init → GetTransactionData → Process → EndProcess → (loop) → End
    """

    def __init__(
        self,
        init_fn: Optional[Callable[[REContext], None]] = None,
        get_data_fn: Optional[Callable[[REContext], Optional[TransactionItem]]] = None,
        process_fn: Optional[Callable[[REContext, TransactionItem], Dict[str, Any]]] = None,
        cleanup_fn: Optional[Callable[[REContext], None]] = None,
        config: Optional[Dict[str, Any]] = None,
    ):
        self.init_fn = init_fn or (lambda ctx: None)
        self.get_data_fn = get_data_fn
        self.process_fn = process_fn or (lambda ctx, item: {"success": True})
        self.cleanup_fn = cleanup_fn or (lambda ctx: None)
        self.ctx = REContext(config=config or {})

    async def run(self) -> Dict[str, Any]:
        """Execute the full REFramework state machine."""
        state = REState.INIT
        while state != REState.END:
            try:
                state = await self._execute_state(state)
            except Exception as e:
                log.error("reframework_fatal", state=state, error=str(e))
                break
        return self._build_report()

    async def _execute_state(self, state: REState) -> REState:
        log.info("reframework_state", state=state.value,
                 transaction=self.ctx.transaction_number)

        if state == REState.INIT:
            return await self._state_init()
        elif state == REState.GET_TRANSACTION_DATA:
            return await self._state_get_data()
        elif state == REState.PROCESS:
            return await self._state_process()
        elif state == REState.END_PROCESS:
            return await self._state_end_process()
        elif state == REState.END:
            return REState.END
        return REState.END

    async def _state_init(self) -> REState:
        try:
            if asyncio.iscoroutinefunction(self.init_fn):
                await self.init_fn(self.ctx)
            else:
                self.init_fn(self.ctx)
            self.ctx.is_initialized = True
            log.info("reframework_initialized")
            return REState.GET_TRANSACTION_DATA
        except Exception as e:
            log.error("init_failed", error=str(e))
            self.ctx.consecutive_system_exceptions += 1
            if self.ctx.consecutive_system_exceptions >= self.ctx.system_exception_limit:
                return REState.END
            return REState.INIT

    async def _state_get_data(self) -> REState:
        if self.get_data_fn is None:
            return REState.END
        try:
            if asyncio.iscoroutinefunction(self.get_data_fn):
                item = await self.get_data_fn(self.ctx)
            else:
                item = self.get_data_fn(self.ctx)

            if item is None:
                log.info("reframework_no_more_data", processed=self.ctx.items_processed)
                return REState.END

            self.ctx.current_item = item
            self.ctx.transaction_number += 1
            self.ctx.retry_number = 0
            return REState.PROCESS
        except Exception as e:
            log.error("get_data_failed", error=str(e))
            self.ctx.consecutive_system_exceptions += 1
            if self.ctx.consecutive_system_exceptions >= self.ctx.system_exception_limit:
                return REState.END
            return REState.GET_TRANSACTION_DATA

    async def _state_process(self) -> REState:
        item = self.ctx.current_item
        if not item:
            return REState.GET_TRANSACTION_DATA
        item.attempts += 1
        try:
            if asyncio.iscoroutinefunction(self.process_fn):
                output = await self.process_fn(self.ctx, item)
            else:
                output = self.process_fn(self.ctx, item)
            item.output = output
            item.status = "Completed"
            self.ctx.items_processed += 1
            self.ctx.items_succeeded += 1
            self.ctx.consecutive_system_exceptions = 0
            log.info("transaction_success", item_id=item.item_id, attempt=item.attempts)
            return REState.END_PROCESS
        except BusinessException as e:
            item.exception = str(e)
            item.status = "BusinessException"
            self.ctx.items_processed += 1
            self.ctx.items_failed += 1
            log.warning("transaction_business_exception", item_id=item.item_id, error=str(e))
            return REState.END_PROCESS
        except SystemException as e:
            item.exception = str(e)
            log.error("transaction_system_exception", item_id=item.item_id, error=str(e))
            self.ctx.consecutive_system_exceptions += 1
            if item.attempts < item.max_attempts:
                log.info("transaction_retrying", item_id=item.item_id, attempt=item.attempts)
                return REState.INIT  # Full reinitialize on system exception
            item.status = "Failed"
            self.ctx.items_processed += 1
            self.ctx.items_failed += 1
            return REState.END_PROCESS
        except Exception as e:
            raise SystemException(str(e)) from e

    async def _state_end_process(self) -> REState:
        return REState.GET_TRANSACTION_DATA

    def _build_report(self) -> Dict[str, Any]:
        from datetime import datetime, timezone
        end_time = datetime.now(timezone.utc).isoformat()
        return {
            "transactions_processed": self.ctx.items_processed,
            "succeeded": self.ctx.items_succeeded,
            "failed": self.ctx.items_failed,
            "success_rate": round(self.ctx.items_succeeded / max(self.ctx.items_processed, 1) * 100, 1),
            "start_time": self.ctx.start_time,
            "end_time": end_time,
        }


class BusinessException(Exception):
    """Expected business rule violation — item marked as BusinessException, no retry."""


class SystemException(Exception):
    """Unexpected system error — triggers reinit + retry up to max_attempts."""


# ── Queue-backed REFramework ────────────────────────────────────────────────

class QueueREFramework(REFramework):
    """REFramework that reads TransactionItems directly from QueueManager."""

    def __init__(self, queue_manager: QueueManager, process_fn: Callable,
                 worker_id: str = "ref-worker", **kwargs):
        self.queue_manager = queue_manager
        self.worker_id = worker_id

        async def get_data_fn(ctx: REContext) -> Optional[TransactionItem]:
            task = await queue_manager.dequeue(worker_id)
            if not task:
                return None
            return TransactionItem(item_id=task.task_id, data={
                "goal": task.goal,
                "app_type": task.app_type,
                "input_data": task.input_data,
                "task": task,
            })

        async def process_with_callback(ctx: REContext, item: TransactionItem) -> Dict:
            result = await process_fn(ctx, item)
            await queue_manager.complete(item.item_id, result)
            return result

        super().__init__(get_data_fn=get_data_fn, process_fn=process_with_callback, **kwargs)
