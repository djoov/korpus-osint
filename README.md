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
- Ollama with BGE-M3 embeddings and Gemma 3 4B generation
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
- [Development guide](docs/DEVELOPMENT.md): setup, running, tests, configuration
- [Architecture decision records](docs/adr/README.md)

## Development status
- **Implemented:** Phase 0, repository foundation (backend and frontend skeletons, configuration, structured logging, `/api/health`).
- **Next:** Phase 1, case management. Before it starts, the data model and authentication model must be decided.

Per-phase status is tracked in [`docs/IMPLEMENTATION_PLAN.md`](docs/IMPLEMENTATION_PLAN.md).

## Quick start
```powershell
# Terminal 1, from the repository root
cd backend;  uv sync; uv run python -m app     # http://127.0.0.1:8000
# Terminal 2, from the repository root
cd frontend; pnpm install --frozen-lockfile; pnpm run dev   # http://127.0.0.1:5173
```
Details in [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md).

## Guiding rule
Every important finding should be traceable to its source, and uncertainty must remain visible.
