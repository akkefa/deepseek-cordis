# ADR 0021: Harness 4.3 lifecycle, event and scope contracts

Status: accepted for 0.3.0. Replaces parts of ADRs [0003](0003-fiber-lifecycle.md),
[0006](0006-reactive-services.md), [0008](0008-owned-events.md),
[0009](0009-scoped-services.md) and [0020](0020-upstream-fixes.md).

## Context

Harness `c66d095` (vendored Cordis 4.3.1-alpha.1) changed contracts that Python had ported
from `ce7073d`. Most of them came from Cordis pull requests that Harness imported one by
one. The [2026-12-30 audit](../upstream-audit-2026-12-30.md) lists the sources.

ADR 0020 declined the new config priority and isolation rule because only Cordis had them.
Harness has had both since `1511a6e`, so that reason no longer holds.

## Decision

Follow Harness for:

- Effects, listeners, tasks and child plugins, which need a LOADING or ACTIVE Fiber.
- Fiber identity (`id`), liveness (`is_live`), readiness (`is_ready`) and disposal
  (`is_disposed`) as separate facts.
- A retained startup failure that only `update()` clears. This replaces the retry on
  restart or notification in ADRs 0003 and 0006.
- `update()` with `internal/commit` and `internal/update`, `task()` and `signal`.
- `emit` running every listener, `False` as a bail result, and skipping listeners removed
  during a dispatch. This replaces those parts of ADR 0008.
- Injected config below `ctx.intercept()`, and isolation as a boundary even with the same
  label. This replaces the injection layers in ADR 0009 and the refusals in ADR 0020.

## Python-specific choices

- **Errors.** `FiberError` (NOT_LIVE, DISPOSED) is a subclass of `CordisError`. Harness
  renamed the class, but Python uses `CordisError` for six codes without a Harness
  equivalent, and existing `except CordisError` clauses keep working.
- **AbortSignal.** A small class with `aborted`, `wait()`, `add_callback()` and
  `remove_callback()`. A callback added after the abort runs at once; JavaScript would
  never call it, which makes late registration easy to get wrong.
- **Tasks.** `task()` returns an `asyncio.Task` that runs in the Fiber's context. Unloading
  waits for it and never cancels it. The caller may cancel it.
- **Waits that cannot finish.** A task that awaits unloading that waits for the task gets
  REENTRANT_AWAIT. In JavaScript it hangs. A task may await its own activation, as in Harness.
- **Update listeners** receive `(fiber, config, next_)`. Harness passes the Fiber as `this`.
- **Update failures** from listeners are logged as well as raised, because a caller may drop
  the awaitable. Startup failures are logged once, by the Fiber.
- **Status observers.** Errors raised by `internal/status` listeners are logged. Harness
  passes them to the code that requested the transition. Before this change such an error
  left a Python Fiber in UNLOADING forever.
- **emit** raises `ExceptionGroup` and still rejects awaitable results. KeyboardInterrupt,
  SystemExit and cancellation stop the dispatch at once instead of joining the group.
- **Old names stay without a runtime warning**, as in Harness: `ctx.plugin()`, `fiber.uid`
  and `fiber.assert_active()`. Python also keeps `Service.resolve_config()`,
  `Service.merge_config()` and `is_bailed()`, which Harness removed, because they are public
  and cheap to support.
- **Not ported:** treating `.` as `:` in service names. Harness plans to remove it, and
  Python has no associated property access that needs it.

## Consequences

Several changes break existing code, so they ship in a minor release with a migration table
in the changelog. The config priority changes results without an error, so it needs the most
attention from users.

A task that never settles blocks unloading, like a setup that never settles. Long-running
tasks have to watch their signal.

## Validation

`tests/test_tasks.py` and `tests/test_update.py` adapt the Harness and Cordis tests for the
new APIs. The audit records the comparison with Harness's published package, the randomized
lifecycle runs and the deliberate-breakage check.
