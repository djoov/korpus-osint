# Implementation Plan — Korpus

## Status legend
Each phase is marked `Planned`, `In progress`, or `Implemented`. Update the marker in the same change as the code. A phase is `Implemented` only when all of its exit criteria are met.

## Working method
Build one vertical slice at a time. Each phase must leave the application runnable and testable. Do not start the next phase while the current phase has unresolved critical failures.

## Phase 0 — Repository foundation
Status: Implemented (2026-11-11). Setup and commands: `DEVELOPMENT.md`. Decisions: ADR-0001, ADR-0002.

Verification: backend starts with `uv run python -m app`, frontend starts with `pnpm run dev`, `GET /api/health` responds directly and through the Vite proxy, 22 backend tests pass, and `.env` files are git-ignored (only `.env.example` is tracked).

Deliverables:
- Repository and directory structure.
- Backend and frontend skeleton.
- Configuration management.
- `.env.example`.
- Health-check endpoint.
- Basic frontend shell.
- Test commands documented.

Exit criteria:
- Backend starts locally.
- Frontend starts locally.
- Health endpoint responds.
- No secrets are committed.

## Phase 1 — Case management
Status: Implemented (2026-11-11). Decisions: ADR-0003, ADR-0004, `DATA_MODEL.md` §5.1, `API_CONVENTIONS.md`.

Verification: case create/list/view/edit/archive/reopen work through the UI's API path (Vite proxy → backend → PostgreSQL); 89 backend tests and 12 frontend tests pass; ADR-0003 guards (Host check, client header, bind refusal) are tested; migrations round-trip and match the models.

Deliverables:
- Database connection and migrations.
- Case model and schemas.
- Case CRUD endpoints.
- Basic case dashboard and detail page.

Exit criteria:
- User can create, view, update, and archive a case.
- Tests cover core case operations.

## Phase 2 — Source and document ingestion
Status: Implemented (2026-11-13)

Design (Accepted 2026-11-11): `FETCH_POLICY.md`, ADR-0005, ADR-0006, `DATA_MODEL.md` §5.9.

Scope decisions: robots.txt is honored for every fetch, including manually submitted URLs; only ports 80/443; feeds are polled on demand (no schedule), at most the 50 newest entries per poll; downloading original files from the UI is deferred (the extracted-text viewer covers inspection).

Milestones, each reviewed before the next starts:

| Milestone | Scope | Status |
|---|---|---|
| 2A | Foundation: `source`, `document`, `ingestion_job` tables; blob store; job worker; source list/detail API and UI (read-only) | Implemented (2026-11-11) |
| 2B | Manual URL ingestion: safe fetcher, robots.txt, HTML and plain-text extraction, add-URL UI, extracted-text viewer | Implemented (2026-11-11) |
| 2C | PDF/TXT upload and parsing; PDFs reached by URL use the same parser | Implemented (2026-11-11) |
| 2D | RSS/Atom feeds: register, poll on demand (≤ 50 newest entries), collect articles | Implemented (2026-11-13) |

Deliverables:
- Manual URL submission.
- Initial RSS ingestion.
- PDF/TXT upload.
- Source metadata model.
- Fetching limits, timeouts, and error states.
- Content hashing where appropriate.

Exit criteria:
- Source records preserve URL and collection time.
- Failed ingestion is visible.
- Duplicate handling is defined and tested.

## Phase 3 — RAG indexing
Status: Implemented (2026-11-17)

Verification: on the development data with the local Ollama and BGE-M3, documents are indexed automatically (a 3-page PDF gives one chunk per page with text; a 194-page PDF shows progress per chunk), every stored chunk is a verbatim slice linked to its document and case, chunks stay within 512 tokens, embeddings carry the model digest and 1024 dimensions checked against the column, exactly one indexing job runs at a time, and 542 backend and 56 frontend tests pass. The backfill of the 70 earlier documents was still running at the time of the commit.

Design (Accepted 2026-11-17): `RAG_DESIGN.md` (spike results, chunking, embedding, storage, triggers).

Scope decisions: chunks never cross a PDF page; indexing starts automatically after text extraction (Phase 2 documents are backfilled); a refetch with identical text is not indexed again; exact cosine search, no HNSW index until Phase 4 measures a need; Ollama must be on loopback unless remote use is explicitly allowed.

