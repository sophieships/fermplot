"""End a worker process when one of its threads dies, so its supervisor restarts it."""

from __future__ import annotations

import logging
import os
import threading

logger = logging.getLogger(__name__)
WORKER_FATAL_EXIT_CODE = 70


def _end_process(args: threading.ExceptHookArgs) -> None:
    name = args.thread.name if args.thread is not None else "unknown"
    exception = args.exc_value
    logger.critical(
        "Thread %s died with %r; ending the worker",
        name,
        exception,
        exc_info=(args.exc_type, exception, args.exc_traceback) if exception is not None else None,
    )
    os._exit(WORKER_FATAL_EXIT_CODE)


def exit_on_thread_death() -> None:
    """Make an exception that escapes any thread end the process with exit code 70."""
    threading.excepthook = _end_process
