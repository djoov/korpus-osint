# System Architecture — Korpus

## Overview
Korpus uses a modular client-server architecture. The React frontend communicates with a FastAPI backend. The backend coordinates case management, OSINT acquisition, document ingestion, RAG, intelligence processing, and storage.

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
