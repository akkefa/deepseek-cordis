"""Fiber.update(), adapted from Cordis update.spec.ts and Harness cordis-core-lifecycle.spec.ts.

Sources: Cordis d8b7ea1 packages/core/tests/update.spec.ts and Harness c66d095
scripts/cordis-core-lifecycle.spec.ts, cordis-core-events-removal.spec.ts and
cordis-config-access.spec.ts. Python passes the Fiber as the first listener argument.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable

import pytest

from deepseek_cordis import (
    Context,
    CordisError,
    Fiber,
    FiberState,
    PluginMeta,
    PluginSpec,
    current_context,
)

pytestmark = pytest.mark.asyncio

Next = Callable[[], Awaitable[object]]


@pytest.mark.parametrize("inject", [False, True])
async def test_concurrent_updates_settle_on_the_latest_config(inject: bool) -> None:
    root = Context()
    root.provide("database", 1)
    started, release = asyncio.Event(), asyncio.Event()
    applied: list[object] = []
    disposed: list[object] = []

    async def setup(ctx: Context, config: object) -> object:
        applied.append(config)
        if config == 1:
            started.set()
            await release.wait()
        return lambda: disposed.append(config)

    fiber = await root.inject(["database"] if inject else [], setup).wait()
    await fiber.update(0)
    applied.clear()
    disposed.clear()

    first = fiber.update(1)
    await started.wait()
    second, third = fiber.update(2), fiber.update(3)
    release.set()
    await asyncio.wait_for(asyncio.gather(first, second, third), 1)
    assert applied == [1, 3]
    assert disposed == [0, 1]
    assert fiber.state is FiberState.ACTIVE
    assert fiber.raw_config == fiber.config == fiber.effective_config == 3
    await root.fiber.dispose()
    assert disposed == [0, 1, 3]


async def test_superseded_loads_never_run_the_plugin() -> None:
    root = Context()
    applied: list[object] = []
    fiber = root.use(lambda ctx, config: applied.append(config), 1)
    await asyncio.gather(fiber.update(2), fiber.update(3), fiber.wait())
    assert applied == [3]
    await root.fiber.dispose()


async def test_updates_during_unloading_are_coalesced() -> None:
    root = Context()
    unloading, release = asyncio.Event(), asyncio.Event()
    applied: list[object] = []

    def setup(ctx: Context, config: object) -> object:
        applied.append(config)

        async def cleanup() -> None:
            if config == 0:
                unloading.set()
                await release.wait()

        return cleanup

    fiber = await root.use(setup, 0)
    first = fiber.update(1)
    await unloading.wait()
    second = fiber.update(2)
    assert applied == [0]
    release.set()
    await asyncio.gather(first, second)
    assert applied == [0, 2]
    await root.fiber.dispose()


@pytest.mark.parametrize("mode", ["restart", "config ABA"])
async def test_requests_while_loading_count_even_when_config_is_unchanged(mode: str) -> None:
    root = Context()
    started, release = asyncio.Event(), asyncio.Event()
    original = {"value": 1}
    applied: list[object] = []

    async def setup(ctx: Context, config: object) -> None:
        applied.append(config)
        started.set()
        await release.wait()

    fiber = root.use(setup, original)
    await started.wait()
    if mode == "restart":
        fiber.restart()
    else:
        fiber.update({"value": 2})
        fiber.update(original)
    release.set()
    await fiber
    assert applied == [original, original]
    assert fiber.raw_config is original
    await root.fiber.dispose()


async def test_superseded_failure_is_cleaned_up_and_does_not_fail_the_update(
    caplog: pytest.LogCaptureFixture,
) -> None:
    root = Context()
    started, release = asyncio.Event(), asyncio.Event()
    disposed: list[object] = []

    async def setup(ctx: Context, config: object) -> None:
        ctx.effect(lambda: lambda: disposed.append(config))
        if config == 1:
            started.set()
            await release.wait()
            raise ValueError("superseded")

    fiber = root.use(setup, 1)
    await started.wait()
    updating = fiber.update(2)
    release.set()
    await updating
    assert disposed == [1]
    assert fiber.state is FiberState.ACTIVE and fiber.error is None
    assert caplog.text.count("setup failed") == 1
    await root.fiber.dispose()


async def test_all_waiting_updates_raise_when_the_latest_load_fails(
    caplog: pytest.LogCaptureFixture,
) -> None:
    root = Context()
    started, release = asyncio.Event(), asyncio.Event()
    failure = ValueError("latest load failed")

    async def setup(ctx: Context, config: object) -> None:
        if config == 1:
            started.set()
            await release.wait()
        elif config == 2:
            raise failure

    fiber = await root.use(setup, 0)
    first = fiber.update(1)
    await started.wait()
    second = fiber.update(2)
    release.set()
    for result in await asyncio.gather(first, second, return_exceptions=True):
        assert result is failure
    assert fiber.state is FiberState.FAILED
    # The Fiber already logged its startup failure; the updates do not log it again.
    assert "Fiber setup setup failed" in caplog.text
    assert "update failed" not in caplog.text
    await root.fiber.dispose()


async def test_outdated_async_generator_stops_and_its_last_yield_is_collected() -> None:
    root = Context()
    started, release = asyncio.Event(), asyncio.Event()
    events: list[str] = []

    async def setup(ctx: Context, config: object) -> AsyncIterator[object]:
        events.append(f"load {config}")
        if config == 1:
            started.set()
            await release.wait()
            yield lambda: events.append("dispose 1")
            events.append("outdated continuation")

    fiber = root.use(setup, 1)
    await started.wait()
    updating = fiber.update(2)
    release.set()
    await updating
    assert events == ["load 1", "dispose 1", "load 2"]
    await root.fiber.dispose()


async def test_pending_fiber_keeps_only_the_latest_raw_config() -> None:
    class Schema:
        def validate(self, value: object) -> object:
            validated.append(value)
            return value

    root = Context()
    validated: list[object] = []
    applied: list[object] = []
    commits: list[object] = []
    root.on("internal/commit", lambda fiber, config: commits.append(config))
    fiber = root.use(
        PluginSpec(
            lambda ctx, config: applied.append(config),
            PluginMeta(inject=["database"], config=Schema()),
        ),
        0,
    )
    await asyncio.gather(fiber.update(1), fiber.update(2))
    assert fiber.state is FiberState.PENDING
    assert (fiber.raw_config, fiber.effective_config) == (2, None)
    assert validated == applied == []
    root.provide("database", object())
    await fiber
    assert validated == applied == [2]
    assert commits == [1, 2]
    await root.fiber.dispose()


async def test_listener_can_apply_an_update_in_place_while_loading() -> None:
    root = Context()
    started, release = asyncio.Event(), asyncio.Event()
    applied: list[object] = []
    received: list[object] = []

    async def setup(ctx: Context, config: object) -> None:
        applied.append(config)
        ctx.on("internal/update", lambda fiber, config, next_: received.append(config))
        started.set()
        await release.wait()

    fiber = root.use(setup, 1)
    await started.wait()
    await fiber.update(2)
    release.set()
    await fiber
    assert applied == [1]
    assert received == [2]
    assert fiber.raw_config == fiber.config == fiber.effective_config == 2
    await root.fiber.dispose()


async def test_queued_config_is_not_loaded_after_disposal() -> None:
    root = Context()
    started, release = asyncio.Event(), asyncio.Event()
    applied: list[object] = []

    async def setup(ctx: Context, config: object) -> None:
        applied.append(config)
        started.set()
        await release.wait()

    fiber = root.use(setup, 1)
    await started.wait()
    updating, disposing = fiber.update(2), fiber.dispose()
    release.set()
    await asyncio.gather(updating, disposing)
    assert applied == [1]
    assert fiber.state is FiberState.DISPOSED
    await root.fiber.dispose()


async def test_only_current_successful_in_place_updates_are_published(
    caplog: pytest.LogCaptureFixture,
) -> None:
    root = Context()
    release = asyncio.Event()
    applied: list[object] = []

    async def listener(fiber: Fiber, config: object, next_: Next) -> None:
        if config == 1:
            await release.wait()
        if config == 3:
            raise ValueError("update rejected")

    def setup(ctx: Context, config: object) -> None:
        applied.append(config)
        ctx.on("internal/update", listener)

    fiber = await root.use(setup, 0)
    first = fiber.update(1)
    published = [fiber.effective_config]
    await fiber.update(2)
    published.append(fiber.effective_config)
    release.set()
    await first
    published.append(fiber.effective_config)
    assert published == [0, 2, 2]
    with pytest.raises(ValueError, match="update rejected"):
        await fiber.update(3)
    assert (fiber.raw_config, fiber.effective_config) == (3, 2)
    assert applied == [0]
    assert fiber.state is FiberState.ACTIVE
    assert caplog.text.count("update failed") == 1
    await root.fiber.dispose()


@pytest.mark.parametrize("action", ["raw config", "restart", "dispose"])
async def test_overtaken_update_is_not_published(action: str) -> None:
    root = Context()
    release = asyncio.Event()
    applied: list[object] = []

    async def listener(fiber: Fiber, config: object, next_: Next) -> None:
        await release.wait()

    def setup(ctx: Context, config: object) -> None:
        applied.append(config)
        ctx.on("internal/update", listener)

    fiber = await root.use(setup, 0)
    old = fiber.update(1)
    if action == "raw config":
        fiber.raw_config = 2
    elif action == "restart":
        await fiber.restart()
    else:
        await fiber.dispose()
    release.set()
    await old
    assert fiber.effective_config == applied[-1]
    await root.fiber.dispose()


async def test_invalid_candidate_raises_and_changes_nothing() -> None:
    class Schema:
        def validate(self, value: object) -> object:
            assert isinstance(value, int)
            if value < 0:
                raise ValueError("negative")
            return value * 10

    root = Context()
    commits: list[object] = []
    root.on("internal/commit", lambda fiber, config: commits.append((fiber.id, config)))
    fiber = await root.use(PluginSpec(lambda ctx, config: None, PluginMeta(config=Schema())), 1)
    with pytest.raises(ValueError, match="negative"):
        fiber.update(-1)
    assert (fiber.raw_config, fiber.effective_config, commits) == (1, 10, [])
    await fiber.update(2, no_save=True)
    await fiber.update(3)
    assert (fiber.raw_config, fiber.effective_config) == (3, 30)
    assert commits == [(fiber.id, 3)]
    await root.fiber.dispose()


async def test_update_listeners_see_their_own_fiber_unless_global() -> None:
    root = Context()
    calls: list[str] = []

    def listener(label: str) -> Callable[[Fiber, object, Next], object]:
        def call(fiber: Fiber, config: object, next_: Next) -> object:
            calls.append(label)
            assert current_context() is fiber.ctx
            return next_()

        return call

    def setup(ctx: Context, config: object) -> None:
        ctx.on("internal/update", listener("own"))
        ctx.on("internal/update", listener("own first"), prepend=True)

    root.on("internal/update", listener("global"), global_=True)
    root.on("internal/update", listener("root only"))
    fiber = await root.use(setup, 0)
    other = await root.use(lambda ctx, config: None, 0)
    root.on("internal/update", listener("global first"), global_=True, prepend=True)
    await fiber.update(1)
    assert calls == ["global first", "own first", "own", "global"]
    calls.clear()
    await other.update(1)
    assert calls == ["global first", "global"]
    await root.fiber.dispose()


async def test_update_listener_removed_during_an_update_is_skipped() -> None:
    root = Context()
    calls: list[str] = []
    applied: list[object] = []

    def setup(ctx: Context, config: object) -> None:
        applied.append(config)

        def first(fiber: Fiber, config: object, next_: Next) -> object:
            removed()
            return next_()

        def last(fiber: Fiber, config: object, next_: Next) -> object:
            calls.append("last")
            return next_()

        ctx.on("internal/update", first)
        removed = ctx.on("internal/update", lambda *args: calls.append("removed"))
        ctx.on("internal/update", last)

    fiber = await root.use(setup, 0)
    await fiber.update(1)
    assert calls == ["last"]
    assert applied == [0, 1]
    await root.fiber.dispose()


async def test_async_listener_can_wait_for_the_restart_it_delegates_to() -> None:
    root = Context()
    timeline: list[object] = []

    def setup(ctx: Context, config: object) -> None:
        timeline.append(config)

        async def listener(fiber: Fiber, config: object, next_: Next) -> None:
            timeline.append("before")
            await next_()
            timeline.append(f"after {fiber.state.name}")

        ctx.on("internal/update", listener)

    fiber = await root.use(setup, 0)
    await fiber.update(1)
    assert timeline == [0, "before", 1, "after ACTIVE"]
    await root.fiber.dispose()


async def test_update_retries_a_failed_fiber_that_lost_its_dependency() -> None:
    root = Context()
    applied: list[object] = []

    def setup(ctx: Context, config: object) -> None:
        applied.append(config)
        if config == "bad":
            raise ValueError("startup")

    provider = await root.use(lambda ctx, config: ctx.provide("database", object()) and None)
    fiber = root.inject(["database"], setup)
    fiber.raw_config = "bad"
    with pytest.raises(ValueError):
        await fiber
    await provider.dispose()
    await fiber.update("good")
    assert fiber.error is None and applied == ["bad"]
    root.provide("database", object())
    await fiber
    assert applied == ["bad", "good"]
    assert fiber.state is FiberState.ACTIVE
    await root.fiber.dispose()


async def test_dropped_update_still_runs_and_reports_listener_failures(
    caplog: pytest.LogCaptureFixture,
) -> None:
    root = Context()
    finished = asyncio.Event()

    async def listener(fiber: Fiber, config: object, next_: Next) -> None:
        finished.set()
        raise ValueError("listener")

    fiber = await root.use(lambda ctx, config: ctx.on("internal/update", listener) and None, 0)
    fiber.update(1)
    await asyncio.wait_for(finished.wait(), 1)
    await asyncio.sleep(0)
    assert "update failed" in caplog.text
    assert fiber.state is FiberState.ACTIVE
    await root.fiber.dispose()


async def test_setup_can_request_but_not_await_its_own_update() -> None:
    root = Context()
    applied: list[object] = []
    codes: list[str] = []

    async def setup(ctx: Context, config: object) -> None:
        applied.append(config)
        if config == 0:
            with pytest.raises(CordisError) as error:
                await ctx.fiber.update(1)
            codes.append(error.value.code)

    fiber = await asyncio.wait_for(root.use(setup, 0).wait(), 1)
    assert applied == [0, 1]
    assert codes == ["REENTRANT_AWAIT"]
    assert fiber.effective_config == 1
    await root.fiber.dispose()


async def test_in_place_update_keeps_the_signal_and_tasks() -> None:
    root = Context()
    release = asyncio.Event()

    def setup(ctx: Context, config: object) -> None:
        ctx.on("internal/update", lambda fiber, config, next_: None)

    fiber = await root.use(setup, 0)
    signal, task = fiber.signal, fiber.task(release.wait)
    await fiber.update(1)
    assert fiber.signal is signal and not signal.aborted and not task.done()
    release.set()
    await root.fiber.dispose()


async def test_cancelling_a_waiter_does_not_cancel_the_update() -> None:
    root = Context()
    release = asyncio.Event()

    async def listener(fiber: Fiber, config: object, next_: Next) -> None:
        await release.wait()

    fiber = await root.use(lambda ctx, config: ctx.on("internal/update", listener) and None, 0)
    updating = fiber.update(1)
    waiter = asyncio.ensure_future(updating)
    await asyncio.sleep(0)
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    release.set()
    await updating
    assert fiber.effective_config == 1
    await root.fiber.dispose()
