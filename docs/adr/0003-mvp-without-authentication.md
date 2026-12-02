# ADR-0003: MVP runs without authentication, local-only

- Status: Accepted
- Date: 2026-11-11
- Deciders: Project owner (no login for the MVP); browser-attack mitigations proposed alongside

## Context
The PRD lists the authentication model as an open decision, and `ENGINEERING_RULES.md` requires authorization on case and evidence endpoints. The MVP targets one investigator working on their own machine (PRD "Primary user", MVP scope "Complex enterprise permissions" out of scope). Building login, sessions, and user management now would delay the core provenance and RAG work without protecting a real multi-user scenario.

## Decision
1. The MVP has **no user accounts and no login**. All cases belong to the single local user.
2. The trust boundary is the machine. The backend binds to loopback (`127.0.0.1`) by default; Phase 0 already logs a warning for any other bind address.
3. The data model has **no owner or user columns** for now (`DATA_MODEL.md`).
4. Because "the API is only on loopback" does not stop attacks that come through the user's own browser, the following controls are required **before the first state-changing endpoint ships (Phase 1)**:
   - **Host header check** (DNS-rebinding defence): reject requests whose `Host` is not `127.0.0.1` or `localhost`.
   - **No CORS**: the API sends no `Access-Control-Allow-*` headers (already true; the Vite proxy makes the UI same-origin).
   - **CSRF defence**: state-changing requests (`POST`, `PUT`, `PATCH`, `DELETE`) must carry a custom header (for example `X-Korpus-Client: web`). Browsers cannot send a custom header cross-origin without a CORS preflight, which the API refuses. This also covers multipart uploads in Phase 2, which are otherwise "simple" cross-site requests.
5. Starting the backend on a non-loopback address should **fail unless explicitly overridden**, instead of only warning. To be implemented in Phase 1.

## Alternatives considered
- **Single-user login (password + session cookie)**: real protection if the API is ever exposed, but adds password storage, sessions, and CSRF tokens for a scenario the MVP does not have.
- **Static API token in `.env`**: simple, but the browser UI would need the token, which then lives in frontend code or local storage and adds little over the loopback boundary.

## Consequences
- The `ENGINEERING_RULES.md` rule "Enforce authorization on case and evidence endpoints" is satisfied in the MVP by the network boundary plus the controls above, not by per-user checks.
- Korpus must not be deployed to a shared or public host under this ADR. Any of these triggers a new ADR: remote access, a second user, or a hosted deployment.
- Adding users later requires a migration that adds owner columns and assigns existing cases to the first user. Keeping `case_id` on every case-owned table (see `DATA_MODEL.md`) keeps that change mechanical.
- Other local processes on the same machine can reach the API. That is accepted for the MVP.
