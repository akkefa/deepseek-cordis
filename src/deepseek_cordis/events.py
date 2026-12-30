"""Fiber-owned listeners and distinct Cordis dispatch strategies."""

from __future__ import annotations

import asyncio
import inspect
from collections import deque
from collections.abc import Callable, Iterable
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .context import Context
    from .effects import Effect

Listener = Callable[..., object]
EventFilter = Callable[["Context"], bool]


def is_bailed(value: object) -> bool:
    """Every result except None stops bail and serial, including False and empty values."""
    return value is not None


def _name(name: object) -> str:
    if not isinstance(name, str) or not name:
        raise TypeError("event names must be nonempty strings")
    return name


async def _resolve(value: object) -> object:
    # JS Promises flatten listener results; Python async callbacks may return
    # another awaitable (notably a continuation) without awaiting it themselves.
    seen: set[int] = set()
    retained: list[object] = []
    while inspect.isawaitable(value):
        if id(value) in seen:
            raise ValueError("cyclic listener awaitable result")
        seen.add(id(value))
        retained.append(value)
        previous = value
        value = await value
        if value is previous:
            # deepseek-cordis Effect/Fiber intentionally settle to their own handle.
            return value
    return value


def _sync_result(value: object) -> object:
    if inspect.isawaitable(value):
        if inspect.iscoroutine(value):
            value.close()
        raise TypeError("synchronous event dispatch cannot use awaitable results")
    return value


@dataclass(eq=False)
class _Hook:
    ctx: Context
    callback: Listener
    global_: bool
    removed: bool = False  # A dispatch that already captured the listener skips it.


