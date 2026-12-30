"""Fiber tasks and signals, adapted from Harness scripts/cordis-core-tasks.spec.ts.

Harness c04561b, 3613194 and ae06f4e (Cordis #441 and part of #499). Reentrant waits
and cancellation are Python-specific; see ADR 0021.
"""

from __future__ import annotations

import asyncio
from typing import cast

import pytest

from deepseek_cordis import (
    AbortSignal,
    Context,
    CordisError,
    Fiber,
    FiberError,
    FiberState,
    current_context,
)

pytestmark = pytest.mark.asyncio


async def spin(turns: int = 5) -> None:
    for _ in range(turns):
        await asyncio.sleep(0)


async def test_cleanup_waits_for_tasks_that_still_use_required_services() -> None:
    root = Context()
    root.provide("database", "open")
    release = asyncio.Event()
    timeline: list[str] = []
    fiber = await root.inject(
        ["database"],
        lambda ctx, config: ctx.effect(lambda: lambda: timeline.append("cleaned")) and None,
    )

    async def work() -> None:
        await release.wait()
        timeline.append(f"task saw {fiber.ctx.require('database')}")

    task = fiber.task(work)
    disposal = asyncio.ensure_future(fiber.dispose())
    await spin()
    assert timeline == [] and not disposal.done()
    release.set()
    await asyncio.gather(task, disposal)
    assert timeline == ["task saw open", "cleaned"]
    await root.fiber.dispose()


async def test_provider_outlives_the_tasks_of_its_dependents() -> None:
    root = Context()
    release = asyncio.Event()
    timeline: list[str] = []

    def provide(ctx: Context, config: object) -> object:
        ctx.provide("database", object())
        return lambda: timeline.append("provider cleaned")

    async def work() -> None:
        await release.wait()
        timeline.append("dependent task")

    provider = await root.use(provide)
    consumer = await root.inject(["database"], lambda ctx, config: None)
    consumer.task(work)
    disposal = asyncio.ensure_future(provider.dispose())
    await spin()
    assert timeline == []
    release.set()
    await disposal
    assert timeline == ["dependent task", "provider cleaned"]
    await root.fiber.dispose()


async def test_signal_aborts_before_the_status_event_and_is_renewed_by_restart() -> None:
    root = Context()
    timeline: list[str] = []
    fiber = await root.use(lambda ctx, config: lambda: timeline.append("cleaned"))
    signal = fiber.signal
    assert signal is fiber.signal
    assert not signal.aborted

    def aborted() -> None:
        timeline.append(f"aborted in {fiber.state.name}")
        with pytest.raises(FiberError) as error:
            fiber.task(lambda: pytest.fail("rejected tasks must not run"))
        timeline.append(error.value.code)

    signal.add_callback(aborted)
    root.on(
        "internal/status",
        lambda changed, old: timeline.append(changed.state.name) if changed is fiber else None,
    )
    fiber.restart()
    assert signal.aborted
    assert timeline == ["aborted in UNLOADING", "NOT_LIVE", "UNLOADING"]
    await signal.wait()
    await fiber
    assert timeline[3:] == ["cleaned", "LOADING", "ACTIVE"]
    assert fiber.signal is not signal
    assert not fiber.signal.aborted
    await root.fiber.dispose()


async def test_tasks_are_rejected_once_unloading_starts() -> None:
    root = Context()
    release = asyncio.Event()
    fiber = await root.use(lambda ctx, config: None)
    fiber.task(release.wait)
    disposal = asyncio.ensure_future(fiber.dispose())
    await spin()
    assert fiber.state is FiberState.UNLOADING
    for state in (FiberState.UNLOADING, FiberState.DISPOSED):
        assert fiber.state is state
        with pytest.raises(FiberError) as error:
            fiber.task(lambda: pytest.fail("rejected tasks must not run"))
        assert error.value.code == "NOT_LIVE"
        assert fiber.signal.aborted
        release.set()
        await disposal
    await root.fiber.dispose()


async def test_task_whose_callback_starts_unloading_is_still_awaited() -> None:
    root = Context()
    release = asyncio.Event()
    timeline: list[str] = []
    fiber = await root.use(lambda ctx, config: lambda: timeline.append("cleaned"))

    def stop() -> object:
        fiber.dispose()
        return release.wait()

    task = fiber.task(stop)
    await spin()
    assert timeline == []
    release.set()
    await task
    await fiber.dispose()
    assert timeline == ["cleaned"]
    await root.fiber.dispose()


async def test_disposal_requested_while_loading_still_accepts_and_awaits_tasks() -> None:
    root = Context()
    loading, release = asyncio.Event(), asyncio.Event()
    timeline: list[str] = []

    async def setup(ctx: Context, config: object) -> object:
        loading.set()
        await release.wait()
        return lambda: timeline.append("cleaned")

    async def work() -> None:
        await fiber.signal.wait()
        timeline.append("task")

    fiber = root.use(setup)
    signal = fiber.signal
    await loading.wait()
    disposal = fiber.dispose()
    assert fiber.signal is signal and not signal.aborted
    fiber.task(work)
    release.set()
    await disposal
    assert signal.aborted
    assert timeline == ["task", "cleaned"]
    await root.fiber.dispose()


