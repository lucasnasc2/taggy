"""
Background execution and scheduler services.

Provides:
  - FlaskAppContextExecutor: a ThreadPoolExecutor subclass that auto-wraps
    submitted functions in a Flask application context, preventing
    "Working outside of application context" errors in background threads.
  - background_executor: a module-level FlaskAppContextExecutor for general
    async tasks
  - start_scheduler(): create and start the APScheduler with the tagging job
  - stop_scheduler(): gracefully stop the APScheduler
  - shutdown(): shut down both executor and scheduler
  - get_scheduler(): return the scheduler instance for introspection
"""

import functools
import concurrent.futures
import logging
from flask import current_app
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.executors.pool import ThreadPoolExecutor as APSThreadPoolExecutor


# ----------------------------------------------------------------------
# Flask-aware ThreadPoolExecutor
# ----------------------------------------------------------------------
class FlaskAppContextExecutor(concurrent.futures.ThreadPoolExecutor):
    """ThreadPoolExecutor that automatically wraps submitted callables in a
    Flask application context.

    When a function is submitted from within a Flask request or application
    context, the executor captures the real app object and ensures the
    background thread runs inside ``app.app_context()``.  If no Flask
    context is active at submission time, the function is submitted as-is
    (e.g. for scheduler-triggered tasks that already manage their own
    context).
    """

    def submit(self, fn, /, *args, **kwargs):
        try:
            app = current_app._get_current_object()
        except RuntimeError:
            # Not inside a Flask context – submit as-is
            return super().submit(fn, *args, **kwargs)

        @functools.wraps(fn)
        def wrapper(*a, **kw):
            with app.app_context():
                return fn(*a, **kw)

        return super().submit(wrapper, *args, **kwargs)


# ----------------------------------------------------------------------
# ThreadPoolExecutor for general background tasks
# ----------------------------------------------------------------------
background_executor = FlaskAppContextExecutor(
    max_workers=10, thread_name_prefix="bg"
)


# ----------------------------------------------------------------------
# APScheduler instance (created by start_scheduler)
# ----------------------------------------------------------------------
_scheduler = None


def start_scheduler(job_func, interval_hours):
    """Create and start the APScheduler, registering the tagging job.

    Args:
        job_func: The callable to run on the schedule (e.g. run_tagging_task).
        interval_hours: Interval in hours between job runs.
    """
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        logging.warning("Scheduler already running, skipping start_scheduler()")
        return

    executor = APSThreadPoolExecutor(max_workers=5)
    _scheduler = BackgroundScheduler(executor=executor)
    _scheduler.add_job(
        job_func, "interval", hours=interval_hours, id="tagging_job"
    )
    _scheduler.start()
    logging.info(
        f"Scheduler started with {interval_hours}h interval"
    )


def stop_scheduler(wait=True, timeout=10):
    """Stop the APScheduler gracefully.

    Args:
        wait: If True, wait for running jobs to finish.
        timeout: Max seconds to wait for running jobs.
    """
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        logging.info("Shutting down scheduler...")
        _scheduler.shutdown(wait=wait, timeout=timeout)
        _scheduler = None
        logging.info("Scheduler shut down complete")


def shutdown():
    """Shutdown both the executor and the scheduler."""
    logging.info("Shutting down background tasks...")
    stop_scheduler(wait=True, timeout=10)
    logging.info("Shutting down executor...")
    background_executor.shutdown(wait=True, timeout=30)
    logging.info("Background tasks shut down complete")


def get_scheduler():
    """Return the scheduler instance (may be None if not started)."""
    return _scheduler
