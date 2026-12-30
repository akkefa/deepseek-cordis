# Fiber lifecycle

Fibers own plugin setup, reversible effects and nested mounts. Context.use
is the normal mounting API; direct Fiber construction remains a low-level option.
See the [effect engine](effects.md). The reference is `fiber.ts` in Harness, with its
local lifecycle patches, at the "Ported through" commit in
[upstream sync](upstream-sync.md).

```python
import asyncio
from deepseek_cordis import Context, Fiber


async def setup(ctx: Context, config: object) -> object:
    print("start", ctx.fiber.name)
    return lambda: print("stop")


async def main() -> None:
    root = Context()
    fiber = Fiber(root, setup, name="example")
    await fiber
    await fiber.restart()
    await fiber.dispose()
    await root.fiber.dispose()


asyncio.run(main())
```

## Public API

| API | Contract |
|---|---|
| ctx.fiber | Root Fiber or mounted owner; inherited by ordinary extensions |
| Fiber(parent, setup, config=None, name=None) | Low-level eager mount on running loop; callback receives ctx/config |
| fiber.ctx | New owning Context under parent; its ordinary extensions share this Fiber |
| fiber.parent | Mounting Context |
| fiber.id | Root 0; child number per root; kept across restarts and after disposal |
| fiber.state | Read-only six-state enum with Harness numeric values |
| fiber.is_live | LOADING or ACTIVE: accepts effects, listeners, tasks and child plugins |
| fiber.is_ready | ACTIVE: provides its services |
| fiber.is_disposed | Permanent disposal was requested; a loading Fiber stays live until it unloads |
| fiber.assert_live() | Raise `FiberError("NOT_LIVE")` unless the Fiber is live |
| fiber.uid, fiber.assert_active() | Deprecated. uid is id, or None once disposed; assert_active is assert_live |
| fiber.config | Latest resolved config; raw input until first successful validation |
| fiber.raw_config | Retained caller input by identity; assignment affects the next activation without reloading and stays legal after disposal |
| fiber.effective_config | Resolved object of the latest activation, or of a later update applied in place |
| fiber.resolve_config(candidate) | Resolve and validate without publishing or replacing retained input |
| fiber.update(config, *, no_save=False) | Request new config; the only way to retry a FAILED Fiber |
| fiber.task(callback) | Run background work that delays cleanup until it settles; returns an asyncio.Task |
| fiber.signal | AbortSignal of the current activation; already aborted when not live |
| fiber.inject | Mutable ordered dependency map; publication observers may extend it before activation |
| fiber.entry | Loader entry associated before publication, inherited by nested plugins |
| fiber.error | Retained setup failure; only update() clears it |
| fiber.cleanup_errors | Immutable snapshot of contained cleanup failures over lifetime |
| await fiber / fiber.wait() | Settle current transitions; return Fiber or raise setup failure |
| fiber.restart() | Immediately request unload/reload; return the same awaitable Fiber; no effect on a FAILED Fiber |
| fiber.dispose() | Immediately request disposal; returned awaitable joins teardown |
| fiber.add_cleanup(callback) | Minimal owned callback registration; no manual disposer returned |

Setup may be sync/async and return None, cleanup callbacks, generators or
composed effect results. It is registered as a labeled effect and uses the shared
effect runner. Registry mounts normalize plugin forms and activate from required
service bindings. Direct Fiber construction has no plugin declaration/validator.
Registry mounts publish `internal/plugin` while still PENDING, before their first
service refresh, and again when disposal starts. During the second notification
`is_disposed` is already true, but an ACTIVE provider remains ready until it enters
UNLOADING. State changes publish `internal/status(fiber, old_state)`. Status
observers can request a restart, update or disposal. Their exceptions, including
`asyncio.CancelledError`, are logged and do not interrupt teardown.

An observer that adds `fiber.inject[name] = {...}` while the Fiber is PENDING adds both
the requirement and its service config, as in Harness.