| Milestone | Scope | Status |
|---|---|---|
| 3A | Migration (`vector` extension, `chunk`, `chunk_embedding`, `index_document` job kind), chunker, Ollama embedding adapter with response checks, settings, embedding status endpoint | Implemented (2026-11-17) |
| 3B | `index_document` job, automatic triggers and backfill, same-text rule, API and UI (badges, chunk viewer, retry, case summary), live check | Implemented (2026-11-17) |

Deliverables:
- Text extraction.
- Chunking strategy.
- Ollama BGE-M3 embedding adapter.
- pgvector schema and persistence.
- Indexing status and structured logs.

Exit criteria:
- A document can be indexed.
- Embedding dimensions are validated.
- Chunks remain linked to their source/document.

## Phase 4 — Retrieval and investigation chat
Status: Implemented (2026-11-17)

Verification: a 15-question calibration set on the development data (`RAG_DESIGN.md` §17): every answerable question retrieved its source first; 7 of 9 were answered with supported citations, the other 2 reported insufficient evidence; all 6 unanswerable questions were refused; no wrong answer shown and no reference to an excerpt the model was not given. 598 backend and 69 frontend tests pass.

Design (Accepted 2026-11-17): `RAG_DESIGN.md` Part 2 (spike results, retrieval, generation, citation checking, background answering, interface). 
| Milestone | Scope | Status |
|---|---|---|
| 4A | `inquiry` tables, retrieval, Gemma adapter and generation status, prompt and context budget, citation checking, `answer_inquiry` job with the indexing gate, API | Implemented (2026-11-17) |
| 4B | Ask tab, answer view with citations and highlighted passages, question history, calibration with a question set, relative window and support check (approved after the 4A live check), documentation | Implemented (2026-11-17) |
| 4C | Answer progress view (steps, streamed draft); cloud answering with Groq and Gemini and the local model as fallback (ADR-0007, trial phase) | Implemented (2026-11-17); live check passed (`RAG_DESIGN.md` §11.1) |
| 4D | Usability, requested by the project owner: "behind the scenes" processing timeline on the source page (`RAG_DESIGN.md` §6); console layout with a case sidebar, numbered case workflow (Sources, Feeds, Ask) with a next-step hint, a system status page, and an inspector beside each answer (Questions, Passage, Evidence) | Implemented (timeline 2026-11-17; console layout and inspector 2026-11-18) |

Current test count: 840 backend and 98 frontend tests pass (after the GDELT progress view).

Deliverables:
- Case-scoped semantic retrieval.
- Ollama Gemma 3 4B adapter.
- Prompt/context assembly.
- Source-grounded answers and citations.
- Insufficient-evidence behavior.

Exit criteria:
- Questions retrieve relevant chunks.
- Answers cite actual retrieved sources.
- No fabricated source references.

## Phase 5 — OSINT discovery
Status: Implemented (2026-11-27)

Verification: exit review in `OSINT_DESIGN.md` §15. Live checks of 5A, 5B, and 5C each added a discovered result to a case, indexed it, and cited it in a supported answer; provider failures stay with their search. 825 backend and 97 frontend tests pass.

Design (Accepted 2026-11-26; proposed 2026-11-24): `OSINT_DESIGN.md` (spike results for GDELT, Wikidata, and RDAP; adapter contract and rate limits; OpenOSINT evaluation; milestones 5A–5C). The spike found that GDELT refuses most requests from this machine (§1.4), which is why the milestones run Wikidata, then RDAP, then GDELT (§11 Q7).

Scope decisions (§11): discovery searches and results are persisted as the collection log; OpenOSINT's fitting modules (RDAP/WHOIS) are implemented directly, the personal-data and scraping tools are not used, key-based tools are deferred; optional `KORPUS_CONTACT` in the User-Agent; queries leave the machine with a notice; Wikidata keeps only allowlisted properties (public roles for people); a Discover step between Sources and Feeds.

| Milestone | Scope | Status |
|---|---|---|
| 5A | Discovery tables, adapter contract, provider limiter, `api` fetch purpose, Discover step; Wikidata lookup and `wikidata_entity` sources; "Found via" on the source page | Implemented (2026-11-26); live check passed (`OSINT_DESIGN.md` §12) |
| 5B | RDAP lookup and `rdap_record` sources; Providers panel on the system page | Implemented (2026-11-27); live check passed (`OSINT_DESIGN.md` §13) |
| 5C | GDELT steady-limit check, GDELT news search as a best-effort background job | Implemented (2026-11-27); steady-limit check partial (6 of 13 requests, `OSINT_DESIGN.md` §1.5); live check passed after a timeout fix (§14) |