async def test_root_tasks_delay_root_disposal() -> None:
    root = Context()
    release = asyncio.Event()
    timeline: list[str] = []
    root.effect(lambda: lambda: timeline.append("cleaned"))
    signal = root.fiber.signal

    async def work() -> None:
        await release.wait()
        timeline.append("task")

    root.fiber.task(work)
    disposal = asyncio.ensure_future(root.fiber.dispose())
    await spin()
    assert signal.aborted and timeline == []
    release.set()
    await disposal
    assert timeline == ["task", "cleaned"]
    assert not root.fiber.signal.aborted


async def test_task_passes_results_and_errors_to_the_caller() -> None:
    root = Context()
    fiber = await root.use(lambda ctx, config: None)

    async def later() -> int:
        await asyncio.sleep(0)
        return 2

    async def fail() -> None:
        await asyncio.sleep(0)
        raise ValueError("async")

    def fail_now() -> None:
        raise ValueError("sync")

    assert await fiber.task(lambda: 1) == 1
    assert await fiber.task(later) == 2
    with pytest.raises(ValueError, match="sync"):
        fiber.task(fail_now)
    failure = fiber.task(fail)
    disposal = fiber.dispose()
    with pytest.raises(ValueError, match="async"):
        await failure
    await disposal
    assert fiber.cleanup_errors == ()
    await root.fiber.dispose()


async def test_cancelled_task_no_longer_delays_cleanup() -> None:
    root = Context()
    fiber = await root.use(lambda ctx, config: None)
    task = fiber.task(asyncio.Event().wait)
    disposal = asyncio.ensure_future(fiber.dispose())
    await spin()
    assert not disposal.done()
    task.cancel()
    await asyncio.wait_for(disposal, 1)
    assert task.cancelled()
    await root.fiber.dispose()


async def test_signal_can_cancel_a_task_and_forget_callbacks(
    caplog: pytest.LogCaptureFixture,
) -> None:
    root = Context()
    fiber = await root.use(lambda ctx, config: None)
    task = fiber.task(asyncio.Event().wait)
    calls: list[str] = []

    def broken() -> None:
        raise ValueError("callback")

    def forgotten() -> None:
        calls.append("forgotten")

    fiber.signal.add_callback(broken)
    fiber.signal.add_callback(forgotten)
    fiber.signal.add_callback(task.cancel)
    fiber.signal.remove_callback(forgotten)
    fiber.signal.remove_callback(forgotten)
    signal = fiber.signal
    await asyncio.wait_for(asyncio.ensure_future(fiber.dispose()), 1)
    assert task.cancelled()
    assert calls == []
    assert caplog.text.count("Abort callback failed") == 1
    signal.add_callback(lambda: calls.append("late"))
    assert calls == ["late"]
    await root.fiber.dispose()


async def test_task_runs_in_the_context_of_its_fiber() -> None:
    root = Context()
    fiber = await root.use(lambda ctx, config: None)
    seen: list[Context | None] = []

    async def work() -> None:
        seen.append(current_context())
        await asyncio.sleep(0)
        seen.append(current_context())

    with root.scope():
        await fiber.task(work)
        assert current_context() is root
    assert seen == [fiber.ctx, fiber.ctx]
    await root.fiber.dispose()


async def test_task_can_wait_for_its_own_activation() -> None:
    root = Context()
    states: list[FiberState] = []

    async def setup(ctx: Context, config: object) -> None:
        async def work() -> None:
            await ctx.fiber
            states.append(ctx.fiber.state)

        ctx.fiber.task(work)
        await spin()

    await root.use(setup)
    await spin()
    assert states == [FiberState.ACTIVE]
    await root.fiber.dispose()


@pytest.mark.parametrize("target", ["own", "parent", "root", "provider"])
async def test_task_cannot_wait_for_unloading_that_waits_for_it(target: str) -> None:
    root = Context()
    provider = await root.use(lambda ctx, config: ctx.provide("database", object()) and None)
    parent = await root.inject(["database"], lambda ctx, config: None)
    child = await parent.ctx.inject(["database"], lambda ctx, config: None)
    stopped = {"own": child, "parent": parent, "root": root.fiber, "provider": provider}[target]

    async def work() -> str:
        with pytest.raises(CordisError) as error:
            await stopped.dispose()
        return error.value.code

    assert await asyncio.wait_for(child.task(work), 1) == "REENTRANT_AWAIT"
    await asyncio.wait_for(asyncio.ensure_future(stopped.dispose()), 1)
    assert not child.is_live
    await asyncio.wait_for(asyncio.ensure_future(root.fiber.dispose()), 1)
    assert not child.cleanup_errors and not parent.cleanup_errors


