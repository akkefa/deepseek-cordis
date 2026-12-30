# Changelog

## 0.3.0

Follows DeepSeek Harness `c66d095` (vendored Cordis 4.3.1-alpha.1). See
the [upstream audit](docs/upstream-audit-2026-12-30.md),
[ADR 0021](docs/adr/0021-harness-4-3-contracts.md) and
[ADR 0022](docs/adr/0022-lifecycle-waits.md).

Breaking changes:

- **Config given in `inject` no longer overrides `ctx.intercept()`.** It now has the lowest
  priority. This changes results without raising an error, so check it first.
- `emit` calls every listener, then raises an `ExceptionGroup`. It used to stop at the first
  error and raise it directly. A failing `internal/plugin` listener reaches `ctx.use()` the
  same way.
- `bail` and `serial` stop at `False`. Only `None` continues.
- A listener removed during a dispatch is skipped if its turn has not come.
- Effects, listeners, services and child plugins need a LOADING or ACTIVE Fiber. Registering
  them on a PENDING or FAILED Fiber raises `FiberError("NOT_LIVE")`.
- `restart()` and returning dependencies no longer retry a FAILED Fiber. Only `update()` does.
- The `INACTIVE_EFFECT` code is replaced by `NOT_LIVE` and `DISPOSED`. `fiber.assert_active()`
  now also fails while a Fiber is PENDING, FAILED or UNLOADING.
- A view made with `ctx.isolate()` no longer sees the enclosing plugin's injected service when
  it reuses the same label.

Migration:

| If your code | Change it to |
|---|---|
| Overrides an outer `ctx.intercept()` through `inject` config | Call `ctx.intercept()` inside the plugin |
| Catches a listener's error around `emit` | Catch `ExceptionGroup`, or use `except*` |
| Returns `False` from a bail or serial listener to continue | Return `None` |
| Registers effects from an `internal/plugin` listener | Use `internal/status` and wait for LOADING |
| Calls `restart()` to retry a failed plugin | Call `update(fiber.raw_config)` |
| Checks for `INACTIVE_EFFECT` | Check for `NOT_LIVE` when registering, `DISPOSED` when restarting |

Additions:

- `Fiber.update()` changes config. A loaded Fiber validates first, publishes `internal/commit`,
  lets `internal/update` listeners apply the change in place, and otherwise restarts.
  PENDING and FAILED Fibers validate when they next load.
- `Fiber.task()` runs background work that finishes before cleanup, and `Fiber.signal` tells
  it when unloading starts. `AbortSignal` callbacks are synchronous. Background task errors
  are logged and still reach callers awaiting the task.
- `ctx.use()`, `Fiber.id`, `Fiber.is_live`, `Fiber.is_ready`, `Fiber.is_disposed`,
  `Fiber.assert_live()`, `FiberError`, `Service.resolve_intercept()` and
  `Service.merge_intercept()`.
- New example `examples/background_task.py`.

Deprecated, still working and without a runtime warning: `ctx.plugin()`, `Fiber.uid`,
`Fiber.assert_active()`, `Service.resolve_config()` and `Service.merge_config()`.

Fixes:

- A status listener can request a restart, update or disposal without losing or duplicating
  the transition. Errors and `CancelledError` from status or abort callbacks are logged
  without stranding teardown.
- Restarts preserve validation during `internal/status` and drain the previous activation
  even when requested immediately after mounting. Eager task factories are supported.
- Failed generator plugins stop their tasks before running the cleanup callbacks they yielded.
- Parents join child cleanup even when a child requested the restart. A replaced service
  stays available to its existing consumers through their task and cleanup drain.
- Cyclic lifecycle and service withdrawal waits raise `REENTRANT_AWAIT` without cancelling
  cleanup. Background watchers no longer inherit a finished setup's wait restrictions.

## 0.2.0

Breaking changes:

- `Fiber.inject` is now a mutable ordered `dict` mapping each dependency name to its
  intercept configuration (or `None`), instead of a `tuple[str, ...]` of names.
  Membership tests and iteration over names still work; code that indexes, compares
  with a tuple or concatenates it must use `tuple(fiber.inject)`.
