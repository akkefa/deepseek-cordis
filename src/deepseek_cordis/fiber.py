"""Serialized Fiber lifecycle with owned effects, with reactive service epochs."""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable, Generator, Mapping
from enum import IntEnum
from typing import TYPE_CHECKING, Any, TypeAlias, TypeVar, overload

from ._ownership import Work, detached, executing, join
from .effects import Effect, EffectMeta
from .errors import FiberError
from .tasks import AbortSignal, _Execution

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from .context import Context
    from .events import _Hook
    from .metadata import PluginMeta
    from .registry import PluginRuntime
    from .scope import ScopeLabel
    from .services import _Binding

T = TypeVar("T")
Cleanup: TypeAlias = Callable[[], object]
Setup: TypeAlias = Callable[["Context", object], object]
Epoch: TypeAlias = tuple[int, ...] | None


class FiberState(IntEnum):
    """State names and numeric values from the pinned Harness implementation."""

    PENDING = 0
    LOADING = 1
    ACTIVE = 2
    FAILED = 3
    DISPOSED = 4
    UNLOADING = 5


class _Disposal:
    def __init__(self, fiber: Fiber) -> None:
        self._fiber = fiber

    def __await__(self) -> Generator[object, None, None]:
        return self._wait().__await__()

    async def _wait(self) -> None:
        await self._fiber._settle()


class _Update:
    """Joins an update that has already been requested; dropping it is safe."""

    def __init__(self, fiber: Fiber, work: asyncio.Task[None] | None) -> None:
        self._fiber = fiber
        self._work = work

    def __await__(self) -> Generator[object, None, None]:
        return self._wait().__await__()

    async def _wait(self) -> None:
        if self._work is not None:
            await self._fiber._join(self._work)