async def test_task_waiting_for_a_failing_activation_is_released() -> None:
    root = Context()
    release = asyncio.Event()
    codes: list[str] = []

    async def setup(ctx: Context, config: object) -> None:
        async def work() -> None:
            with pytest.raises(CordisError) as error:
                await ctx.fiber
            codes.append(error.value.code)

        ctx.fiber.task(work)
        await release.wait()
        raise ValueError("startup")

    fiber = root.use(setup)
    await spin()
    release.set()
    with pytest.raises(ValueError, match="startup"):
        await asyncio.wait_for(fiber.wait(), 1)
    assert codes == ["REENTRANT_AWAIT"]
    await root.fiber.dispose()


async def test_task_can_request_disposal_without_waiting() -> None:
    root = Context()
    timeline: list[str] = []
    parent = await root.use(lambda ctx, config: lambda: timeline.append("parent cleaned"))

    async def slow_cleanup() -> None:
        await asyncio.sleep(0)
        timeline.append("child cleaned")

    child = await parent.ctx.use(lambda ctx, config: slow_cleanup)

    async def work() -> None:
        parent.dispose()
        await asyncio.sleep(0)
        timeline.append("task finished")

    await child.task(work)
    await asyncio.wait_for(asyncio.ensure_future(parent.dispose()), 1)
    assert timeline[0] == "task finished"
    assert sorted(timeline[1:]) == ["child cleaned", "parent cleaned"]
    assert not parent.cleanup_errors and not child.cleanup_errors
    await root.fiber.dispose()


async def test_invalid_callbacks_are_rejected() -> None:
    root = Context()
    with pytest.raises(TypeError):
        root.fiber.task(cast("type[object]", 1))
    with pytest.raises(TypeError):
        AbortSignal().add_callback(cast("type[object]", 1))


async def test_settled_tasks_are_not_retained() -> None:
    root = Context()
    fiber: Fiber = await root.use(lambda ctx, config: None)
    await fiber.task(lambda: None)
    await asyncio.sleep(0)
    assert fiber._execution is not None and not fiber._execution.tasks
    await root.fiber.dispose()


async def test_dropped_failure_is_observed_once_and_cancellation_is_quiet(
    caplog: pytest.LogCaptureFixture,
) -> None:
    root = Context()
    failure = ValueError("background")

    async def fail() -> None:
        await asyncio.sleep(0)
        raise failure

    root.fiber.task(fail)
    root.fiber.task(asyncio.Event().wait).cancel()
    await root.fiber.dispose()
    errors = [(record.name, record.exc_info[1]) for record in caplog.records if record.exc_info]
    assert errors == [("deepseek_cordis.tasks", failure)]
    assert not root.fiber.cleanup_errors


async def test_abort_callbacks_must_be_synchronous(caplog: pytest.LogCaptureFixture) -> None:
    root = Context()
    signal = root.fiber.signal
    calls: list[str] = []

    async def callback() -> None:
        calls.append("async")

    with pytest.raises(TypeError, match="synchronous"):
        signal.add_callback(callback)
    signal.add_callback(lambda: callback())
    signal.add_callback(lambda: calls.append("sync"))
    await root.fiber.dispose()
    assert calls == ["sync"]
    assert "awaitable" in caplog.text


async def test_replaced_binding_keeps_provider_open_until_old_tasks_settle() -> None:
    root = Context()
    release = asyncio.Event()
    order: list[object] = []
    provider = await root.use(lambda ctx, config: lambda: order.append("closed"))
    original = provider.ctx.provide("db", "old")
    consumer = await root.inject(["db"], lambda ctx, config: None)

    async def work() -> None:
        await release.wait()
        order.append(consumer.ctx.require("db"))

    task = consumer.task(work)
    signal = consumer.signal
    retiring = original()
    assert retiring is not None
    await asyncio.wait_for(signal.wait(), 1)
    provider.ctx.provide("db", "new")
    disposal = provider.dispose()
    await spin()
    release.set()
    await asyncio.wait_for(asyncio.gather(task, retiring, disposal), 1)
    assert order == ["old", "closed"]
    await root.fiber.dispose()


async def test_eager_factory_cannot_unload_before_a_task_is_registered() -> None:
    eager = getattr(asyncio, "eager_task_factory", None)
    if eager is None:
        pytest.skip("asyncio.eager_task_factory requires Python 3.12")
    root = Context()
    order: list[str] = []
    release = asyncio.Event()
    loop = asyncio.get_running_loop()
    previous = loop.get_task_factory()
    loop.set_task_factory(eager)
    try:
        fiber = await root.use(lambda ctx, config: lambda: order.append("closed"))

        def work() -> object:
            fiber.dispose()
            return release.wait()

        task = fiber.task(work)
        try:
            await spin()
            assert not order and not task.done()
        finally:
            release.set()
        await task
        await fiber.dispose()
        assert order == ["closed"]
        await root.fiber.dispose()
        assert root.fiber.is_ready
    finally:
        loop.set_task_factory(previous)
