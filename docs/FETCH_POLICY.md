# Fetch Policy — Korpus

- Status: **Accepted** (2026-11-11). Implemented for manual URLs in Milestone 2B (`backend/app/ingestion/`), for uploads in 2C (`backend/app/sources/upload.py`), and for feeds in 2D (`backend/app/feeds/`).
- Applies to every server-side HTTP request Korpus makes to collect content: manual URLs, RSS feeds, articles linked from feeds, and discovery provider APIs (`OSINT_DESIGN.md`; Wikidata since Milestone 5A, RDAP since 5B, GDELT since 5C). Every adapter uses the same fetcher.

Fetched content and uploads are **untrusted input**. They are stored and parsed as data, never executed, rendered as HTML, or followed as instructions.

## 1. Which URLs are accepted

| Rule | Value | On violation |
|---|---|---|
| Scheme | `http`, `https` only | `422 url_not_allowed` (reason `scheme`) |
| Credentials in URL (`user:pass@`) | rejected | `url_not_allowed` (`credentials`) |
| Port | 80 and 443 only (default ports of the scheme) | `url_not_allowed` (`port`) |
| Host | must be a DNS name or a public IP literal | `url_not_allowed` (`host`) |
| Length | ≤ 2,048 characters | `422 validation_error` |
| Internationalized hosts | converted to IDNA (punycode) before any check | |

These checks run synchronously when the URL is submitted, so obvious mistakes fail immediately.

## 2. Which addresses may be contacted (SSRF defence)

An address is **blocked** if it is any of: loopback (`127.0.0.0/8`, `::1`), unspecified (`0.0.0.0`, `::`), private (`10/8`, `172.16/12`, `192.168/16`, `fc00::/7`), carrier-grade NAT (`100.64/10`), link-local (`169.254/16` including cloud metadata `169.254.169.254`, `fe80::/10`), multicast, reserved, broadcast, documentation/benchmark ranges, or an IPv4-mapped/compatible IPv6 form of any of these (`::ffff:127.0.0.1`). In code: Python `ipaddress` `is_global` must be true and `is_multicast` false.

**Enforcement point: when the socket is opened, not only when the URL is checked.** The fetcher's network backend resolves the host, rejects the connection if *any* resolved address is blocked, and connects to the validated address. TLS still verifies the certificate and sends SNI for the original host name. This closes DNS rebinding (a name that resolves to a public address at check time and to `127.0.0.1` at connect time).

- No HTTP proxy is used, and proxy environment variables are ignored (`trust_env=False`).
- Blocked → error code `blocked_address`, never retried.

## 3. Redirects
- Followed manually, at most **5** hops. Each hop is re-checked against §1 and §2.
- `https` → `http` downgrades are allowed only to the same host.
- More hops → `too_many_redirects`. The final URL is stored as `source.final_url`.

## 4. Limits

| Limit | Value |
|---|---|
| Connect timeout | 5 s |
| Read timeout (between bytes) | 15 s |
| Total time per request | 30 s |
| Max body, HTML / text | 10 MB |
| Max body, PDF | 25 MB |
| Max body, feed | 5 MB |
| Max upload, PDF / text | 25 MB / 10 MB |
| Max PDF pages parsed | 2,000 |

The size limit is enforced while streaming the **decoded** body, so a compressed response cannot expand past it (decompression bombs). Exceeding it → `too_large`. All limits are settings with these defaults.

## 5. Content types

| Ingestion path | Accepted (after sniffing) |
|---|---|
| Manual URL, feed article | `text/html`, `application/xhtml+xml`, `text/plain`, `application/pdf` |
| Feed URL | `application/rss+xml`, `application/atom+xml`, `application/xml`, `text/xml` |
| Provider API (`api`, 5A) | `application/json`, `application/rdap+json`; the body must start with `{` or `[`; at most 5 MB |
| Provider API with text errors (`api_text`, 5C) | as `api`, plus `text/plain` and `text/html` read as plain text only (GDELT's error line); never parsed as HTML |
| Upload | `application/pdf`, `text/plain` |

The declared `Content-Type` is not trusted alone. The body is sniffed: PDF must start with `%PDF-`; text must decode and contain no NUL bytes; HTML/XML must look like markup. A mismatch → `unsupported_content_type`.

## 6. Request identity and state
- `User-Agent: Korpus/<version> (local investigative research tool)`. When `KORPUS_CONTACT` is set (a URL or e-mail address), it is appended: `(local investigative research tool; <contact>)`. Wikimedia asks automated clients for a contact; the setting is empty by default (`OSINT_DESIGN.md` §11 Q3).
- No cookies are sent or stored; every fetch uses a fresh client without a cookie jar. Browser cookies and sessions never reach the backend.
- No `Authorization` or other credentials. Korpus does not fetch content behind logins or paywalls; a `401`/`403`/`402` is recorded as a failure, not worked around.
- No JavaScript execution and no headless browser. Pages that need JavaScript to show content are captured as-is and may extract to `empty`.

## 7. Respecting sources
- **robots.txt** is checked for every fetch (cached per host for 1 hour). The robots.txt request uses the same time limits as the fetch it guards, so a slow provider's per-call limits apply to it too (5C: GDELT's TLS handshake takes about 10 s). Disallowed → `blocked_by_robots`, not retried. If robots.txt cannot be fetched (4xx), fetching is allowed; on 5xx or timeout, the fetch is retried later.
- **Politeness**: at most one request per host per second from the worker.
- **`429` / `503`** honor `Retry-After` (capped at 1 hour) and count as transient.

