"""Background work that a Fiber waits for before it releases its resources."""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from ._ownership import Work


class AbortSignal:
    """Tells background work that its Fiber has started unloading.

    A signal aborts once and stays aborted. After a restart, fiber.signal is a new one.
    """

    def __init__(self) -> None:
        self._event = asyncio.Event()
        self._callbacks: list[Callable[[], object]] = []

    @property
    def aborted(self) -> bool:
        return self._event.is_set()

    async def wait(self) -> None:
        """Wait until unloading starts; return at once if it already has."""
        await self._event.wait()

    def add_callback(self, callback: Callable[[], object]) -> None:
        """Call back synchronously on abort, or immediately if already aborted.

        The callback runs inside the state change, so it must be synchronous and
        must not restart, update or dispose the Fiber. Its errors are logged.
        """
        if not callable(callback) or inspect.iscoroutinefunction(callback):
            raise TypeError("abort callback must be a synchronous callable")
        if self.aborted:
            self._call(callback)
        else:
            self._callbacks.append(callback)

    def remove_callback(self, callback: Callable[[], object]) -> None:
        """Forget one registration of a callback; unknown callbacks are ignored."""
        if callback in self._callbacks:
            self._callbacks.remove(callback)

    def _abort(self) -> None:
        if self.aborted:
            return
        self._event.set()
        callbacks, self._callbacks = self._callbacks, []
        for callback in callbacks:
            self._call(callback)

    @staticmethod
    def _call(callback: Callable[[], object]) -> None:
        try:
            result = callback()
            if inspect.isawaitable(result):
                if inspect.iscoroutine(result):
                    result.close()
                raise TypeError("abort callback must not return an awaitable")
        except (Exception, asyncio.CancelledError):
            logger.error("Abort callback failed", exc_info=True)


class _Execution:
    """The signal and running tasks of one activation."""

    def __init__(self, name: str) -> None:
        self._name = name
        self.signal = AbortSignal()
        self.tasks: set[asyncio.Task[Any]] = set()

    def track(self, task: asyncio.Task[Any], position: Work) -> None:
        self.tasks.add(task)

        def settled(done: asyncio.Task[Any]) -> None:
            position.active = False
            self.tasks.discard(done)
            if done.cancelled():
                return
            # asyncio.wait() alone does not retrieve exceptions. Awaiting the
            # public task still raises the same error after we have logged it.
            error = done.exception()
            if error is not None:
                logger.error("Fiber %s background task failed", self._name, exc_info=error)

        task.add_done_callback(settled)