class Fiber:
    """One child mount, or the special root owner created by Context.

    Direct construction is the low-level Phase 2 API. It starts setup on the
    running loop after a checkpoint. Setup may be synchronous or asynchronous
    and produce cleanup callables or sync/async iterables through the effect
    engine. Registry mounts add declared service dependencies.
    """

    _id: int
    _counter: int

    def __init__(
        self,
        parent: Context,
        setup: Setup,
        config: object = None,
        *,
        name: str | None = None,
        _dependencies: tuple[str, ...] | Mapping[str, Mapping[str, object] | None] = (),
        _defer_activation: bool = False,
    ) -> None:
        # Validate before changing parent ownership or allocating an id.
        loop = asyncio.get_running_loop()
        parent.fiber.assert_live()
        parent.fiber._bind_loop(loop)
        if not callable(setup):
            raise TypeError("fiber setup must be callable")
        self._initialize(parent, setup, config, name, root=False)
        owner = parent.root.fiber
        owner._counter += 1
        self._id = owner._counter
        self._ctx = parent.extend()
        self._ctx._owner = self._ctx
        self._ctx._fiber = self
        self._parent_cleanup: Cleanup | None = self._dispose_owned
        parent.fiber.add_cleanup(self._parent_cleanup)
        self._inject: dict[str, Mapping[str, object] | None] = (
            dict(_dependencies)
            if isinstance(_dependencies, Mapping)
            else dict.fromkeys(_dependencies)
        )
        if not _dependencies and not _defer_activation:
            self._set_epoch((), loop=loop)

    @classmethod
    def _create_root(cls, ctx: Context) -> Fiber:
        self = object.__new__(cls)
        self._initialize(ctx, None, None, "root", root=True)
        return self

    def _initialize(
        self, parent: Context, setup: Setup | None, config: object, name: str | None, *, root: bool
    ) -> None:
        self._parent = parent
        self._ctx = parent
        self._setup = setup
        self._raw_config = config
        self._config = config
        self._effective_config: object = None
        self._config_revision = 0
        self._validate: Callable[[object], object] | None = None
        self._name = name
        self._root = root
        self.entry: object | None = None
        self._id = 0
        self._disposed = False
        self._counter = 0
        self._state = FiberState.ACTIVE if root else FiberState.PENDING
        self._revision = 0
        self._dependency_epoch: Epoch = () if root else None
        self._epoch: Epoch = (self._revision,) if root else None
        self._task: asyncio.Task[None] | None = None
        self._waiters: list[tuple[Work, ...]] = []
        self._loop: asyncio.AbstractEventLoop | None = None
        self._error: BaseException | None = None
        self._cleanup_errors: list[BaseException] = []
        self._cleanups: list[Cleanup] = []
        self._update_hooks: list[_Hook] = []
        self._execution: _Execution | None = None
        self._parent_cleanup = None
        self._runtime: PluginRuntime | None = None
        self._plugin_meta: PluginMeta | None = None
        self._unregister: Callable[[], None] | None = None
        self._inject = {}
        self._bindings: dict[str, _Binding] = {}
        # A slot can be re-provided while an older generation is still draining.
        self._owned_bindings: dict[tuple[str, ScopeLabel], list[_Binding]] = {}
        self._store: dict[str, _Binding] | None = {}

    @property
    def parent(self) -> Context:
        return self._parent

    @property
    def ctx(self) -> Context:
        return self._ctx

    @property
    def runtime(self) -> PluginRuntime | None:
        """Shared registry record; None for root and direct low-level mounts."""
        return self._runtime

    @property
    def plugin_meta(self) -> PluginMeta | None:
        """This mount's declaration snapshot; None for root/direct Fibers."""
        return self._plugin_meta

    @property
    def inject(self) -> dict[str, Mapping[str, object] | None]:
        """Mutable ordered service requirements resolved before activation."""
        return self._inject

    @property
    def raw_config(self) -> object:
        """Original input by identity; used again on each activation."""
        return self._raw_config

    @raw_config.setter
    def raw_config(self, config: object) -> None:
        """Retain new raw input without reloading or replacing the running config."""
        self._raw_config = config
        self._config_revision += 1

    @property
    def config(self) -> object:
        """Last resolved config; original mount input until first successful validation."""
        return self._config

    @property
    def effective_config(self) -> object:
        """Config of the latest activation, or of a later update that kept it running."""
        return self._effective_config

    @property
    def id(self) -> int:
        """Number of this Fiber within its root, kept after disposal; the root is 0."""
        return self._id

    @property
    def uid(self) -> int | None:
        """Deprecated: use ``id`` for identity and ``is_disposed`` for disposal."""
        return None if self._disposed else self._id

    @property
    def name(self) -> str:
        return self._name or self.parent.fiber.name

    @property
    def state(self) -> FiberState:
        return self._state

    @property
    def is_live(self) -> bool:
        """Whether effects, listeners, tasks and child plugins are accepted now."""
        return self._state in (FiberState.LOADING, FiberState.ACTIVE)

    @property
    def is_ready(self) -> bool:
        """Whether this Fiber currently provides its services."""
        return self._state is FiberState.ACTIVE

    @property
    def is_disposed(self) -> bool:
        """Whether permanent disposal was requested; a loading Fiber can still be live."""
        return self._disposed

    @property
    def error(self) -> BaseException | None:
        """Retained setup failure, rethrown by wait/await, even after disposal."""
        return self._error

    @property
    def cleanup_errors(self) -> tuple[BaseException, ...]:
        """Contained teardown errors over this Fiber's lifetime."""
        return tuple(self._cleanup_errors)

    def assert_live(self) -> None:
        """Raise ``FiberError("NOT_LIVE")`` unless this Fiber is LOADING or ACTIVE."""
        if not self.is_live:
            raise FiberError("NOT_LIVE")

    def assert_active(self) -> None:
        """Deprecated: use ``assert_live``."""
        self.assert_live()

    def _current_execution(self) -> _Execution:
        if self._execution is None:
            self._execution = _Execution(self.name)
        return self._execution

    @property
    def signal(self) -> AbortSignal:
        """Aborts when the current activation starts unloading; already aborted if not live."""
        if self.is_live:
            return self._current_execution().signal
        signal = AbortSignal()
        signal._abort()
        return signal

    @overload
    def task(self, callback: Callable[[], Awaitable[T]]) -> asyncio.Task[T]: ...

    @overload
    def task(self, callback: Callable[[], T]) -> asyncio.Task[T]: ...

    def task(self, callback: Callable[[], Any]) -> asyncio.Task[Any]:
        """Run work that must finish before this Fiber releases its effects.

        The callback is called now, in this Fiber's context, and its awaitable result
        becomes a Task. Unloading waits for that Task without cancelling it, so
        long-running work should stop when ``signal`` aborts. Task failures are
        logged and still reach the caller that awaits the Task.
        """
        self.assert_live()
        if not callable(callback):
            raise TypeError("task callback must be callable")
        loop = self._bind_loop()
        execution = self._current_execution()
        position = Work(self, background=True)
        context = detached(self.ctx, position)
        try:
            result = context.run(callback)
        except BaseException:
            position.active = False
            raise

        async def settle() -> Any:
            return await result if inspect.isawaitable(result) else result

        work = result if inspect.iscoroutine(result) else settle()
        task: asyncio.Task[Any] = loop.create_task(work, context=context)
        execution.track(task, position)
        return task

    def add_cleanup(self, cleanup: Cleanup) -> None:
        """Register a lifecycle cleanup; not the full Cordis effect API.

        Legal only while LOADING or ACTIVE. Sibling cleanups start in reverse order
        and are awaited concurrently. Returns no manual effect disposer.
        """
        self.assert_live()
        if not callable(cleanup):
            raise TypeError("cleanup must be callable")
        self._cleanups.append(cleanup)

    def effect(self, setup: Callable[[], object], label: str = "anonymous") -> Effect:
        """Register reversible setup before invoking its synchronous body."""
        return Effect(self, setup, label)

    def resolve_config(self, config: object) -> object:
        """Resolve a candidate through ``internal/config`` and the plugin validator.

        Resolution is side-effect free with respect to ``raw_config`` and
        ``effective_config``.  Configuration hooks and validators are synchronous,
        matching the rest of the Python configuration protocol.
        """
        result = self.ctx.waterfall(
            "internal/config",
            self,
            next_=lambda: config,
        )
        if inspect.isawaitable(result):
            if inspect.iscoroutine(result):
                result.close()
            raise TypeError("Async config resolution is not supported")
        return result

    def get_effects(self) -> tuple[EffectMeta, ...]:
        """Diagnostic snapshots of currently owner-visible effect trees."""
        return tuple(cleanup.metadata for cleanup in self._cleanups if isinstance(cleanup, Effect))

    def _bind_loop(
        self, loop: asyncio.AbstractEventLoop | None = None
    ) -> asyncio.AbstractEventLoop:
        current = loop or asyncio.get_running_loop()
        if self._loop is not None and self._loop is not current:
            raise RuntimeError("a Fiber cannot move between event loops")
        self._loop = current
        return current

    def _set_epoch(self, epoch: Epoch, *, loop: asyncio.AbstractEventLoop | None = None) -> None:
        """Apply the dependency binding epoch; None means unavailable."""
        self._dependency_epoch = epoch
        self._request_epoch(epoch, loop=loop)

    def _request_epoch(
        self, epoch: Epoch, *, loop: asyncio.AbstractEventLoop | None = None
    ) -> None:
        if self._disposed and epoch is not None:
            raise FiberError("DISPOSED")
        # A restart changes the target in one step. Observers must never see a
        # temporarily missing epoch and accept an unvalidated update.
        target = None if epoch is None else (self._revision, *epoch)
        # Only update() clears a failure, so nothing else reloads a FAILED Fiber.
        if target == self._epoch or self._error is not None:
            return
        current = self._bind_loop(loop)
        old = self._epoch
        self._epoch = target
        if self._task is not None:
            return
        self._start_transition(current, target if old is None else None)

    def _start_transition(self, loop: asyncio.AbstractEventLoop, activation: Epoch) -> None:
        if activation is not None:
            self._commit_bindings()
        # Install the driver before publication: an observer may request another transition.
        self._task = loop.create_task(self._drive(activation), context=detached(self.ctx))
        self._change_state(FiberState.LOADING if activation is not None else FiberState.UNLOADING)

    def _commit_bindings(self) -> None:
        """LOADING observers, tasks and immediate updates all see this activation's snapshot."""
        self._store = dict(self._bindings)
        for binding in self._store.values():
            if binding.fiber is not self:
                binding.dependents.add(self)

    def _change_state(self, state: FiberState) -> None:
        old = self._state
        self._state = state
        if old is state:
            return
        if state is FiberState.UNLOADING and self._execution is not None:
            self._execution.signal._abort()
        try:
            self.ctx.emit("internal/status", self, old)
        except (Exception, asyncio.CancelledError):
            # Observers only report the change; they must not strand the lifecycle.
            logger.error("Fiber %s status observer failed", self.name, exc_info=True)
        if (old is FiberState.ACTIVE) != self.is_ready:
            self.ctx._services.owner_changed(self)

    def _finish(self, state: FiberState) -> None:
        """End the running transition first, so an observer can start the next one."""
        self._task = None
        self._change_state(state)

    async def _drive(self, activation: Epoch) -> None:
        try:
            while True:
                # Even an eager task factory must let the caller finish registering
                # this driver and any task whose callback just requested unloading.
                await asyncio.sleep(0)
                if activation is not None:
                    with executing(self.ctx):
                        loaded = await self._load(activation)
                    if loaded:
                        self._finish(FiberState.ACTIVE)
                        return
                    self._change_state(FiberState.UNLOADING)
                with executing(self.ctx):
                    await self._unload()
                if self._disposed:
                    self._finish(FiberState.DISPOSED)
                    self._detach()
                    return
                activation = self._epoch
                if activation is None:
                    self._finish(
                        FiberState.FAILED if self._error is not None else FiberState.PENDING
                    )
                    return
                self._commit_bindings()
                self._change_state(FiberState.LOADING)
        finally:
            if self._task is asyncio.current_task():
                self._task = None  # Only an interrupted transition gets here unfinished.

    async def _load(self, activation: tuple[int, ...]) -> bool:
        """Run one activation and return whether it succeeded and is still wanted."""

        def current() -> bool:
            return not self._disposed and self._epoch == activation

        if not current():
            return False
        try:
            resolved = self.resolve_config(self.raw_config)
            # A synchronous validator may invalidate its own lifecycle.
            if current():
                self._config = resolved
                self._effective_config = resolved
                if self._setup is not None:
                    setup = self._setup
                    await Effect(
                        self,
                        lambda: setup(self.ctx, self.config),
                        "plugin setup",
                        _activation=current,
                    )
        except (Exception, asyncio.CancelledError) as error:
            # A superseded activation still drains but cannot fail its replacement.
            if self._disposed or current():
                self._error = error
                self._epoch = None
            logger.error("Fiber %s setup failed", self.name, exc_info=error)
        return current()

    async def _unload(self) -> None:
        execution = self._execution
        # Keep provider resources alive until committed consumers finish cleanup.
        provisions = [binding for slot in self._owned_bindings.values() for binding in slot]
        for binding in provisions:
            await self.ctx._services.wait_dependents(binding)
        # Tasks may still use this Fiber's effects, children and required services.
        if execution is not None and execution.tasks:
            await asyncio.wait(tuple(execution.tasks))
        self._execution = None
        cleanups = self._cleanups[::-1]
        self._cleanups.clear()
        results = await asyncio.gather(
            *(self._run_cleanup(cb) for cb in cleanups), return_exceptions=True
        )
        for result in results:
            if isinstance(result, BaseException):
                self._cleanup_errors.append(result)
                logger.error("Fiber %s cleanup failed", self.name, exc_info=result)

        for binding in (self._store or {}).values():
            binding.dependents.discard(self)
            binding.released.set()
        self._store = {} if self._root else None

    async def _run_cleanup(self, cleanup: Cleanup) -> None:
        result = cleanup._dispose_owned() if isinstance(cleanup, Effect) else cleanup()
        if inspect.isawaitable(result):
            await result

    def _emit_plugin_disposed(self) -> None:
        """Publish terminal plugin disposal while containing observer failures."""
        try:
            callbacks = self.ctx.events.dispatch("emit", "internal/plugin", (self,))
        except BaseException as error:
            logger.error("Fiber %s disposal publication failed", self.name, exc_info=error)
            return

        async def contain(awaitable: Awaitable[object]) -> None:
            try:
                await awaitable
            except BaseException:
                logger.error("Fiber %s disposal observer failed", self.name, exc_info=True)

        for callback in callbacks:
            try:
                with self.ctx.scope():
                    result = callback(self)
                if inspect.isawaitable(result):
                    asyncio.get_running_loop().create_task(contain(result))
            except BaseException:
                logger.error("Fiber %s disposal observer failed", self.name, exc_info=True)

    def _detach(self) -> None:
        cleanup = self._parent_cleanup
        if cleanup is not None:
            try:
                self.parent.fiber._cleanups.remove(cleanup)
            except ValueError:
                pass  # The parent's unload snapshot already owns this cleanup.
            self._parent_cleanup = None

    async def _join(self, work: asyncio.Task[None]) -> None:
        """Await lifecycle work, refusing a wait that the work itself depends on."""
        self._bind_loop()
        await join(work, {self})

    async def _settle(self) -> None:
        while self._task is not None:
            await self._join(self._task)

    async def wait(self) -> Fiber:
        """Settle current transitions; PENDING is settled, not future activation."""
        await self._settle()
        if self.error is not None:
            raise self.error
        return self

    def __await__(self) -> Generator[object, None, Fiber]:
        return self.wait().__await__()

    def _dispose_owned(self) -> Awaitable[None] | None:
        # The parent-child edge is permanent and already checked by public
        # waits. A child requesting a transition cannot opt out of this drain.
        self.dispose()
        return None if self._task is None else asyncio.shield(self._task)

    def dispose(self) -> Awaitable[None]:
        """Request disposal immediately; awaiting joins cleanup without cancellation.

        Root disposal retains Cordis's restart behavior. Child disposal is
        terminal. Repeated child disposal joins the same in-flight transition.
        """
        if self._root:
            self.restart()
            return _Disposal(self)
        if not self._disposed:
            self._bind_loop()
            self._disposed = True
            if self.runtime is not None:
                self._emit_plugin_disposed()
            if self._unregister is not None:
                self._unregister()
                self._unregister = None
            self._request_epoch(None)
            if self._task is None and self.state in (FiberState.PENDING, FiberState.FAILED):
                self._change_state(FiberState.DISPOSED)
                self._detach()
        if self.state in (FiberState.LOADING, FiberState.UNLOADING) and (
            self._task is None or self._task.cancelled()
        ):
            # An interrupted driver is not evidence that its resources were released.
            self._start_transition(self._bind_loop(), None)
        return _Disposal(self)

    def restart(self) -> Fiber:
        """Request an unload/reload and return this awaitable Fiber.

        A FAILED Fiber stays failed; use update() to give it another attempt.
        """
        if self._disposed:
            raise FiberError("DISPOSED")
        self._revision += 1
        if self.runtime is not None:
            self.ctx._services.refresh(self)
        else:
            self._request_epoch(self._dependency_epoch)
        return self

    def update(self, config: object, *, no_save: bool = False) -> Awaitable[None]:
        """Request new raw config now; awaiting joins the update and raises its failure.

        A loaded Fiber validates before ``internal/commit``, including during a restart.
        ``internal/update`` listeners may apply the change in place; otherwise the Fiber
        restarts. PENDING and FAILED Fibers validate on their next activation. This is
        the only way to retry a FAILED Fiber. ``no_save`` skips ``internal/commit``.
        """
        if self._disposed:
            raise FiberError("DISPOSED")
        loop = self._bind_loop()
        loaded = self._epoch is not None
        resolved = self.resolve_config(config) if loaded else None
        if not no_save:
            self.ctx.emit("internal/commit", self, config)
        self.raw_config = config
        self._error = None
        requested = (self._config_revision, self._epoch)
        store = self._store
        restarted = False

        def restart() -> Fiber:
            nonlocal restarted
            restarted = True
            return self.restart()

        def publish() -> None:
            # A restart, disposal or newer config already decided what is effective.
            latest = (self._config_revision, self._epoch)
            if not (restarted or self._disposed) and latest == requested and self._store is store:
                self._config = resolved
                self._effective_config = resolved

        result = (
            self.ctx.waterfall("internal/update", self, resolved, next_=restart)
            if loaded
            else restart()
        )
        if not inspect.isawaitable(result):
            publish()
            return _Update(self, None)

        async def finish() -> None:
            await result
            publish()

        # Listeners run even if the caller drops the result, and never as part of the
        # setup or cleanup that may have requested the update.
        work = loop.create_task(finish(), context=detached(self.ctx))
        work.add_done_callback(self._observe_update)
        if inspect.iscoroutine(result):
            # Closing matters only if the loop shuts down before finish() starts.
            work.add_done_callback(lambda _: result.close())
        return _Update(self, work)

    def _observe_update(self, work: asyncio.Task[None]) -> None:
        if work.cancelled():
            return
        error = work.exception()
        if error is not None and error is not self._error:  # Setup failures are already logged.
            logger.error("Fiber %s update failed", self.name, exc_info=error)