- A waterfall listener that calls its `next_` continuation twice now raises
  `RuntimeError("next() called multiple times")`. Previously the second call
  advanced the shared queue and could run the terminal again.

Additions:

- Audited Harness `ce7073d` (vendored Cordis 4.0.6-alpha.1) and Cordis `d8b7ea1`;
  see `docs/upstream-audit-2026-10-31.md`.
- Added public `Events.dispatch()` and `Fiber.assert_active()` equivalents of the
  official Cordis APIs while retaining the existing private compatibility surface.
- Added `internal/plugin` creation/disposal publication and `internal/status`
  transitions with official PENDING-before-activation ordering, mutable dependency
  injection, publication rollback, observer-failure containment and parent/child
  cleanup joining.
- Added non-publishing `Fiber.resolve_config()`, assignable `raw_config` (also after
  disposal, as in Harness), `effective_config`, and `internal/config` interception.
- Loader-created fibers now expose their originating `PluginEntry` as `fiber.entry`
  before publication and activation.
- Documented the remaining deliberate differences from current Harness: restart can
  still recover a FAILED Fiber because `Fiber.update()` is not implemented, and
  intercept configuration includes dependencies added by `internal/plugin`
  observers.

## 0.1.2

- The package logger now has a `NullHandler`, and modules log through their own
  child loggers, so unconfigured applications stay quiet.

- Audited Cordis `bd427d0` and Harness `f3803c9`. No runtime port was needed.
  Added regressions for the upstream async-generator effect close fix. Recorded
  the Harness config-access API as deferred.

## 0.1.1 

- Providers now wait for committed dependent cleanup before closing resources,
  including consumers already removed from the registry.

- Restart revisions prevent superseded setup from satisfying or failing a newer
  restart. Added lifecycle regressions and a source-indexed upstream audit.
  
- Adopted Cordis parallel-event diagnostics fixes: telemetry now reports
  `parallel` instead of `emit`, and grouped failures identify the event.
  Observers matching the old mode or exact error text need updating.
  Listener scheduling, exception members and public signatures are unchanged.

## 0.1.0 

- Completed the deepseek-cordis rebrand: Python imports and source package are
  deepseek_cordis, repository/documentation links target akkefa/deepseek-cordis,
  and logger/context metadata identifiers use the new namespace.

- Selected deepseek-cordis as the PyPI distribution name after pending publisher
  registration; the later full rebrand changed imports to deepseek_cordis.
- Updated archive and installed-distribution checks for the distinct distribution
  and import names, normalized artifact names, and release/documentation links.

- Added matching-version GitHub tag releases to PyPI through Trusted Publishing,
  gated by reusable CI and isolated build artifacts; documented one-time setup.
- Added release-tag guard tests and made clean-wheel version checks read package
  metadata so future releases do not require a hardcoded checker edit.

- Phase 15: GitHub Actions checks for Python 3.11, 3.12 and 3.13; locked tools,
  warnings-as-errors tests, lint/format/type checks, builds, distribution audits,
  strict metadata validation and isolated wheel installation.
- Expanded contribution guidance and GitHub readiness checklist. Source archives
  now include CONTRIBUTING.md; runtime behavior and dependencies are unchanged.

- Added opt-in packaging tools, strict metadata validation, and reproducible
  archive and clean-wheel installation checkers.

- Phase 14: alpha package metadata/version, project URLs, package-index README,
  explicit source archive contents, distribution integrity checks and clean wheel
  installation verification. Zero runtime dependencies and no implemented extras.
- Package artifacts are prepared locally; nothing is uploaded or published.

- Phase 13: README ownership-first walkthrough, checkout installation, services,
  dependency/reactive lifecycle, effects, events, waterfall and lifecycle diagram.
- Mental-model guide, ordered index for 16 runnable examples, five beginner examples,
  current guide wording and attribution; no runtime behavior changes.