## Transitions

```mermaid
stateDiagram-v2
    PENDING --> LOADING: available epoch
    LOADING --> ACTIVE: setup settles with same epoch
    LOADING --> UNLOADING: error, stale epoch or disposal
    ACTIVE --> UNLOADING: epoch change, restart or disposal
    UNLOADING --> PENDING: unavailable epoch
    UNLOADING --> FAILED: retained setup error
    UNLOADING --> LOADING: available epoch
    UNLOADING --> DISPOSED: disposal
    FAILED --> LOADING: update
    PENDING --> DISPOSED: disposal
    FAILED --> DISPOSED: disposal
```

A PENDING or FAILED Fiber owns nothing, so its disposal skips UNLOADING.

Each activation captures its required bindings and restart revision **before** it
publishes LOADING. Together these identify the activation's epoch. A service refresh
with the same epoch does nothing. A change during setup waits for setup to finish;
returning to the same epoch can preserve the activation. An explicit restart always
changes the revision. Even a restart requested immediately after `ctx.use()` drains
any effects and tasks already registered for that first activation.

A pending Fiber is already settled: awaiting it does not wait for future
providers. Setup/config is not run for an unavailable epoch or a child disposed
before the first checkpoint. Failure sets FAILED after rollback; wait rethrows
its error. As in Harness, restart and dependency changes are then ignored until
`update()` clears the error. Cordis 4.0.0-rc.16 differs: its restart retries a failed
Fiber.

## Updating configuration

`fiber.update(config)` requests new raw config immediately and returns an awaitable
that joins the result. When the Fiber has an activation target, including during
LOADING and a restart with available dependencies, the steps are:

1. The candidate is resolved and validated. An invalid one raises here and changes nothing.
2. `internal/commit(fiber, config)` is published, unless `no_save=True`.
3. `internal/update(fiber, resolved, next_)` listeners run. If none of them keeps the
   plugin running by returning without calling `next_()`, the Fiber restarts.

Without an activation target (PENDING, FAILED or unloading after dependency loss),
the Fiber skips steps 1 and 3. It retains the new input and validates it when it
next loads. `internal/commit` can therefore receive unvalidated input in this case.

When several restarts overlap, the next activation uses the latest config, and
callers awaiting those restarts settle with that result. An in-place update is published to `config` and
`effective_config` after its listeners finish, unless a restart, disposal or newer config
overtook it. Dropping the awaitable is safe: listeners still run and their errors are logged.

```python
def plugin(ctx, config):
    def apply(fiber, config, next_):
        if config["port"] == fiber.config["port"]:
            return None  # Applied in place.
        return next_()  # Restart.

    ctx.on("internal/update", apply)
```

## Background tasks

`fiber.task(callback)` calls the callback now, in the Fiber's context, and returns an
`asyncio.Task` for its result. Unloading waits for these tasks before it releases effects,
children and required services. It never cancels them, so long-running work should watch
`fiber.signal`:

- `signal.aborted` is True as soon as unloading starts, before `internal/status`.
- `await signal.wait()` returns when unloading starts.
- `signal.add_callback(callback)` calls back at that moment; for example, pass `task.cancel`.
  A late registration runs immediately. Callbacks must be synchronous and must not restart,
  update or dispose the Fiber. Exceptions, including `CancelledError`, are logged; the
  remaining callbacks still run. Use `signal.remove_callback(callback)` to unregister.

A signal and its tasks belong to one activation. An in-place update keeps them; a restart
gets a new signal. A synchronous callback error escapes `task()` immediately. A failure
of the returned task is logged and still raised by `await task`. Cancellation counts
as settlement and is not logged as a failure.

A task may await its own Fiber's activation. Do not make setup await that same task.
If a task needs to stop its owner, a parent or a direct or indirect provider, request
disposal without awaiting it. Awaiting a teardown that depends on the task raises
`CordisError` with code `REENTRANT_AWAIT`. This also applies to withdrawal of a required
service via its registration handle. The request still takes effect.

