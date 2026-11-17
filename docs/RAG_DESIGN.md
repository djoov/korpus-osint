# RAG Design — Korpus

- Status: **Accepted** (2026-11-17; proposed 2026-11-14), for Phase 3 (indexing). Retrieval and chat (Phase 4) extend this document.
- Scope: how a document's extracted text becomes chunks and embeddings, when that happens, and how failures are shown. It refines `DATA_MODEL.md` §5.4–5.5, which point here for the distance metric and the verified dimension.

## 1. Spike results (2026-11-14, this machine)
Measured against the local Ollama, not assumed:

| Item | Result |
|---|---|
| Runtime | Ollama 0.40.16, model `bge-m3:latest` (567M parameters, F16), digest `7907646426070047a77226ac3e684fbbe8410524f7b4a74d02837e43f2146bab` |
| Dimension | **1024** (every response), model metadata `bert.embedding_length = 1024` |
| Normalization | Vectors are unit length (norm 1.000), so cosine similarity equals the dot product |
| Model context | 8,192 tokens (`bert.context_length`) |
| Over-long input | Default request **silently truncates** (12,000 words came back as 2,048 tokens). With `"truncate": false` Ollama answers `400 the input length exceeds the context length` |
| Cross-lingual | Indonesian sentence vs. its English translation: cosine 0.81; vs. an unrelated Indonesian sentence: 0.30 |
| Speed (warm) | About 220-token inputs: 8 single requests 3.2 s, the same 8 as one batch 3.9 s. Long inputs are slower per token (32 × 427 tokens: 47 s) |
| Cold start | First request after loading: about 60 s |
| Characters per token | About 5.8 (Indonesian), 5.5 (English) |

**Live chunk check (2026-11-17, Milestone 3A)** on the development data (69 parsed documents: 66 web pages, 3 PDFs, mostly English technical pages and RFCs; 1,885 chunks, median 1,538 characters): in a random sample of 60 chunks the median was **376 tokens** (about 3.9 characters per token, lower than the prose measured above), and 19 were over 512 tokens. Those 19 all came from one RFC whose appendix is base64 test vectors (about 1.3 characters per token, up to 1,206 tokens per chunk). The over-limit rule in §2.5 handles them; the chunk parameters are unchanged.

Consequences: the dimension is fixed at 1024 for `bge-m3`; every request uses `truncate: false`; one request per chunk is not slower and gives each chunk its exact token count; a large document (a 460,000-character PDF is about 80,000 tokens) takes a few minutes, so indexing must run in the background with visible progress and lease extension.

## 2. Chunking
Input is `document.extracted_text` exactly as stored (normalized in Phase 2; in PDFs `\f` separates pages).

1. **Pages are hard boundaries.** A chunk never spans a form feed, so `page_start = page_end` and a citation names one page. Non-PDF text has one "page" and both columns are null.
2. Within a page, text is split at the largest available boundary: blank line (paragraph), line break, sentence end (`.`, `!`, `?`, `…` followed by whitespace), then whitespace. Pieces are packed greedily up to a **target of 1,600 characters** (about 280 tokens), never above **2,400 characters**.
3. **Overlap:** each chunk after the first in a page starts with the last whole sentence(s) of the previous chunk, up to **300 characters**, so a statement cut at a boundary is still retrievable with its context.
4. Every chunk is a **verbatim slice**: `chunk.text == extracted_text[char_start:char_end]`. Whitespace-only chunks are dropped.
5. **Token limit:** each chunk's exact token count comes from the embedding response (`prompt_eval_count`). A chunk over **512 tokens** (tables, code, encoded data, unusual scripts) is split in two at the strongest boundary in its middle half (a hard cut at the middle if there is none) and each half is embedded again, repeating until every piece fits; the limit is checked, never assumed from characters. Chunks are renumbered after splitting.
6. Chunker name: `paragraph/1 target=1600 max=2400 overlap=300` (stored in `chunk.chunker`). Changing any value is a new version and re-indexes documents.

Why about 280–380 tokens (prose about 280, technical English about 380, §1): small enough that a citation points at a specific passage and that Phase 4 can give Gemma 3 4B eight to ten chunks in its context; large enough to keep a paragraph's argument together. The value can change later; chunks carry their chunker version.

