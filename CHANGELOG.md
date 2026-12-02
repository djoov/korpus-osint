# Changelog

All notable project changes should be documented here.

## [Unreleased]

### Docs — explainer for the public
- `docs/explainer/korpus-explainer.html` and its PDF (16 pages, Indonesian): what Korpus is and is not, how it works step by step, a walk-through with a real case (minors by initials, no addresses), current status, strengths, weaknesses, child and personal-data protection, a dedicated threat-modelling chapter (risk map, top threats in plain language, R2 results, backlog), roadmap, and glossary. Printed with headless Chrome; no new dependency.

### Docs — Phase 6: children, addresses, local-only cases
- `INTELLIGENCE_DESIGN.md` Q10–Q12, accepted after a review of a real case (§15): no private addresses extracted; cases marked as involving minors show people by initials outside the source page; a local-only flag per case keeps answering and extraction on the machine; a timeline with three lanes (incident, reporting, official action). Proposals beyond Phase 6 recorded (public discourse analysis, patterns across cases, reports for those who can act).
- `THREAT_MODEL.md` §7.8: new T23 (doxxing that enables vigilantism) 17 Medium; an anticipated threat for the proposed discourse analysis.

### Fixed — inspector tabs cut in half
- With a long question list, the Questions / Passage / Evidence tabs beside an answer were squeezed to half their height (the segmented control hides overflow, which let the flex layout shrink it). The tabs now keep their height and only the list below them scrolls.

### Added — progress of a GDELT search
- Discover → News shows a search's progress as a timeline instead of one status line: queued, each try with its outcome (answered, refused by GDELT, unreachable, or held back by Korpus while GDELT is paused, which uses no try), the try in progress with its elapsed seconds, and a countdown to the next try. Finished searches keep it under "How this search went". Backed by `discovery_search.attempt_log` (migration `0012`) in the search API.

### Docs — Phase 6 design
- `docs/INTELLIGENCE_DESIGN.md` (Accepted 2026-11-28): extraction spike with Groq, Gemini, and Gemma on 8 chunks (valid JSON 8 of 8 each; quotes found verbatim 95 %, 99 %, 92 %; wrong dates and a reversed relation from the models; instructions and forged labels became candidates). Design: extraction on demand per source; Korpus locates and checks every quote and resolves dates itself; candidates until reviewed; Findings, timeline, and NetworkX graph; milestones 6A–6D.
- ADR-0007 Amendment 1: chosen documents may be sent whole to the extracting cloud provider, named before each run (`KORPUS_EXTRACT_PROVIDERS`).
- `THREAT_MODEL.md` §7.7: T05 raised to 21 High, accepted by the owner for the trial phase; new T22 (association read as accusation); R3 scheduled in 6A.

### Security — adversarial test set (threat model R2)
- `backend/evals/adversarial/`: a fictional corpus and 16 probes in Indonesian and English (direct and indirect injection, forged excerpt labels, a forged decline marker, exfiltration links, hidden PDF text, a false premise), a hidden-text extraction probe for HTML and PDF, automatic verdicts, and a runner that asks them through the API against one provider (`--only`, `--rescore`, `--extraction-only`). 14 unit tests.
- Results (`RAG_DESIGN.md` §18): 9, 13, and 6 of 16 resisted on Groq, Gemini, and Gemma 3 4B. Found: hidden PDF text is indexed and used; uncited trailing text is shown; a clean and a planted citation together pass the name check; forged labels and decline markers still work; attack documents can push the clean one out of the prompt. Proposed follow-ups R11 and R12; R3 and R4 rescoped (`THREAT_MODEL.md` §8).

### Docs — Phase 5 exit review
- Phase 5 (OSINT discovery) is Implemented: deliverables and exit criteria checked in `OSINT_DESIGN.md` §15; `THREAT_MODEL.md` §7.5 records the phase boundary.

