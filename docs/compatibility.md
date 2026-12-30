# Compatibility status

Phase 12 adds a source-indexed compatibility suite over the implemented Python
kernel and explicit loader. This is partial behavioral compatibility, not a claim
of full Cordis compatibility or DeepSeek Harness boot support.

The test catalog is pinned to DeepSeek Harness
`639ed015397290b3745d163aafe02ffee4aa3f84` (vendored Cordis 4.0.4) and upstream
`56b3d4f725681cf4556c1a8695a709cc3b6eed74`. The code follows a newer Harness commit;
[upstream sync](upstream-sync.md) names it and lists the changes that are still pending.
Newer upstream tests are comparisons, not silently substituted contracts.

## Selected newer fixes

The [2026-10-16 upstream audit](upstream-audit-2026-10-16.md) records selective
provider-cleanup, restart-revision and event-diagnostic fixes, their supplemental
source-indexed tests, and compatibility risks. The original 72-case catalog stays
pinned. The
[2026-10-28 upstream audit](upstream-audit-2026-10-28.md) found no further runtime
port needed and added two async-generator effect regressions. The
[2026-10-31 upstream audit](upstream-audit-2026-10-31.md) adopts the Harness
publication hooks, config-access API (`raw_config` assignment, `effective_config`,
`resolve_config(candidate)`, `internal/config`) and single-use waterfall
continuations. The [2026-12-30 upstream audit](upstream-audit-2026-12-30.md) adopts Harness
4.3.1-alpha.1: liveness, tasks, updates, grouped emit errors, config priority and isolation
boundaries. [ADR 0022](adr/0022-lifecycle-waits.md) records the follow-up fixes for
startup rollback, service replacement and cyclic waits at the same Harness pin.

## Current behavior matrix

| Cordis feature | deepseek-cordis | Evidence / boundary |
|---|---|---|
| Context | Python adaptation | Root/parent/owner, immutable metadata views and subclass identity; no attribute/service proxies |
| Fiber lifecycle | Implemented scoped core | Serialized setup/unload/restart, owned child drain, failures retained until update, shielded waits, identity/liveness/readiness and internal plugin/status publication |
| Fiber tasks and signal | Python adaptation | Owned asyncio Tasks drain before plugin cleanup; synchronous AbortSignal callbacks; detected lifecycle cycles raise REENTRANT_AWAIT |
| Fiber update | Implemented scoped core | Loaded candidates validate before internal/commit, pending and failed mounts defer validation; internal/update listeners receive the Fiber as an argument |
| Effects | Implemented with deviations | Callable/awaitable handles, sync/async generators, joined rollback; nested cleanup drains all after errors |
| Registry/plugin forms | Python adaptation | Functions, objects/apply, classes/start; original callbacks share runtimes, mounts own distinct Fibers |
| provide/get/set/require | Explicit Python APIs | Owned scoped slots and loaded snapshots; property traps, mixins and associated types future |
| inject/reactive reload | Implemented scoped core | Required bindings, startup gating, provider loss/restoration and joined snapshots; generations strengthen source uid epochs |
| Service | Python adaptation | Named self registration, start/check and native callability; transparent method tracing and prototype extension future |
| emit/parallel/serial/bail | Python adaptation | Owned listeners, snapshots that skip removed listeners, explicit filtering, grouped emit/parallel errors, only None continues bail; emit/bail reject awaitables |
| waterfall | Python adaptation | Fixed arguments, veto and zero-argument single-use continuation; async bridge documented |
| isolate | Explicit Python labels | Scoped slots, shared ScopeLabel and a boundary for injected access; explicit event filtering replaces source thisArg routing |
| intercept | Explicit configuration layers | Injected config first, then intercepts; caller ContextVar, resolve_intercept/merge_intercept and Service.matches_scope; automatic get/set/method interception future |
| Metadata/decorators | Explicit records | PluginMeta/PluginSpec/plugin-wide decorator; source method @Inject is not implemented |
| Configuration | Synchronous Python protocol | Defaults/transforms, mutable raw and published effective config, non-publishing candidate resolution through internal/config, reload and update validation and structured errors; async validation future |
| Loader | Explicit deterministic subset | Ordered references/rows, real Fibers with entry association before publication, batch rollback/disposal; includes, expression trees, discovery, nested config groups and HMR future |
| Logger/association/tracing | Future | Python failure logs do not implement Cordis LoggerService, exporter, tracker or proxy contracts |