Deliverables:
- GDELT adapter after API behavior is validated.
- RSS feed registry and adapter.
- Wikidata lookup adapter.
- OpenOSINT adapter (added 2026-11-17 at the project owner's request), after evaluation. OpenOSINT (MIT) is an AI agent whose modules wrap third-party services such as Shodan, Censys, and VirusTotal; its agent chooses tools through a cloud LLM, and a hosted API exists. Evaluate first: which modules exist, the service and API key behind each, their terms and rate limits, what each sends out, and whether it collects personal data. Integrate only the modules that fit the OSINT and privacy rules in `ENGINEERING_RULES.md`, called directly as adapters through the common adapter contract. Its AI agent and its hosted API are not used unless approved as explicit cloud processing. The evaluation and the module list need approval before implementation.
- Source registry and per-provider rate limits.
- Collection logs and provenance.

Exit criteria:
- User can discover and add sources to a case.
- Provider failures do not break the whole case workflow.
- Source attribution is preserved.

## Phase 6 — Intelligence processing
Status: In progress

Design (Accepted 2026-11-28): `INTELLIGENCE_DESIGN.md` (extraction spike with Groq, Gemini, and Gemma; on-demand extraction per source; quotes located and checked by Korpus; dates resolved by Korpus; data model; review, timeline, graph; milestones 6A–6D; decisions Q1–Q9, all accepted as drafted; Q2 amends ADR-0007; Q10–Q12 added the same day after a review of a real case: no private addresses, minors masked, local-only cases, a three-lane timeline).

| Milestone | Scope | Status |
|---|---|---|
| 6A | Tables (with case flags), `extract_document` job, prompt `extract/1`, quote location and support rules, dates, private-address filter, R3 flags, local-only routing, API, Extract on the source page | Planned |
| 6B | Findings step: review, edit, merge, minor and public-role marks, masking | Planned |
| 6C | Timeline with three lanes (incident, reporting, official action) | Planned |
| 6D | Relationship graph (NetworkX) | Planned |

Deliverables:
- Candidate entity extraction.
- Candidate claim extraction.
- Event extraction and timeline.
- Candidate relationship extraction.
- Human review state.
- Basic NetworkX graph visualization.

Exit criteria:
- Every extracted item links to supporting source material.
- Unreviewed machine output is clearly labeled.
- Conflicting dates and claims remain visible.

## Phase 7 — Reports and developer observability
Status: Planned

Deliverables:
- Investigation report view/export.
- Pipeline status UI. Started early in Phase 4D: each source page shows its own processing steps and their times, and the system status page shows the backend, database, embedding model, and answering models. Remaining: one view of the pipeline across all sources and jobs (queues, failures, retries).
- Structured terminal logs.
- Timing and error metrics.
- Documentation and deployment guide.

Exit criteria:
- Report includes methodology, limitations, and source references.
- Developer can inspect ingestion, embedding, retrieval, and generation stages.
- Logs do not expose secrets or unnecessary personal data.

## Cross-cutting: threat modelling
Status: In progress (adopted 2026-11-26 at the project owner's request). Document: `THREAT_MODEL.md`.

Threat modelling is applied throughout development, benchmarked against aimlthreats.com (its questionnaire and scoring), with identifiers from OWASP Top 10 for LLM Applications 2025 and MITRE ATLAS. Every design document has a "Threats and controls" section, every milestone updates `THREAT_MODEL.md`, and at each phase boundary the owner fills in aimlthreats.com and keeps its report. Remediation items (`THREAT_MODEL.md` §8) are scheduled once approved; R1, R2, and R10 are implemented.

## Task execution template
For every task, record:
- Goal.
- Scope and non-goals.
- Files/modules affected.
- Acceptance criteria.
- Tests to run.
- Risks, including the threat review (`THREAT_MODEL.md`).
- Documentation updates.

## Change control
Architecture changes require an ADR. Product requirement changes update PRD and MVP scope. Keep the changelog current.
