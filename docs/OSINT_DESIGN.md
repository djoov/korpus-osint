# OSINT Discovery Design — Korpus

- Status: **Accepted** (2026-11-26; proposed 2026-11-24), for Phase 5. The project owner accepted every proposal in §11 (Q1–Q7) as drafted.
- Scope: how Korpus searches outside providers (GDELT, Wikidata, RDAP), how results become sources, how providers are rate-limited and logged, and which OpenOSINT modules fit Korpus. It answers `DATA_MODEL.md` §7 Q4 and extends `FETCH_POLICY.md` to API calls.

Discovery and RAG stay separate pipelines (`ENGINEERING_RULES.md`). Discovery only *finds* candidate material. Once the user adds a result, it goes through the existing source → fetch → parse → index path, unchanged.

## 1. Spike results (2026-11-24, this machine)
Measured against the live services, not assumed. The scripts were throwaway and are not in the repository.

### 1.1 GDELT DOC 2.0 API (`api.gdeltproject.org/api/v2/doc/doc`, `mode=artlist`, `format=json`)

| Item | Result |
|---|---|
| Latency | **12–25 s per request**, including requests that end in an error. Two connections timed out at connect (no response). |
| Rate limit | Stated in the 429 body: "Please limit requests to one every 5 seconds". **429 arrived even with 18–21 s between requests**, and with no `Retry-After` header. The real limit is stricter or slower to reset than stated (details: §1.4). |
| Success | `200 application/json`, `{"articles": [...]}`. Up to 250 records (250 records = 118 KB). |
| No results | `200 application/json` with body `{}` (2 bytes), not an empty list. |
| Bad query | **`200 text/html`** with a one-line message, e.g. `Your query was too short or too long.` or `Invalid/Unsupported Language.` The status code alone does not reveal the error. |
| Fields | `url`, `url_mobile`, `title`, `seendate` (`20261124T063000Z`, UTC), `socialimage`, `domain`, `language`, `sourcecountry`. No snippet, no author, no publication date. |
| Languages | Matching is translingual: the English query `flood relief` returned Italian and Chinese articles. 250 results for `election` spanned 22 languages (117 Chinese, 53 English, 6 Indonesian). Titles are in the original language. |
| URLs | 6 of 250 were `http://`. No duplicates within one response. |
| robots.txt | `404` on `api.gdeltproject.org`, so fetching is allowed (`FETCH_POLICY.md` §7). |

### 1.2 Wikidata API (`www.wikidata.org/w/api.php`)

| Item | Result |
|---|---|
| `wbsearchentities` | About 0.5 s. Five results per query, each with ID, label, description, and the matched text. |
| Ambiguity | `Joko Widodo` returned **five different people** with that exact label (the president, two politicians, a university lecturer, a candidate). The wrong one is easy to pick automatically, so a human must choose. |
| Not found | `200` with `"search": []`. Unknown ID: `200` with `{"error": {"code": "no-such-entity"}}`. Errors also come with status 200. |
| `maxlag` | Bots are told to send `maxlag=5`. With it, **every read was refused** (`maxlag` error, query service 8.6 s behind). It is meant for edits, so Korpus does not send it. |
| Rate limit | Six requests within about 5 s, with a generic User-Agent without contact details, gave `429 text/plain` with `Retry-After: 2`. One request per 3 s was not limited. |
| Entity size | `wbgetentities` for Microsoft and one dish, with all statements: **560 KB** (Microsoft has 258 properties). Statements cannot be filtered by property in the request, so filtering happens after download. |
| Privacy | Wikidata also describes people who are not public figures (the lecturer above). Items about people can carry birth date, birthplace, spouse, children, religion, and social media accounts. |

### 1.3 RDAP (`rdap.org` bootstrap → registry server)

| Item | Result |
|---|---|
| Flow | `rdap.org` answers with one redirect to the responsible registry (Verisign for `.com`, PIR for `.org`, PANDI for `.co.id`, ARIN for `8.8.8.8`). |
| Latency | 1.0–1.6 s including the redirect. |
| Response | `200 application/rdap+json`, 2.5–8 KB. Events (registration, expiration, last changed), name servers, status, handle, and contact entities. |
| Not found | `404 application/rdap+json` with an empty body. |
| Contacts | Registrar entities carry an organization name. For `kompas.co.id` the registrar entity also had an e-mail address and a postal address. Registries may also return registrant contacts for individuals. |

### 1.4 GDELT rate limiting in practice
Three runs, 27 requests in about 40 minutes:

