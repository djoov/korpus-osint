# ADR-0001: Python 3.12 managed with uv

- Status: Accepted
- Date: 2026-11-11
- Deciders: Project owner

## Context
`ENGINEERING_RULES.md` and `docs/TECH_STACK.md` approve Python 3.12 for the backend. The primary development machine (Windows 11) has only Python 3.14 installed, so the approved version must be installed without disturbing the system Python.

The documentation does not yet name a Python package manager. The backend also needs reproducible dependency installs so that test results are comparable across runs and machines.

## Decision
Use [uv](https://docs.astral.sh/uv/) for the backend Python toolchain:
- uv installs and selects Python 3.12; the project pins it with a `.python-version` file.
- Dependencies are declared in `pyproject.toml`, and `uv.lock` is committed.
- The virtual environment (`.venv/`) is created by uv and never committed.
- Backend commands run through `uv run` (for example, `uv run pytest`).

The system Python 3.14 remains installed but is not used for Korpus.

This ADR covers the backend only. The frontend package manager is still undecided.

## Alternatives considered
- **pip + venv**: no lockfile and no Python version management, so Python 3.12 would have to be installed manually.
- **Poetry**: provides a lockfile but does not install Python interpreters.
- **Keep Python 3.14**: would change the approved technology direction without a reason.

## Consequences
- Every developer must install uv once.
- Interpreter and dependency versions are reproducible from `.python-version`, `pyproject.toml`, and `uv.lock`.
- Setup and test commands in the documentation use `uv`.
- Any future CI pipeline should use uv as well.
