# ADR 0022: Separate lifecycle requests from waits

Status: accepted for 0.3.0. Replaces the executing-owner exclusion in
[ADR 0006](0006-reactive-services.md) and [ADR 0020](0020-upstream-fixes.md).
Clarifies the task and signal contracts in [ADR 0021](0021-harness-4-3-contracts.md).

## Context

The [4.3 port](../upstream-audit-2026-12-30.md) added tasks that must settle before
cleanup. A consumer can request its provider's disposal and still need the provider
while it finishes. Treating the request as a wait closed resources early. Conversely,
awaiting that disposal from the consumer's task would wait for the task itself.

Python copies context variables into new tasks. A parent restarted by its child could
inherit the child's setup context, reject the parent's required wait for that child
and start the next activation too early. An independent watcher could also inherit a
setup that had already finished.

## Decision

Follow Harness `c66d095` (`vendor/cordis/src/fiber.ts` and `reflect.ts`):

- Commit the dependency snapshot and restart revision before publishing LOADING.
  A restart with available dependencies never publishes a temporarily absent target.
- On unloading, abort the signal, notify observers and dependents, then wait for
  dependent teardown and owned tasks before disposing effects. This includes the
  disposers yielded by a plugin whose setup failed. An independent `ctx.effect()`
  still rolls back its own failed setup immediately.
- Keep retired provisions until their consumers finish, even after a replacement
  occupies the same slot.

Python-specific rules:

- A lifecycle driver starts with the application's context variables but without the
  requester's execution path. It yields before acting, even under an eager task factory.
  Work entries expire when the corresponding setup, cleanup or task finishes.
- `_ownership.py` follows parents, committed providers and outstanding public waits.
  A public await that would block its own completion raises `CordisError` with code
  `REENTRANT_AWAIT`. A background task can wait for activation until unloading would
  create a cycle. Cancelling a waiter removes its wait without cancelling the driver.
- The request still takes effect. Structural owners always join children and collected
  effects. A service withdrawal still waits for the requesting consumer; only the
  provider and its structural ancestors are excluded from its dependent drain.
- Status and abort callbacks cannot interrupt teardown by raising `CancelledError`.
  Abort callbacks must be synchronous. Task failures are retrieved and logged, and
  remain observable by awaiting the task. Task cancellation is not a cleanup failure.

This guard cannot detect arbitrary application waits, such as two events that only
the other task can set. A plugin must still arrange for its background work to stop.

## Evidence

`tests/test_lifecycle_edges.py`, `tests/test_tasks.py` and `tests/test_effects.py`
cover the cases above, including mutual disposal, service withdrawal through a
collected effect, watcher updates and Python 3.12+ eager execution. The source-test
catalog remains pinned; these are supplemental regressions.