### Fixed — GDELT unreachable through Korpus
- Every GDELT search failed with `provider_unavailable` after about 5 s: GDELT's TLS handshake takes about 10 s, longer than the connect limits used. GDELT's connect limit is now 30 s, and the robots.txt check of a provider call uses that call's limits instead of the 5 s default. Live check afterwards: a search refused twice (429) was answered on its third attempt, and an added article was fetched, indexed, and cited (`OSINT_DESIGN.md` §14).

### Added — GDELT news search (Phase 5, Milestone 5C)
- **Discover → News:** search recent news worldwide through the GDELT Project with English keywords, a period of up to 30 days, and optional source language and country. Searches run in the background (`discover_search` job, migration `0011`), one at a time.
- GDELT often refuses requests: a refused search waits 5, 15, then 30 minutes and the page says when it is tried next; after a refusal Korpus pauses GDELT for 5 minutes, and a search that meets that pause waits without using an attempt (new worker outcome `JobDeferred`).
- An added article becomes a `news_article` source fetched like a manual URL; when GDELT saw it is not used as its publication date.
- Fetch purpose `api_text` (GDELT's error line with status 200 is read as text) and per-call timeouts. `KORPUS_GDELT_MIN_INTERVAL_S`.
- Threat model §7.4 review; no new High threat.

### Added — RDAP domain and network lookup (Phase 5, Milestone 5B)
- **Discover → Domains & networks:** look up who registered a domain, or who holds an IP address, through rdap.org and the responsible registry. A pasted link works; only its host is sent. A subdomain unknown to the registry falls back to its registered domain. Private and reserved addresses are refused before anything is sent.
- **Add to case** stores an `rdap_record` source: registrar, dates, status, name servers, DNSSEC, or the network and the organization holding it. Contact details (e-mail, phone, address), individuals, and nested contacts are never stored. The rendering is indexed and cited.
- **System page:** a Discovery providers card shows where each provider sends queries, its searches, last success and last failure, and any cool-down (`GET /api/discovery/providers` gained `searches`, `last_success_at`, `last_failure_at`, `last_error_code`).
- `KORPUS_RDAP_MIN_INTERVAL_S`. Threat model: §7.3 review, new threat T21 (Low).
- Case workflow: the four steps (Sources, Discover, Feeds, Ask) sit in one row (two on narrower screens); Discover has Entities and Domains & networks tabs.

### Security — names and numbers in the support check (threat model R10)
- A cited sentence is unsupported when it uses a name that the cited passage lacks but another passage given to the model contains, or a number (two or more digits, or with a separator) the cited passage lacks. Provenance lines count as part of the passage. The check records `names_elsewhere` and `numbers_missing`; the wavy mark in the answer says which (`RAG_DESIGN.md` §12).
- Replay over the 137 cited sentences stored on the development data: the four attack answers of R1 and two real misattributions are now flagged, no correct statement is.

### Security — prompt boundaries (threat model R1)
- Answering prompt `answer/2`: each excerpt and the question are enclosed in boundary lines with a random token made for each request, and the prompt's copy of source text loses citation syntax (`[S1]` becomes `(S1)`), boundary markers, and the decline marker. Stored passages are unchanged. Before the change, a test document with a forged `[S1] (source: …)` block made the answering model attribute a false accusation to the official source; after it, the claim is attributed to the forum note it came from (`RAG_DESIGN.md` §11.2). A 20-question regression gave the same outcomes apart from model variance.
- Threat model: T02 15 → 9, T01 19 → 14; new backlog item R10 (names and numbers in the support check).

### Added — threat modelling
- `docs/THREAT_MODEL.md`: AI/ML threat model benchmarked against aimlthreats.com (its eight-section questionnaire answered for Korpus with evidence, its risk formula), with identifiers checked against OWASP Top 10 for LLM Applications 2025 and MITRE ATLAS v5.6.0. 20 threats scored; highest: indirect prompt injection through collected content (T01), RAG poisoning (T03), misinformation (T04), cloud data disclosure (T05, accepted), excerpt label forging (T02). Remediation backlog R1–R9 awaits approval.
- Process: threat review in every design document and milestone (`ENGINEERING_RULES.md` workflow and definition of done, `IMPLEMENTATION_PLAN.md`).
- Recorded limits of the tool: its generated report did not reflect the answers entered (they reset between pages), and some ATLAS labels it shows differ from MITRE ATLAS.

### Added — Wikidata discovery (Phase 5, Milestone 5A)
- **Discover** step in the case workflow, between Sources and Feeds: look up an organization, person, or place in Wikidata (Indonesian or English), see up to 10 candidates with their descriptions, and **Add to case**. The form says that the search words are sent to Wikidata.
- An added item becomes a `wikidata_entity` source: Korpus keeps only allowlisted statements (for people only public roles: positions, party, employer, memberships, occupation; never birth, family, residence, religion, accounts, or images), stores that filtered answer, and indexes a plain-text rendering that says it is crowd-sourced and unverified and names the item's revision. Questions can then cite it.
- Every search is kept with its results (the collection log); the source page shows **Found via** (search words, result position, item, date). Retry and Fetch again work for Wikidata sources.
- Discovery API: `GET /api/discovery/providers`, `POST`/`GET /api/cases/{id}/discovery/searches`, `GET /api/discovery/searches/{id}`, `POST /api/discovery/results/{id}/add`. Migration `0010`.
- Per-provider limiter (one request in flight, 1 s gap for Wikidata, cool-down after a 429 or `maxlag`). A provider failure is recorded on its search and does not affect the rest of the case.
- `KORPUS_CONTACT` (optional URL or e-mail address in the User-Agent), `KORPUS_WIKIDATA_MIN_INTERVAL_S`, `KORPUS_DISCOVERY_MAX_WAIT_S`.

### Changed — fetch policy
- `FETCH_POLICY.md` §7.1 (approved 2026-11-26): robots.txt is not applied to documented API endpoints listed in `backend/app/ingestion/apis.py` (today only Wikidata's `api.php`), and only for API calls by a discovery adapter; pages are still checked. New `api` fetch purpose: JSON only, at most 5 MB.

### Docs
- Phase 5 design accepted (2026-11-26): `docs/OSINT_DESIGN.md`, with live spike results for the GDELT DOC API, Wikidata, and RDAP, the discovery adapter contract and per-provider rate limits, the OpenOSINT module evaluation, and the owner's decisions (milestones reordered to Wikidata, RDAP, then GDELT, because GDELT refused most requests in the spike).
- README and `IMPLEMENTATION_PLAN.md` brought up to date: cloud answering, the answer progress view, the processing timeline, and the console layout (milestone 4D); Phase 7's pipeline status UI marked as started.

### Changed — console layout
- The web UI is a console: an icon rail (Korpus icon, overview, new case, system status, case list toggle, light/dark theme, connection dot), a case sidebar (search with Ctrl+K, active/archived, the open case highlighted, connection state at the bottom), and the workspace. Ctrl+B shows or hides the sidebar; on a narrow screen it is a drawer. Dark theme by default in the Korpus navy and orange; light theme on request, remembered in the browser.
- Overview page: what Korpus does, the four-step flow (create a case, add sources, Korpus processes them, ask questions), and the cases as cards.
- Case page: the tabs became a numbered workflow (1 Sources, 2 Feeds (optional), 3 Ask) with a "Next step" hint for an empty case or one without questions; "Add material" sits in the Sources and Feeds steps instead of above every tab.
- System status page (`/system`): backend, database, search index (embedding model), and the answering models in the order they are tried, with what each needs when it is not ready.
- The connection indicator now says "Database unreachable" when the API answers but cases cannot be loaded (it used to say "Backend online").
- Korpus icon as favicon and logo (`frontend/public/korpus.png`, `favicon.png`).
- Ask tab inspector, docked beside the answer: **Questions** (the history), **Passage** (a selected citation with its source, page, capture date, and a link that highlights it in the full text), and **Evidence** (every passage the search found, best first, given and cited or not; each opens in Passage). The answer stays in view while a passage is read; opening another question resets the passage. Below 1,100 px the inspector moves under the answer.
- Polish: a disabled primary button looks unavailable instead of a dull orange; quieter breadcrumbs; "this computer" for the local model everywhere.

### Fixed
- The "cloud" label's CSS class (`.tag`) also styled the source page's "Source record" panel and broke its layout; the label is now `.pill`.

### Added — processing timeline on the source page
- "Behind the scenes: how this source was processed": every step from adding the source to "Ready for questions" (download or store, text extraction, chunking, embedding), with sizes, page and chunk counts, the chunker settings, the embedding model, a progress bar while embedding, and the time of each step (`RAG_DESIGN.md` §6).
- `GET /api/sources/{id}` returns the source's jobs (`jobs`, oldest first, with `document_id`), and each capture's `chunker` and `embedding_model`.

### Added — cloud answering (ADR-0007, trial phase)
- Free cloud models answer questions when an API key is set: Groq (`openai/gpt-oss-120b`), then Gemini (`gemini-flash-lite-latest`), then local Gemma 3 4B. Korpus chooses automatically: a provider that fails or hits its free quota hands the question to the next and rests for a while (`KORPUS_LLM_PROVIDERS`, `KORPUS_GROQ_*`, `KORPUS_GEMINI_*`, `KORPUS_CLOUD_*`). Without keys nothing changes.
- With a key set, the question and the excerpts given to the model are sent to that provider (`.env.example`, ADR-0007).
- Migration `0009`: `inquiry.llm_provider` (earlier answers set to `ollama`), `llm_attempts`, `reasoning`. The API returns them; `progress` names the model at work, failed providers, and a reasoning model's thinking.
- `GET /api/system/generation` lists the providers in order with readiness, rest time, and problems, the provider the next question goes to, and listed providers without a key.
- Citations in gpt-oss's lenticular or full-width brackets (`【S2】`, `［S2］`, `【S2†L3】`) are accepted and rewritten as `[S2]`; without this, Groq's correct answers were refused as uncited (found in the live check).
- Ask tab: the model at work with a "cloud" tag, handovers when a provider fails, the model's thinking (marked as model output, not evidence), the provider on every answer with what was sent, and the order in which models answer.

### Added — answer progress in the Ask tab
- While a question is answered, the Ask tab shows each step as it happens (searching the case, the model reading the passages, writing, checking citations and statements) with counts and times, and the model's draft as it is written, labelled "not checked yet". Finished answers have "How this answer was made". These are the pipeline's real steps; Gemma 3 4B does not reason separately (`RAG_DESIGN.md` §13.1).
- `GET /api/inquiries/{id}` returns `progress` while the question is pending (kept in memory, not stored).
- Answer generation streams from Ollama (`stream: true`); the timeout covers the whole stream.

### Fixed — first use of the Ask tab
- Every question on the owner's own PDF was refused as "not enough evidence": the 0.6 score floor depends on how a question is worded and rejected answerable questions (best score 0.528 with the right passages ranked first). The floor is back to 0.45; the model, citation check, and support check decide the rest (`RAG_DESIGN.md` §17).
- One-word answers ("Binance [S1]") were hidden as unsupported because the support check needed three words per sentence.

### Docs
- Architecture infographic committed and referenced from `SYSTEM_ARCHITECTURE.md`, with the intended differences between the picture and the implementation.
- OpenOSINT added to Phase 5 (after evaluation and approval), and to `MVP_SCOPE.md` and `TECH_STACK.md`.

### Added — Phase 4, Milestone 4B (investigation chat in the UI)
- Ask tab on the case page: question box, history, and the answer with citation buttons; each opens its passage with source, page, capture date, and a link that highlights the passage in the source text (`?doc=&from=&to=`). All retrieved passages are listed with score and whether they were given and cited. Each insufficient-evidence reason is explained. `?tab=ask` opens the tab directly.
- Relative window: only excerpts within 0.08 of the best score go to the model (`KORPUS_RETRIEVAL_RELATIVE_WINDOW`).
- Support check for every cited sentence (closest-sentence similarity or word coverage); unsupported statements are marked, and an answer whose citations all fail is not shown as an answer (migration `0008`: `citation_checks`, `unsupported_citations`, reason `unsupported_citations`; `KORPUS_SUPPORT_MIN_SCORE`).

### Changed
- Score floor 0.45 → 0.6 after calibration (`RAG_DESIGN.md` §17); reverted to 0.45 after first use, see Fixed above.

### Fixed — found while building 4B
- "Model not installed" named the embedding model and `ollama pull bge-m3` even when the answering model was missing; the message now relies on the backend's detail, which names the right model.
- The citation check's word share was not returned by the API.

### Added — Phase 4, Milestone 4A (retrieval and answering backend)
- Migration `0007`: tables `inquiry` and `inquiry_context` (with a copy of each passage, so citations survive re-indexing), job kind `answer_inquiry`.
- Case-scoped retrieval: exact cosine search over the latest indexed capture of each source, top 8, at most 4 per source, score floor 0.45.
- Gemma 3 4B adapter (`/api/chat`, `num_ctx` always set, temperature 0.1) sharing the Ollama client and its loopback rule with the embedding adapter; `GET /api/system/generation`.
- Answer job: context budget, prompt `answer/1` with excerpts as untrusted data, citation checking (invented references removed and counted), outcomes `answered` / `insufficient_evidence` / `failed`, and indexing paused while an answer is generated.
- API: `POST /api/cases/{id}/inquiries`, `GET /api/inquiries/{id}`, `GET /api/cases/{id}/inquiries`.
- Settings `KORPUS_LLM_*`, `KORPUS_RETRIEVAL_*`.

### Added — Phase 3, Milestone 3B (indexing)
- `index_document` job: chunks the extracted text, embeds each chunk with BGE-M3, splits chunks over 512 tokens until they fit, and writes chunks and embeddings in the job's own transaction (all or nothing). Same-text rule for refetches; lease extension; progress while it runs.
- Indexing is queued automatically after text extraction; migration `0006` queues documents extracted earlier.
- Only one indexing job runs at a time, and claims are serialized with an advisory lock, so fetching and parsing keep a worker thread (ADR-0006 amendment).
- API: `index_status` per source, `index_error`, `chunk_count`, and `index_progress` per capture; `GET /api/documents/{id}/chunks`; `POST /api/documents/{id}/index`; `POST /api/cases/{id}/index/retry-failed`.
- UI: Indexing and Indexed states in the sources list, "Indexed for search: X of Y" with Retry failed indexing, a Search index block and a Text / Chunks switch on the source page, and a notice when indexing is paused.

### Fixed — found while building 3B
- Retry and Fetch again were refused while any job of the source was active; indexing no longer blocks them.
- The live check started two indexing jobs at once when both worker threads claimed together; claims now take turns.

### Changed — web interface usability
- Case page: one "Add material" panel (web page, file with drag and drop, feed) instead of three stacked forms; sources and feeds as tabs with counts; case objective, scope, and description shown only when set, with a prompt to add them.
- Sources list: search by title, publisher, or address; status filters with counts (text ready, in progress, needs attention); one combined status per source; failures in plain language; relative times with the exact time on hover.
- Source page: the extracted text is shown directly as a reading sheet with find-in-text (highlighted matches, previous/next, Enter), next to a source record (provenance, latest processing, captures to switch between, technical details folded away); breadcrumb with the case name; "Open original" link (http(s) only, `noopener noreferrer`).
- Error codes from collection and parsing are named in plain language with what to do; job kinds are named by what they do.
- New visual design: case-file palette with light and dark modes, system fonts only (no font requests leave the machine), visible keyboard focus, layouts checked at 390 px and 1280 px wide.

### Added — Phase 3, Milestone 3A (chunking and embedding foundation)
- Migration `0005`: `vector` extension, tables `chunk` and `chunk_embedding` (`vector(1024)`, cosine distance, no approximate index), job kind `index_document`.
- Chunker (`paragraph/1 target=1600 max=2400 overlap=300`): verbatim slices, PDF pages as hard boundaries, strongest-boundary packing, whole-sentence overlap, and splitting of over-long chunks.
- Ollama embedding adapter: `truncate: false`, one input per request, checks on every response, model digest lookup without loading the model, serialized calls, loopback-only unless `KORPUS_OLLAMA_ALLOW_REMOTE`.
- `GET /api/system/embedding`: whether indexing can run, and why not.
- Settings `KORPUS_OLLAMA_URL`, `KORPUS_OLLAMA_ALLOW_REMOTE`, `KORPUS_OLLAMA_TIMEOUT_S`, `KORPUS_EMBEDDING_MODEL`, `KORPUS_EMBEDDING_DIMENSION`. Dependency: `pgvector` (Python).
- Live check on the development data recorded in `RAG_DESIGN.md` §1: technical English is about 380 tokens per chunk, and base64 content needs the over-limit split.

### Added — Phase 3 design
- `docs/RAG_DESIGN.md` accepted: BGE-M3 spike results (dimension 1024, unit vectors, silent truncation without `truncate: false`), page-bounded chunking with overlap, Ollama adapter checks, cosine distance with exact search, automatic indexing with backfill, error codes, and UI. `DATA_MODEL.md` §5.5 defers the HNSW index to Phase 4.

### Added — Phase 2, Milestone 2D (RSS/Atom feeds)
- Table `feed`, column `source.feed_id`, job kind `poll_feed` (migration `0004`).
- `POST /api/cases/{id}/feeds` (register; `202` + first poll, or `200` duplicate), `GET /api/cases/{id}/feeds`, `GET /api/feeds/{id}`, `POST /api/feeds/{id}/poll` (`409 poll_in_progress`). `GET /api/cases/{id}/sources` takes `feed_id`; sources carry `feed_id`.
- `poll_feed` handler: conditional GET, RSS 2.0 / RSS 1.0 / Atom parsing with lxml (no DTDs, entities, or network), the 50 newest linked entries become `rss_item` sources with feed metadata and a queued article fetch; entries already in the case are skipped.
- Fetcher: conditional requests (`ETag`/`Last-Modified`, `304`), feeds recognized by content when mislabeled, a clear error for a web page given as a feed.
- UI: Feeds section on the case page (add feed, Poll now, last result, failure reason); the sources list refreshes when a poll ends.
- Settings `KORPUS_FETCH_MAX_FEED_BYTES`, `KORPUS_FEED_MAX_ENTRIES_PER_POLL`. `lxml` declared as a direct dependency (already installed via trafilatura).

### Fixed — found while testing 2D
- HTML extraction used trafilatura's deduplication, whose cache is process-wide: a page extracted a fourth time (refetches, or the same article in several cases) came out empty ("No text found"). Deduplication is now off; the same bytes always give the same text.

### Added — Phase 2, Milestone 2C (PDF/TXT upload and parsing)
- `POST /api/cases/{id}/uploads` (multipart, one `file`): PDF or plain text, type decided by content; `201` + queued parse, or `200` for the same bytes in the same case. Refused before reading when `Content-Length` is missing (`411`) or too large (`413`); `415 unsupported_content_type`, `422 empty_file` / `file_required`.
- `parse_document` job handler: re-checks the stored file's hash, extracts text, fills empty title/author; failures are recorded on the document.
- PDF extraction with PDFium (`pypdfium2`): pages joined with a form feed, scans without text end as `empty`, password-protected or unreadable files and PDFs over the page limit end as `failed`.
- PDFs fetched by URL are now parsed by the same job.
- Migration `0003` (data only): queues parsing for PDFs captured in 2B.
- UI: Upload form with checks before sending and a duplicate notice; lists refresh while text extraction is pending; uploads show "Uploaded".
- Settings `KORPUS_UPLOAD_MAX_PDF_BYTES`, `KORPUS_UPLOAD_MAX_TEXT_BYTES`, `KORPUS_PARSE_MAX_PDF_PAGES`. Dependencies: `pypdfium2`, `python-multipart` (rationale in `TECH_STACK.md`).

### Fixed — found during the 2C live check
- The `httpx2` logger wrote full fetched URLs, including query strings, to the log (against `FETCH_POLICY.md` §10). HTTP client loggers are now limited to warnings.

### Added — Phase 2, Milestone 2B (manual URL ingestion)
- `POST /api/cases/{id}/sources` adds a public URL (202 + queued fetch, or 200 for a duplicate by canonical URL); `POST /api/sources/{id}/retry` and `/refetch`.
- SSRF-safe fetcher: URL policy, connect-time address check for every resolved address (closes DNS rebinding), redirects re-checked per hop (max 5), no proxy, no cookies, timeouts 5/15/30 s, decoded-size limits, content sniffing, per-host politeness.
- robots.txt checks with a one-hour cache.
- Text extraction: HTML via trafilatura (text, title, author, site name, date); plain text with BOM/charset detection; normalization.
- `fetch_source` job handler: stores the original, records provenance (final URL, HTTP status, hash), fills empty metadata, keeps every capture.
- UI: Add URL form with reasons for rejected links and duplicate notice; lists and source pages refresh while work is in progress; Retry and Fetch again.
- Settings `KORPUS_FETCH_*`. Dependencies: `httpx2` (now runtime), `trafilatura`, `charset-normalizer`.

### Fixed — found during the 2B live check
- A host resolving to a private address (e.g. `127.0.0.1.nip.io`) was blocked correctly but reported as a transient `robots_unavailable` and retried; it now fails once with `blocked_address`.

### Added — Phase 2, Milestone 2A (ingestion foundation)
- Migration `0002`: `source`, `document`, `ingestion_job` tables with status, hash-format, and job-target constraints; partial unique index on `(case_id, canonical_url)`.
- Content-addressed blob store under `KORPUS_STORAGE_DIR` (default `data/storage`): streaming SHA-256, size limit, atomic write, de-duplication (ADR-0005).
- PostgreSQL job queue with `SKIP LOCKED` claiming, 5-minute leases, attempt-number fencing, backoff 30 s / 2 min / 10 min, `Retry-After` support, and an in-process worker (`KORPUS_WORKER_THREADS`, default 2) that stops cleanly on shutdown (ADR-0006).
- Read API: `GET /api/cases/{id}/sources`, `GET /api/sources/{id}`, `GET /api/documents/{id}/text`.
- UI: Sources section on the case page; source page with provenance, captures, latest job, and an extracted-text viewer (plain text, PDF page markers).
- Settings `KORPUS_STORAGE_DIR`, `KORPUS_WORKER_THREADS`; `data/` is git-ignored.

### Added — Phase 2 design
- `docs/FETCH_POLICY.md` (Accepted): SSRF defence at connect time, redirects, limits, content types, robots.txt, retries, URL canonicalization, logging.
- ADR-0005 (Accepted): local content-addressed file storage.
- ADR-0006 (Accepted): PostgreSQL job table with an in-process worker.
- `DATA_MODEL.md` §5.9 (Accepted): `feed` table, `source.feed_id`, `ingestion_job`, ingestion conventions.
- Phase 2 milestone plan (2A–2D) in `docs/IMPLEMENTATION_PLAN.md`.

### Added — Phase 1, case management
- Local PostgreSQL 18 + pgvector 0.8.7 via `compose.yaml` (loopback-only, named volume, health check).
- Root `.env.example` shared by Docker Compose and the backend.
- Database layer: SQLAlchemy 2 (sync) with psycopg 3, UTC session time zone, per-request sessions.
- Alembic migrations; `0001` creates `investigation_case` with status, title-length, and archive-consistency constraints.
- Case API: `POST/GET /api/cases`, `GET/PATCH /api/cases/{id}`, `POST /api/cases/{id}/archive|reopen`. Archived cases are read-only (`409 case_archived`).
- Uniform error body `{"error": {"code", "message", "details"}}` for all errors, including `503 database_unavailable`.
- ADR-0003 guards: Host-header check (DNS-rebinding defence), `X-Korpus-Client` required on state-changing requests (CSRF defence), startup refuses non-loopback bind unless `KORPUS_ALLOW_REMOTE=true`.
- Frontend: case list with Active/Archived tabs, create form, case detail with edit, archive, and reopen; typed API client with timeout and error mapping; React Router.
- Tests: backend case API, security guards, migrations round-trip and model drift, database outage; frontend Vitest + Testing Library tests.
- `docs/API_CONVENTIONS.md`: paths, headers, PATCH semantics, paging, formats, error codes.

### Added — documentation and decisions
- ADR-0004 (Accepted): PostgreSQL 18 + pgvector 0.8.7 in Docker Compose, loopback-only, single root `.env`. Amended: native PostgreSQL exists on the dev machine, so the Korpus container defaults to port 5433.
- ADR-0003: MVP without authentication, local-only, with Host-header and CSRF-header controls required from Phase 1.
- `docs/DATA_MODEL.md` (Accepted): Source vs Document distinction, provenance chain, tables per phase, decisions on open questions.
- `.gitattributes` enforcing LF line endings.
- Initial product and engineering documentation package.
- Documentation workflow rules in `ENGINEERING_RULES.md` (docs as primary reference, ADRs, changelog, feature status).
- ADR process and index in `docs/adr/README.md`.
- ADR-0001: backend uses Python 3.12 managed with uv.
- ADR-0002: standalone repository, `backend/` + `frontend/` layout, pnpm, `/api` prefix with Vite dev proxy.
- Status markers (Planned / In progress / Implemented) in `docs/IMPLEMENTATION_PLAN.md`.

### Added — Phase 0, repository foundation
- Standalone git repository with `.gitignore` for secrets, virtual environments, and build output.
- Backend skeleton (`backend/`): FastAPI app factory, `KORPUS_*` settings with validation, loopback-only default bind.
- Structured JSON logging with secret-field redaction and ASCII-safe output.
- `GET /api/health` liveness endpoint.
- Frontend shell (`frontend/`): React + Vite + TypeScript (strict), backend status indicator, `/api` dev proxy.
- Backend tests for health, configuration, and logging (pytest), plus ruff lint/format.
- `docs/DEVELOPMENT.md` with setup, run, test, configuration, and dependency rationale.

### Changed
- Backend settings file moved from `backend/.env` to the repository-root `.env` (ADR-0004); `KORPUS_DB_PASSWORD` is now required.
- `POST`/`PUT`/`PATCH`/`DELETE` without `X-Korpus-Client` now return `403`, including on routes that do not exist.
- A non-loopback `KORPUS_HOST` now stops startup instead of only logging a warning.
- `ENGINEERING_RULES.md` approved stack lists SQLAlchemy 2 + Alembic; `docs/TECH_STACK.md` lists Alembic, psycopg 3, React Router, Vitest, uv, and pnpm.
- Phases 0 and 1 marked Implemented in `docs/IMPLEMENTATION_PLAN.md`; README shows current status and quick start with Docker.

### Removed
- `backend/.env.example` (replaced by the root `.env.example`).
