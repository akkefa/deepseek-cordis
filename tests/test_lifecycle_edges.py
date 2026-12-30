"""Cross-feature regressions for Harness c66d095 and Python's lifecycle wait guards."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Iterator

import pytest

from deepseek_cordis import Context, CordisError, Fiber, FiberState, PluginMeta, PluginSpec

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("asynchronous", [False, True])
async def test_failed_plugin_stops_tasks_before_rolling_back_yields(asynchronous: bool) -> None:
    root = Context()
    order: list[str] = []

    def acquire(ctx: Context) -> Callable[[], object]:
        signal = ctx.fiber.signal

        async def work() -> None:
            await signal.wait()
            order.append("stopped")

        task = ctx.fiber.task(work)

        async def close() -> None:
            order.append("closing")
            # If rollback runs before abort, the plugin and task would wait for one another.
            await asyncio.wait_for(task, 1)

        return close if asynchronous else lambda: order.append("closing")

    def setup(ctx: Context, config: object) -> Iterator[object]:
        yield acquire(ctx)
        raise ValueError("startup")

    async def async_setup(ctx: Context, config: object) -> AsyncIterator[object]:
        yield acquire(ctx)
        raise ValueError("startup")

    fiber = root.use(async_setup if asynchronous else setup)
    with pytest.raises(ValueError, match="startup"):
        await asyncio.wait_for(fiber.wait(), 2)
    assert order == ["stopped", "closing"]
    assert fiber.state is FiberState.FAILED
    assert not fiber.cleanup_errors and not fiber.get_effects()
    await root.fiber.dispose()


@pytest.mark.parametrize("action", ["restart", "update"])
async def test_replacement_before_the_first_checkpoint_drains_the_old_activation(
    action: str,
) -> None:
    root = Context()
    order: list[object] = []
    fiber = root.use(lambda ctx, config: order.append(config), "initial")
    signal = fiber.signal
    fiber.ctx.effect(lambda: lambda: order.append("cleanup"))
    task = fiber.task(signal.wait)
    async with asyncio.timeout(1):
        await (fiber.restart() if action == "restart" else fiber.update("updated"))
    assert signal.aborted and signal is not fiber.signal
    assert task.done()
    assert order == ["cleanup", "initial" if action == "restart" else "updated"]
    await root.fiber.dispose()


async def test_immediate_update_can_resolve_its_declared_injections() -> None:
    root = Context()
    root.provide("db", 42)
    seen: list[object] = []

    def resolve(fiber: Fiber, next_: Callable[[], object]) -> object:
        seen.append(fiber.ctx.require("db"))
        return next_()

    root.on("internal/config", resolve)
    fiber = root.inject(["db"], lambda ctx, config: None)
    await fiber.update("new")
    assert fiber.effective_config == "new" and seen == [42, 42]
    await root.fiber.dispose()


async def test_status_update_during_restart_validates_before_commit() -> None:
    class Schema:
        def validate(self, value: object) -> object:
            if value == "bad":
                raise ValueError("invalid")
            return value

    root = Context()
    fiber = await root.use(PluginSpec(lambda ctx, cfg: None, PluginMeta(config=Schema())), "good")
    events: list[object] = []

    def observe(changed: Fiber, old: FiberState) -> None:
        if changed is fiber and old is FiberState.ACTIVE and not changed.is_disposed:
            try:
                changed.update("bad")
            except ValueError:
                events.append("rejected")

    root.on("internal/status", observe)
    root.on("internal/commit", lambda changed, config: events.append(config))
    await fiber.restart()
    assert events == ["rejected"]
    assert fiber.raw_config == fiber.effective_config == "good"
    await root.fiber.dispose()


@pytest.mark.parametrize("observer", ["status", "abort"])
async def test_cancelled_observer_cannot_interrupt_failed_activation_cleanup(observer: str) -> None:
    root = Context()
    events: list[str] = []

    def cancelled() -> None:
        raise asyncio.CancelledError

    def observe(fiber: Fiber, old: FiberState) -> None:
        if fiber is not root.fiber and fiber.state is FiberState.UNLOADING:
            cancelled()

    def setup(ctx: Context, config: object) -> None:
        ctx.effect(lambda: lambda: events.append("closed"))
        if observer == "abort":
            ctx.fiber.signal.add_callback(cancelled)
        ctx.fiber.signal.add_callback(lambda: events.append("aborted"))
        raise ValueError("startup")

    if observer == "status":
        root.on("internal/status", observe)
    fiber = root.use(setup)
    with pytest.raises(ValueError, match="startup"):
        await fiber
    await fiber.dispose()
    assert events == ["aborted", "closed"]
    assert not fiber.get_effects()
    await root.fiber.dispose()


@pytest.mark.parametrize("observer", ["status", "abort"])
async def test_cancelled_observer_does_not_skip_dependency_notification(observer: str) -> None:
    root = Context()
    provider = await root.use(lambda ctx, config: ctx.provide("db", 1))
    consumer = await root.inject(["db"], lambda ctx, config: None)

    def cancelled() -> None:
        raise asyncio.CancelledError

    def observe(fiber: Fiber, old: FiberState) -> None:
        if fiber is provider and fiber.state is FiberState.UNLOADING:
            cancelled()

    if observer == "status":
        root.on("internal/status", observe)
    else:
        provider.signal.add_callback(cancelled)

    await asyncio.wait_for(provider.dispose(), 1)
    assert consumer.state is FiberState.PENDING
    assert not provider.cleanup_errors
    await root.fiber.dispose()


async def test_child_requesting_parent_update_is_still_joined_by_its_parent() -> None:
    root = Context()
    order: list[object] = []
    stopping = asyncio.Event()
    parent = await root.use(lambda ctx, config: order.append(config), "first")

    def observe(fiber: Fiber) -> None:
        if fiber.is_disposed and fiber.parent is parent.ctx:
            stopping.set()

    async def setup(ctx: Context, config: object) -> object:
        parent.update("second")
        await stopping.wait()
        return lambda: order.append("child closed")

    root.on("internal/plugin", observe)
    async with asyncio.timeout(1):
        child = await parent.ctx.use(setup)
        await parent
    assert child.state is FiberState.DISPOSED
    assert order == ["first", "child closed", "second"]
    assert not parent.cleanup_errors
    await root.fiber.dispose()


async def test_provider_disposed_by_consumer_setup_still_waits_for_consumer() -> None:
    root = Context()
    order: list[str] = []

    def provide(ctx: Context, config: object) -> object:
        ctx.provide("db", 1)
        return lambda: order.append("provider")

    provider = await root.use(provide)

    def setup(ctx: Context, config: object) -> object:
        signal = ctx.fiber.signal

        async def work() -> None:
            await signal.wait()
            order.append("task")

        ctx.fiber.task(work)
        provider.dispose()
        return lambda: order.append("consumer")

    async with asyncio.timeout(1):
        await root.inject(["db"], setup)
        await provider.dispose()
    assert order == ["task", "consumer", "provider"]
    await root.fiber.dispose()


async def test_disposal_observers_see_the_provider_until_it_leaves_active() -> None:
    root = Context()
    provider = await root.use(lambda ctx, config: ctx.provide("db", 1))
    seen: list[tuple[bool, object]] = []

    def observe(fiber: Fiber) -> None:
        if fiber is provider and fiber.is_disposed:
            seen.append((fiber.is_ready, root.get("db")))

    root.on("internal/plugin", observe)
    await provider.dispose()
    assert seen == [(True, 1)]
    assert root.get("db") is None
    await root.fiber.dispose()


@pytest.mark.parametrize("target", ["provider", "registration", "collected"])
@pytest.mark.parametrize("indirect", [False, True])
async def test_task_cannot_join_its_own_dependency_teardown(target: str, indirect: bool) -> None:
    root = Context()
    provider = await root.use(lambda ctx, config: None)
    if target == "collected":
        registration = provider.ctx.effect(lambda: provider.ctx.provide("db", 1), "bundle")
    else:
        registration = provider.ctx.provide("db", 1)
    if indirect:
        await root.inject(["db"], lambda ctx, config: ctx.provide("search", 2))
    consumer = await root.inject(["search" if indirect else "db"], lambda ctx, config: None)

    async def work() -> str:
        request = provider.dispose() if target == "provider" else registration()
        assert request is not None
        with pytest.raises(CordisError) as error:
            await request
        if target == "collected":
            # Only the caller's wait was refused. The owner must still join withdrawal.
            assert any(effect.label == "bundle" for effect in provider.get_effects())
        return error.value.code

    try:
        assert await asyncio.wait_for(consumer.task(work), 1) == "REENTRANT_AWAIT"
        await asyncio.wait_for(consumer.signal.wait(), 1)
        await consumer
        assert consumer.state is FiberState.PENDING
    finally:
        await asyncio.wait_for(root.fiber.dispose(), 1)
    assert not provider.cleanup_errors and not consumer.cleanup_errors


@pytest.mark.parametrize("nested", [False, True])
async def test_mutual_disposal_rejects_only_the_cyclic_wait(nested: bool) -> None:
    root = Context()
    peers: list[Fiber] = []
    closed: list[int] = []
    waits: list[str] = []

    def mount(index: int) -> Callable[[Context, object], object]:
        async def close() -> None:
            try:
                async with asyncio.timeout(1):
                    await peers[1 - index].dispose()
            except CordisError as error:
                waits.append(error.code)
            else:
                assert 1 - index in closed
                waits.append("joined")
            closed.append(index)

        return lambda ctx, config: close

    for index in range(2):
        if nested:
            parent = await root.use(lambda ctx, config: None)
            await parent.ctx.use(mount(index))
            peers.append(parent)
        else:
            peers.append(await root.use(mount(index)))

    await root.fiber.dispose()
    assert waits == ["REENTRANT_AWAIT", "joined"]
    assert sorted(closed) == [0, 1]
    assert not root.fiber.cleanup_errors and all(not peer.cleanup_errors for peer in peers)


async def test_task_breaks_a_wait_cycle_when_its_owner_fails_during_loading() -> None:
    root = Context()
    joining_first, joining_second = asyncio.Event(), asyncio.Event()
    jobs: list[asyncio.Task[str]] = []

    async def work() -> str:
        joining_second.set()
        async with asyncio.timeout(1):
            with pytest.raises(CordisError) as error:
                await second
        return error.value.code

    async def start_first(ctx: Context, config: object) -> None:
        await joining_first.wait()
        jobs.append(ctx.fiber.task(work))
        await joining_second.wait()
        raise ValueError("startup")

    async def start_second(ctx: Context, config: object) -> None:
        joining_first.set()
        with pytest.raises(ValueError, match="startup"):
            await first

    first = root.use(start_first)
    second = root.use(start_second)
    await asyncio.wait_for(second.wait(), 2)
    assert await jobs[0] == "REENTRANT_AWAIT"
    await root.fiber.dispose()


@pytest.mark.parametrize("from_effect", [False, True])
async def test_watcher_does_not_inherit_an_already_finished_setup(from_effect: bool) -> None:
    root = Context()
    ready = asyncio.Event()
    watchers: list[asyncio.Task[None]] = []

    async def apply(fiber: Fiber, config: object, next_: object) -> None:
        await asyncio.sleep(0)

    def setup(ctx: Context, config: object) -> None:
        async def watch() -> None:
            await ready.wait()
            await ctx.fiber.update("changed")

        def start() -> None:
            watchers.append(asyncio.create_task(watch()))

        ctx.on("internal/update", apply)
        if from_effect:
            ctx.effect(start)
        else:
            start()

    fiber = await root.use(setup, "initial")
    ready.set()
    await asyncio.wait_for(watchers[0], 1)
    assert fiber.effective_config == "changed"
    await root.fiber.dispose()