class Events:
    """A context-scoped facade over one root's shared listener store.

    on/once return owned Effects. Explicit filter_ selects listener contexts;
    ordinary child dispatch does not imply isolation or callback rebinding.
    """

    def __init__(self, ctx: Context) -> None:
        self._ctx = ctx
        from .config import _validate_config

        def resolve_config(fiber: Any, next_: Callable[[], object]) -> object:
            return _validate_config(fiber._validate, next_())

        def own_updates(fiber: Any, config: object, next_: Callable[[], object]) -> object:
            events: Events = fiber.ctx.events
            return events._compose(fiber._update_hooks, (fiber, config), next_)

        self._hooks: dict[str, list[_Hook]] = {
            "internal/config": [_Hook(ctx, resolve_config, False)],
            "internal/update": [_Hook(ctx, own_updates, True)],
        }

    def _view(self, ctx: Context) -> Events:
        view = Events(ctx)
        view._hooks = self._hooks
        return view

    def on(
        self, name: str, listener: Listener, *, prepend: bool = False, global_: bool = False
    ) -> Effect:
        """Register an owned listener; ``internal/update`` only sees its own Fiber's updates
        unless ``global_`` is set."""
        name = _name(name)
        if not callable(listener):
            raise TypeError("event listener must be callable")
        if not isinstance(prepend, bool) or not isinstance(global_, bool):
            raise TypeError("event options must be bool")

        def register() -> object:
            hook = _Hook(self._ctx, listener, global_)
            if name == "internal/update" and not global_:
                hooks = self._ctx.fiber._update_hooks
            else:
                hooks = self._hooks.setdefault(name, [])
            hooks.insert(0, hook) if prepend else hooks.append(hook)

            def remove() -> None:
                hook.removed = True
                hooks.remove(hook)
                if not hooks and self._hooks.get(name) is hooks:
                    del self._hooks[name]

            return remove

        return self._ctx.effect(register, f'ctx.on("{name}")')

    def once(
        self, name: str, listener: Listener, *, prepend: bool = False, global_: bool = False
    ) -> Effect:
        if not callable(listener):
            raise TypeError("event listener must be callable")

        def call(*args: Any) -> object:
            effect()
            return listener(*args)

        effect = self.on(name, call, prepend=prepend, global_=global_)
        return effect

    def dispatch(
        self,
        mode: str,
        name: str,
        args: tuple[object, ...] = (),
        filter_: EventFilter | None = None,
    ) -> tuple[Listener, ...]:
        """Return the matching listener snapshot without invoking it.

        This is the public equivalent of official Cordis ``Events.dispatch``.
        Callers that need per-listener error containment may invoke each returned
        callback themselves.  The snapshot preserves registration order and the
        same global/filter rules used by the built-in dispatch modes.  A callback
        whose listener has been removed does nothing; in ``waterfall`` mode it
        calls its continuation instead.
        """

        def bind(hook: _Hook) -> Listener:
            def call(*values: Any) -> object:
                if not hook.removed:
                    return hook.callback(*values)
                return values[-1]() if mode == "waterfall" else None

            return call

        return tuple(bind(hook) for hook in self._snapshot(mode, name, args, filter_))

    def _snapshot(
        self, mode: str, name: str, args: tuple[object, ...], filter_: EventFilter | None
    ) -> tuple[_Hook, ...]:
        with self._ctx.scope():
            name = _name(name)
            if filter_ is not None and (
                not callable(filter_) or inspect.iscoroutinefunction(filter_)
            ):
                raise TypeError("event filter must be a synchronous callable")
            if not name.startswith("internal/"):
                self.emit("internal/dispatch", mode, name, args, filter_)
            return tuple(
                hook
                for hook in tuple(self._hooks.get(name, ()))
                if hook.global_ or filter_ is None or _sync_result(filter_(hook.ctx))
            )

    def emit(self, name: str, *args: object, filter_: EventFilter | None = None) -> None:
        """Call every listener inline, ignoring sync results, then raise their errors as a group."""
        errors: list[Exception] = []
        for hook in self._snapshot("emit", name, args, filter_):
            if hook.removed:
                continue
            try:
                with self._ctx.scope():
                    _sync_result(hook.callback(*args))
            except Exception as error:
                errors.append(error)
        if errors:
            raise ExceptionGroup(f"emit event dispatch failed for {name!r}", errors)

    def bail(self, name: str, *args: object, filter_: EventFilter | None = None) -> object:
        """Call inline and return the first result other than None."""
        for hook in self._snapshot("bail", name, args, filter_):
            if hook.removed:
                continue
            with self._ctx.scope():
                result = _sync_result(hook.callback(*args))
            if is_bailed(result):
                return result
        return None

    async def parallel(self, name: str, *args: object, filter_: EventFilter | None = None) -> None:
        """Await all listeners concurrently and group all failures in registration order."""

        async def run(hook: _Hook) -> None:
            if hook.removed:
                return
            with self._ctx.scope():
                await _resolve(hook.callback(*args))

        results = await asyncio.gather(
            *(run(hook) for hook in self._snapshot("parallel", name, args, filter_)),
            return_exceptions=True,
        )
        errors = [result for result in results if isinstance(result, BaseException)]
        if errors:
            raise BaseExceptionGroup(f"parallel event dispatch failed for {name!r}", errors)

    async def serial(self, name: str, *args: object, filter_: EventFilter | None = None) -> object:
        """Await in order; the first result other than None, or an error, ends the dispatch."""
        for hook in self._snapshot("serial", name, args, filter_):
            if hook.removed:
                continue
            with self._ctx.scope():
                result = await _resolve(hook.callback(*args))
            if is_bailed(result):
                return result
        return None

    def waterfall(
        self,
        name: str,
        *args: object,
        next_: Callable[[], object],
        filter_: EventFilter | None = None,
    ) -> object:
        """Compose middleware around a zero-argument terminal; may return an awaitable."""
        if not callable(next_):
            raise TypeError("waterfall terminal must be callable")
        return self._compose(self._snapshot("waterfall", name, args, filter_), args, next_)

    def _compose(
        self, hooks: Iterable[_Hook], args: tuple[object, ...], next_: Callable[[], object]
    ) -> object:
        pending = deque(hooks)
        asynchronous: ContextVar[bool] = ContextVar(
            "deepseek_cordis_waterfall_async", default=False
        )

        async def resolve(value: object) -> object:
            token = asynchronous.set(True)
            try:
                with self._ctx.scope():
                    return await _resolve(value)
            finally:
                asynchronous.reset(token)

        def advance() -> object:
            with self._ctx.scope():
                while pending and pending[0].removed:
                    pending.popleft()
                if pending:
                    callback = pending.popleft().callback
                    called = False

                    def continuation() -> object:
                        nonlocal called
                        if called:
                            raise RuntimeError("next() called multiple times")
                        called = True
                        return advance_async() if asynchronous.get() else advance()

                    result = callback(*args, continuation)
                else:
                    result = next_()
            return resolve(result) if inspect.isawaitable(result) else result

        async def advance_async() -> object:
            return await _resolve(advance())

        return advance()
