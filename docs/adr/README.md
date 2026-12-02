# Architecture Decision Records

An ADR records a significant architecture or technology decision: what was decided, why, and what it costs. ADRs are required before introducing new infrastructure and for any change to the approved technology direction in `ENGINEERING_RULES.md` or `docs/TECH_STACK.md`.

## Process
1. Copy the template below into `NNNN-short-title.md`, using the next free number.
2. Set the status to `Proposed` and describe the context, options, and consequences.
3. A decision becomes `Accepted` only after the project owner approves it.
4. Never rewrite an accepted ADR to change its decision. Write a new ADR and mark the old one `Superseded by ADR-NNNN`.
5. Update the index below, and update `ENGINEERING_RULES.md` / `docs/TECH_STACK.md` if the decision changes them.

## Index

| ADR | Title | Status | Date |
|---|---|---|---|
| [0001](0001-python-toolchain-uv.md) | Python 3.12 managed with uv | Accepted | 2026-11-11 |
| [0002](0002-repository-layout-and-dev-topology.md) | Repository layout and local development topology | Accepted | 2026-11-11 |
| [0003](0003-mvp-without-authentication.md) | MVP runs without authentication, local-only | Accepted | 2026-11-11 |
| [0004](0004-local-postgres-pgvector-docker-compose.md) | Run PostgreSQL + pgvector locally with Docker Compose | Accepted | 2026-11-11 |
| [0005](0005-local-content-addressed-file-storage.md) | Local content-addressed file storage | Accepted | 2026-11-11 |
| [0006](0006-postgres-job-queue-in-process-worker.md) | PostgreSQL job table with an in-process worker | Accepted | 2026-11-11 |
| [0007](0007-cloud-answer-generation.md) | Free cloud models answer questions, with the local model as fallback | Accepted (trial phase); amended 2026-11-28 for extraction | 2026-11-17 |

## Template

```markdown
# ADR-NNNN: <Title>

- Status: Proposed | Accepted | Rejected | Superseded by ADR-NNNN
- Date: YYYY-MM-DD
- Deciders: <who approved>

## Context
What problem or constraint forces a decision? Include relevant facts and requirements.

## Decision
What we will do, stated plainly.

## Alternatives considered
Each option with the reason it was not chosen.

## Consequences
What becomes easier, what becomes harder, and what follow-up work is required.
```
