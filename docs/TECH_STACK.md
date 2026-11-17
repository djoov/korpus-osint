# Technology Stack — Korpus

## Approved initial direction

| Layer | Technology | Purpose |
|---|---|---|
| Language | Python 3.12 | Backend and AI/OSINT processing |
| Python tooling | uv | Python 3.12 install, dependencies, lockfile ([ADR-0001](adr/0001-python-toolchain-uv.md)) |
| Backend | FastAPI | REST API and orchestration |
| Validation | Pydantic | Request/response schemas |
| ORM | SQLAlchemy 2 (sync) | Relational persistence |
| Migrations | Alembic | Schema migrations ([ADR-0004](adr/0004-local-postgres-pgvector-docker-compose.md)) |
| Database driver | psycopg 3 | PostgreSQL access from SQLAlchemy |
| Frontend | React + Vite | Web application |
| Frontend language | TypeScript | Type-safe UI |
| Routing | React Router | Frontend pages |
| HTTP fetching | httpx2 | Server-side fetching with a connect-time address guard (`FETCH_POLICY.md`) |
| HTML extraction | trafilatura | Main text and metadata from web pages |
| Frontend tooling | pnpm | Frontend dependencies and lockfile ([ADR-0002](adr/0002-repository-layout-and-dev-topology.md)) |
| Database | PostgreSQL 18 (Docker, local dev) | Cases, sources, metadata, findings |
| Vector search | pgvector | Embedding storage and similarity search |
| Local model runtime | Ollama | Local inference |
| Embedding | BGE-M3 | Text embeddings |
| Local LLM | Gemma 3 4B | Local answer generation |
| Graph analysis | NetworkX | Initial entity relationship analysis |
| Tests | pytest | Backend tests |
| Frontend tests | Vitest + Testing Library | Component and API-client tests |

## Model integration
Use provider adapters so model choices can change without rewriting RAG services.

### Embedding adapter
- Accept text input.
- Call configured embedding model.
- Validate response shape and vector dimension.
- Return vectors and model identifier.
- Handle timeout and model-unavailable errors.

Do not assume vector dimensions without checking the installed model/API response. Database dimensions must match the configured model.

Implemented in Phase 3 (`app/rag/ollama.py`, `RAG_DESIGN.md` §3): BGE-M3 through Ollama, dimension 1024 verified, every response checked.

### LLM adapter
- Accept messages and retrieved context.
- Call local Ollama or explicitly configured cloud provider.
- Return generated text and provider metadata.
- Handle timeout, quota, and provider errors.

Never send case content to a cloud provider without explicit configuration and clear disclosure.

## OSINT integration
Use a common adapter contract for sources such as GDELT, RSS/Atom feeds, Wikidata, and selected OpenOSINT modules (Phase 5, after evaluation). Each adapter documents supported parameters, attribution, rate limits, and error handling.

## Document processing
Start with PDF and TXT. Add DOCX/PPTX after the initial ingestion flow is reliable. Select and document parsing libraries during implementation.

Selected in Milestone 2C:
- **PDF: `pypdfium2`** (Python binding of PDFium, the PDF engine in Chrome; Apache-2.0/BSD-3). Chosen for text quality, speed (a 194-page PDF in about one second), and prebuilt wheels for Windows. PDFium is heavily fuzzed; it runs native code on untrusted files, so input is capped by size and page count and parsing is serialized (PDFium is not thread-safe). Rejected: PyMuPDF (AGPL), pdfminer.six/pdfplumber (slow on large files), pypdf (pure Python and memory-safe, but weaker text layout and past infinite-loop bugs that would hang a worker thread). No OCR in the MVP.
- **Uploads: `python-multipart`**, the parser FastAPI requires for `multipart/form-data`.

Selected in Milestone 2D:
- **RSS/Atom: a small parser on `lxml`** (`backend/app/feeds/parse.py`). lxml was already installed as a dependency of trafilatura and is now declared directly; no new package. It is configured without DTD loading, entity resolution, or network access. Rejected: `feedparser` (adds `sgmllib3k`, and its tolerant fallback parser and HTML sanitizer do more than Korpus needs, since only links, titles, authors, and dates are read).

## Deferred technologies
Do not introduce these in the first MVP without an ADR:
- Neo4j or another dedicated graph database.
- Redis or a task queue.
- Kubernetes.
- Distributed search infrastructure.
- Multiple vector databases.
- Autonomous agent frameworks.

## Environment configuration
Use environment variables for database connection, Ollama URL/model names, external API keys, storage paths, and logging level. Commit `.env.example`, never `.env`.
