# ADR-0002: Repository layout and local development topology

- Status: Accepted
- Date: 2026-11-11
- Deciders: Project owner (standalone repository, pnpm, Phase 0 dependencies); API prefix and dev proxy proposed during Phase 0

## Context
Korpus started as an untracked folder inside a university course repository whose `.gitignore` did not exclude `.env`, `.venv/`, or `node_modules/`. Phase 0 needs a repository structure, a frontend package manager, and a way for the browser UI to reach the API during development.

## Decision
1. **Standalone repository.** Korpus has its own git repository rooted at `Korpus/`. The course repository ignores `Korpus/`.
2. **Single repository, two applications.** `backend/` (FastAPI, managed by uv per ADR-0001) and `frontend/` (React + Vite + TypeScript) live side by side. `docs/` is shared.
3. **pnpm** is the frontend package manager. `pnpm-lock.yaml` is committed, and `package.json` pins the pnpm version in its `packageManager` field.
4. **All HTTP endpoints live under `/api`.** In development, the Vite dev server proxies `/api` to the backend, so the browser talks to one origin and the backend does not enable CORS.
5. **Loopback by default.** Backend (`127.0.0.1:8000`) and Vite (`127.0.0.1:5173`) bind to loopback until authentication exists.

## Alternatives considered
- **Keep Korpus inside the course repository**: mixes unrelated history and risks committing secrets or dependencies.
- **npm**: ships with Node, but is slower and allows code to import packages that are not declared as dependencies. pnpm's strict `node_modules` layout catches those mistakes.
- **CORS instead of a proxy**: adds backend configuration and a second origin to secure, with no benefit while a deployment target is undecided.

## Consequences
- Developers run two processes in development (see `docs/DEVELOPMENT.md`).
- The production serving strategy (reverse proxy, or FastAPI serving the built frontend) is still open and must be decided with the deployment target.
- API versioning (for example `/api/v1`) is not decided; it should be settled with the API conventions in Phase 1.
