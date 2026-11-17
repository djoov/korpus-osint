# MVP Scope — Korpus

## Objective
Deliver a usable case-centered investigation workspace that collects a small set of public sources, ingests documents, performs RAG, and preserves source provenance.

## In scope — P0
### Case workspace
- Create, list, view, edit, and archive cases.
- Case-specific source and document lists.

### Source ingestion
- Add URL manually.
- RSS ingestion from configured feeds.
- Initial news discovery integration using GDELT, after API behavior is validated.
- OpenOSINT modules as discovery adapters, after evaluation and approval (`IMPLEMENTATION_PLAN.md` Phase 5).
- Capture title, URL, publication date when available, collection time, and retrieval status.

### Document processing
- Upload PDF and TXT initially.
- Extract text and metadata.
- Chunk content.
- Generate embeddings using BGE-M3 through Ollama.
- Store chunks and vectors in PostgreSQL + pgvector.

### RAG
- Case-scoped semantic retrieval.
- Chat using local Gemma 3 4B through Ollama.
- Source citations pointing to source/document and chunk.
- Explicit insufficient-evidence response.

### Evidence provenance
- Record source URL and timestamps.
- Store content hash where appropriate.
- Preserve source-to-chunk links.

### Developer observability
- Structured logs for ingestion, parsing, chunking, embedding, retrieval, and generation.
- Clear error states and durations.

## In scope — P1
- Wikidata entity enrichment.
- Claim and entity extraction.
- Basic event timeline.
- Basic relationship graph using NetworkX.
- Human review and correction of extracted items.
- Investigation report export.

## Out of scope
- Crawling the entire web.
- Automated social media scraping.
- Private-account monitoring or access.
- Facial recognition or identity matching.
- Automated accusation, guilt scoring, or legal conclusions.
- Real-time global monitoring.
- Complex enterprise permissions.
- Dedicated graph database.
- Autonomous agents that take external actions.

## MVP quality gates
- Every collected source has provenance metadata.
- Every generated answer traces to retrieved context.
- Ingestion failures are visible.
- No secrets are exposed in logs or repository.
- Extracted relationships are labeled as candidates until reviewed.
- Tests cover the main user flow.

## Delivery order
1. Repository foundation and configuration.
2. Database models and case CRUD.
3. URL/document ingestion and provenance.
4. Parsing and chunking.
5. Embedding and vector storage.
6. Retrieval and source-grounded chat.
7. GDELT/RSS adapters.
8. Developer logs and UI status.
9. Entity/claim extraction as the first P1 capability.
