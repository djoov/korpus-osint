# API Conventions — Korpus

Rules every HTTP endpoint follows. The endpoint list itself is not kept here: FastAPI's OpenAPI schema (http://127.0.0.1:8000/docs while the backend runs) is the authoritative reference. `DEVELOPMENT.md` lists what is implemented.

Status: **Implemented** (Phase 1).

## Base path and versioning
- All endpoints live under `/api` ([ADR-0002](adr/0002-repository-layout-and-dev-topology.md)).
- No version segment (`/api/v1`) in the MVP. The only client is the frontend in the same repository, released together with the backend. Add versioning if an independent client appears.

## Required headers (ADR-0003)
| Header | When | Otherwise |
|---|---|---|
| `Host` | Every request. Must be `127.0.0.1`, `localhost`, or `::1` (any port). | `400 invalid_host` |
| `X-Korpus-Client` | Every `POST`, `PUT`, `PATCH`, `DELETE`. Any non-empty value; the web UI sends `web`. | `403 client_header_missing` |
| `Content-Type: application/json` | Requests with a JSON body. | `422` or `400` |
| `Content-Type: multipart/form-data` and `Content-Length` | File uploads: one file in the field `file`. | `422 file_required`, `411 length_required` |

The API sends no CORS headers. In development the browser reaches it through the Vite proxy (same origin).

## Resources and methods
- Collections are plural nouns: `/api/cases`.
- `POST /collection` creates and returns `201` with the full resource.
- `GET /collection/{id}` returns one resource; `GET /collection` returns a page (below).
- `PATCH /collection/{id}` is a partial update: omitted fields stay unchanged, `null` clears an optional field, unknown fields are rejected.
- State transitions that are not plain field edits are actions: `POST /collection/{id}/<verb>` (for example `/archive`, `/reopen`). Actions are idempotent where possible and return the full resource.
- No `DELETE` unless deletion is an approved feature (`DATA_MODEL.md` Q2).

## Lists and paging
Query parameters `limit` (default 50, 1–200) and `offset` (default 0). Response:

```json
{ "items": [ ... ], "total": 123, "limit": 50, "offset": 0 }
```

`total` counts all matches of the filter, ignoring paging. Ordering is fixed per endpoint and documented in OpenAPI.

## Data formats
- IDs are UUID strings.
- Timestamps are ISO 8601 in UTC (`2026-11-10T19:20:44.961078Z`). Clients convert to local time for display.
- Text fields are trimmed; an optional text field that is blank after trimming is stored as `null`.
- Field names are `snake_case`.

## Errors
Every error response has the same body:

```json
{ "error": { "code": "case_archived", "message": "Archived cases are read-only. Reopen the case to edit it.", "details": null } }
```

- `code` is stable and machine-readable; clients branch on it, never on `message`.
- `message` is for humans and may change.
- `details` is optional. For validation errors it lists `{loc, msg, type}` per problem; the submitted input is not echoed back.

| Status | Codes in use |
|---|---|
| 400 | `invalid_host`, `bad_request` (unparseable body, or more than one file or field in an upload) |
| 403 | `client_header_missing` |
| 404 | `feed_not_found`, `not_found` (unknown route), `case_not_found`, `source_not_found`, `document_not_found`, `discovery_search_not_found`, `discovery_result_not_found` |
| 405 | `method_not_allowed` (with an `Allow` header) |
| 409 | `case_archived`, `capture_in_progress`, `source_not_failed`, `source_not_captured`, `not_fetchable`, `poll_in_progress` |
| 411 | `length_required` |
| 413 | `too_large` (with `details.max_bytes` when refused before reading) |
| 415 | `unsupported_content_type` |
| 422 | `provider_not_available`, `validation_error`, `url_not_allowed` (with `details.reason`: `scheme`, `credentials`, `port`, `host`, `length`), `file_required`, `empty_file` |
| 503 | `database_unavailable` |

## Logging
Handlers log identifiers (for example `case_id`) and outcomes, never user-entered text such as case titles, which may contain personal data.
