"""
The scoring worker: one background thread, one episode at a time.

Several concurrent uploads would otherwise fire a dozen Claude calls at once on a
single-machine internal tool, so jobs queue instead of racing. Keeping it to one
thread also keeps every write to the SQLite file on a single writer.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Final

log: Final = logging.getLogger("devscope.worker")

_executor: Final = ThreadPoolExecutor(max_workers=1, thread_name_prefix="devscope-scoring")


def _report(future: Future) -> None:
    """A job is expected to handle its own failures; log anything that still escapes."""
    err = future.exception()
    if err is not None:
        log.exception("A scoring job raised past its own error handling.", exc_info=err)


def enqueue(job: Callable[[], None]) -> Future:
    future = _executor.submit(job)
    future.add_done_callback(_report)
    return future


def shutdown(*, wait: bool = False) -> None:
    _executor.shutdown(wait=wait, cancel_futures=True)
