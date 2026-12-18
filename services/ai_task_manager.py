"""
AI Task Manager — encapsulates tracking of asynchronous AI analysis tasks.

Provides:
  - AITaskManager class with thread-safe create / update / get / cleanup
  - Singleton accessor for app-wide use
"""

import logging
import threading
import time
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


class AITaskManager:
    """Thread-safe manager for tracking AI analysis tasks in-memory."""

    def __init__(self):
        self._tasks: dict = {}
        self._lock = threading.Lock()
        self._counter = 0

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def create_task(self, task_type: str, data: dict = None) -> str:
        """Create a new AI task and return its ID."""
        with self._lock:
            self._counter += 1
            task_id = f"ai_{self._counter}_{int(time.time())}"

            task = {
                "id": task_id,
                "type": task_type,
                "status": "queued",
                "created_at": datetime.now(timezone.utc).isoformat(),
                "data": data or {},
                "result": None,
                "error": None,
                "completed_at": None,
            }

            self._tasks[task_id] = task
            logger.info(f"Created AI task {task_id} of type {task_type}")
            return task_id

    def update_task(
        self,
        task_id: str,
        status: str = None,
        result: object = None,
        error: str = None,
    ) -> bool:
        """Update an AI task's status, result, and/or error."""
        with self._lock:
            if task_id not in self._tasks:
                logger.warning(f"Attempted to update non-existent AI task {task_id}")
                return False

            task = self._tasks[task_id]
            if status:
                task["status"] = status
            if result is not None:
                task["result"] = result
            if error is not None:
                task["error"] = error

            if status in ("completed", "failed"):
                task["completed_at"] = datetime.now(timezone.utc).isoformat()
                # Keep the task list bounded (last 50)
                if len(self._tasks) > 50:
                    oldest = sorted(
                        self._tasks.items(), key=lambda x: x[1]["created_at"]
                    )[: len(self._tasks) - 50]
                    for old_id, _ in oldest:
                        del self._tasks[old_id]

            logger.info(
                f"Updated AI task {task_id} to status {status or task['status']}"
            )
            return True

    def get_task(self, task_id: str) -> dict | None:
        """Return a task dict, or None if it doesn't exist."""
        with self._lock:
            return self._tasks.get(task_id)

    def cleanup_old_tasks(self, max_age_seconds: int = 3600):
        """Remove tasks older than *max_age_seconds* (default 1 hour)."""
        cutoff = datetime.now(timezone.utc).timestamp() - max_age_seconds
        with self._lock:
            to_delete = [
                tid
                for tid, t in self._tasks.items()
                if datetime.fromisoformat(t["created_at"]).timestamp() < cutoff
            ]
            for tid in to_delete:
                del self._tasks[tid]
            if to_delete:
                logger.info(f"Cleaned up {len(to_delete)} old AI tasks")

    def start_cleanup_loop(self, interval_seconds: int = 3600):
        """Start a daemon thread that periodically calls *cleanup_old_tasks*."""
        thread = threading.Thread(
            target=self._cleanup_loop,
            args=(interval_seconds,),
            daemon=True,
        )
        thread.start()
        logger.info(
            f"AI task cleanup loop started (interval={interval_seconds}s)"
        )

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _cleanup_loop(self, interval: int):
        while True:
            time.sleep(interval)
            self.cleanup_old_tasks()


# ------------------------------------------------------------------
# Singleton
# ------------------------------------------------------------------
_manager: AITaskManager | None = None


def get_ai_task_manager() -> AITaskManager:
    """Return the application-wide AITaskManager singleton."""
    global _manager
    if _manager is None:
        _manager = AITaskManager()
    return _manager


# Convenience wrappers so callers can do:
#   from services.ai_task_manager import create_ai_task, ...
def create_ai_task(task_type: str, data: dict = None) -> str:
    return get_ai_task_manager().create_task(task_type, data)


def update_ai_task(
    task_id: str, status: str = None, result: object = None, error: str = None
) -> bool:
    return get_ai_task_manager().update_task(task_id, status, result, error)


def get_ai_task(task_id: str) -> dict | None:
    return get_ai_task_manager().get_task(task_id)


def cleanup_old_ai_tasks(max_age_seconds: int = 3600):
    return get_ai_task_manager().cleanup_old_tasks(max_age_seconds)


def start_ai_task_cleanup(interval_seconds: int = 3600):
    return get_ai_task_manager().start_cleanup_loop(interval_seconds)
