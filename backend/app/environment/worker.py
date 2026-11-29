"""Asynchronous background transaction worker."""

import asyncio
import logging

from app.config import settings
from app.database.audit import record_event
from app.environment.processor import process_job
from app.environment.queue import claim_next_job

logger = logging.getLogger(__name__)


class TransactionWorker:
    """Manage the lifecycle of the background job processor."""

    def __init__(self) -> None:
        self._task: asyncio.Task[None] | None = None

    @property
    def is_running(self) -> bool:
        """Return whether the worker task is active."""
        return self._task is not None and not self._task.done()

    async def start(self) -> None:
        """Start background transaction processing."""
        if self.is_running:
            return

        await record_event(
            "worker_started",
            {
                "interval_seconds": settings.worker_interval_seconds,
                "lease_seconds": settings.job_lease_seconds,
            },
        )

        self._task = asyncio.create_task(
            self._run(), name="reconcilai-transaction-worker"
        )
        logger.info("Transaction worker started")

    async def stop(self) -> None:
        """Cancel the background worker and await termination."""
        task = self._task

        if task is None:
            return

        task.cancel()

        try:
            await task
        except asyncio.CancelledError:
            pass
        finally:
            self._task = None

        await record_event("worker_stopped", {})
        logger.info("Transaction worker stopped")

    async def run_once(self) -> bool:
        """Claim and process at most one queued job."""
        lease = await claim_next_job()

        if lease is None:
            return False

        return await process_job(lease)

    async def _run(self) -> None:
        """Continuously process queued business transactions."""
        while True:
            try:
                await self.run_once()

            except asyncio.CancelledError:
                raise

            except Exception:
                logger.exception("Transaction processing failed")

                try:
                    await record_event(
                        "worker_error",
                        {
                            "message": "Transaction processing failed",
                        },
                    )
                except Exception:
                    logger.exception("Unable to persist worker error")

            await asyncio.sleep(settings.worker_interval_seconds)


worker = TransactionWorker()
