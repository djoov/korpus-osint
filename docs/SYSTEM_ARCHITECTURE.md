# System Architecture — Korpus

## Overview
Korpus uses a modular client-server architecture. The React frontend communicates with a FastAPI backend. The backend coordinates case management, OSINT acquisition, document ingestion, RAG, intelligence processing, and storage.

## Diagram
![Korpus system architecture](../Korpus%20System%20Architecture%20Infographic.png)

The infographic in the repository root (`Korpus System Architecture Infographic.png`) is the reference picture. Where the implementation differs, on purpose:
- **Parsing** belongs to ingestion (`app/ingestion`), not to the RAG engine: OSINT acquisition and RAG retrieval are separate pipelines (`ENGINEERING_RULES.md`).
- **Storage** is used by every component, not only after intelligence processing: sources are stored as soon as they are collected, and RAG reads from storage.
- **Evidence vault** is the content-addressed file store (ADR-0005) together with each capture's provenance in PostgreSQL (URL, collection time, SHA-256, extracted text).
- **Cloud LLMs:** Groq and Gemini answer questions when their API keys are set, with local Ollama as the fallback (ADR-0007, trial phase). Only the question and the excerpts given to the model are sent; every answer names its provider.
- **OSINT sources:** RSS and manual URLs exist (Wikipedia pages can be added as URLs). Wikidata entity lookup (5A) and RDAP domain and network lookup (5B, the fitting OpenOSINT check) and GDELT news search (5C, a best-effort background search) are implemented (`OSINT_DESIGN.md`). urlscan and the Internet Archive are not planned.

Implementation status per phase: `IMPLEMENTATION_PLAN.md`.

## Logical components

### Frontend
- Case dashboard and workspace.
- Source and evidence views.
- Investigation chat.
- Timeline and relationship graph.
- Developer/pipeline status.
- Report presentation.

### Backend API (FastAPI)
- API endpoints and validation.
- Case and source management.
- Authentication/authorization: none in the MVP; local-only with Host and CSRF-header checks (ADR-0003).
- Orchestration of ingestion and analysis workflows.
- Background task coordination when introduced.
- Structured logging and error handling.

### OSINT Engine
- Query configured public sources.
- Fetch permitted public pages and API responses.
- Normalize source metadata.
- Deduplicate sources.
- Preserve retrieval timestamps and provenance.

Each provider implements a source adapter interface. Provider-specific logic must not leak into core case or RAG services.

### RAG Engine
- Parse and normalize text.
- Chunk content.
- Generate embeddings.
- Store and retrieve vectors.
- Assemble grounded context.
- Call configured LLM provider.
- Return answers with source references.

### Intelligence Processing
- Extract candidate entities, claims, and events.
- Normalize entity labels where possible.
- Propose candidate relationships.
- Build timeline entries.
- Surface conflicting or missing information.
- Keep generated inferences distinct from source observations.

### Storage
- PostgreSQL: cases, sources, documents, chunks, claims, entities, events, relationships, and review state.
- pgvector: embeddings associated with chunks.
- File storage: original uploads and optional source snapshots; backend to be selected.
- NetworkX: in-memory graph analysis for MVP; persisted graph facts remain in PostgreSQL.

## High-level data flow
1. User creates a case.
2. User adds URLs, selects configured sources, or uploads files.
3. OSINT adapters and upload handlers collect source material.
4. Ingestion normalizes metadata and preserves provenance.
5. Parser extracts text.
6. Chunker creates traceable chunks.
7. Embedding provider creates vectors.
8. PostgreSQL/pgvector stores records and vectors.
9. User asks a case-scoped question.
10. Retriever selects relevant chunks.
11. LLM generates an answer from retrieved context.
12. UI displays answer and source references.
13. Intelligence processing extracts candidate claims/entities/events for human review.

## Important boundaries
- Source acquisition is not RAG retrieval.
- A search result is not automatically verified evidence.
- LLM output is analysis, not source material.
- Graph edges retain supporting source references.
- Cloud model use is explicit and documented.
- Long-running work should not block normal API requests.

## Initial local topology
- React/Vite development server.
- FastAPI application.
- Local PostgreSQL with pgvector.
- Ollama running locally.
- Optional external public APIs for OSINT discovery.

A cloud database or cloud LLM changes the privacy boundary and must be documented.

## Scalability path
Do not add distributed infrastructure prematurely. Consider a task queue, object storage, dedicated graph database, or separate workers only when measured workload justifies them.
