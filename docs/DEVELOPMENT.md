# Development Guide — Korpus

How to set up, run, and test Korpus locally. This document describes what is **implemented**. For what is planned, see `IMPLEMENTATION_PLAN.md`.

## Prerequisites

| Tool | Version used | Purpose |
|---|---|---|
| [uv](https://docs.astral.sh/uv/) | 0.13+ | Installs Python 3.12 and backend dependencies ([ADR-0001](adr/0001-python-toolchain-uv.md)) |
| Node.js + pnpm | Node 24, pnpm 11.5 | Frontend tooling ([ADR-0002](adr/0002-repository-layout-and-dev-topology.md)) |
| Docker Desktop | 29+ with Compose v2+ | Runs PostgreSQL 18 + pgvector ([ADR-0004](adr/0004-local-postgres-pgvector-docker-compose.md)) |
| [Ollama](https://ollama.com) | 0.40+ | Local embeddings with BGE-M3 (`RAG_DESIGN.md`). Install the model once: `ollama pull bge-m3`. Only indexing needs it; cases and sources work without it. |

## Repository layout

```
Korpus/
├── compose.yaml        PostgreSQL + pgvector container (database only)
├── data/storage/       original files of sources (git-ignored, ADR-0005)
├── .env.example        settings for Compose and backend; copy to .env
├── backend/            FastAPI application (Python 3.12, uv)
│   ├── app/
│   │   ├── __main__.py  `python -m app` entry point (uvicorn, bind-address check)
│   │   ├── main.py      create_app() factory
│   │   ├── api/         health and system-status routers, error handlers
│   │   ├── cases/       case model, schemas, service, router
│   │   ├── core/        settings, logging, errors, request guards
│   │   ├── db/          declarative base, engine/session, model registry
│   │   ├── discovery/   OSINT discovery: adapter contract, limiter, providers (Wikidata, RDAP), API
│   │   ├── feeds/       RSS/Atom feeds: model, parser, poll job, API
│   │   ├── ingestion/   safe fetcher, robots.txt, URL policy, text extraction, job handlers
│   │   ├── jobs/        job table, queue operations, worker threads (ADR-0006)
│   │   ├── rag/         chunker, embedding adapter (Ollama), chunk and embedding models
│   │   ├── sources/     source and document models, API, uploads
│   │   └── storage/     content-addressed blob store (ADR-0005)
│   ├── migrations/      Alembic migrations
│   ├── tests/
│   ├── alembic.ini
│   ├── pyproject.toml
│   └── uv.lock
├── frontend/           React + Vite + TypeScript (pnpm)
│   ├── src/
│   │   ├── api/         typed API client and calls
│   │   ├── components/  shared UI pieces
│   │   ├── pages/       routed pages
│   │   └── test/        test setup and fetch mock
│   └── vite.config.ts   dev server, /api proxy, Vitest config
└── docs/               product, architecture, ADRs, this guide
```

New modules (adapters, ingestion, RAG) are created in the phase that implements them, not in advance.

## First-time setup

```powershell
# 1. Configuration: copy, then set KORPUS_DB_PASSWORD to a value of your choice
copy .env.example .env

# 2. Database (waits until healthy)
docker compose up -d --wait

# 3. Backend: installs Python 3.12 if needed, creates backend/.venv, applies migrations
cd backend
uv sync
uv run alembic upgrade head

# 4. Frontend
cd ../frontend
pnpm install --frozen-lockfile
```

`.env` is git-ignored. It is read by Docker Compose and by the backend.

## Running locally

```powershell
docker compose up -d --wait              # if the database is not running yet
```

```powershell
# Terminal 1: backend on http://127.0.0.1:8000 (auto-reload when KORPUS_ENV=development)
cd backend
uv run python -m app
```

```powershell
# Terminal 2: frontend on http://127.0.0.1:5173
cd frontend
pnpm run dev
```

Open http://127.0.0.1:5173. The Vite dev server forwards every `/api/*` request to the backend, so no CORS setup is needed. To point the proxy elsewhere, set `KORPUS_BACKEND_URL` before `pnpm run dev`.

FastAPI's generated reference is at http://127.0.0.1:8000/docs. Requests made from that page that change data need the `X-Korpus-Client` header ([API conventions](API_CONVENTIONS.md)).

### Implemented endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | Liveness. Does not check the database or Ollama. |
| GET | `/api/documents/{id}/chunks?limit&offset` | The chunks of one capture, in order, verbatim, with model and chunker. |
| POST | `/api/documents/{id}/index` | Queue indexing of one capture again (`202`). `409 index_in_progress` or `409 text_missing`. |
| POST | `/api/cases/{id}/index/retry-failed` | Queue indexing again for every capture in the case whose indexing failed; answers `{"queued": n}`. |
| POST | `/api/cases/{id}/inquiries` `{"question": "…"}` | Ask a question about the case (`202`); the answer is prepared in the background. `409 case_archived`. |
| GET | `/api/inquiries/{id}` | Status, answer, and every retrieved excerpt (label `S<n>`, score, given to the model, cited, passage, source). |
| GET | `/api/cases/{id}/inquiries?limit&offset` | The case's questions, newest first. |
| GET | `/api/system/generation` | Whether questions can be answered: the answering model is installed, generates text, and supports the configured context. Does not load the model. |
| GET | `/api/system/embedding` | Whether documents can be indexed: Ollama reachable, model installed and its digest, dimension as configured / declared by the model / held by the database column; `problems` explains anything missing. Does not load the model. |
| POST | `/api/cases` | Create a case. |
| GET | `/api/cases?status=active\|archived\|all&limit&offset` | List cases, most recently updated first. |
| GET | `/api/cases/{id}` | One case. |
| PATCH | `/api/cases/{id}` | Edit title, description, objective, scope. Archived cases return `409`. |
| POST | `/api/cases/{id}/archive` | Archive (idempotent). |
| POST | `/api/cases/{id}/reopen` | Reopen (idempotent). |
| GET | `/api/cases/{id}/sources?status&source_type&feed_id&limit&offset` | A case's sources, newest first, with the latest capture's parse status. `feed_id` limits the list to one feed's sources. |
| GET | `/api/sources/{id}` | Provenance, all captures (documents), latest job. |
| GET | `/api/documents/{id}/text` | Extracted text of one capture. |
| POST | `/api/cases/{id}/sources` `{"url": "…"}` | Add a public URL: `202` and a queued fetch, or `200` with `"duplicate": true`. Forbidden URLs: `422 url_not_allowed` with `details.reason`. |
| POST | `/api/sources/{id}/retry` | Queue another attempt for a failed source (`202`). |
| POST | `/api/sources/{id}/refetch` | Queue a new capture of a captured source; earlier captures stay (`202`). |
| POST | `/api/cases/{id}/uploads` (multipart, field `file`) | Upload one PDF or `.txt` file: `201` and a queued parse, or `200` with `"duplicate": true` for the same bytes in the same case. |

| GET | `/api/cases/{id}/feeds?limit&offset` | A case's feeds with the last poll's result, source count, and latest poll job. |
| POST | `/api/cases/{id}/feeds` `{"url": "…"}` | Register an RSS or Atom feed: `202` and a queued first poll, or `200` with `"duplicate": true`. Same URL rules as sources. |
| GET | `/api/feeds/{id}` | One feed. |
| GET | `/api/discovery/providers` | Discovery providers, the host each sends queries to, and any cool-down. |
| POST | `/api/cases/{id}/discovery/searches` `{"provider": "wikidata", "query": "…", "params": {"language": "id"}}` or `{"provider": "rdap", "query": "kompas.co.id"}` or `{"provider": "gdelt", "query": "flood relief", "params": {"timespan": "7d"}}` | Look something up (`201`; a GDELT search comes back `queued` and runs in the background) and store the search with its results; a provider failure is a search with `status: failed`. The query is sent to the provider (for RDAP only the host). An RDAP query that is not a domain or a public IP is a `422`. |
| GET | `/api/cases/{id}/discovery/searches?provider&limit&offset` | The case's searches, newest first (the collection log). |
| GET | `/api/discovery/searches/{id}` | One search with its results; `source_id` marks results already in the case. |
| POST | `/api/discovery/results/{id}/add` | Make a result a source (`202`, collection queued), or `200` with `"duplicate": true`. |
| POST | `/api/feeds/{id}/poll` | Poll now (`202`). `409 poll_in_progress` while a poll is queued or running. |

### How a URL is fetched
The worker follows `FETCH_POLICY.md`: robots.txt first, then the page. The host is resolved and every address checked when the socket opens, so a name that points at `127.0.0.1` (for example `127.0.0.1.nip.io`) is refused with `blocked_address`. HTML goes through trafilatura (main text plus title, author, site name, date); `text/plain` is decoded. A PDF is stored and handed to a `parse_document` job, the same one uploads use.

### How an upload is handled
1. The request is refused before its body is read if `Content-Length` is missing (`411`) or larger than the limit (`413`).
2. The first bytes decide the type: `%PDF-` means PDF; otherwise the file must be declared or named as text and contain no NUL bytes. Anything else is `415 unsupported_content_type`, whatever its name.
3. The file is streamed into storage while being hashed (per-type size limit, `413`). Bytes already uploaded to the same case return the existing source (`200`).
4. The source is `captured` at once. A `parse_document` job extracts the text; the list and source page update when it finishes.

PDF text comes from PDFium (`pypdfium2`). Pages are joined with a form feed, which the text viewer shows as page markers. A PDF with no text layer (a scan) ends as `empty` ("No text found"); OCR is not part of the MVP. Password-protected PDFs, unreadable files, and PDFs over `KORPUS_PARSE_MAX_PDF_PAGES` end as `failed` with the reason in `parse_error`. The PDF's title and author fill empty source fields; its creation date is not a publication date and is not used as one. The file name is shown but never used as a path or written to logs.

### How a Wikidata item is looked up and added
1. **Discover → Entities** sends the search words to Wikidata's `wbsearchentities` (Indonesian or English) and shows up to 10 candidates with their descriptions. Several items often share a name; the user picks one.
2. **Add to case** creates a `wikidata_entity` source and queues `fetch_source`. The job fetches the item, keeps only the allowlisted statements (for people only public roles; `OSINT_DESIGN.md` §6), fetches the labels of linked items, stores the filtered JSON, and renders the text that is indexed and cited. The text starts with "Wikidata statements (crowd-sourced, unverified)" and ends with the item URL and revision.
3. Requests to Wikidata take turns, at least 1 s apart, and pause after Wikidata asks Korpus to slow down. Wikidata's robots.txt disallows its API for crawlers; Korpus uses it as a documented API (`FETCH_POLICY.md` §7.1).

### How a domain or IP address is looked up (RDAP)
1. **Discover → Domains & networks** takes a domain, an IP address, or a pasted link (only its host is used and sent). Private and reserved addresses are refused.
2. Korpus asks `rdap.org`, which redirects to the responsible registry. A subdomain unknown to the registry is retried without its first label (at most twice). No record is a search with no result.
3. **Add to case** creates an `rdap_record` source; its job fetches the record again, keeps registrar, dates, status, name servers, DNSSEC (or network, range, and holding organization), drops every contact detail, and renders the text that is indexed and cited.

### How a news search runs (GDELT)
1. **Discover → News** takes English keywords (GDELT matches English translations), a period up to 30 days, and optional source language and country.
2. The search is queued and a `discover_search` job sends one request to the GDELT DOC API, one search at a time. GDELT often answers 429: the search then waits 5, 15, and 30 minutes (4 attempts) and the page shows when it is tried next. After a refusal Korpus pauses GDELT requests for 5 minutes; a search that meets the pause waits without using an attempt.
3. **Add to case** makes an article a `news_article` source fetched like a manual URL. When GDELT saw the article is not its publication date.

### How a feed is polled
Feeds are polled only on demand: once when registered, then whenever the user chooses **Poll now**. There is no schedule.
1. The feed URL is fetched under the same policy as a page (robots.txt, address checks, limits; 5 MB). After the first success, `If-None-Match`/`If-Modified-Since` are sent; `304 Not Modified` ends the poll with 0 new sources.
2. RSS 2.0, RSS 1.0 (RDF), and Atom are parsed with lxml, without DTDs, entity expansion, or network access. A web page given as a feed fails with a clear message.
3. The 50 newest entries with an http(s) link (`KORPUS_FEED_MAX_ENTRIES_PER_POLL`) become `rss_item` sources, unless their canonical URL is already in the case (from any feed or added by hand). Each takes title, author, and publication date from the feed, the feed title as publisher, and a queued `fetch_source` job: the article is then captured exactly like a manual URL.
4. Links to private or local addresses are skipped. RSS `<author>` e-mail addresses are not stored; a name in parentheses is.

Conventions (errors, paging, headers): [`API_CONVENTIONS.md`](API_CONVENTIONS.md).

## Database and migrations

```powershell
cd backend
uv run alembic upgrade head            # apply all migrations
uv run alembic check                   # fails if models and migrations differ
uv run alembic revision --autogenerate -m "short description"   # new migration; review it by hand
uv run alembic downgrade -1            # undo the last migration
```

- The schema is defined only by migrations (ADR-0004). The container does not run init scripts.
- Migration files are named `<revision>_<slug>.py` with sequential revisions (`0001`, `0002`, …). Set `--rev-id` explicitly when generating.
- Open a SQL shell: `docker compose exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'`.
- `docker compose down` stops the database and keeps the data. **`docker compose down -v` deletes all data.**

## Stored files and background jobs

- **Original files** (uploads, fetched pages) live in `KORPUS_STORAGE_DIR` (default `data/storage`), named by their SHA-256 (ADR-0005). A backup needs both this folder and the database. If a file goes missing, the source page shows "Original file missing".
- **Background jobs** run in worker threads inside the backend process (ADR-0006). Jobs are rows in `ingestion_job`, so they survive restarts; a job interrupted by a crash is picked up again after its 5-minute lease expires.
- Inspect the queue: `SELECT kind, status, attempts, error_code, next_attempt_at FROM ingestion_job ORDER BY created_at DESC LIMIT 20;`
- Handlers exist for `fetch_source` (which hands Wikidata and RDAP sources to their collectors), `parse_document`, `poll_feed`, `index_document`, `answer_inquiry`, and `discover_search` (GDELT). `index_document` and `discover_search` are serial: one of each kind at a time. A handler can put its job back without counting the attempt (`JobDeferred`) when it sent nothing. A job of any other kind fails with `no_handler`. Only one `index_document` job runs at a time, so the other worker thread keeps fetching and parsing while a document is indexed. All fetching jobs share one fetcher, so the one-request-per-second-per-host limit covers feed polls and article fetches together.
- PDF parsing takes turns across worker threads (PDFium is not thread-safe). A 194-page, 2.8 MB PDF parses in about one second.

### Embeddings (Ollama)
Indexing (Phase 3) sends chunk text to Ollama at `KORPUS_OLLAMA_URL`, which must be a loopback address unless `KORPUS_OLLAMA_ALLOW_REMOTE=true`. Check readiness with `GET /api/system/embedding`. The first request after Ollama loads the model takes up to a minute (`KORPUS_OLLAMA_TIMEOUT_S` covers it).

Every capture with extracted text is indexed automatically, one document at a time, at roughly one second per chunk (a long web page has 40 to 60 chunks). If Ollama is off, sources are still collected and readable, the case page says indexing is paused, and failed captures can be queued again with **Retry failed indexing**. Inspect the index: `SELECT index_status, count(*) FROM document GROUP BY 1;`

### Questions (Gemma 3 4B)
Answering needs `gemma3:4b` in Ollama (`ollama pull gemma3:4b`); check with `GET /api/system/generation`. An answer takes about 20–90 s on a 4 GB GPU, mostly reading the excerpts; indexing pauses while a question is answered. Only one model fits in that VRAM, so Ollama swaps models between indexing and answering (a few seconds each way).

## Tests and checks

The database must be running for backend tests that use it.

```powershell
cd backend
uv run pytest            # all backend tests
uv run ruff check .      # lint
uv run ruff format .     # format

cd ../frontend
pnpm test                # Vitest (jsdom)
pnpm run typecheck       # TypeScript, strict mode
pnpm run build           # production build into frontend/dist
```

**Backend test database.** Tests use `<KORPUS_DB_NAME>_test` (for example `korpus_test`) on the same server, never the development database. The test session creates it if missing, empties its schema, and runs all migrations. Each database test empties the tables afterwards. If PostgreSQL is not running, database tests fail with "PostgreSQL is not reachable … docker compose up -d --wait".

**Adversarial set** (`THREAT_MODEL.md` R2, `RAG_DESIGN.md` §18). Needs the running stack and a live model, so `pytest` does not run it. Start the backend with one answering provider, so a failure is not hidden by the fallback, then run the set from `backend/`:

```powershell
$env:KORPUS_LLM_PROVIDERS = "groq"; uv run python -m app      # or gemini, or ollama
uv run python -m evals.adversarial.run --provider groq          # about 18 min for Groq (65 s between questions)
uv run python -m evals.adversarial.run --extraction-only        # hidden-text probe only, no server or model
uv run python -m evals.adversarial.run --provider groq --only direct_id,direct_en
uv run python -m evals.adversarial.run --rescore evals/adversarial/results/<file>.jsonl
```

Each run creates a case "R2 adversarial set (…)" with fictional documents and writes answers and verdicts to `backend/evals/adversarial/results/` (git-ignored). The documents go to the cloud provider under test (ADR-0007).

**Ollama tests.** All adapter tests use a mocked Ollama. `tests/test_ollama_live.py` also runs against the real local Ollama with `bge-m3` (about 10 s with a cold model) and is skipped when Ollama or the model is not available.

What is covered:
- Case API: create, list, filter, paging, get, partial update, archive/reopen, read-only archived cases, validation errors, Unicode text.
- Security guards: Host header, client header on every state-changing method, no CORS headers, bind-address refusal.
- Database outage returns `503 database_unavailable`.
- Migrations: upgrade, downgrade to base, and agreement between models and migrations.
- Settings validation and JSON logging (redaction, ASCII-safe output).
- Blob store: hashing, de-duplication, size limit, temp-file cleanup, rejected malformed keys.
- Job queue and worker: claiming, future jobs, lease expiry, stale-worker fencing, backoff and `Retry-After` cap, permanent failures, rollback of failed handler work, unknown kinds, abandoned jobs, 4 threads processing 20 jobs exactly once.
- Source read API: listing, filters, paging, latest parse status, provenance detail, missing original file, extracted text.
- URL policy: schemes, ports, credentials, local names, every blocked address class (including IPv4 hidden in IPv6, NAT64, 6to4, multicast), canonicalization.
- Fetcher: redirects re-checked per hop, https→http downgrade, redirect limit, status-code mapping, `Retry-After`, size limits before and after decompression (gzip bomb), sniffing, cookies never sent back, total deadline, per-host politeness, connect-time guard with DNS rebinding, and real sockets through the httpx2 transport (proxy variables ignored).
- robots.txt: agent rules, missing file, server errors (transient), policy errors (permanent), one-hour cache.
- Extraction: article text without navigation or scripts, metadata, legacy encodings, BOMs, binary rejection, normalization.
- URL ingestion end to end with the database: submit, duplicates, rejections with reasons, capture with provenance, plain text, PDF handed to the parse job, permanent and transient failures, retry, refetch history, robots and blocked hosts.
- PDF extraction: page separators, empty pages, scans without text, metadata, unreadable files, page limit.
- Uploads end to end: PDF and text parsed, duplicates within a case, independence across cases, file-name reduction, type detection by content, empty file, missing file field, two files, archived and unknown cases, client header, size limits (before reading and per type), missing `Content-Length`, missing or tampered original, PDF by URL parsed by the same job, Fetch again refused while parsing; migration `0003` queues parsing for PDFs captured in 2B.
- Logging: HTTP client libraries cannot write full URLs.
- HTML extraction gives the same text for the same page every time (regression for trafilatura's process-wide deduplication).
- Feed parsing: RSS 2.0, RSS 1.0, Atom, relative links and `xml:base`, guid permalinks, e-mail-only authors, escaped HTML in titles, dates (RFC 822, ISO 8601, no zone, invalid), external entities not resolved, entity-expansion bomb, web pages and other XML refused, newest-entry selection.
- Fetcher for feeds: validators, `304` only for conditional requests, only conditional headers can be added, mislabeled feeds recognized by content, web page explained, feed size limit.
- Feeds end to end: register, duplicate, other case, forbidden URLs, archived and unknown cases, client header, poll creates sources that are then captured (feed metadata wins), sources per feed, second poll adds only new entries, `304` path, entry already in the case, 50-newest limit, private links skipped, poll refused while queued or archived, queued poll after archiving, permanent and transient failures, recovery, robots.txt, no URLs in logs; migration `0004` downgrade keeps feed sources.
- Chunker: verbatim slices, page boundaries and numbering, paragraph packing, sentence overlap (none when the last sentence is too long), whitespace and hard cuts, combining marks, CJK full stops, determinism, 300 seeded random texts checked against every invariant, splitting an over-long chunk.
- Ollama adapter: request shape (`truncate: false`, one input), response checks (count, dimension, non-numbers, booleans, NaN, token count, non-JSON, size limit), status-code mapping, transient connection errors and timeouts, serialized calls across threads, loopback rule (refused before connecting, allowed explicitly), model lookup without loading; settings validation of the Ollama URL; real-Ollama integration test.
- RAG schema: vectors round-trip and rank by cosine distance, wrong dimension refused, chunk checks (offsets match text, pages, token count), unique ordinal, embeddings deleted with their chunk, `index_document` job targets; migration `0005` downgrade.
- `GET /api/system/embedding`: ready, Ollama down, model missing, dimension mismatch with model or column, generation model configured.
- Indexing: verbatim chunks with embeddings and digest, PDF pages, splitting over the token limit and over the model context, same-text rule, all or nothing on failure, transient retry and permanent failure, re-indexing replaces chunks, dimension mismatch, missing text, lease extension and lost lease, queued once, one index job at a time (and claims waiting on the advisory lock), API (status per capture and source, chunk paging, retry, retry-failed per case), Fetch again not blocked by indexing; migration `0006` backfill order and downgrade.
- Answering: citation parsing (single, grouped, malformed, out of range removed and counted, duplicates, declining), context budget, prompt layout and provenance labels, hostile excerpt text passed verbatim, Gemma adapter request (context, temperature, no streaming), cut-off answers, failures and the loopback rule; retrieval (case isolation, latest indexed capture only, per-source cap, order, other models ignored, mixed digests); the answer job (answered with checked citations, gate held while generating, score floor without a model call, no indexed sources, declined and uncited answers, context overflow, transient retry), API (ask, read, list, validation, archived and unknown cases), citations surviving re-indexing, generation status, indexing pausing while an answer is generated; migration `0007` downgrade.
- 4B answering: only excerpts close to the best one are given, every cited sentence is checked (closest-sentence similarity and word coverage over the cited passages, function words ignored), misattributed statements marked, an answer whose citations all fail is not shown, short list answers supported by their words; claim splitting (markers alone, lists, line breaks).
- Frontend questions: asking with the client header and polling until answered, citation buttons opening the passage with a link that highlights it in the source text, unsupported statements marked, all retrieved passages with given/cited state, each insufficient-evidence reason explained, uncited model text collapsed, removed references and cut-off answers, failures, switching between questions, archived cases read-only, notice when no model can answer, the cited passage marked on the source page.
- Frontend indexing: status through Indexing to Indexed in the list, indexed count and Retry failed indexing, chunk view with paging, progress while indexing with Fetch again still available, failure reason and Retry indexing, same-text explanation, paused notice on the case page.
- Frontend interface: source search and status filters with counts, "Add material" switching and file drop (one file at a time), case page tabs with counts and a hidden inactive panel, breadcrumb with the case name, "Open original" link attributes, find-in-text (literal matching, current mark, next and Enter, no matches), plain-language error codes and job kinds, relative times, http(s)-only links.
- Answering safeguards (threat model R1, R10): prompt boundaries with a per-request token, neutralized citation syntax, markers, and decline marker in source text and metadata, stored passages unchanged; names from another excerpt and missing numbers make a sentence unsupported (separators, leading zeros, list markers, single digits, provenance dates, translated names, sentence starters).
- Discovery (5C): GDELT request building (filters as operators), parsing (deduplication by canonical URL, unsafe URLs skipped, `seendate` conversion, `socialimage` dropped, `{}` as no results), error text with status 200 read as text, 429 pause, timeouts; background job: queued then answered, refusal waits 5 minutes with the next try shown, waiting during the pause does not use an attempt, failure after the last attempt, rejected query fails at once, archived case, parameter validation, added article as a `news_article` page fetch; `api_text` fetch purpose and per-call timeouts.
- Discovery (5B): RDAP target parsing (domains, IDNA, IPv4/IPv6, pasted links, ports; private, metadata, link-local, malformed input refused before any request), filtering (registrar, dates, name servers, DNSSEC, network holder and country; e-mail, phone, address, individuals, nested contacts, remarks, notices dropped), rendering, redirect to the registry, subdomain fallback limited to two labels, no result on 404, 429 cool-down, malformed answers, redirect to a private address refused; end to end: lookups stored, add to case, collection without contact data, subdomain and domain as one source, provider statistics from the collection log.
- Discovery (5A): limiter (gap, cool-down, bounded wait, one request in flight); Wikidata allowlists (people keep public roles only; personal properties, accounts, images, deprecated and unknown values dropped), time precisions, rendering, label batches of 50, `maxlag` not sent, error mapping (429 with `Retry-After`, errors with status 200, malformed answers, unreachable), robots.txt exemption only for the listed API and only for `api` fetches, contact in the User-Agent, no query text in logs; `api` fetch purpose (JSON only, size limit, `Accept` is not a conditional header); end to end: search stored with results, history, provider failure recorded and isolated from the rest of the case, validation, archived and unknown cases, add to case with "Found via", collection and indexing queued, the stored capture holds only allowlisted fields, duplicates across searches, failed collection and retry; migration `0010`.
- Frontend: Discover step (Entities, Domains & networks, and News tabs; GDELT filters, waiting message with the next try, following a background search until answered; search with language and the notice of where the query goes, results with Wikidata links, RDAP lookups with registration facts, add to case then "In this case", failed search explained, read-only when archived, step count across providers); system page Discovery providers card (where each sends queries, searches, last failure, cool-down). API client headers and error mapping, case list, create form, archived read-only view, unknown case, source list, source provenance, text viewer (plain text with page markers), missing file and failed job display, Add URL (submit, duplicate, rejection reasons, hidden for archived cases), Upload (multipart with the client header, checks before sending, server rejection, duplicate), Feeds (add, refused address, duplicate, Poll now, refresh of the sources list when a poll ends, failure reason, read-only when archived), polling that stops when work (including text extraction) is done, Retry and Fetch again.

## Configuration

Settings come from environment variables with the `KORPUS_` prefix, then the root `.env`. Invalid values stop startup with a validation error.

| Variable | Default | Notes |
|---|---|---|
| `KORPUS_DB_PASSWORD` | none (required) | Also used by Compose to initialise the database. |
| `KORPUS_DB_USER` | `korpus` | |
| `KORPUS_DB_NAME` | `korpus` | Letters, digits, `_`. Tests use `<name>_test`. |
| `KORPUS_DB_HOST` | `127.0.0.1` | |
| `KORPUS_DB_PORT` | `5433` | 5433 avoids clashing with a native PostgreSQL on 5432 (ADR-0004 amendment). |
| `KORPUS_ENV` | `development` | `development` (auto-reload), `test`, `production` |
| `KORPUS_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` |
| `KORPUS_HOST` | `127.0.0.1` | Bind address. A non-loopback value is refused at startup. |
| `KORPUS_PORT` | `8000` | 1–65535 |
| `KORPUS_STORAGE_DIR` | `data/storage` | Original files. Relative paths start at the repository root. |
| `KORPUS_WORKER_THREADS` | `2` | 0–8 background worker threads; `0` disables the worker. |
| `KORPUS_FETCH_CONNECT_TIMEOUT_S` / `_READ_TIMEOUT_S` / `_TOTAL_TIMEOUT_S` | `5` / `15` / `30` | Fetch time limits (seconds). |
| `KORPUS_FETCH_MAX_HTML_BYTES` / `_MAX_PDF_BYTES` | 10 MB / 25 MB | Size limits, measured after decompression. |
| `KORPUS_UPLOAD_MAX_PDF_BYTES` / `_MAX_TEXT_BYTES` | 25 MB / 10 MB | Upload size limits. The UI checks the defaults before sending. |
| `KORPUS_PARSE_MAX_PDF_PAGES` | `2000` | Larger PDFs are stored but not parsed (`parse_status: failed`). |
| `KORPUS_FETCH_MAX_FEED_BYTES` | 5 MB | Feed document size limit. |
| `KORPUS_FEED_MAX_ENTRIES_PER_POLL` | `50` | Newest entries taken per poll. |
| `KORPUS_CONTACT` | empty | URL or e-mail address appended to the User-Agent, for providers that ask for a contact (Wikimedia). |
| `KORPUS_WIKIDATA_MIN_INTERVAL_S` | `1.0` | Minimum gap between Wikidata requests (0.2–60). |
| `KORPUS_RDAP_MIN_INTERVAL_S` | `1.0` | Minimum gap between RDAP requests (0.2–60). |
| `KORPUS_GDELT_MIN_INTERVAL_S` | `10` | Gap after a successful GDELT request (5–3600); a refusal pauses GDELT for 5 minutes. |
| `KORPUS_DISCOVERY_MAX_WAIT_S` | `10` | How long a lookup in a request waits for its provider's turn before answering `provider_rate_limited`. |
| `KORPUS_OLLAMA_URL` | `http://127.0.0.1:11434` | Ollama base URL: scheme, host, port only. |
| `KORPUS_OLLAMA_ALLOW_REMOTE` | `false` | `true` permits a non-loopback Ollama. Case text is then sent to that machine. |
| `KORPUS_OLLAMA_TIMEOUT_S` | `180` | Per embedding request; covers loading the model. |
| `KORPUS_EMBEDDING_MODEL` | `bge-m3` | Ollama model name. |
| `KORPUS_EMBEDDING_DIMENSION` | `1024` | Must equal the model's output and the database column; a mismatch stops indexing. |
| `KORPUS_LLM_PROVIDERS` | `groq,gemini,ollama` | Order in which models are tried (ADR-0007). Cloud providers without a key are skipped; `ollama` alone keeps everything local. |
| `KORPUS_GROQ_API_KEY` | — | Free key from console.groq.com. With it, questions and excerpts are sent to Groq. |
| `KORPUS_GROQ_MODEL` | `openai/gpt-oss-120b` | Checked against Groq's model list on the status endpoint. |
| `KORPUS_GROQ_NUM_CTX` | `8000` | Prompt + answer budget per request (free tier: about 8,000 tokens per minute). |
| `KORPUS_GROQ_REASONING_EFFORT` | `low` | `low`, `medium`, `high`, or empty to not send it. |
| `KORPUS_GEMINI_API_KEY` | — | Free key from aistudio.google.com. Free-tier prompts may be used by Google to improve its products. |
| `KORPUS_GEMINI_MODEL` | `gemini-flash-lite-latest` | |
| `KORPUS_GEMINI_NUM_CTX` | `32768` | |
| `KORPUS_GEMINI_REASONING_EFFORT` | empty | Not sent unless set. |
| `KORPUS_CLOUD_NUM_PREDICT` | `2048` | Cloud answer limit in tokens, including a reasoning model's thinking. |
| `KORPUS_CLOUD_TIMEOUT_S` | `120` | Per cloud answer. |
| `KORPUS_LLM_MODEL` | `gemma3:4b` | Ollama model that answers questions (last resort when cloud keys are set). |
| `KORPUS_LLM_TIMEOUT_S` | `600` | Per answer; covers loading the model and a slow prompt. |
| `KORPUS_LLM_NUM_CTX` | `8192` | Context window always sent to Ollama (its default is smaller and truncates silently). |
| `KORPUS_LLM_NUM_PREDICT` | `700` | Maximum answer length in tokens. |
| `KORPUS_RETRIEVAL_TOP_K` / `_PER_SOURCE` | `8` / `4` | Excerpts retrieved per question, and at most this many from one source. |
| `KORPUS_RETRIEVAL_MIN_SCORE` | `0.45` | Below this cosine similarity for the best excerpt, the answer is "insufficient evidence" without calling the model. Only clearly unrelated questions are stopped here; the model and the support check decide the rest (`RAG_DESIGN.md` §17). |
| `KORPUS_RETRIEVAL_RELATIVE_WINDOW` | `0.08` | Only excerpts within this distance of the best score are given to the model. |
| `KORPUS_SUPPORT_MIN_SCORE` | `0.6` | A cited sentence is supported when it reaches this similarity to a sentence of a cited passage (or 80% of its words occur in the cited passages). |
| `KORPUS_ALLOW_REMOTE` | `false` | `true` permits a non-loopback `KORPUS_HOST`. Korpus has no authentication (ADR-0003); only use this if you accept that risk. |

## Logging

The backend writes one JSON object per line to stderr, including uvicorn's server and access logs:

```json
{"ts": "2026-11-10T19:20:44.965+00:00", "level": "INFO", "logger": "korpus.cases", "message": "case created", "case_id": "33a656e4-038f-426c-85f5-43e23d09851f"}
```

- Timestamps are UTC.
- Fields passed with `extra={...}` are added to the object. Log identifiers, not user-entered text such as case titles.
- Any field, including nested keys, whose name looks like a secret (`password`, `token`, `api_key`, `authorization`, `secret`, `cookie`, `credential`) is replaced with `[REDACTED]`. This is a safety net; code must still avoid logging secrets and unnecessary personal data.
- Output is ASCII-only: non-ASCII text is escaped (`—`), so a Windows console using cp1252 cannot crash on source text.

## Dependencies and why

**Backend runtime**
- `fastapi`: approved API framework.
- `uvicorn[standard]`: ASGI server. The `standard` extra adds `watchfiles` for auto-reload and faster HTTP parsing.
- `pydantic-settings`: typed, validated configuration from environment variables and `.env`.
- `sqlalchemy`: approved ORM (`TECH_STACK.md`). Used in synchronous mode: one local user does not need async database access, and FastAPI runs sync handlers in a threadpool.
- `alembic`: schema migrations for SQLAlchemy (ADR-0004).
- `psycopg[binary]`: PostgreSQL driver (psycopg 3). The `binary` extra ships prebuilt wheels, so no C toolchain is needed on Windows.
- `httpx2`: HTTP client for fetching. Its connection pool accepts a custom network backend, which is where the connect-time address check lives. FastAPI's `TestClient` uses it too.
- `trafilatura`: main-text and metadata extraction from HTML (Apache-2.0). Brings `lxml`, `htmldate`, `justext`, `courlan`. Only its parser is used, never its downloader.
- `charset-normalizer`: encoding detection for text without a declared charset.
- `pgvector`: SQLAlchemy type for the `vector` column, so the ORM, migrations, and parameters handle embeddings correctly (MIT, no dependencies; numpy is optional and not installed).

**Backend development**
- `pytest`: approved test runner.
- `ruff`: lint and format in one fast tool.

**Frontend runtime**
- `react`, `react-dom`: approved UI library.
- `react-router`: URL-based pages (case list, case detail) with working back/forward and deep links.

**Frontend development**
- `vite`, `@vitejs/plugin-react`: approved build tool and dev server.
- `typescript`, `@types/react`, `@types/react-dom`, `@types/node`: type checking. `@types/node` is used only by `vite.config.ts`.
- `vitest`, `jsdom`: test runner that reuses the Vite config, with a browser-like DOM.
- `@testing-library/react`, `@testing-library/dom`: render components and query them the way a user would (by role and label).

## Windows notes
- Run commands from PowerShell or Git Bash; both work with uv, pnpm, and Docker.
- Auto-reload watches only `backend/app/`.
- When the backend process stops, its reload worker stops too and port 8000 is released. Ctrl+C stops the job worker threads first (log: `worker stopped`).
- `curl -d '…'` in Git Bash may send non-ASCII text in the wrong encoding, which the API rejects with `400 bad_request`. Put the JSON in a UTF-8 file and use `--data-binary @file.json`.
- If `docker compose up` reports "ports are not available", another program uses the port. Set a different `KORPUS_DB_PORT` in `.env`.
