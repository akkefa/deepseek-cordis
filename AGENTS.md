# Guide for AI coding agents

This file is for any AI model working in this repository: Claude, Codex, Cursor or
another. `CLAUDE.md` only imports it, so make changes here.

## What this repository is

deepseek-cordis is a Python version of Cordis, the TypeScript plugin runtime inside
DeepSeek Harness. It reproduces Cordis's behavior through ordinary Python APIs. It is
not a line-by-line translation, it has no runtime dependencies, and compatibility is
partial.

Cordis keeps changing, so most work here is one of two jobs:

- **Sync:** find what changed in Cordis, record it, and port it to Python.
- **Maintenance:** fix or improve the Python code while keeping Cordis's behavior.

## Read first

1. [docs/upstream-sync.md](docs/upstream-sync.md): the Cordis version this repository
   matches, which changes are ported, pending or not being ported, and the steps for a
   sync.
2. [docs/compatibility.md](docs/compatibility.md): what works today and where Python
   differs on purpose.
3. The guide for the part you are changing, such as [docs/events.md](docs/events.md), and
   its decision record in `docs/adr/`, such as `0008-owned-events.md`.

To answer "does this repository support X?", check the ledger in the first file and
then the code. Do not answer from what you remember about Cordis.

These files are history, and parts of them are out of date: `docs/architecture.md`,
`docs/phase-0.md`, `docs/compatibility-history.md`, `docs/github-readiness.md` and the
dated `docs/upstream-audit-*.md` files.

## Which source to follow

- **DeepSeek Harness is the target.** Follow `vendor/cordis/src` in
  <https://github.com/deepseek-ai/deepseek-harness>, published on npm as
  `@deepseek-ai/cordis`.
- **Cordis explains the reasons.** Harness imports most changes from `packages/core` in
  <https://github.com/cordiverse/cordis>. Where the two behave differently, follow
  Harness.
- A Cordis bug fix that Harness does not have yet can be ported early if you can
  reproduce the bug in Python. Wait for Harness before porting Cordis features or renames.
- Take commits from `docs/upstream-sync.md`. Older files call Harness `639ed01` the "primary
  target"; today it is only the source of the test catalog.

## Where the code lives

| Cordis (TypeScript) | Python, in `src/deepseek_cordis/` |
|---|---|
| `context.ts` | `context.py`, `scope.py` |
| `fiber.ts` | `fiber.py`, `effects.py`, `tasks.py`, `config.py`, `errors.py` |
| `events.ts` | `events.py` |
| `registry.ts` | `registry.py`, `metadata.py` |
| `reflect.ts` | `services.py` |
| `service.ts` | `service.py` |
| `logger.ts` | None. Python uses standard `logging`. |
| `utils.ts` | None. It is mostly JavaScript proxy and Symbol support. |
| `vendor/loader` (separate package) | `loader.py`, a small subset by design |

## Writing Cordis behavior in Python

- Use `snake_case`. Add a trailing underscore when a name clashes with Python: `next_`,
  `filter_`, `global_`.
- Treat `null` and `undefined` as `None`, and compare with `is`. Zero, `""` and empty
  containers are real values, so never test results by truthiness.
- Replace Symbols with explicit APIs: `ScopeLabel` for isolation labels, and plain methods
  such as `start` and `check` for symbol-named hooks.
- Replace property access such as `ctx.database` with `ctx.require("database")` or
  `ctx.get("database")`. There are no attribute proxies.
- Raise `BaseExceptionGroup` where Cordis throws `AggregateError`.
- A JavaScript async function starts running when called; a Python coroutine does not run
  until it is awaited or scheduled. Decide who awaits each result. `emit` and `bail`
  reject awaitables for this reason (ADR 0008).
- New waiting code must handle cancellation, and must not let a fiber wait for its own
  cleanup. See how `fiber.py` uses `asyncio.shield` and `REENTRANT_AWAIT`.

When Python has to behave differently from Harness, write a new record in `docs/adr/` and
list the difference in `docs/compatibility.md`. Also write one when a port replaces an
earlier decision.

## Rules

- Keep runtime dependencies at zero and support Python 3.11 to 3.13.
- Do not copy TypeScript source into the package. If you adapt code directly, update
  `THIRD_PARTY_NOTICES.md`.
- Do not claim full compatibility or quote a compatibility percentage.
- Do not weaken or delete a test to make a change pass. If Harness changed the behavior on
  purpose, update the test and name the Harness commit in the audit.
- Do not rewrite old ADRs or dated audits. Add a new one that links back. The only edit
  allowed in an old ADR is a line at the top saying which ADR replaces it.
- Do not change dependency versions as part of other work.
- Do not commit, push, tag or publish unless the maintainer asks. Suggest a commit message
  instead. Pushing a `v*` tag publishes to PyPI.
- Never put tokens or passwords in files, commands or git remote URLs.

## Checks

```sh
uv sync --locked --group packaging
uv run --locked --group packaging pytest -W error
uv run --locked --group packaging ruff check .
uv run --locked --group packaging ruff format --check .
uv run --locked --group packaging mypy --python-version 3.11 src tests examples scripts
```

CI also builds the package and checks its contents; [CONTRIBUTING.md](CONTRIBUTING.md) has
those commands.

## A port is finished when

- New tests cover the behavior through public APIs, and they failed before the change.
- The ledger in `docs/upstream-sync.md` shows the new status.
- `CHANGELOG.md` describes it, and no current document, docstring or example still describes
  the old behavior. Search for it: `README.md`, `README.pypi.md` and `docs/mental-model.md`
  repeat many rules from the guides.
- All checks pass.
- Your summary says what you did not port and what you could not verify.
