# Product Requirements Document — Korpus

## Overview
Korpus is an AI-powered Investigative Intelligence Platform combining OSINT source acquisition, document ingestion, RAG, and investigation analysis.

## Problem statement
Investigative information is fragmented. Users need a repeatable way to collect sources, preserve provenance, analyze documents, compare claims, and understand relationships without losing the distinction between evidence and inference.

## Primary user
An individual investigator or researcher who needs to:
- Create a case around a topic or event.
- Collect public sources and upload documents.
- Search across collected materials.
- Ask questions and receive source-grounded answers.
- Review claims, entities, events, and relationships.
- Produce a report that another person can check.

## Functional requirements

### FR-01 Case management
- Create, view, update, and archive cases.
- Each case has a title, description, objective, status, and timestamps.
- Sources, documents, claims, entities, events, and notes belong to a case.

### FR-02 Source collection
- Add a URL manually.
- Retrieve permitted public content with timeouts and size limits.
- Record URL, title, source type, retrieval timestamp, publication timestamp when available, and status.
- Handle inaccessible, duplicate, and malformed sources gracefully.

### FR-03 Document ingestion
- Upload supported documents.
- Extract text and basic metadata.
- Record parsing status and errors.
- Preserve original files according to the configured storage policy.

### FR-04 RAG indexing
- Chunk extracted text.
- Generate embeddings using the configured provider.
- Store vectors linked to source/document/chunk records.
- Support semantic retrieval within a case.

### FR-05 Investigation chat
- Ask questions scoped to a case.
- Generate answers using retrieved context.
- Include source references.
- Indicate when evidence is insufficient.
- Never fabricate citations.

### FR-06 Claim and entity extraction
- Propose claims, entities, and events from collected content.
- Link each extracted item to its source and text span where possible.
- Mark machine-generated items as requiring review.

### FR-07 Timeline
- Display events with dates and source references.
- Represent uncertain or conflicting dates as uncertain.
- Allow users to correct or annotate events.

### FR-08 Relationship graph
- Display candidate relationships among entities.
- Store relationship type, supporting sources, extraction method, and review status.
- Never imply wrongdoing from association alone.

### FR-09 Evidence and provenance
- Record source metadata and collection history.
- Store content hash and archived snapshot where appropriate.
- Distinguish original source material from generated summaries and analysis.

### FR-10 Observability
- Log ingestion, parsing, chunking, embedding, retrieval, and model execution stages.
- Developer mode may show pipeline metadata.
- Never expose secrets or unnecessary personal data in logs.

### FR-11 Reporting
- Generate reports containing scope, methodology, chronology, claims, entities, findings, limitations, and references.
- Distinguish source statements, corroborated claims, disputed claims, and analyst inference.

## Non-functional requirements
- Security: validate input, protect secrets, enforce case-level authorization.
- Privacy: minimize personal data and document cloud data flows.
- Reliability: handle source/API failures and partial ingestion.
- Traceability: preserve provenance from source to generated answer.
- Maintainability: modular adapters and clear service boundaries.
- Performance: use background processing for long-running ingestion when needed.
- Usability: show understandable status and errors.
- Portability: support local development and documented deployment.

## Core user flow
1. Create an investigation case.
2. Define objective and scope.
3. Add public URLs and upload documents.
4. Review source metadata and ingestion status.
5. Index content for semantic retrieval.
6. Ask questions and inspect citations.
7. Review extracted claims, entities, and events.
8. Build timeline and relationship graph.
9. Generate and manually review a report.

## Initial MVP acceptance criteria
- A case can be created and reopened.
- A user can add a public URL and upload at least one supported document type.
- Source metadata and ingestion status are recorded.
- Text is indexed and relevant passages can be retrieved.
- Investigation chat returns answers with working source references.
- Failed ingestion is visible and recoverable.
- Logs show pipeline stages without exposing secrets.
- Tests cover case, ingestion, and retrieval workflows.

## Open decisions
Supported file formats, background task mechanism, file storage backend, and deployment target must be finalized during implementation.

Decided:
- Authentication: none in the MVP; local single user on loopback, with browser-attack mitigations ([ADR-0003](adr/0003-mvp-without-authentication.md)).
