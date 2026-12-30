# Upstream sync: status and procedure

This file answers two questions: which Cordis changes are in this repository, and how to
bring in new ones. Update it in every sync. General rules for AI agents are in `AGENTS.md`
at the repository root.

"Harness" means DeepSeek Harness, whose `vendor/cordis` is the porting target. "Cordis"
means the original cordiverse project.

## Where this repository stands

Last updated: 2026-12-30.

| Position | Harness | Cordis | Meaning |
|---|---|---|---|
| Ported through | [c66d095](https://github.com/deepseek-ai/deepseek-harness/tree/c66d0951286d8351e85186dc50d660ae2703ba4c), vendored 4.3.1-alpha.1 | [d8b7ea1](https://github.com/cordiverse/cordis/tree/d8b7ea1dac73f441aa2f02414d1cf90c9c31274e) | The version this code matches, starting with release 0.3.0. |
| Reviewed through | [c66d095](https://github.com/deepseek-ai/deepseek-harness/tree/c66d0951286d8351e85186dc50d660ae2703ba4c), vendored 4.3.1-alpha.1 | [d8b7ea1](https://github.com/cordiverse/cordis/tree/d8b7ea1dac73f441aa2f02414d1cf90c9c31274e) | Start the next review here. |
| Test catalog pin | [639ed01](https://github.com/deepseek-ai/deepseek-harness/tree/639ed015397290b3745d163aafe02ffee4aa3f84), vendored 4.0.4 | [56b3d4f](https://github.com/cordiverse/cordis/tree/56b3d4f725681cf4556c1a8695a709cc3b6eed74) | Source of the 72 cases in `compatibility-cases.json`. It does not move with the other two. |

The 2026-12-30 review read all of `vendor/cordis/src` in Harness. It did not cover the
Harness loader, include and group packages. In Cordis it only looked at the commit list and
main API changes up to
[b81fa5d](https://github.com/cordiverse/cordis/tree/b81fa5d239620c2883e5ab43f36a14d90b398864),
so 88 core commits, 21 of them titled as fixes, still need a proper review.

## Change ledger

Every change is in one of four tables: **Pending**, **Waiting for a decision**, **Not
ported** or **Ported**. Names such as U4 and P19 are entries in Harness's
`vendor/README.md`. Guide names are folders under `docs/upgrade-guide/<version>/` in
Harness.

### Pending

Changes that Harness has and Python does not. A Cordis bug fix worth porting before Harness
has it goes here too, with its Cordis commit as the source. For each change, give the Harness
source, what Python does today and the main files.

Nothing is pending.

### Waiting for a decision

Changes to ask the maintainer about before porting, with the reason and a suggestion. After
the decision, move them to "Pending", or to "Not ported" with the reason.

Nothing is waiting.

### Not ported

These do not apply to Python, or the maintainer declined them.

| Change in Harness | Harness source | Reason |
|---|---|---|
| Cheaper error stacks for failed property access | `4944b4f`, U3 | Python has no property proxies. |
| `ctx.std` accessor and the `std:timer` service | `0f8f5ea`, U5 | Python has no property accessors or timer service. `std:timer` already works as a plain name. |
| Boolean listener options removed | `d5a468f`, U6 | Python options are already keyword-only. |
| Rest of the 4.0.0-rc.12 update: symbol-keyed root, `ValidationError` helpers, empty aggregate logging | `1511a6e` | Settled in the 2026-10-16 and 2026-10-28 audits. Python keeps `ctx.root`. |
| Comment changes only | `1b45ca1`, `118b64d` | No behavior change. |
| `.` in a service name is treated as `:` | `1947214`, `a5692ae`, P19, `cordis-associate-colon` | Declined on 2026-12-30: Harness calls it temporary and plans to remove it. In Python, `foo.bar` and `foo:bar` stay two different names. Use `:` in documentation. |

### Ported

| Release | What came in | Record |
|---|---|---|
| 0.1.1 | Providers stay open until dependents finish cleanup; a restart during setup runs the new setup; `parallel` diagnostics name the mode and event | [Audit 2026-10-16](upstream-audit-2026-10-16.md), [ADR 0020](adr/0020-upstream-fixes.md) |
| 0.1.2 | No behavior change needed; two async-generator regression tests | [Audit 2026-10-28](upstream-audit-2026-10-28.md) |
| 0.2.0 | `internal/plugin`, `internal/status` and `internal/config`; editable `fiber.inject`; `raw_config`, `effective_config` and `resolve_config()`; `assert_active()`; `events.dispatch()`; single-use waterfall `next_` | [Audit 2026-10-31](upstream-audit-2026-10-31.md) |
| 0.3.0 | Harness core changes up to `c66d095`: grouped `emit` errors, skipped removed listeners and `False` as a bail result (U4, U11); `id`, liveness and `FiberError` (U8, U10); `task()` and `signal` (U7); `update()` with its events and the failure latch; `ctx.use()` (U9); injected config below intercepts and isolation boundaries (`1511a6e`) | [Audit 2026-12-30](upstream-audit-2026-12-30.md), [ADR 0021](adr/0021-harness-4-3-contracts.md) |
| 0.3.0 follow-up | Same Harness pin: commit bindings before LOADING, validate through restart, drain tasks before plugin rollback, retain replaced provisions. Python guards cyclic waits and supports eager task factories. | [ADR 0022](adr/0022-lifecycle-waits.md), [regressions](../tests/test_lifecycle_edges.py) |

Features that were in the first release are in the
[compatibility matrix](compatibility.md).

### In Cordis but not in Harness

Harness still builds on Cordis 4.0.0-rc.12 and imports later changes one at a time. Do not
port the following until Harness has them: plugins renamed to components, the logger moved
out of core, the loader replaced by spec, group and include packages, async config
validation, `fiber.settle()`, `EventEmitter` with `emitAsync`, `bailAsync` and `cascade`,
and services declared through `provide` instead of `ctx.provide(name, value)`.

## How to sync

Review and port can be separate pieces of work. Steps 1 to 3 are the review.

### 1. Get the sources and list what changed

Clone outside this repository. The two commits come from "Reviewed through" above.

```sh
work="$(mktemp -d)"
git clone https://github.com/deepseek-ai/deepseek-harness.git "$work/harness"
git clone https://github.com/cordiverse/cordis.git "$work/cordis"
since=c66d0951286d8351e85186dc50d660ae2703ba4c
cordis_since=d8b7ea1dac73f441aa2f02414d1cf90c9c31274e

git -C "$work/harness" log --no-merges --reverse --format='%h %ad %s' --date=short \
  "$since"..HEAD -- vendor/cordis | grep -v 'release(vendor)'
git -C "$work/harness" diff "$since" HEAD -- vendor/cordis/src
git -C "$work/harness" diff "$since" HEAD -- vendor/README.md
git -C "$work/harness" diff --name-only --diff-filter=A "$since" HEAD -- \
  'docs/upgrade-guide/*/cordis-*/guide.md'

git -C "$work/cordis" log --no-merges --reverse --format='%h %ad %s' --date=short \
  "$cordis_since"..HEAD -- packages/core
```

In the Cordis list, look only for bug fixes that Harness does not have and that you can
reproduce in Python. Cordis features wait until Harness has them.

If your tool cuts off long output, read the diff one file at a time. Do not mark a change as
reviewed from a partial diff.

### 2. Understand each change

Harness explains most changes in three places:

- `vendor/README.md`, "Local modifications". U entries are imported from Cordis and link the
  original pull request. P entries are DeepSeek's own changes.
- `docs/upgrade-guide/<version>/cordis-*/guide.md`: old behavior, new behavior and how users
  migrate. Not every change has one.
- `scripts/cordis-core-*.spec.ts` and
  `packages/extensions/tool-cordis/tests/cordis-lifecycle.spec.ts`: the tests. Port the
  behavior they check, not their JavaScript details.

### 3. Record it

Give every Harness commit from step 1 a place in the ledger, and add each Cordis bug fix
worth porting early. Then update the date, "Reviewed through" and the commits in the
commands above. Search the older audits and ADRs for the
same change. A change declined because "only Cordis has it" must be reopened once Harness
adopts it.

### 4. Port one change at a time

1. Reproduce the current Python behavior through the public API, so you know the difference
   is real.
2. Write a failing test in `tests/test_*.py`. Include failure and cleanup paths when
   ownership, cancellation or dependencies are involved. Tests in `tests/compatibility/` are
   only for cases in the pinned catalog.
3. Change the code. Keep the old name as a deprecated alias when Harness does.
4. Write an ADR if Python has to differ from Harness, or if the port replaces an earlier
   decision.

### 5. Update the records

- This file: move the row to "Ported". When "Pending" and "Waiting for a decision" hold
  nothing newer than "Ported through", move that position up to "Reviewed through".
- One `docs/upstream-audit-YYYY-MM-DD.md` for each release, with the sources, decisions,
  compatibility impact and test results. Start it with the first port and add to it until
  the release. Use the latest audit as the model.
- `CHANGELOG.md`, with breaking changes marked, and every current document, docstring and
  example that describes the old behavior.
- `docs/compatibility-cases.json` and `docs/compatibility-cases.md`, if a listed case is
  affected. See the first trap below.

Then run the checks in `AGENTS.md`. For a release, follow [publishing.md](publishing.md).

## Traps

- **The test catalog can contradict a new port.** It describes the pinned commits, and
  `tests/compatibility/test_catalog.py` enforces that. For an example, see the case "keeps
  effect registration legal while child fibers are PENDING and LOADING", which 0.3.0 changed.
  When a port replaces a listed behavior:
  - Keep the case and all its source fields. The test accepts only four values for
    `classification`, and none of them means "replaced". Keep the current value, but change
    `identical semantic behavior` to `Python-specific adaptation`.
  - In `notes`, name the Harness commit that replaced the behavior.
  - Set `coverage` to `partial` if part of the case still holds. Otherwise set it to `none`
    and empty `python_tests`.
  - Every test in `tests/compatibility/` must be linked from a case. If no case uses one any
    more, update it for the new behavior and move it to `tests/test_*.py`.
  - Make the same edit in `compatibility-cases.md` and correct the counts in
    `compatibility.md`. Both are edited by hand.
  - Do not move the pin unless the maintainer asks. It means listing every source test again.
- **An old test can hang instead of failing.** Some tests wait for an event that a listener or
  effect sets. If the port now rejects that registration, the event never comes. Run the suite
  with `-o faulthandler_timeout=20 -o faulthandler_exit_on_timeout=true` to see where it stops.
- **An npm version can differ from the source with the same version number.** On npm,
  `@deepseek-ai/cordis` 4.0.6-alpha.1 lets `restart()` recover a failed fiber. The source at
  `ce7073d`, also 4.0.6-alpha.1, does not. Compare the package's `src` with the commit before
  you rely on it. If they match, running the same scenario in both languages is the quickest
  way to check a port.
- **Harness and Cordis can disagree.** After a failed start, `restart()` tries again in Cordis
  4.0.0-rc.16 and does nothing in Harness 4.3.1-alpha.1.
- **The version numbers are unrelated.** Harness 4.3.1-alpha.1 is based on Cordis
  4.0.0-rc.12. The manifest table in `vendor/README.md` gives the exact Cordis commit.