### 7.1 Documented APIs (accepted 2026-11-26)
robots.txt is written for crawlers of web pages. Some operators disallow their API paths there while documenting the same API for automated clients under their own rules. Wikidata's robots.txt disallows `/w/` and `/wiki/Special:` for every agent, yet Wikimedia documents `https://www.wikidata.org/w/api.php` for clients that identify themselves, keep a modest request rate, and honor `Retry-After` ([API:Etiquette](https://www.mediawiki.org/wiki/API:Etiquette)).

- Only endpoints listed in `backend/app/ingestion/apis.py` skip the robots.txt check: exact `https` host and path, default port. Today that is Wikidata's `api.php` alone.
- The exemption applies only to `api` fetches made by a discovery adapter. A page fetch of the same URL, or any other path on the host, is still checked (`blocked_by_robots`).
- Every other rule of this policy still applies, plus the provider's own: one request in flight per provider, a minimum gap (Wikidata 1 s), and a cool-down after `429` or a `maxlag`/`ratelimited` answer (`OSINT_DESIGN.md` §4).
- Adding an endpoint to the list is a policy change and needs the project owner's approval.

## 8. Errors and retries

| Code | Meaning | Retried |
|---|---|---|
| `timeout`, `connection_error`, `http_5xx`, `http_429` | transient | yes, up to 3 attempts, backoff 30 s → 2 min → 10 min |
| `blocked_address`, `url_not_allowed`, `blocked_by_robots` | policy | no |
| `http_4xx` (e.g. `http_404`) | permanent | no |
| `too_large`, `unsupported_content_type`, `too_many_redirects` | permanent | no |

A user can always trigger **Retry** on a failed source.

## 9. URL canonicalization (de-duplication key)
`canonical_url` is derived from the submitted URL:
1. Lowercase scheme and host; IDNA-encode the host; drop the default port.
2. Drop the fragment (`#…`).
3. Drop known tracking parameters: `utm_*`, `fbclid`, `gclid`, `mc_cid`, `mc_eid`, `igshid`, `ref_src`.
4. Keep remaining query parameters in their original order. An empty path becomes `/`.

Two submissions with the same canonical URL in the same case are the same source (`DATA_MODEL.md` §5.2). Redirect targets do not change the canonical URL.

## 10. Logging
Fetch logs record `source_id`, host, status code, bytes, content type, duration, and outcome. They **never** record query strings, full URLs, or response bodies, because query strings can carry tokens or personal data.

## 11. Implementation notes (Milestone 2B)
- Python's `ipaddress.is_global` treats multicast, the NAT64 prefix `64:ff9b::/96`, and the IPv4-compatible form `::a.b.c.d` as global. `is_public_ip` therefore also rejects multicast and checks the IPv4 address embedded in IPv4-mapped, 6to4, NAT64, and IPv4-compatible forms.
- Host names without a dot and names ending in `.localhost`, `.local`, `.internal`, `.home.arpa` are rejected at submission; everything else is checked at connect time.
- Policy failures while fetching robots.txt (`blocked_address`, `url_not_allowed`, `too_many_redirects`) fail the page permanently with the same code. Only transient robots.txt failures become `robots_unavailable` and are retried. (Found in the live check with `127.0.0.1.nip.io`.)
- A refetch that fails keeps the source `captured` (earlier captures stay valid) and records the error code on it.
- The `httpx2`/`httpcore2` loggers write `HTTP Request: GET <full URL>` at INFO. They are raised to WARNING at startup so §10 holds. (Found in the 2C live check.)

## 12. Implementation notes (Milestone 2C)
- Upload type detection: bytes starting with `%PDF-` are a PDF regardless of name; otherwise the part must be declared `text/plain` or named `*.txt` and have no NUL byte in its first 64 KB (UTF-16 with a BOM is allowed). HTML is not accepted as an upload.
- A PDF fetched by URL is stored by `fetch_source` and parsed by a separate `parse_document` job, the same path uploads take.
- Before parsing, the stored bytes are re-hashed and compared with `content_sha256`; a mismatch fails the parse with `blob_corrupt`.

## 13. Implementation notes (Milestone 2D)
- A feed response labeled `text/html`, `text/plain`, or `application/octet-stream` is accepted when its first markup is `<?xml`, `<rss`, `<feed`, or `<rdf:RDF` (many servers mislabel feeds); the parser then decides. A real HTML page fails with `unsupported_content_type` and "This address serves a web page, not an RSS or Atom feed."
- Conditional GET: only `If-None-Match` and `If-Modified-Since` can be added to a request. `304` is a result only when one of them was sent; otherwise it is an error (`http_304`). `ETag`/`Last-Modified` values over 512 characters are ignored.
- XML is parsed by lxml with `resolve_entities=False`, `load_dtd=False`, `no_network=True`, `huge_tree=False`: no external entities (XXE), no entity expansion.
- Feed article links pass §1 before a source is created; links that fail (for example `http://127.0.0.1/…`) are skipped and never fetched.
- Feed polls and article fetches share one fetcher, so the per-host politeness limit (§7) applies to both together.
- The feed document itself is not stored. ADR-0005 lists feeds among the bytes to keep, but `feed` has no storage column (`DATA_MODEL.md` §5.9 a); provenance is kept per source (`feed_id`, `adapter`, the entry's dates) and in the captured article. Storing feed snapshots needs a schema change and approval.
- `poll_feed` errors: `feed_unreadable` (not RSS/Atom, or broken XML), `case_archived` (the case was archived while a poll was queued), plus the fetch codes of §8.