| Run | Spacing (start to start) | 200 | 429 | Connect timeout |
|---|---|---|---|---|
| 1 | about 20 s, then a burst of 4 | 7 | 5 | 2 |
| 2 | 30 s | 2 | 5 | 0 |
| 3 | 75 s (about 60 s idle between a response and the next request) | 1 | 5 | 0 |

- In runs 2 and 3, only the **first request after an idle period** succeeded. Waiting 60 s did not help. The limit is far stricter than "one every 5 seconds", or GDELT got stricter after the early bursts, or it refuses requests when it is busy. These runs cannot tell those apart.
- A 429 also takes 12–16 s to arrive, so a refused request costs as much time as a successful one.
- Other findings: `startdatetime` in 2015 → `Invalid query start date.` (the DOC API covers only recent months); `banjir sourcelang:ind` over 3 days → `{}`. Matching is done on GDELT's English translations of each article, so **queries should be written in English**, even for Indonesian sources. The one successful `flood indonesia` search (3 days) returned 4 articles, 3 of them unrelated (a Zika case, a lawsuit about a "flood" of images, a supermoon). That is one sample, not a measurement, but relevance cannot be assumed.

**Assessment:** the API works and its format is stable, but from this machine it currently allows about **one search every several minutes**, and it may refuse more. GDELT is usable only as a best-effort, slow provider, not as an interactive search.

### 1.5 GDELT steady-limit check (2026-11-27, §11 Q7)
One request every 10 minutes, a different English query each time, 25 records, 3 days. Planned: 13 requests over two hours. **Stopped after 6 requests** (05:28 UTC) by the development environment because the machine was low on memory; it was not restarted. The first request came after about 12 hours without any GDELT request from this machine.

| # | Time (UTC) | Answer | Articles | Seconds |
|---|---|---|---|---|
| 1 | 04:37 | 429 | — | 13.1 |
| 2 | 04:47 | 200 | 25 | 13.1 |
| 3 | 04:57 | 429 | — | 11.1 |
| 4 | 05:07 | 429 | — | 12.3 |
| 5 | 05:17 | 429 | — | 12.7 |
| 6 | 05:27 | 429 | — | 12.0 |

**Result:** 1 of 6 answered at 10-minute spacing, so the refusals of §1.4 are not caused by Korpus asking too often; GDELT refuses most requests from this machine whatever the pace. With the back-off of §14 (4 attempts over about 50 minutes), a search succeeds with roughly even odds if this rate holds (1 − (5/6)⁴ ≈ 0.52), from a sample too small to be more than a rough guide. GDELT therefore ships as a best-effort provider, as decided in Q7, and the per-case RSS feeds remain the dependable way to follow news.

