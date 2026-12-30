"""Track whose setup, cleanup or background work would be blocked by a wait."""

from __future__ import annotations

import asyncio
import contextvars
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .errors import CordisError
from .scope import _current_context

if TYPE_CHECKING:
    from .context import Context
    from .effects import Effect
    from .fiber import Fiber


@dataclass(eq=False, slots=True)
class Work:
    owner: Fiber
    effect: Effect | None = None
    background: bool = False
    active: bool = True


_stack: contextvars.ContextVar[tuple[Work, ...]] = contextvars.ContextVar(
    "deepseek_cordis_work", default=()
)


@contextmanager
def executing(ctx: Context, effect: Effect | None = None) -> Iterator[None]:
    """A copied context must not keep a finished callback on the execution path."""
    work = Work(ctx.fiber, effect)
    token = _stack.set((*_stack.get(), work))
    try:
        with ctx.scope():
            yield
    finally:
        # asyncio.create_task copies the stack, but shares the individual entries.
        work.active = False
        _stack.reset(token)


def detached(ctx: Context, task: Work | None = None) -> contextvars.Context:
    """Preserve application context variables, not the requester's lifecycle stack."""
    context = contextvars.copy_context()
    context.run(_current_context.set, ctx)
    stack: tuple[Work, ...] = ()
    if task is not None:
        parents = (work for work in _stack.get() if work.active and work.background)
        stack = (*parents, task)
    context.run(_stack.set, stack)
    return context


def in_effect(effect: Effect) -> bool:
    return any(work.active and work.effect is effect for work in _stack.get())


def _blockers(callers: tuple[Work, ...]) -> Iterator[tuple[Fiber, Fiber | None]]:
    """Yield each blocked fiber and the task owner whose unload would block it, if any."""
    pending = [(work.owner, work.owner if work.background else None) for work in callers]
    seen: set[tuple[Fiber, Fiber | None]] = set()
    while pending:
        fiber, task_owner = pending.pop()
        if (fiber, task_owner) in seen:
            continue
        seen.add((fiber, task_owner))
        yield fiber, task_owner
        # Parents and committed providers must drain this fiber. Other plugins
        # can also be waiting explicitly, e.g. two siblings disposing one another.
        if fiber.parent.fiber is not fiber:
            pending.append((fiber.parent.fiber, task_owner))
        if fiber._store is not None:
            pending.extend((binding.fiber, task_owner) for binding in fiber._store.values())
        for waiters in fiber._waiters:
            for work in waiters:
                if work.active:
                    pending.append((work.owner, work.owner if work.background else task_owner))


async def join(task: asyncio.Task[None], targets: set[Fiber], *, withdrawal: bool = False) -> None:
    """Shield a public wait, refusing cycles without interrupting the requested work."""
    callers = tuple(work for work in _stack.get() if work.active)
    if task.done() or not callers or not targets:
        await asyncio.shield(task)
        return
    watch: set[Fiber] = set()
    for target, owner in _blockers(callers):
        if target not in targets:
            continue
        if withdrawal:
            raise CordisError("REENTRANT_AWAIT", "cannot await withdrawal of a required service")
        if owner is None:
            raise CordisError("REENTRANT_AWAIT", "cannot await own or ancestor lifecycle work")
        # A background task may wait for activation. If either end begins
        # unloading, the wait would keep that very task alive forever.
        watch.update((target, owner))
    for target in targets:
        target._waiters.append(callers)
    try:
        if watch:
            await _wait_until_abort(task, watch)
        await asyncio.shield(task)
    finally:
        for target in targets:
            target._waiters.remove(callers)


async def _wait_until_abort(task: asyncio.Task[None], watch: set[Fiber]) -> None:
    aborted = asyncio.get_running_loop().create_future()

    def wake() -> None:
        if not aborted.done():
            aborted.set_result(None)

    signals = [fiber.signal for fiber in watch]
    for signal in signals:
        signal.add_callback(wake)
    try:
        await asyncio.wait((task, aborted), return_when=asyncio.FIRST_COMPLETED)
    finally:
        for signal in signals:
            signal.remove_callback(wake)
        aborted.cancel()
    if not task.done():
        raise CordisError("REENTRANT_AWAIT", "cannot await unloading that waits for this task")