## 3. Embedding
- **Adapter** `EmbeddingProvider` (`app/rag/embeddings.py`): `embed(text) -> (vector, token_count)`, `describe() -> (installed name, digest, metadata dimension, context length, embedding capability)`, and `model` / `dimension` properties. The Ollama implementation (`app/rag/ollama.py`) calls `POST /api/embed` with `truncate: false`, one input per request; `describe()` uses `/api/tags` and `/api/show`, which do not load the model.
- **Checks on every response:** exactly one vector, length equal to the configured dimension (`dimension_mismatch`), finite numbers and a positive token count (`embedding_invalid`). Responses are read up to 4 MB; no proxy, no redirects.
- **Model pinning:** the digest from `/api/tags` is stored with every embedding; the indexer reads it at the start of each job. If the installed model's digest changes, new embeddings carry the new digest; mixing digests in one search is reported in Phase 4.
- The text sent is the chunk text; a form feed never occurs inside a chunk (§2.1).
- Ollama calls are serialized across worker threads (one at a time), like PDF parsing: a second concurrent request would not finish sooner and would compete for the same GPU/CPU.

### Settings
| Setting | Default | Notes |
|---|---|---|
| `KORPUS_OLLAMA_URL` | `http://127.0.0.1:11434` | |
| `KORPUS_OLLAMA_ALLOW_REMOTE` | `false` | A non-loopback Ollama URL is refused unless this is set: case text would leave the machine (`CLAUDE.md`: cloud and remote processing must be explicit) |
| `KORPUS_EMBEDDING_MODEL` | `bge-m3` | |
| `KORPUS_EMBEDDING_DIMENSION` | `1024` | Must match the response and the database column; a mismatch stops indexing with `dimension_mismatch` |
| `KORPUS_OLLAMA_TIMEOUT_S` | `180` | Covers the cold start |

Ollama is a local service configured by the operator, not a user-supplied URL, so it does not go through the public-web fetcher; the loopback rule above replaces the SSRF checks. The adapter enforces it: with a non-loopback URL and no explicit permission, every call fails with `ollama_not_local` before any connection, and the status endpoint shows the problem. Startup is not blocked, so case work continues. A URL with credentials, a path, a query, or a fragment is invalid and stops startup like any invalid setting.

## 4. Storage (refines `DATA_MODEL.md` §5.4–5.5)
- Migration creates the extension: `CREATE EXTENSION IF NOT EXISTS vector` (ADR-0004: the schema belongs to migrations).
- `chunk` as in §5.4. `token_count` is the exact count from §2.5.
- `chunk_embedding.embedding` is `vector(1024)`. Another model with another dimension needs a migration (a new column or table); the configured dimension is checked against the column as declared in the database (`pg_attribute`) by the status endpoint and before indexing. Deleting a chunk deletes its embeddings (`ON DELETE CASCADE`).
- **Distance: cosine** (`<=>`, `vector_cosine_ops`). With unit vectors it ranks like inner product, and stays correct if a later model does not normalize.
- **No approximate index in Phase 3.** Retrieval always filters by case first; for the case sizes the MVP expects (thousands to tens of thousands of chunks) an exact scan is a few milliseconds and never misses a passage, while HNSW with a case filter can return fewer results than asked. `DATA_MODEL.md` §5.5 planned an HNSW index; this defers it to Phase 4, to be added when a measured case size needs it (pgvector 0.8 iterative scans address the filter problem).
- Python access uses the `pgvector` package (MIT, small; SQLAlchemy type and psycopg adapter). New dependency, needed so the ORM, Alembic comparisons, and parameters handle `vector` correctly; the alternative is a hand-written SQLAlchemy type.
- Size: 4 KB per embedding; 100,000 chunks ≈ 400 MB.

