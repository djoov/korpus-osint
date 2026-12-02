# ADR-0004: Run PostgreSQL + pgvector locally with Docker Compose

- Status: Accepted
- Date: 2026-11-11
- Deciders: Project owner

## Context
Phase 1 needs PostgreSQL; Phase 3 needs the pgvector extension in the same database (`TECH_STACK.md`, `DATA_MODEL.md`). On the development machine (Windows 11):
- PostgreSQL is not installed (no `psql`).
- pgvector has no official Windows binaries. Building it requires Visual Studio C++ build tools and `nmake`, and must be repeated for every PostgreSQL or pgvector upgrade.
- Docker Desktop 29.5 with Compose v5 is installed and running. Port 5432 is free.

`ENGINEERING_RULES.md` requires an ADR before introducing new infrastructure. The architecture prefers local-first processing; a cloud database would move case data across the privacy boundary.

## Decision
1. **Only the database runs in Docker.** Backend, frontend, and Ollama keep running natively. Ollama in particular stays native for direct GPU access.
2. A `compose.yaml` at the repository root defines one service, `db`, using the official pgvector image pinned to an exact tag: **`pgvector/pgvector:0.8.7-pg18-trixie`** (PostgreSQL 18, pgvector 0.8.7). Upgrades change the tag deliberately and are recorded in the changelog.
3. **Loopback only:** the port is published as `127.0.0.1:${KORPUS_DB_PORT:-5433}:5432` (default changed from 5432, see Amendment), consistent with [ADR-0003](0003-mvp-without-authentication.md). The database is not reachable from the network.
4. **Persistence:** data lives in a named volume `korpus_pgdata`, mounted at `/var/lib/postgresql`. That is the mount point PostgreSQL 18 images expect; they keep data under a version-specific subdirectory. `docker compose down` keeps the data; `docker compose down -v` deletes it, and the docs must warn about that.
5. **One configuration file:** the root `.env` (git-ignored, with a root `.env.example`) holds `KORPUS_DB_USER`, `KORPUS_DB_PASSWORD`, `KORPUS_DB_NAME`, and `KORPUS_DB_PORT`. Compose reads them for the container, and the backend reads the same variables to build its connection URL. The backend's settings file therefore moves from `backend/.env` to the root `.env`. There are no default passwords in `compose.yaml`: startup fails with a clear message if `KORPUS_DB_PASSWORD` is unset.
6. **Health check:** `pg_isready` in Compose, so `docker compose up --wait` returns only when the database accepts connections.
7. **Schema belongs to migrations:** `CREATE EXTENSION vector` and all tables are created by Alembic migrations (Phase 1/3), not by container init scripts. This keeps the schema reproducible on any PostgreSQL server, not only this container.
8. **Tests use a separate database** (`<db_name>_test`) on the same server. The test suite creates it if missing and never touches the development database. Tests that need the database fail with a clear "database not running" message instead of silently skipping.

## Alternatives considered
- **Native PostgreSQL on Windows + build pgvector from source**: no Docker needed, but fragile toolchain setup and a manual rebuild on every upgrade.
- **PostgreSQL inside WSL2 without Docker**: works, but needs manual service management and its own pgvector install, with no gain over the Docker Desktop WSL2 backend already present.
- **Hosted PostgreSQL (Neon, Supabase, …)**: no local setup, but sends case data off the machine, breaking local-first and the privacy boundary (`SYSTEM_ARCHITECTURE.md`).
- **SQLite + sqlite-vec**: lighter, but diverges from the approved stack and from the PostgreSQL features the data model uses (`timestamptz`, `CHECK` constraints, HNSW indexes).
- **Testcontainers for tests**: fully isolated test databases, but adds a dependency and container start-up time to every test run. Can be revisited for CI.
- **PostgreSQL 17 instead of 18**: equally supported by pgvector 0.8.7. 18 is chosen as the newest major, with the longest support window.

## Consequences
- Docker Desktop must be running before the backend can reach the database. `docs/DEVELOPMENT.md` gains `docker compose up -d --wait` as a setup step.
- The Docker VM on this machine has about 8 GB of memory. PostgreSQL's footprint is small, but Docker Desktop and Ollama with Gemma 3 4B share the same RAM.
- Phase 0 configuration changes: `backend/.env.example` is replaced by a root `.env.example`, and `Settings` reads the root `.env`.
- Phase 1 adds the Python database stack: SQLAlchemy 2 (already approved), Alembic for migrations, and psycopg 3 as the driver. Their rationale is recorded in `DEVELOPMENT.md` when they are added.
- Backups are out of scope for the MVP. The volume can be dumped with `pg_dump` when needed.

## Amendment (2026-11-11, during implementation)
The context above was wrong on one point: PostgreSQL **is** installed natively on the development machine. It runs as the Windows service `postgresql-x64-18` (EDB installer, auto-start) and listens on port 5432. The earlier check only looked for `psql` on `PATH`.

The decision is unchanged, because that installation has no pgvector (`share/extension/vector.control` is absent) and the build-from-source problem remains. Two adjustments follow:
- The default host port for the Korpus container is **5433**, so it never collides with a native PostgreSQL on 5432. `KORPUS_DB_PORT` still overrides it.
- The native service is left untouched; Korpus does not use it.
