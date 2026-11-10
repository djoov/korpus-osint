# Changelog

All notable project changes should be documented here.

## [Unreleased]
### Added
- `.gitattributes` enforcing LF line endings.
- ADR-0003: MVP without authentication, local-only, with Host-header and CSRF-header controls required from Phase 1.
- ADR-0004 (Accepted): PostgreSQL 18 + pgvector 0.8.7 in Docker Compose, loopback-only, single root `.env`.
- `docs/DATA_MODEL.md` (Accepted): Source vs Document distinction, provenance chain, tables per phase, decisions on open questions.
- Initial product and engineering documentation package.
- Documentation workflow rules in `CLAUDE.md` (docs as primary reference, ADRs, changelog, feature status).
- ADR process and index in `docs/adr/README.md`.
- ADR-0001: backend uses Python 3.12 managed with uv.
- Status markers (Planned / In progress / Implemented) in `docs/IMPLEMENTATION_PLAN.md`.
- Phase 0 — repository foundation:
  - Standalone git repository with `.gitignore` for secrets, virtual environments, and build output.
  - Backend skeleton (`backend/`): FastAPI app factory, `KORPUS_*` settings with validation, `backend/.env.example`, loopback-only default bind.
  - Structured JSON logging with secret-field redaction and ASCII-safe output.
  - `GET /api/health` liveness endpoint.
  - Frontend shell (`frontend/`): React + Vite + TypeScript (strict), backend status indicator, `/api` dev proxy.
  - Backend tests for health, configuration, and logging (pytest), plus ruff lint/format.
  - `docs/DEVELOPMENT.md` with setup, run, test, configuration, and dependency rationale.
- ADR-0002: standalone repository, `backend/` + `frontend/` layout, pnpm, `/api` prefix with Vite dev proxy.

### Changed
- `CLAUDE.md` and `docs/TECH_STACK.md` list uv as the Python tooling.
- `docs/TECH_STACK.md` lists pnpm as the frontend tooling.
- Phase 0 marked Implemented in `docs/IMPLEMENTATION_PLAN.md`; README shows current development status.