## 5. What gets indexed, and when
- A document is indexed when its text is extracted with `parse_status = parsed`. `empty` and `failed` documents are not indexed.
- **Automatic:** extraction queues an `index_document` job (new job kind; `ingestion_job` CHECK extended as ADR-0006 foresaw). A data migration queues jobs for documents already parsed in Phase 2.
- **One current capture per source.** A source can have several captures (refetches). If a new capture's `text_sha256` equals the text already indexed for that source, it is not indexed again (`index_status = not_indexed`, reason shown: same text as an earlier capture). Retrieval (Phase 4) uses the latest indexed capture of each source; earlier captures keep their chunks, because answers may already cite them.
- **All or nothing:** chunks and embeddings for a document are computed first, then written in one transaction. A failed or interrupted job leaves no partial index. Re-running replaces the document's chunks.
- Status lives on `document.index_status` (`not_indexed` → `indexing` → `indexed` | `failed`) and `index_error`. `indexing` means queued or running; while a transient failure waits for its retry the document stays `indexing` and `index_error` says why. `index_error` is `code: detail`, or `same_text: <document id>` for the same-text rule.
- Long jobs extend their lease every minute (ADR-0006). The chunks embedded so far are kept in process memory and shown by the API while the job runs; the worker runs in the API process, so no column is needed.
- **One indexing job at a time.** A second one would only wait for the model and hold a worker thread that fetches and parsing need (a backfill keeps the model busy for half an hour or more). The queue does not claim an `index_document` job while another holds a live lease; claims take turns on a PostgreSQL advisory lock so two workers starting together cannot both take one (the live check caught exactly that).
- Indexing does not block collecting: Retry and Fetch again check only `fetch_source` and `parse_document` jobs.
- Migration `0006` (data only) queued the documents extracted before 3B, oldest capture first.

### Errors
| Code | Meaning | Retried |
|---|---|---|
| `ollama_unavailable` | connection refused, timeout, Ollama `5xx` | yes (backoff 30 s → 2 min → 10 min) |
| `ollama_not_local` | non-loopback Ollama URL without `KORPUS_OLLAMA_ALLOW_REMOTE` | no |
| `model_missing` | Ollama answers model not found; detail: `ollama pull bge-m3` | no |
| `model_not_embedding` | the configured model cannot embed (e.g. a generation model) | no |
| `input_too_long` | over the model's context; cannot happen for chunks within 2,400 characters, split if it does | no |
| `ollama_rejected` | any other refusal or an unexpected response format | no |
| `dimension_mismatch`, `embedding_invalid` | response does not match the configuration | no |
| `text_missing` | the document has no extracted text | no |
| `chunk_too_long` | a piece over the token limit cannot be split further (fewer than two characters) | no |
| `lease_lost` | another worker took the job over after its lease expired; nothing is written | no |

A user can retry a failed index from the source page (`POST /api/documents/{id}/index`), or every failed capture of a case at once (`POST /api/cases/{id}/index/retry-failed`), which matters when Ollama was down during a backfill.

## 6. Interface
- Source page, per capture (3B): a "Search index" block (Indexed with the chunk count, Waiting to index, Indexing with a progress bar, Indexing failed with the reason, or Not indexed because an earlier capture with the same text is indexed), **Retry indexing**, and a Text / Chunks switch. The chunk view (`GET /api/documents/{id}/chunks`, 100 per page) shows ordinal, page, token count, character range, and verbatim text, with the model and chunker, so the reviewer sees exactly what retrieval will see.
- Sources list: one status per source runs through Indexing to Indexed; "Indexed for search: X of Y sources" and **Retry failed indexing**.
- Case page: "Indexing for search is paused" with the reason and what to do whenever `GET /api/system/embedding` is not ready; sources are still collected and readable.
- `GET /api/system/embedding` (3A): `ready`, Ollama URL, installed model name and digest, and the dimension as configured, as declared by the model, as the database column holds it, and as last returned by a real embedding in this process; `problems` lists codes and messages (`ollama_unavailable`, `model_missing`, `model_not_embedding`, `dimension_mismatch`, `schema_missing`, …). It never loads the model, so it answers quickly. The UI warns when indexing cannot run (3B).
- Logs: document id, chunk count, token totals, duration, model, digest. Never chunk text.

## 7. Testing
- Chunker: verbatim-slice invariant, page boundaries, overlap, size limits, unusual text (no punctuation, one long line, only whitespace, mixed scripts), determinism.
- Indexing with a fake provider: triggers, all-or-nothing, same-text skip, retries, lease extension, dimension mismatch, model missing.
- One integration test against the real Ollama, skipped when it is not reachable.

## 8. Milestones
| Milestone | Scope |
|---|---|
| 3A | Migration (extension, `chunk`, `chunk_embedding`, job kind), chunker, Ollama adapter with response checks, settings, embedding status endpoint |
| 3B | `index_document` job, automatic triggers and backfill, same-text rule, API and UI (badges, chunk viewer, retry, case summary), live check on the development data |

Phase 3 exit criteria (`IMPLEMENTATION_PLAN.md`): a document can be indexed (3B), embedding dimensions are validated (3A), chunks remain linked to their source and document (3A schema, 3B data).
