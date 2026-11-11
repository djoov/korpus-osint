# ADR-0005: Local content-addressed file storage

- Status: Accepted
- Date: 2026-11-11
- Deciders: Project owner

## Context
Phase 2 must keep the original bytes of uploads and of fetched pages, PDFs, and feeds (PRD FR-03, FR-09). `DATA_MODEL.md` gives each document a `storage_key` and a `content_sha256`, and leaves the storage backend open. The MVP is single-user and local-first (ADR-0003); no object store exists.

## Decision
1. Original bytes are stored as files under a configurable directory, `KORPUS_STORAGE_DIR`, default `<repository>/data/storage` (git-ignored).
2. **Content-addressed layout:** `sha256/<first 2 hex>/<next 2 hex>/<full hash>`, for example `sha256/3f/a1/3fa1…e9`. `document.storage_key` holds this relative path, never an absolute path.
3. Identical bytes are stored once, even across cases. Deleting files is not supported in the MVP (`DATA_MODEL.md` Q2); when deletion arrives, a file is removed only when no document references its hash.
4. **Write procedure:** stream to a temporary file in the same directory while hashing and enforcing the size limit, `fsync`, then atomically rename to the final name. An existing final file is kept (same hash means same bytes).
5. Paths are built only from the hash. User-supplied file names are stored in `source.original_filename` for display and never touch the file system.
6. A small `BlobStore` interface (`put`, `open`, `exists`) keeps an object-store backend possible later without changing callers.

## Alternatives considered
- **Store bytes in PostgreSQL (`bytea`)**: one backup unit, but bloats the database and its backups with large PDFs, and makes streaming awkward.
- **One directory per case with original file names**: readable, but duplicates bytes and lets user-controlled names reach the file system (path traversal, Windows reserved names).
- **Object storage (MinIO/S3)**: new infrastructure without a current need (`SYSTEM_ARCHITECTURE.md` scalability path).

## Consequences
- Backups must cover two things: the database volume and `data/storage`. `DEVELOPMENT.md` documents both.
- `docker compose down -v` does not delete stored files, and deleting `data/storage` breaks documents' `storage_key` links. The source detail view reports a missing file instead of failing.
- Files are not encrypted at rest; disk encryption of the machine is the user's responsibility (documented).
