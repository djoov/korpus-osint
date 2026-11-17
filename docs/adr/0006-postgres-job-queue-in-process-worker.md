# ADR-0006: PostgreSQL job table with an in-process worker

- Status: Accepted
- Date: 2026-11-11
- Deciders: Project owner

## Context
Fetching URLs, parsing PDFs, and collecting RSS articles take seconds to minutes. The architecture says long-running work must not block API requests, and the PRD asks for visible, recoverable ingestion failures with retries. `TECH_STACK.md` defers Redis and task queues unless an ADR approves them. Phase 3 (embedding) will need the same mechanism.

## Decision
1. A table **`ingestion_job`** in PostgreSQL is the queue (schema below). Jobs survive restarts.
2. The backend process starts a **worker with 2 threads** (setting `KORPUS_WORKER_THREADS`, `0` disables it). Each thread claims one job at a time with `SELECT … FOR UPDATE SKIP LOCKED`, so two threads never take the same job.
3. **Leases:** a claimed job gets `locked_until = now() + 5 min`. A job whose lease expired (worker crashed, process killed) is claimable again. Long jobs extend their lease.
4. **Retries:** transient failures re-queue the job with `next_attempt_at` backoff (30 s, 2 min, 10 min) up to `max_attempts = 3`; permanent failures fail immediately. Error codes follow `FETCH_POLICY.md` §8.
5. Job kinds in Phase 2: `fetch_source` (URL or feed article), `parse_document` (uploads), `poll_feed`. Phase 3 adds indexing kinds.
6. The API returns `202 Accepted` after inserting the job; the UI polls status.
7. Tests do not start threads; they call `worker.run_once()` to process queued jobs deterministically.

### `ingestion_job`
| Column | Type | Notes |
|---|---|---|
| `id` | uuid PK | |
| `case_id` | uuid FK → investigation_case | |
| `kind` | text | `fetch_source` \| `parse_document` \| `poll_feed` |
| `source_id` | uuid FK → source, null | target for `fetch_source` |
| `document_id` | uuid FK → document, null | target for `parse_document` |
| `feed_id` | uuid FK → feed, null | target for `poll_feed` |
| `status` | text | `queued` \| `running` \| `succeeded` \| `failed` |
| `attempts`, `max_attempts` | int | |
| `next_attempt_at` | timestamptz | when the job may run |
| `locked_until` | timestamptz, null | lease |
| `error_code`, `error_detail` | text, null | last failure |
| `created_at`, `started_at`, `finished_at` | timestamptz | |

Index on `(status, next_attempt_at)`. A `CHECK` ensures the target columns match `kind`: `fetch_source` needs `source_id`; `parse_document` needs `document_id` and also carries `source_id`, so a source's latest job is found with one query; `poll_feed` needs `feed_id` (column added with the `feed` table in Milestone 2D).

## Alternatives considered
- **FastAPI `BackgroundTasks`**: no persistence, so work is lost on restart or reload and failures cannot be retried.
- **Redis + RQ/Celery/Dramatiq**: mature, but new infrastructure and another service to run, without a measured need.
- **Synchronous ingestion in the request**: simplest, but a slow site or a 50-item feed blocks the UI and hits HTTP timeouts.
- **Separate worker process**: cleaner isolation, but a third process to start in development. Can be split out later; the job table does not change.

## Consequences
- One more table, owned by the application layer, not by `DATA_MODEL.md`'s source-material or analysis groups.
- CPU-heavy parsing runs in the API process's threads. A pathological PDF can slow API responses; the size and page limits bound this. If it becomes a problem, the worker moves to its own process.
- With `uvicorn --reload`, the worker restarts on code changes; leases make that safe.
- Finished jobs accumulate. A cleanup of succeeded jobs older than 30 days is added when it matters.

## Amendment (2026-11-17, Phase 3B)
Some job kinds run one at a time across all workers (`SERIAL_KINDS`, currently `index_document`): a job of such a kind is not claimed while another holds a live lease. Every claim first takes a transaction-level advisory lock (`pg_advisory_xact_lock`), so concurrent claims see each other's commits; a claim lasts milliseconds. Reason and measurements: `RAG_DESIGN.md` §5.
