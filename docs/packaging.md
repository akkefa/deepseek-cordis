# Packaging deepseek-cordis

The PyPI distribution is `deepseek-cordis`; the Python import is `deepseek_cordis`.
The API is alpha. Cordis/Harness compatibility remains partial; see
[compatibility.md](compatibility.md).
Tagged releases are published to PyPI; see [publishing.md](publishing.md).

## Metadata and archive contents

`pyproject.toml` defines Python >=3.11, MIT licensing, author, Python 3.11–3.13
classifiers, project URLs, and the alpha development status. Runtime dependencies
and optional adapter extras are empty. The `dev` and opt-in `packaging` dependency
groups are maintainer tools, not installed package dependencies.

`README.pypi.md` supplies the package-index description with a complete first
plugin and absolute documentation links. `README.md` remains the repository
learning path. Keep their introductory example and compatibility claims aligned.
Links refer to the repository's `main` branch; they require these changes to land.

The pure-Python wheel contains runtime modules, `py.typed`, metadata, and both
`LICENSE` and `THIRD_PARTY_NOTICES.md`. The explicitly selected source archive also
contains tests, documentation, examples, verification scripts, the lockfile and
repository README and contribution guidance. It excludes environments, caches and repository internals.
Both targets explicitly use core metadata 2.4: the installed Twine 6.2 validator
rejects the builder's current default 2.5. Version 2.4 retains the license
expression and license-file fields used here.

## Build and validate

From the repository root, use the version declared in `pyproject.toml` and a fresh
output directory so older distributions cannot be checked by mistake:

```sh
uv sync --locked --group packaging
uv run --locked --group packaging pytest -W error
uv run --locked --group packaging ruff check .
uv run --locked --group packaging ruff format --check .
uv run --locked --group packaging mypy --python-version 3.11 src tests examples scripts

version="$(uv version --short)"
artifacts="$(mktemp -d)"
uv build --out-dir "$artifacts"
wheel="$artifacts/deepseek_cordis-$version-py3-none-any.whl"
sdist="$artifacts/deepseek_cordis-$version.tar.gz"
uv run --locked --group packaging python scripts/check_distribution.py "$wheel" "$sdist"
uv run --locked --group packaging twine check --strict "$wheel" "$sdist"
```

The standard-library distribution checker compares archive contents with the
checkout, checks metadata and license payloads, verifies every wheel RECORD hash
and size, rejects unexpected files, and prints artifact SHA-256 hashes.
Twine independently validates metadata and the package-index description.

## Verify the installed wheel

In the same shell, use the wheel from the previous step and a clean environment
for each supported Python version. Run the checker outside the checkout:

```sh
(
  set -e
  checker="$PWD/scripts/check_installation.py"
  cd "$artifacts"
  for py in 3.11 3.12 3.13; do
    uv venv --no-project --python "$py" "venv-$py"
    uv pip install --no-deps --python "venv-$py/bin/python" "$wheel"
    "venv-$py/bin/python" -I "$checker"
  done
)
```

`-I` excludes checkout and user import paths. The checker requires the installed module to
live inside the environment, the checkout's package version, only the deepseek-cordis distribution,
a non-editable wheel install, no runtime dependencies, public exports and the
typing marker. It exercises validation, consumer-before-provider loading,
service injection, event delivery and cleanup through installed public APIs.

The installation checks are smoke tests. Run the full suite on each supported
Python version as described in [CONTRIBUTING.md](../CONTRIBUTING.md).

## Publication boundary

No upload, tag, commit or release is created by these checks. A read-only PyPI
JSON lookup on 2026-10-03 returned HTTP 404 for the former `pycordis` name; that does not reserve
the name or establish publishing permissions. PyPI later rejected that name as
too similar to an existing project. The provided pending-publisher confirmation
selects `deepseek-cordis`; this remains an independent implementation.
Publication requires a separate
explicit request and fresh verification of package ownership and release state.

References: [PyPA metadata guide](https://packaging.python.org/en/latest/guides/writing-pyproject-toml/)
and [uv package guide](https://docs.astral.sh/uv/guides/package/).

For production publishing from matching GitHub tags, follow
[publishing.md](publishing.md). Account setup and an authorized tag push are
separate from local package preparation.
