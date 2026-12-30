# Owned event listeners and dispatch

Each Context exposes on/once/emit/parallel/serial/bail/waterfall and a scoped
events facade with those same operations. Context views share their root's
listener store, but registration belongs to the calling view's Fiber. Separate
roots have independent buses. Event names are nonempty strings.

```python
listener = ctx.on("message", lambda value: print(value))
ctx.emit("message", "hello")
listener()  # synchronous manual removal; repeated calls return None
```

on and once return owned Effects, not bool-valued disposers. Owner unload,
restart, dependency loss, setup rollback and parent disposal remove listeners.
Registration needs a LOADING or ACTIVE owner; other states raise FiberError("NOT_LIVE").
Use prepend=True for insertion before existing listeners. Duplicate callbacks
have distinct registrations; each handle removes only its own entry. Once
removes before invoking its callback, so exceptions and nested or concurrent
delivery cannot invoke it a second time.

Every dispatch snapshots selected callbacks before invoking them. A listener removed
before its turn is skipped, and in a waterfall the chain continues with the next one.
New listeners wait until the next dispatch.
Ordinary child dispatch reaches sibling/root listeners without implicit filtering.
`ctx.events.dispatch(mode, name, args, filter_)` exposes that uninvoked snapshot
for official-Cordis call sites that must contain failures per listener. Its callbacks
follow the same removal rule.

| Mode | Result and ordering |
|---|---|
| emit | Calls every listener inline in registration order; ignores synchronous values; then groups all errors |
| bail | Calls inline until a result is not None; returns it or None |
| parallel | Awaits all concurrently; ignores successful values; groups all failures after settlement |
| serial | Awaits one at a time until a bail result/error; returns result or None |
| waterfall | Wraps a terminal with middleware; outermost return is the result; omission of next vetoes |

Bail uses identity, not truthiness: only None continues. False, 0 and empty
strings/lists/dicts all bail. Returned exception objects are ordinary values; only
raised exceptions count as failures. emit and parallel group even one error, using
ExceptionGroup; parallel uses BaseExceptionGroup when cancellation exceptions occur.
emit does not hold back KeyboardInterrupt, SystemExit or cancellation: those stop the
dispatch at once.

Python async callbacks do not run when merely called. Therefore emit/bail reject
awaitable results with TypeError and close bare coroutine results to avoid leaks. In
emit that TypeError joins the other errors.
Use parallel/serial for async listeners. Already-created Tasks/Futures are not
cancelled by this rejection; their creator still owns them. Sync callback prefixes
may already have run before a returned awaitable is rejected.

Async dispatch belongs to its caller. Await it; cancellation propagates to its
awaited callbacks and their finally blocks. Disposing a listener's owner removes
the registration but does not join an already-started dispatch. A callback that has
started keeps running after removal. Use owned effects for resources; dispatch Tasks
are not plugin-owned background work. Use fiber.task for work the owner must wait for.

Explicit filter_ selects registering contexts; global_=True bypasses filtering:

```python
left = root.extend({"scope": "left"})
left.on("message", listener)
root.emit("message", value, filter_=lambda ctx: ctx.metadata["scope"] == "left")
```

Filters must be synchronous. They apply before callback delivery; errors propagate
before the dispatch starts. Listeners keep ordinary Python function/method binding;
no JavaScript thisArg or method-context rebinding is emulated. Phase 8 activates
the dispatcher view in current_context across callback awaits; use a service
operation's resolve_intercept to read those caller intercepts. Use service.matches_scope
as filter_ to dispatch only within that service label. Child emission still has
no implicit filtering.

Waterfall receives fixed event args, plus a shared zero-argument continuation.
Its terminal is a required keyword callback next_, invoked with no arguments:

```python
def middleware(value, next_):
    return value + next_()


ctx.on("calculate", middleware)
result = ctx.waterfall("calculate", 1, next_=lambda: 2)
```

For async middleware, await next_() before doing work with its result. Once an
async body runs, the continuation returns an awaitable even if the remaining tail
is synchronous. Sync middleware within that async tail can forward by returning
next_(), but must not perform synchronous arithmetic on an awaitable. Waterfall
returns an immediate result for sync paths and an awaitable for async paths; the
caller awaits when appropriate. Returned nested awaitables are flattened, preserving
self-settling Effect/Fiber handles and rejecting indirect result cycles.

```python
async def middleware(value, next_):
    result = await next_()
    return value + result


ctx.on("calculate", middleware)
result = await ctx.waterfall("calculate", 1, next_=lambda: 2)
```

Arguments cannot be replaced by next_(new_value). Not calling next vetoes remaining
listeners and the terminal. Each listener receives its own continuation; calling
it a second time raises `RuntimeError("next() called multiple times")`, matching
the guard in Harness `ce7073d` instead of the pinned source's shared queue. Async
continuations execute when awaited/returned, so calling and dropping an async
continuation is unsupported and leaves the usual Python unawaited coroutine.

Non-internal events first emit internal/dispatch(mode, name, args_tuple, filter_).
That observer may alter registrations before the public snapshot is selected.
Events beginning internal/ skip telemetry to prevent recursion. Parallel reports
mode parallel. Grouped failures include the event name; exception members retain
their original identities and registration order. The final slot carries the
Python filter instead of JS thisArg.

## Lifecycle events

| Event | Mode | Published |
|---|---|---|
| internal/plugin(fiber) | emit | After mounting, while PENDING, and again when disposal starts |
| internal/status(fiber, old_state) | emit | After each state change |
| internal/config(fiber, next_) | waterfall | To resolve raw config before activation or update |
| internal/commit(fiber, raw_config) | emit | Before retaining the new input, unless no_save is set; validation is deferred if no activation is available |
| internal/update(fiber, config, next_) | waterfall | To apply resolved config to a loaded Fiber |

An internal/update listener only sees updates of the Fiber that registered it; pass
global_=True to see every update. A plugin's own listeners run before global ones,
except global listeners added with prepend=True. Returning without calling next_()
keeps the plugin running with its new config; next_() continues the chain and finally
restarts the Fiber. See [Fiber lifecycle](lifecycle.md).

Errors raised by `internal/status` listeners are logged and do not interrupt the
transition. A listener raising `asyncio.CancelledError` still ends that event's
delivery, but dependency notification and cleanup continue. This containment is
specific to lifecycle publication; ordinary `emit` still propagates cancellation.
`internal/service` and `internal/listener` remain future work.