- Phase 12: 23 pinned-source behavioral compatibility cases and a catalog integrity
  check; 72 classified source tests with commits, lines, fingerprints and Python
  evidence. Current compatibility matrix replaces stale status with explicit gaps.
- Historical phase evidence moved to compatibility-history.md; pinned decorator
  source wording corrected. No runtime behavior changed and no full parity claim made.

- Phase 11: separate deterministic Loader, PluginEntry records/config rows, explicit
  Python imports, batch ownership and actual Fiber inspection, preflight/rollback,
  dependency settlement and cancellation cleanup; 34 new cases, guide, ADR and example.
- Discovery, file formats, nested configuration groups, expressions/update hooks
  and HMR remain deferred. No runtime dependencies added.

- Phase 10: synchronous ConfigValidator protocol, structured ValidationIssue /
  ValidationError, raw and resolved Fiber config, validation before each valid
  activation, failure cleanup/restart recovery, 27 new cases, guide, ADR and example.
- No schema runtime dependencies; async validation, loader expression/update hooks
  and schema-aware operation config merging remain future work.

- Phase 9: immutable PluginMeta, PluginSpec, identity-preserving plugin_meta
  decorator, inspect_plugin, per-runtime/per-mount snapshots, Service provide-name
  fallback, 30 metadata cases, guide, ADR and runnable example.
- Explicit declarations replace conventional attributes; provide/intercept remain
  descriptive for generic plugins. Validator execution and automatic method
  injection remain deferred.

- Phase 8: identity ScopeLabel isolation, slot-specific reactive notifications,
  owned bindings separated from dependency snapshots, inherited/copied intercept
  mappings and inject config, Service config merge/filter helpers, task-local
  caller scopes across setup/cleanup/events, 31 scope test cases, docs and example.
- Deliberate scope strengthening: slots key by service name plus label; require
  verifies snapshot labels to prevent crossing changed isolation boundaries.


- Phase 7: scoped Events facade, owned on/once, prepend/global/filter options,
  emit/parallel/serial/bail/waterfall, dispatch diagnostics, 57 event test cases,
  guide, ADR and runnable example.
- Python event policy: emit/bail reject awaitable results; async waterfall bridges
  synchronous tails; once guards recursive stale snapshots. Async dispatch is
  caller-owned and cancellable, distinct from shielded Fiber lifecycle waits.


- Phase 6: exported Service base class with declared/overridden name, defining
  context, original config, owned registration, start/check hooks and native
  callable subclasses; 25 service-class cases, guide, ADR and runnable example.


- Phase 5: owned service bindings, get/set/require, reactive inject declarations,
  activation/cleanup snapshots, provider availability notifications, joined
  dependent teardown, 41 service cases, guide, ADR and runnable example.
- Intentional compatibility strengthening: binding generation epochs detect
  same-provider replacement during loading; structural ancestors are excluded
  from service-removal joins to prevent awaiting their own cleanup.


- Phase 4: root-local Registry, Context.plugin mounting, shared PluginRuntime
  inspection, function/object/class forms, synchronous unregister with joined
  teardown, 26 registry test cases, guide, ADR and runnable example.

- Phase 3: Context/Fiber effects, nested sync/async collection, rollback and
  joined in-flight cleanup, immutable diagnostics, 29 effect test cases and docs.
- Deliberate compatibility deviation: drain remaining nested cleanup callbacks
  after errors, then report single/aggregated failures.

- Phase 2: root and mounted Fiber ownership, serialized lifecycle epochs,
  setup/cleanup rollback, await/restart/disposal, reentrancy/cancellation policy,
  30 Fiber tests, guide, ADR and example.

- Phase 1: public Context with root/parent/owner identity, read-only inherited
  metadata, shallow-copy extend, Context tests, guide, example and design ADR.

- Phase 0: source audit, compatibility plan, uv-managed typed package scaffold,
  development checks, and import smoke test.
- Kernel event publication hooks, advanced method reflection and tracing remain future work; no release published.