## Ownership and teardown

Root Context constructs an ACTIVE root Fiber synchronously without a loop.
Ordinary extend views inherit root/owner/Fiber. A child mount creates a fresh
context which owns itself and binds the child Fiber; children mounted below
that context are registered in its Fiber before any setup can execute.

`add_cleanup` is legal only while LOADING or ACTIVE. Cleanup returned by setup is
retained even if disposal was requested while setup was awaiting. Unloading first
drains consumers of the Fiber's services, then its own tasks, then its effects and
child mounts. That order also applies to callbacks yielded by a failed plugin.
The Fiber releases its own required service snapshot last.

Teardown snapshots callbacks in reverse registration order and awaits them
concurrently; completion order is not globally LIFO. Each callback error is
logged and retained without starving siblings. Child disposal removes its
parent cleanup registration after teardown settles. A parent snapshot joins
child disposal already in flight. Repeated child disposal also joins, and never
runs its cleanup twice. This joined repeated await is a deliberate Python API
adaptation from Harness's single-shot public effect disposer.

Root fiber.dispose retains restart semantics: it drains registered callbacks
and children and returns ACTIVE with id 0. It is not a terminal runtime close.
There is no Context.dispose yet; terminal shutdown must be a later deliberate
API decision. Child disposal is terminal and does not raise prior setup failures;
await fiber continues to surface them, as the source retains that diagnostic.

## Python async choices

Mount/transition requests require one running loop. The root becomes loop-bound
on first mounting/transition work. Moving a live runtime between loops raises
RuntimeError; no lock is intended to protect use from another thread.

One private Task per Fiber serializes transitions. Requests mutate the desired
epoch immediately, so calls made without awaiting still invalidate stale work.
The returned disposal object creates its coroutine only when awaited; dropping
a request creates no unawaited-coroutine warning. Waiters shield the transition
Task: cancellation of a caller does not cancel setup/teardown. A setup callback
that raises CancelledError is a retained setup failure and triggers rollback.
Setup tasks are not forcibly cancelled on dependency loss or disposal, matching
the source's wait-for-setup behavior; a callback that never settles blocks drain.

The lifecycle driver yields before loading or unloading, including under Python 3.12+'s
`asyncio.eager_task_factory`. This lets a task callback request disposal before the
callback returns, without letting cleanup run before the task has been registered.

The wait guard follows ownership, committed service dependencies and outstanding
lifecycle waits. It rejects the wait that would close a cycle, not the owner's duty
to finish cleanup. A watcher started with `asyncio.create_task()` no longer counts as
part of setup after setup returns. Such watchers still need explicit cleanup. The
guard cannot detect arbitrary application-level waits on events or locks. See
[ADR 0022](adr/0022-lifecycle-waits.md).

## Test evidence and limits

See [lifecycle regressions](../tests/test_lifecycle_edges.py), [tasks](../tests/test_tasks.py)
and [updates](../tests/test_update.py) for executable examples. The
[compatibility matrix](compatibility.md) records current test counts and limits.

## Reactive dependencies (Phase 5)

Registered mounts now derive their epochs from required service bindings.
Missing dependencies settle PENDING; await never waits for a future provider.
Provider activation schedules consumers; await those consumers separately to
settle their work. Availability loss invalidates loading and unloads active
consumers, retaining their original binding snapshot until teardown completes.
Restoration loads a new snapshot. Restart rechecks requirements. Direct Fiber
mounts remain the low-level API without declarations or registry notifications.

## Configuration validation (Phase 10)

Validation runs after the loading checkpoint and dependency snapshot, before
setup. Failure uses existing FAILED/error/draining behavior; restart and update
validate raw input again. A disposed or stale activation never enters setup. Direct low-level
Fibers have no validator. Read [config.md](config.md) for the protocol and boundaries.
