# Korpus

**Korpus** is an AI-powered Investigative Intelligence Platform for collecting, organizing, analyzing, and connecting information from authorized public sources and user-provided documents.

## Product idea
Korpus combines:
- **OSINT acquisition** to discover and collect information from public sources.
- **RAG** to index documents and retrieve relevant context.
- **Intelligence processing** to extract claims, entities, events, and candidate relationships.
- **Investigation workspace** to review sources, timelines, evidence, and reports.

Korpus supports human investigation. It does not autonomously determine guilt, establish legal conclusions, or replace source verification.

## Initial technology direction
- Python 3.12 + FastAPI
- React + Vite + TypeScript
- PostgreSQL + pgvector
- Ollama with BGE-M3 embeddings and Gemma 3 4B generation; free cloud models (Groq, Gemini) answer first when API keys are set ([ADR-0007](docs/adr/0007-cloud-answer-generation.md), trial phase)
- NetworkX for initial graph analysis

See [`docs/TECH_STACK.md`](docs/TECH_STACK.md).

## Documentation
- [Product vision](docs/PRODUCT_VISION.md)
- [PRD](docs/PRD.md)
- [MVP scope](docs/MVP_SCOPE.md)
- [System architecture](docs/SYSTEM_ARCHITECTURE.md)
- [Technology stack](docs/TECH_STACK.md)
- [Implementation plan](docs/IMPLEMENTATION_PLAN.md)
- [Data model](docs/DATA_MODEL.md)
- [API conventions](docs/API_CONVENTIONS.md)
- [Threat model](docs/THREAT_MODEL.md): AI/ML threat modelling, benchmarked against aimlthreats.com
- [Development guide](docs/DEVELOPMENT.md): setup, running, tests, configuration
- [Architecture decision records](docs/adr/README.md)

## Development status
- **Implemented:** Phase 0, repository foundation. Phase 1, case management: create, list, view, edit, archive, and reopen cases in the web UI, stored in PostgreSQL.
- **Implemented:** Phase 2, source and document ingestion: public URLs (safe fetch, robots.txt), PDF and TXT upload, RSS/Atom feeds, text extraction.
- **Implemented:** Phase 3, RAG indexing (`docs/RAG_DESIGN.md`): every capture with text is chunked and embedded with BGE-M3 through a local Ollama, automatically; the source page shows the chunks retrieval will see and a "behind the scenes" timeline of each processing step with its time.
- **Implemented:** Phase 4, investigation chat: ask a question in a case's Ask tab; the answer comes only from the case's indexed passages, every citation opens its passage, statements that do not match their passage are marked, and Korpus says when the evidence is not enough. While it is written, the steps, the model's thinking (when it returns it), and the draft appear live.
- **Implemented:** answering models chosen automatically: Groq (`openai/gpt-oss-120b`), then Google Gemini, then local Gemma 3 4B; a provider that fails or runs out of free quota hands the question to the next (ADR-0007, trial phase: the question and the passages given to the model are sent to the cloud provider that answers).
- **Implemented:** console web UI: a case sidebar, a numbered case workflow (Sources, Discover, Feeds, Ask) with a next-step hint, an inspector beside each answer (questions, cited passage, all evidence), a system status page, and a dark or light theme.
- **Implemented:** Phase 5, OSINT discovery (`docs/OSINT_DESIGN.md`): look up organizations, people, and places in Wikidata (5A), who registered a domain or holds an IP address through RDAP (5B), and recent news worldwide through GDELT (5C, best effort: GDELT often makes searches wait); pick the right item and add it to the case as a source that is indexed and cited. Only allowlisted facts are kept: for people only public roles, for registrations no contact details.

Per-phase status is tracked in [`docs/IMPLEMENTATION_PLAN.md`](docs/IMPLEMENTATION_PLAN.md).

## Quick start
```powershell
# Once, from the repository root: copy .env.example to .env and set KORPUS_DB_PASSWORD
docker compose up -d --wait                     # PostgreSQL + pgvector on 127.0.0.1:5433
# Terminal 1, from the repository root
cd backend;  uv sync; uv run alembic upgrade head; uv run python -m app     # http://127.0.0.1:8000
# Terminal 2, from the repository root
cd frontend; pnpm install --frozen-lockfile; pnpm run dev   # http://127.0.0.1:5173
```
Details in [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md).

## License
MIT, see [`LICENSE`](LICENSE). Third-party services Korpus can call (Wikidata, RDAP, GDELT, Groq, Gemini) keep their own terms.

## Guiding rule
Every important finding should be traceable to its source, and uncertainty must remain visible.
