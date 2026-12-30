# Cordis and Harness update audit — 2026-12-30

For release 0.3.0. Decisions are in [ADR 0021](adr/0021-harness-4-3-contracts.md).

## Inspected sources

- Python starting commit: `b99c1381af80245fab4a0d3f3b522da0467ccee2` (0.2.0).
- [Harness HEAD](https://github.com/deepseek-ai/deepseek-harness/tree/c66d0951286d8351e85186dc50d660ae2703ba4c),
  compared with the previous inspected Harness `ce7073d51254c26cd63b22a60835b8f948deb447`.
  Vendored `@deepseek-ai/cordis` moved from 4.0.6-alpha.1 to 4.3.1-alpha.1.
- [Cordis HEAD](https://github.com/cordiverse/cordis/tree/b81fa5d239620c2883e5ab43f36a14d90b398864),
  commit list and main API changes only.

All of `vendor/cordis/src` was read: 8 files, 521 insertions and 255 deletions. The Harness
loader, include and group packages were not reviewed.

`packages/extensions/tool-cordis/tests/cordis-lifecycle.spec.ts` changed and no longer matches
the catalog fingerprint. Its SHA-256 is now
`8007a9fbdd52ea1cef92c54ab20aa6f58bda21c2f27f7e325f6f4d3e5368927d`. The catalog stays pinned.

## Harness changes and Python decisions

| Harness commits | Change | Python outcome |
|---|---|---|
| `53f3138` | `emit` isolates listener errors; dispatches skip removed listeners | Adopted in `Events`. |
| `522ee51` | `False` is a bail result | Adopted. `is_bailed` stays public with the new rule. |
| `d6db1ae`, `2d200d4`, `e5d6c92` | Fiber identity, liveness and readiness | Adopted as `id`, `is_live`, `is_ready`, `is_disposed` and `assert_live()`. |
| `16eec3f` | `FiberError` with NOT_LIVE and DISPOSED | Adopted as a subclass of `CordisError`. |
| `c04561b`, `3613194`, `ae06f4e` | Fiber tasks and signals | Adopted as `task()` and `signal`, with a Python `AbortSignal`. |
| `6e83b26` | `ctx.use()` | Adopted. `ctx.plugin()` is a deprecated alias. |
| Before `ce7073d` | `update()`, `internal/commit`, `internal/update` and the failure latch | Adopted. Deferred in the previous audit. |
| `1511a6e` | Injected metadata below context intercepts; isolation boundary | Adopted. Deferred on 2026-10-16, when only Cordis had them. |
| `1511a6e` | Direct disposal of pending and failed fibers | Adopted: they no longer publish UNLOADING. |
| `1947214`, `a5692ae` | `.` read as `:` in service names | Declined. Harness calls it temporary. |
| `4944b4f`, `0f8f5ea`, `d5a468f`, `1b45ca1`, `118b64d` | Error stacks, `std` accessor and timer, option shorthand, comments | No port needed; see [upstream sync](upstream-sync.md). |

Two 0.2.0 defects were found and fixed on the way. An error in an `internal/status` listener
left the Fiber in UNLOADING forever. A restart requested by such a listener during activation
was lost, and a disposal during loading started a second lifecycle driver.

## Supplemental source-indexed regressions

| Source | Python regression |
|---|---|
| Harness `scripts/cordis-core-tasks.spec.ts` | `tests/test_tasks.py` |
| Cordis `d8b7ea1` `packages/core/tests/update.spec.ts`; Harness `scripts/cordis-core-lifecycle.spec.ts` and `cordis-config-access.spec.ts` | `tests/test_update.py` |
| Harness `scripts/cordis-core-liveness.spec.ts` | `tests/test_fiber.py::test_identity_and_liveness_follow_the_lifecycle` and the tests after it |
| Harness `scripts/cordis-core-emit.spec.ts`, `cordis-core-events-removal.spec.ts` and `cordis-core-bail.spec.ts` | `tests/test_events.py` |
| Harness `scripts/cordis-core-rc12.spec.ts` | `tests/test_scope.py`, from `test_injected_config_sits_below_outer_and_inner_intercepts` |
| Harness `scripts/cordis-core-use.spec.ts` | `tests/test_registry.py::test_plugin_is_a_deprecated_alias_of_use` |

In the pinned catalog, three cases became partial because Harness replaced part of their
behavior, and "update config on wrapped fiber" is now ported.

## Compatibility assessment

This release breaks existing code; the 0.3.0 changelog has a migration table. The config
priority change is the riskiest because it raises no error. Old names keep working. No runtime
dependency was added.

## Validation

- Before changes: 420 tests passed.
- After changes: 487 tests passed on Python 3.11.15, 3.12.13 and 3.13.13 with warnings treated
  as errors. Ruff lint and format, strict mypy, the distribution check, strict Twine validation
  and the clean-wheel installation check passed.
- 14 scenarios ran against both Python and `@deepseek-ai/cordis` 4.3.1-alpha.1 from npm, whose
  `src` is identical to Harness `c66d095`. All 14 gave the same results. They cover events,
  liveness, the failure latch, updates, tasks, status sequences, config priority and isolation.
  They were chosen for this release and are not a compatibility percentage.
- 15,000 random mixes of updates, restarts, disposals, provider changes and tasks ran on
  Python 3.11 without a hang, leak or overlapping activation, plus 2,000 more on each version.
- 12 deliberate breaks of the new code were each caught by the test suite.
- The comparison, random and deliberate-break scripts are not part of the repository. No upstream
  JavaScript test suite, full Harness boot or GitHub-hosted CI was run.
