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

### LLM adapter
- Accept messages and retrieved context.
- Call local Ollama or explicitly configured cloud provider.
- Return generated text and provider metadata.
- Handle timeout, quota, and provider errors.

Never send case content to a cloud provider without explicit configuration and clear disclosure.

## OSINT integration
Use a common adapter contract for sources such as GDELT, RSS/Atom feeds, and Wikidata. Each adapter documents supported parameters, attribution, rate limits, and error handling.

## Document processing
Start with PDF and TXT. Add DOCX/PPTX after the initial ingestion flow is reliable. Select and document parsing libraries during implementation.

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