## Source-indexed evidence

[The readable catalog](compatibility-cases.md) and
[its structured data](compatibility-cases.json) enumerate all 61 literal tests
across the 11 core spec files at the pinned upstream commit, plus all 11 tests in
Harness's `packages/extensions/tool-cordis/tests/cordis-lifecycle.spec.ts` at the
pinned Harness commit. Each of the 72 records includes source commit, file, line,
exact test title, classification, Python evidence and remaining gaps. File SHA-256
fingerprints capture the inspected sources. Unrelated Harness integration suites,
loader suites, compile-time type fixtures and newer upstream specs are outside this
inventory; they are not assumed covered.

| Classification | Source cases | Meaning |
|---|---:|---|
| identical semantic behavior | 5 | The listed case's observed assertions are retained; API spelling/representation may differ |
| Python-specific adaptation | 50 | An explicit Python equivalent or deviation is recorded; some cases have only partial evidence |
| not applicable in Python | 2 | JS/Node-specific representation contracts, with a reason |
| future work | 15 | Full source behavior still needs unimplemented APIs or a port; partial related evidence may exist |

Coverage is tracked separately: 44 records have ports, 15 have partial evidence,
and 13 have no executable port. Three of the partial records describe behavior that newer
Harness commits replaced; their notes name the commit. These are source-case bookkeeping counts, not a
compatibility percentage or counts of Python test invocations. A partial record
must not be described as a complete source test passing. In particular, property
association, retained-method tracing, logger naming and method decorators remain gaps
despite related core tests passing.

## Running and maintaining the suite

```sh
uv run --locked --group packaging pytest -m compatibility
uv run --locked --group packaging pytest -W error
uv run --locked --group packaging ruff check .
uv run --locked --group packaging ruff format --check .
uv run --locked --group packaging mypy --python-version 3.11 src tests examples scripts
```

The compatibility suites contain 25 behavioral cases in
`tests/compatibility/test_upstream.py` and `test_harness.py`, plus one catalog integrity
check. The focused selection has 26 cases. The full suite collects 515 tests;
the eager task factory test requires Python 3.12+ and is skipped on 3.11.
Source ports include nested plugin listener ownership, effect listener trees,
ordinary error rollback, Service initialization through an event, inactive
snapshots, scoped activation, fixed-argument waterfall,
retained failures/logging, and reentrant parent/effect cleanup barriers.

The catalog integrity test checks pinned provenance, unique source records,
classifications/coverage consistency, source inventory counts, existence of linked
Python test definitions, and evidence links for every new behavioral port. It is
bookkeeping verification, not a behavioral port. It runs without either TypeScript
checkout or network access. To add a port, inspect the pinned body, update its
record and readable table, record deviations, and run the focused and full suites.

No TypeScript suite or live Harness boot was executed. Passing Python tests verify
this checkout's Python behavior only. [Historical phase notes](compatibility-history.md)
retain earlier evidence and counts; this page and the catalog are the current view.

## Intentional differences and remaining work

- Nested cleanup drains peers after failures; Python aggregates errors after draining.
- Binding generations detect same-provider replacements; the source same-uid inertia
  scenario is only partially equivalent at the public service API.
- Scope slots include service name and label. `foo.bar` and `foo:bar` are different names.
- Async waterfall bridges synchronous tails.
- Errors from `internal/status` listeners are logged; Harness passes them to the caller.
  In Python, `CancelledError` from a status or abort callback does not cancel teardown.
- The wait guard follows parents, committed services and explicit lifecycle waits.
  Detected cycles raise `REENTRANT_AWAIT` without skipping cleanup. It does not detect
  arbitrary application waits. Failed background tasks are logged and still raise
  when awaited. See [ADR 0022](adr/0022-lifecycle-waits.md).
- FiberError is a CordisError subclass, and deprecated names stay without a warning. See
  [ADR 0021](adr/0021-harness-4-3-contracts.md).
- Explicit caller scopes do not rebind Service.ctx or retained methods automatically.
- Metadata and validators belong to each mount; shared runtime inspection describes
  the first mount. Config adapters raise instead of returning JS schema envelopes.
- Batch failure rolls back owned mounts, while normal Python imports remain cached
  and module-level side effects cannot be undone.

internal/service and internal/listener remain future work. Missing async-generator timer
scenarios remain explicitly partial. Config persistence, HMR, schema adapters and transparent
proxy/tracker behavior also remain future work.
