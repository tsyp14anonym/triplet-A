"""CPU work off the event loop (plan step S1.4): the solvers, embedding and Qdrant's blocking client run on one worker thread, so a solve
at its 200 ms limit no longer holds up a pushed emergency call. Inputs are read from the store on the loop; the thread only computes."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Any, TypeVar

from brain import clock

T = TypeVar("T")
_pool: ThreadPoolExecutor | None = None


async def off_loop(fn: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
    if clock.current().deterministic:
        return fn(*args, **kwargs)  # nothing else may run meanwhile, so a repeatable run keeps one order of events
    global _pool
    if _pool is None:
        # One worker: an embedded Qdrant is not safe to call from two threads, and the GIL would serialise most of the work anyway.
        _pool = ThreadPoolExecutor(1, thread_name_prefix="brain-cpu")
    return await asyncio.get_running_loop().run_in_executor(_pool, partial(fn, *args, **kwargs))