## 2. Consequences of the spike
- **GDELT runs as a background job**, never inside an API request: 12–25 s per call plus waiting for the rate limit is longer than a request should block. The answer page already shows progress for slow work, and the discovery view does the same.
- **One GDELT request at a time, with a gap of at least 5 minutes after a 429**, shared by everything in the process. Without `Retry-After`, a 429 is retried after 5, 15, and 30 minutes, then the search fails as `provider_rate_limited`. The UI says plainly "GDELT is refusing requests; Korpus tries again at 14:35", so a slow search does not look broken. Successful requests keep a 10 s gap.
- **The search form asks for English keywords** and says why (matching runs on GDELT's English translations). The language and country filters select Indonesian sources.
- **GDELT errors are detected by content, not status:** a `200` that is not JSON is a rejected query and its one-line message is shown to the user; `{}` is zero results.
- **GDELT's `seendate` is not a publication date.** It is stored with the result as "seen by GDELT" and never fills `source.published_at`; the article fetch fills that from the page metadata, as it does now.
- **Wikidata lookups are quick enough to run in the request**, serialized at one request per second per process, with `Retry-After` honored.
- **Wikidata never links an entity automatically.** The user picks from the candidates, which show the description so namesakes can be told apart.
- **Wikidata and RDAP keep only allowlisted fields** (§6, §7). Everything else in the response, including personal data, is discarded before storage.

## 3. Concepts
- **Provider:** an outside service Korpus can query (`gdelt`, `wikidata`, `rdap`). Each has one adapter, one rate limiter, and a status shown on the system page.
- **Discovery search:** one query sent to one provider for one case, with its parameters, time, status, and result count. It is the collection log for discovery.
- **Discovery result:** one candidate returned by a search. It is **not a source** and is not evidence (`DATA_MODEL.md` §4).
- **Adding a result** creates a source in the case, linked to the result it came from. From then on, the normal pipeline applies.

## 4. Adapter contract
Each provider implements a small interface in `backend/app/discovery/providers/`. Provider-specific code does not leak into case, source, or RAG services.

```python
class DiscoveryAdapter(Protocol):
    name: str          # "gdelt"
    version: str       # "0.1"; stored as source.adapter = "gdelt/0.1"
    def search(self, query: DiscoveryQuery) -> list[DiscoveredItem]: ...
```

- `DiscoveryQuery` is a Pydantic model validated at the API boundary: query text (2–300 characters) and provider-specific filters (GDELT: time span, language, country; Wikidata: language).
- `DiscoveredItem` carries what the result list shows (title, URL or external ID, provider metadata) and nothing that was not in the response.
- Failures raise `ProviderError(code, detail, transient, retry_after)`. Codes: `provider_timeout`, `provider_unavailable` (connect error, 5xx), `provider_rate_limited`, `provider_query_rejected` (shown to the user), `provider_response_invalid` (malformed or oversized), plus the fetch policy codes.
- Every HTTP call goes through `SafeFetcher` with a new purpose `api` (accepted types `application/json`, `application/rdap+json`, and `text/html`/`text/plain` read only as provider error text; at most 2 MB, or 5 MB for Wikidata entities). SSRF checks, redirects, robots.txt, no cookies, and the User-Agent stay as in `FETCH_POLICY.md`. GDELT gets a total timeout of 60 s instead of 30 s.

### Rate limiting
A `ProviderLimiter` per provider, held in the process (ADR-0006: API and worker share one process): at most one request in flight, a minimum gap, and a cool-down after 429 that respects `Retry-After` when given. Defaults are settings: GDELT 10 s gap, Wikidata 1 s, RDAP 1 s. The fetcher's existing per-host politeness still applies underneath.

### Failure isolation
A provider failure marks only that search as failed, with its code and message. Sources, feeds, questions, and other providers keep working. The system page shows each provider's last success, last error, and whether it is cooling down.

## 5. GDELT news search (adapter `gdelt/0.1`)
- Parameters: query text, time span (1 day to 3 months, default 7 days), optional source language and source country, number of results (default 50, at most 250), sort by date or relevance.
- A search is a `discover_search` job (§14). The UI shows it as queued, waiting for the provider (with the next try), running, done, or failed.
- Results show title, domain, language, country, and when GDELT saw the article. Results already in the case (same canonical URL) are marked "already a source".
- **Add to case** creates a `news_article` source with `retrieval_method = gdelt_api`, `adapter = gdelt/0.1`, `submitted_url` = the result URL, and `discovery_result_id` set. The article is then fetched with the normal fetch policy (robots.txt, size limits) like a manual URL. `socialimage` is not fetched.
- Attribution: the result list says "News discovery by the GDELT Project" with a link.

## 6. Wikidata entity lookup (adapter `wikidata/0.1`)
- Search: `wbsearchentities` in the chosen language (Indonesian or English), up to 10 candidates with label, description, and ID. Runs in the request.
- **Add to case** (one chosen candidate) fetches that entity with `wbgetentities`, keeps only the allowlisted properties below, fetches the labels of the items they point to (one batched request), and stores a `wikidata_entity` source whose document is a plain-text rendering, for example: `Bank Indonesia (Q1906161) — central bank of the Republic of Indonesia. Instance of: central bank. Country: Indonesia. Inception: 1953-07-01. Official website: https://www.bi.go.id/.` The document is then indexed and citable like any other.
- The source records `canonical_url = https://www.wikidata.org/wiki/Q…`, the entity's revision ID, and the retrieval time, so the exact version can be traced.
- Wikidata is crowd-edited. The rendered text starts with "Wikidata statements (crowd-sourced, unverified)", so neither the user nor the model reads it as verified fact.

Proposed property allowlist (§11 Q5):

| Group | Properties |
|---|---|
| Any item | instance of (P31), country (P17), headquarters location (P159), located in (P131), inception (P571), dissolved (P576), official website (P856), founded by (P112), owned by (P127), parent organization (P749), subsidiary (P355), industry (P452), legal form (P1454), stock exchange (P414) |
| People, public roles only | position held (P39), member of political party (P102), employer (P108), member of (P463), occupation (P106) |
| Never stored | birth date and place, death date and place, sex or gender, family (spouse, children, parents, siblings, relatives), residence, religion, ethnic group, sexual orientation, burial place, images, and all account or contact identifiers (social media, e-mail, phone) |

## 7. RDAP domain and network lookup (adapter `rdap/0.1`)
- Input: a domain name or a public IP address (validated like a URL host, `FETCH_POLICY.md` §1–2; private addresses are refused).
- Kept: registrar name, registration, expiration, and last-changed dates, status, name servers, handle; for an IP: network name, range, and the organization holding it, with its country.
- **Discarded:** every contact detail (e-mail, phone, postal address) and any entity of kind `individual`.
- **Add to case** stores an `rdap_record` source (`retrieval_method = rdap`) whose document is a short plain-text rendering, plus the registry server's URL as provenance.
- This is the passive "who registered this domain, and when" check that OpenOSINT offers as `search_rdap` and `search_whois`. RDAP is the structured successor of WHOIS.

## 8. OpenOSINT evaluation
Evaluated 2026-11-24 against the repository README, the PyPI page (version 2.38.2, 2026-11-15), and the LICENSE file (MIT). The README lists 21 tools.

| Tool | Service | Key | Verdict | Reason |
|---|---|---|---|---|
| `search_rdap`, `search_whois` | RDAP / WHOIS | No | **Fit:** implemented directly (§7) | Passive, about domains and organizations. Contact data is discarded. |
| `search_dns` | DNS | No | Later, optional | Passive, but needs a DNS library (new dependency) and Korpus has no use for it until Phase 6 links domains to entities. |
| `search_ip` | not stated | Optional | Later, optional | RDAP already gives the network holder. |
| `search_gdelt_geo` | GDELT | No | Covered | Duplicates the GDELT adapter (§5). |
| `search_virustotal`, `search_abuseipdb`, `search_shodan`, `search_censys` | Commercial APIs | Yes | Deferred | Security-reputation data, off the main Korpus use case. Each needs the owner's own key and a terms check: VirusTotal's public API excludes commercial use, Shodan and Censys licenses limit reuse. Can be added later as opt-in adapters. |
| `search_ip2location` | IP2Location.io | Yes | Deferred | Sponsored geolocation; same reasons. |
| `search_github` | GitHub | Optional | Deferred | Organization and repository search could be useful; user search is personal data. Needs scoping. |
| `search_breach` | HaveIBeenPwned | Yes | **Not used** | Breach data about individuals' e-mail addresses. |
| `search_email` | holehe | No | **Not used** | Probes sign-up pages to see whether an e-mail has accounts: private account data, and it touches third-party services. |
| `search_username` | sherlock | No | **Not used** | Enumerates a person's accounts across platforms. |
| `search_phone` | phoneinfoga | No | **Not used** | Personal phone numbers. |
| `search_paste` | paste sites | No | **Not used** | Paste sites are mostly leaked data, including credentials and personal data. |
| `generate_dorks`, `search_dorks_live`, `search_footprint` | Bright Data SERP | Yes | **Not used** | Automated scraping of search engines against their terms. |
| `scrape_url` | Bright Data Web Unlocker | Yes | **Not used** | Built to get past anti-bot measures; Korpus does not bypass technical restrictions. |
| `search_domain` | sublist3r | No | **Not used** | Scrapes search engines for subdomains (same terms issue); it runs a local binary. |

**How to integrate:** call the services directly through Korpus adapters instead of installing the `openosint` package. The README documents a CLI, a web UI, and an MCP server, but no Python API, so Korpus would depend on internal functions of a package that released 38 versions in five months. It would also add a dependency that installs the excluded tools. Implementing RDAP ourselves is about 150 lines on top of the existing fetcher, needs no new dependency, and passes the fetch policy. OpenOSINT's AI agent, its web UI, and its hosted cloud are not used (they would send case queries to another service).

## 9. Data model
New tables (refines `DATA_MODEL.md`; migration `0010`):

| Table | Columns |
|---|---|
| `discovery_search` | `id`, `case_id`, `provider`, `adapter`, `query` (text), `params` (jsonb, validated), `status` (`queued` \| `running` \| `succeeded` \| `failed`), `error_code`, `error_detail`, `result_count`, `job_id` null, `created_at`, `started_at`, `finished_at` |
| `discovery_result` | `id`, `search_id`, `case_id`, `rank`, `external_id` (URL, Q-ID, domain, or IP), `url` (the canonical URL it has as a source), `title`, `details` (jsonb: e.g. `description`, `domain`, `language`, `sourcecountry`, `seendate`), `created_at` |

Changes to `source`:
- `source_type` adds `wikidata_entity` and `rdap_record`; `retrieval_method` adds `wikidata_api` and `rdap`.
- New nullable `discovery_result_id`, so a source can say how it was found ("GDELT search 'banjir', 24 Nov 2026, result 3").
- For Wikidata and RDAP sources the document's bytes are the provider's JSON response *after* filtering (so the stored copy contains no discarded fields), and `extracted_text` is the rendering. The usual content hash, blob store, and index path apply.

**Answer to Q4 (persist discovery results?):** yes, persisted, as proposed above. The search log is the provenance of every added source, results are expensive to fetch again (GDELT), and the user can return to a list. Results are kept with their search; deleting searches is not in scope (same as sources, `DATA_MODEL.md` §7 Q2).

## 10. Interface, logging, testing, milestones
**Interface.** A new case workflow step **Discover** between Sources and Feeds, with three tabs: News (GDELT), Entities (Wikidata), Domains and networks (RDAP). Each shows a notice: "This query is sent to *provider*." Each tab has the search form, the past searches, and the results with **Add to case**. The source page shows "Found via …" for discovered sources. The system page gets a Providers panel. The existing per-case RSS feeds (2D) already cover the "RSS feed registry" deliverable; the Providers panel lists RSS as a provider with its feed count.

**Logging.** Structured logs record provider, case ID, search ID, status, duration, result count, and error code. They **never** record the query text, because queries contain the names being investigated (`FETCH_POLICY.md` §10). The query is stored in the database, which is local.

**Testing.** All tests run offline with recorded responses taken from the spike (GDELT JSON, `{}`, text error, 429; Wikidata search, entity, `no-such-entity`, 429; RDAP domain, IP, 404, redirect). Tests cover: parsing and field allowlists (no discarded field reaches storage), the limiter (gap, cool-down, `Retry-After`), error mapping, failure isolation (a failing provider leaves the rest of the case usable), add-to-case de-duplication by canonical URL, the archived-case guard, and that logs contain no query text. A live check script runs one query per provider by hand, as in Phase 4.

**Milestones,** each reviewed before the next starts:

| Milestone | Scope |
|---|---|
| 5A | Discovery tables and migration, adapter contract, limiter, `api` fetch purpose, API, Discover step; Wikidata adapter, property allowlist, `wikidata_entity` sources with rendered documents, Entities tab; "Found via" on the source page; live check |
| 5B | RDAP adapter, `rdap_record` sources, Domains tab, Providers panel on the system page |
| 5C | GDELT steady-limit check (§11 Q7), GDELT adapter and `discover` job with long back-off, News tab, documentation |

This order follows the proposal in §11 Q7. If the owner keeps GDELT first, 5A takes GDELT and Wikidata moves to 5B.

## 11. Decisions needed
| # | Question | Proposal |
|---|---|---|
| Q1 | Persist discovery searches and results (`DATA_MODEL.md` Q4)? | Yes (§9) |
| Q2 | OpenOSINT: implement the fitting modules (RDAP) directly instead of depending on the package, and not use the excluded tools? | Yes (§8). Key-based modules deferred to a later, opt-in step |
| Q3 | Wikimedia asks automated clients to put contact details in the User-Agent. Korpus sends a generic one today. | Add an optional setting `KORPUS_CONTACT` (URL or e-mail) appended to the User-Agent when set; empty by default. The owner decides whether to fill it |
| Q4 | Queries leave the machine (GDELT, Wikidata, RDAP see them). | Accept for the trial phase, with the "sent to *provider*" notice; consistent with ADR-0007's trial stance |
| Q5 | Wikidata property allowlist for people (§6) | As proposed: public roles only, no personal details |
| Q6 | New `Discover` step in the case workflow | Between Sources and Feeds |
| Q7 | GDELT refuses most requests from this machine (§1.4). Build it now as a slow, best-effort provider, or start with Wikidata and RDAP? | Reorder: **5A = framework + Wikidata**, **5B = RDAP + Providers panel**, **5C = GDELT**. Before 5C, a check sends one request every 10 minutes for two hours to measure GDELT's steady limit. If it still refuses most requests, GDELT ships as best effort with the UI wording in §2, and the per-case RSS feeds stay the dependable way to follow news |

## 12. Implementation notes (Milestone 5A, 2026-11-26)
- **Threats and controls:** reviewed in `THREAT_MODEL.md` §7 (new flows: search words to Wikidata, Wikidata text into the index; threats T01, T03, T18, T19).
- **Layout.** `backend/app/discovery/`: `contract.py` (adapter protocol, `ProviderError`, mapping of fetch errors), `limiter.py`, `registry.py`, `providers/wikidata.py`, `service.py`, `router.py`. `backend/app/ingestion/collect.py` is the interface the `fetch_source` job uses for sources collected through an API; ingestion does not import discovery.
- **Changes against §9.** `discovery_result` has `url` and `details` instead of `metadata` (a reserved name in SQLAlchemy), and no `source_id`/`added_at`: whether a result is already a source is looked up by its canonical URL in the case, which also covers the same item added from another search or by hand. `source.discovery_result_id` records which result a source came from.
- **robots.txt.** Wikidata's robots.txt disallows `/w/api.php` for all agents. The owner approved an exemption for documented API endpoints only (`FETCH_POLICY.md` §7.1).
- **Search** runs in the request (about 0.5 s) and waits at most `KORPUS_DISCOVERY_MAX_WAIT_S` (10 s) for its turn. The search row is committed as `running` before the call, so an attempt is in the log even if the call never returns. A provider error is stored on the search (`failed`, code, detail) and returned with `201`.
- **Add to case** creates a `wikidata_entity` source (`retrieval_method = wikidata_api`, `adapter = wikidata/0.1`, `canonical_url = https://www.wikidata.org/wiki/Q…`) and queues the usual `fetch_source` job. The job hands it to the Wikidata collector, which fetches the entity, keeps the allowlist, fetches labels (50 IDs per request), stores the filtered JSON as the capture (`application/json`, parser `wikidata/0.1`), and renders the text that is indexed. Retry and **Fetch again** work as for pages; a newer Wikidata revision becomes a new capture.
- **Allowlist details.** People (instance of human, Q5) keep instance of plus the public roles; other items keep the "any item" group plus member of (P463). Deprecated statements and "no value"/"unknown value" are dropped; only start and end time (P580, P582) are kept as qualifiers; at most 25 values per property; official websites must be http(s). Repeated values are listed once. Labels, descriptions, and aliases are kept in Indonesian and English only, rendered in the search's language first.
- **Downgrade** of migration `0010` refuses while Wikidata or RDAP sources exist, because deleting them would also delete the evidence of answers that cite them.
- **Live check (2026-11-26, this machine).** Search "Bank Indonesia" (Indonesian): 10 candidates, the central bank first. Added it: collected (1,543 bytes of filtered JSON), one chunk, indexed with `bge-m3`. The question "Kapan Bank Indonesia didirikan dan di mana kantor pusatnya?" was answered by Groq, "didirikan pada tahun 1953, dan kantor pusatnya berada di Jakarta", citing the Wikidata source. The backend log contained neither the search words nor the question. In the earlier adapter check, "Joko Widodo" kept only positions held, party, and occupation, and Microsoft (258 properties) rendered 12 properties in 8.9 KB of filtered JSON.

## 13. Implementation notes (Milestone 5B, 2026-11-27)
- **Threats and controls:** reviewed in `THREAT_MODEL.md` §7.3 before coding (new flow: the looked-up domain or address to rdap.org and the registry; user input inside an outbound URL; contact data in answers).
- **Input.** A domain name, a public IP address, or a URL whose host is used (`parse_target`). Internationalized names become IDNA; labels must be LDH and at most 63 characters; private, loopback, link-local, metadata, and reserved addresses are refused. The API validates this (`422`) before anything is sent or stored. Only the host leaves the machine; the path of a pasted link does not.
- **Lookup.** `https://rdap.org/{domain|ip}/{target}`, `Accept: application/rdap+json`, one redirect to the registry; every hop passes the fetch policy. A registry knows registered domains only (spike 2026-11-26: `www.kompas.co.id` → 404, `kompas.co.id` → found), so on 404 the leftmost label is dropped, at most twice, down to two labels. A 404 at the end is a successful search with no result (for example `.de`, which has no RDAP service).
- **Search and add.** A lookup is a search with 0 or 1 result, stored in the collection log like a Wikidata search. The result's URL is the canonical `https://rdap.org/domain/kompas.co.id`, so a subdomain and its domain become one source. Add to case creates an `rdap_record` source; the `fetch_source` job fetches the record again, keeps the allowlisted fields of §7, stores them as JSON with `served_by` (the registry URL), and renders the text that is indexed and cited ("RDAP registration record (registry data as published; not verified by Korpus)").
- **Kept and discarded.** Domain: name, handle, status, registration/expiration/last-changed dates, name servers, DNSSEC flag, registrar name and IANA ID. Network: range, name, handle, type, version, country, parent handle, status, dates, and the holding organization (`kind` org) with its country. Discarded: every e-mail, phone, and postal address; entities of kind `individual`; nested entities (abuse, administrative, technical contacts); domain registrants; remarks and notices; the "last update of RDAP database" event.
- **Limiter.** One request in flight, 1 s apart (`KORPUS_RDAP_MIN_INTERVAL_S`); a 429 cools down for its `Retry-After` (default 10 s, at most 5 min). rdap.org and the registries answered robots.txt with 4xx, so the normal robots rule allows them; no exemption is needed.
- **Providers panel.** `GET /api/discovery/providers` adds, per provider, the number of searches, the last success, and the last failure with its code, read from the collection log; the system page shows them with the cool-down. RSS feeds are not listed as a provider: they are per case and have no shared log yet; the panel says where they are.
- **Live check (2026-11-27).** A pasted `https://www.kompas.co.id/read/…` link → `kompas.co.id` (PT Jetcoms Netindo, registered 1998-01-01); `8.8.8.8` → 8.8.8.0–8.8.8.255 held by Google LLC, United States; `bücher.de` → no result; `10.0.0.1` → 422 before any request. Both records were collected (no contact data), indexed, and answered with supported citations by Groq: "Registrar domain kompas.co.id adalah PT Jetcoms Netindo, dan domain tersebut didaftarkan pada tanggal 1 Januari 1998 [S1]" and "Google LLC, Amerika Serikat [S1]". The backend log contained neither the domain, the pasted link, nor the questions.

## 14. Implementation notes (Milestone 5C, 2026-11-27)
- **Threats and controls:** reviewed in `THREAT_MODEL.md` §7.4 (new flow: English keywords to api.gdeltproject.org; arbitrary news sites become candidate sources).
- **Steady-limit check (§11 Q7):** results in §1.5 (6 of 13 planned requests; 1 answered). GDELT ships as a best-effort provider, as decided.
- **Background job.** A GDELT search is stored as `queued` and a `discover_search` job runs it (`ingestion_job.discovery_search_id`, migration `0011`). The job kind is serial: one GDELT search at a time across the worker threads. `POST /api/cases/{id}/discovery/searches` answers `201` with `status: queued`; the UI follows the search until it is done.
- **Back-off.** A refused request (429, a timeout, or a connection error) counts as an attempt; the search waits 5, 15, then 30 minutes (4 attempts in all) and then fails with the last error code. While waiting, the search shows `queued` with the error code, the attempt, and `next_attempt_at`, and the UI says "GDELT is refusing requests right now. Korpus tries again at …".
- **Waiting is not an attempt.** After a 429 Korpus itself holds GDELT requests back for 5 minutes (`COOL_DOWN_S`). A job that meets this pause sends nothing and is put back without counting the attempt (`JobDeferred`, a new worker outcome), so several queued searches cannot use up each other's retries. Successful requests keep a 10 s gap (`KORPUS_GDELT_MIN_INTERVAL_S`).
- **Reading GDELT.** New fetch purpose `api_text`: JSON is parsed; a text or HTML body (GDELT's one-line error with status 200, sometimes plain text labelled `text/html`) is read as text, tags removed, at most 300 characters, and reported as `provider_query_rejected`; it is never parsed as HTML. `{}` is no results. Per-call limits: connect 30 s (GDELT's TLS handshake takes about 10 s), read 60 s, total 90 s; the robots.txt check uses the same limits.
- **Parameters** (validated, `422` otherwise): period 1, 3, 7, 14, or 30 days (default 7; §5 planned up to 3 months, but only day ranges up to 30 were checked), source language any/Indonesian/English, source country from a short list, 10–250 results (default 50), sort by date or relevance. They become GDELT operators (`sourcelang:`, `sourcecountry:`) and query parameters.
- **Results.** Articles whose URL passes the fetch policy's URL rules, deduplicated by canonical URL (tracking parameters removed), with domain, language, country, and `seen_by_gdelt` (ISO time). `socialimage` is not kept. Added results become `news_article` sources (`retrieval_method = gdelt_api`, publisher = the domain) and are fetched as pages by the normal `fetch_source` job; GDELT is not a collector. `seen_by_gdelt` never fills `published_at`; the page's own metadata does, as for any page.
- **Interface.** Discover → **News**: English keywords, period, source language, source country; the notice names api.gdeltproject.org, explains the English keywords, warns that searches can wait several minutes, and credits the GDELT Project. Results link to the article (opened by the user's browser, `noopener noreferrer`).
- **Live check (2026-11-27).** First run: all 4 attempts failed after about 5.4 s with `provider_unavailable`. Measured: DNS 0.01 s, TCP 0.3 s, **TLS handshake 10 s**, first byte 0.7 s; httpx counts the handshake as connecting, so the 5 s default (robots.txt) and the planned 10 s both expired. Fix: GDELT's connect limit is 30 s (total 90 s), and the robots.txt check of a provider call now uses that call's limits instead of the defaults (`FETCH_POLICY.md` §7). Second run, "flood Jakarta", 7 days: attempt 1 → 429, retried 5 minutes later; attempt 2 → 429, retried 15 minutes later; **attempt 3 answered, 15 articles**, 21 minutes after the search was queued. The results were translingual (Italian, Thai, Bulgarian, Portuguese, English) and about a flooded illegal gold mine in Bogor, West Java, rather than Jakarta: GDELT's matching is loose (§1.4). An English article (gulfcoastnewsnow.com) was added, fetched as a page (title and publication date 2026-11-25 from the page, not from GDELT), indexed in 3 chunks, and the question "What does the article report about the flood?" was answered by Groq with a supported citation. The backend log contained neither the keywords nor the article URL's words. The status page then showed GDELT with its last failure from the first run.

- **Progress view (added 2026-11-28 at the project owner's request).** A GDELT search showed only one line of status, so it was unclear what it was doing. Each try is now written to `discovery_search.attempt_log` (migration `0012`): when GDELT was asked, the outcome (answered, refused, unreachable, or held back by Korpus because GDELT is paused after a refusal, which uses no try), and when it is tried again. The Discover panel shows it as a timeline: the try in progress with its elapsed seconds, a countdown to the next try, and every earlier try; a finished search keeps it under "How this search went". Checked live: a search held back while GDELT was paused showed the hold and the countdown, then "Try 1 of 4: asking GDELT" with its seconds running.

## 15. Phase 5 exit review (2026-11-27)
Checked against the deliverables and exit criteria in `IMPLEMENTATION_PLAN.md` (Phase 5), on branch `phase-5-osint` before the merge; 825 backend and 97 frontend tests pass.

| Deliverable | Result |
|---|---|
| GDELT adapter after API behavior is validated | Spike (§1.4) and steady-limit check (§1.5, partial: 6 of 13 requests) before building; adapter `gdelt/0.1` as a best-effort background search (§14); live check passed after the timeout fix |
| RSS feed registry and adapter | Already delivered by Milestone 2D (per-case feeds); kept as the dependable news path (§1.5, Q7) |
| Wikidata lookup adapter | `wikidata/0.1`, allowlisted properties, public roles only for people (§6, §12); live check passed |
| OpenOSINT adapter, after evaluation | Evaluated (§8, approved in Q2): its fitting module, RDAP/WHOIS, is implemented directly as `rdap/0.1` (§7, §13); its personal-data and scraping tools are not used; key-based tools and its agent and hosted API are deferred |
| Source registry and per-provider rate limits | Provider registry with one request in flight, a minimum gap, and a cool-down per provider (`ProviderLimiter`); the system page shows each provider's state |
| Collection logs and provenance | Every search and result is stored (`discovery_search`, `discovery_result`); a source added from a result keeps "Found via" with the provider, query, and time (DATA_MODEL §5.10) |

| Exit criterion | Evidence |
|---|---|
| User can discover and add sources to a case | Live checks of 5A, 5B, 5C: a result added from each provider became a source, was indexed, and was cited in a supported answer (§12, §13, §14) |
| Provider failures do not break the whole case workflow | A failure marks only that search (§4); tests `test_provider_failure_is_recorded_and_isolated`, `test_collection_failure_is_shown_and_can_be_retried`, and the GDELT refusal and retry tests (`test_gdelt.py`); in the first 5C live run all four GDELT attempts failed and only that search was marked failed |
| Source attribution is preserved | Discovered sources store source URL, provider name, retrieval method, collection time, publication time when known, and the SHA-256 of the stored capture like any source, plus the link to their discovery result |

Open items carried forward, none blocking: the rest of the GDELT steady-limit check (7 requests, when memory allows); threat-model remediation R2–R9 (`THREAT_MODEL.md` §8, proposed); the owner's aimlthreats.com report for this phase boundary (`THREAT_MODEL.md` §9).
