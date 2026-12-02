# Threat Model — Korpus

- Status: **Proposed** (2026-11-26), at the project owner's request: threat modelling is applied throughout development, benchmarked against [aimlthreats.com](https://www.aimlthreats.com/). The remediation proposals in §8 need the owner's approval; the process in §9 applies from now on.
- Scope: the system as built through Phase 5A (cases, URL/upload/RSS ingestion, chunking and embedding, retrieval, answering with cloud and local models, Wikidata discovery). Living document: every milestone updates it (§9).
- This is a design-time assessment, not an audit or a penetration test.

## 1. Benchmark and how it was applied
**aimlthreats.com** is an interactive AI/ML threat-modelling questionnaire (a Streamlit app). Its structure, read on 2026-11-26 by rendering the app in a headless browser:

- **Eight sections:** Project; Data & Behavior; RAG & Memory; Deployment; Security; Governance; LLM / GenAI; Fine-Tune & Alignment. Some questions appear only when they apply (for example, tenant isolation and KV-cache isolation are hidden for a local deployment).
- **Frameworks it maps to:** OWASP Top 10 for LLM Applications, OWASP ML Top 10, OWASP Agentic Top 10, OWASP MCP Top 10, MITRE ATLAS, NIST AI RMF, EU AI Act.
- **Scoring:** `Risk = (Likelihood × Impact) + Control Gap`, with control gap `Yes = 0`, `Partial = 1`, `Unknown = 2`, `No = 3`; a hidden or not applicable question counts 2. It states that its output "is a design-time indicator, not a formal audit".
- **Report:** severity counts, maturity, attack chains, a remediation order, and findings with OWASP and ATLAS references, each with mitigation, abuse case, and how to test.

**Limits found while applying it:**
1. **The generated report could not be used as Korpus's assessment.** With Korpus's answers entered, the report was identical to the one produced with the default answers, and it contradicted the answers (for example "System prompt confirmed to contain secrets" and "LLM can call external systems", both answered *No*). Returning to the questionnaire after generating showed the answers reset to their defaults. Whether this also happens in a normal browser session was not established; the owner can check by filling it in by hand (§9).
2. **Some of its ATLAS labels do not match MITRE ATLAS.** Checked against ATLAS data v5.6.0 (`mitre-atlas/atlas-data`): it shows `AML.T0054` as "Indirect Prompt Injection" (ATLAS: *LLM Jailbreak*), `AML.T0048` as "Exfiltration via Cyber Intrusion" (ATLAS: *External Harms*), and `AML.T0049` as "Exfiltration via ML Inference" (ATLAS: *Exploit Public-Facing Application*). This document uses the ATLAS IDs and names as ATLAS defines them.

So Korpus uses aimlthreats.com as the **checklist and scoring method** (its questions in §4, its formula in §6, its threat themes in §5–6), and the **identifiers come from the primary sources**: OWASP Top 10 for LLM Applications **2025** (`LLM01`–`LLM10`, genai.owasp.org; a 2026 edition exists and has not been reviewed yet) and **MITRE ATLAS v5.6.0**.

## 2. System and assets
```
Investigator (browser, loopback only)
   │  HTTP + Host check + X-Korpus-Client (ADR-0003)
   ▼
FastAPI backend ──► PostgreSQL + pgvector (127.0.0.1:5433): cases, sources, documents,
   │                 chunks, embeddings, questions, answers, discovery log
   ├─► blob store (data/storage): original bytes
   ├─► SafeFetcher ──► public web pages, PDFs, RSS feeds (robots.txt, SSRF checks)
   ├─► Wikidata API (discovery, 5A): search words leave the machine
   ├─► Ollama on this machine: bge-m3 embeddings, gemma3:4b fallback answers
   └─► Groq / Gemini (ADR-0007, trial): question + selected excerpts leave the machine
```

| Asset | Why it matters |
|---|---|
| Case content: questions, objectives, collected documents, answers | May name people under investigation; confidential to the investigator |
| Integrity of answers and citations | Investigators act on them; a wrong or manipulated answer can harm a named person |
| Provenance records (URL, time, hash, revision) | The basis for trusting any finding |
| API keys in `.env` (Groq, Gemini) | Misuse, quota theft |
| The investigator's machine | Parsers handle untrusted files; the backend fetches untrusted URLs |

**Trust boundaries:** (1) everything fetched, uploaded, polled, or looked up is untrusted data; (2) the cloud providers receive data; (3) the browser talks to the backend over loopback without login; (4) third-party models and packages are trusted code.

## 3. Threat actors
| Actor | Capability |
|---|---|
| **Content author** (most relevant) | Publishes a web page, RSS item, PDF, or Wikidata edit that the investigator later collects. Can hide instructions, craft text to rank high in retrieval, or plant false facts. Needs no access to Korpus. |
| **Subject of the investigation** | Same as a content author, with a motive to mislead the investigator. |
| **Malicious local process or web page in the browser** | Can reach `127.0.0.1`; the browser path is limited by the Host and client-header checks. |
| **Provider** (cloud LLM, Wikidata) | Sees what is sent to it. |
| **Supply chain** | A compromised package or model. |

## 4. aimlthreats.com questionnaire — Korpus's answers
Answers as of 2026-11-26 (after Milestone 5A), with the evidence. *Gap* is the tool's control-gap score.

### 4.1 Project
| Question | Answer | Evidence |
|---|---|---|
| Project stage | Development | `IMPLEMENTATION_PLAN.md` |
| Business impact | High | Answers can affect named people (`PRD.md`) |
| AI type / pattern | RAG / AI Search; RAG Application | `RAG_DESIGN.md` |
| Model source | Third-party API / SaaS (Groq, Gemini answer first); open-source local models (bge-m3, gemma3:4b) | ADR-0007 |
| Model updated regularly? | No (no training; cloud vendors may change their models) | |
| Regulated / high-impact domains | None listed | |
| Supply-chain controls | Version pinning; checksum verification (`uv.lock`, `pnpm-lock.yaml` hashes; embedding model digest recorded) | `backend/uv.lock`, `app/rag/ollama.py` |

### 4.2 Data & Behavior
| Question | Answer | Gap / note |
|---|---|---|
| Training data types | None (Korpus trains nothing) | |
| Sensitive data at runtime | Public, Confidential, PII | |
| Data governance controls | Data minimization (Wikidata allowlist, no e-mail from RSS authors), provenance tracking | No retention or deletion policy (`DATA_MODEL.md` Q2) |
| Model outputs | Text, embeddings | |
| Output rendered by | HTML/UI, as **plain text** (no Markdown, no HTML, no `dangerouslySetInnerHTML`) | `frontend/src/components/AnswerView.tsx` |
| Primary users | Internal (one local investigator) | |
| Uses external sources during inference? | No: retrieval reads the local index only | `app/rag/retrieval.py` |
| Direct user query to model? | Yes | |
| Real-time inputs? Auto actions without review? Tools/plugins? External systems? | No; no; no; no | |
| Users influence training data? Unlearning for PII? | No training; no deletion yet (No) | |
| Human override available? | Yes: answers are advisory, every statement links to its passage | |

### 4.3 RAG & Memory
| Question | Answer | Gap | Evidence |
|---|---|---|---|
| Uses RAG | Yes | | |
| Retrieval sources | Public web, uploaded files, third-party APIs (Wikidata, RDAP) | | |
| Retrieval access control | Partial: every query is filtered by `case_id`; no users or roles | 1 | `app/rag/retrieval.py`, ADR-0003 |
| Retrieved content filtering | Partial: since R1 the prompt's copy of source text loses citation syntax, boundary markers, and the decline marker; instruction-like text itself is not filtered | 1 | `app/rag/prompt.py` |
| Vector DB isolation | Partial: one local database, logical isolation by case | 1 | |
| Embedding-model provenance reviewed | Partial: model, digest, and dimension recorded and checked; no signature | 1 | `RAG_DESIGN.md` §1, §3 |
| Embedding-inversion / leakage controls | Partial: vectors never leave the machine and the API does not return them; database unencrypted | 1 | |

### 4.4 Deployment
| Question | Answer | Gap |
|---|---|---|
| Infrastructure / exposure / access control | Developer workstation; developer-only; network allowlist (loopback bind, Host check, client header) | |
| Rate limits / quotas | No (on Korpus's own API) | 3 |
| Abuse monitoring, WAF / API gateway, AI gateway | No | 3 |
| Network segmentation | Yes: backend, database, and Ollama on loopback | 0 |
| CI/CD & registry protected | No (no CI) | 3 |
| Rollback / backup | Partial: git for code; data backup manual (`DEVELOPMENT.md`) | 1 |
| AI incident-response plan | No | 3 |
| Environment patched & scanned | No | 3 |
| Token / cost monitoring | No (free tiers; context and answer limits per request) | 3 |

### 4.5 Security
| Question | Answer | Gap / note |
|---|---|---|
| Input validation | Yes: Pydantic at every boundary, question ≤ 1,000 characters, URL policy, content sniffing, size and page limits | No prompt-injection classifier |
| Output filtering / moderation | No content moderation or DLP. Citation checking and the support check validate *grounding*, not content | 3 |
| Tool / plugin sandbox | Not applicable (no tools) | |
| Data encrypted at rest; model artifacts encrypted; secrets in a vault | No; no; no (`.env`, read as `SecretStr`, never logged) | 3 |
| Logs & monitoring | Structured JSON logs without URLs, query text, or keys; no monitoring | 3 |
| Audits / pen tests; red team; automated safety evals | No; no; no (the 15-question calibration of `RAG_DESIGN.md` §17 is manual) | 3 |
| Adversarial test types / tools | None. One unit test checks that hostile text is passed as data; no test against a model | 3 |

### 4.6 Governance
| Question | Answer |
|---|---|
| Model documentation | Yes (`RAG_DESIGN.md`, ADR-0007, models and versions stored with every answer) |
| Explainability | Yes (citations, evidence inspector, processing timeline) |
| RLHF / feedback loop, AI-BOM, AI incident-response plan, ISO/IEC 42001, third-party audit readiness | No |
| EU AI Act classification | Unknown (not assessed) |

### 4.7 LLM / GenAI
| Question | Answer | Evidence |
|---|---|---|
| Prompt strategy | System prompt with policy, versioned (`answer/2`: excerpts and question in boundaries with a per-request token, source text neutralized; `RAG_DESIGN.md` §11.2) | `app/rag/prompt.py` |
| Guardrails | Output policy checker: cited labels must exist; each cited sentence must reach a similarity threshold to its excerpt; otherwise marked unsupported | `app/rag/citations.py`, `app/rag/support.py` |
| System prompt contains secrets? | No | |
| Instruction protection tested? | Partly: one live attack (forged excerpt label and question), before and after R1 (`RAG_DESIGN.md` §11.2); no systematic set yet (R2) | |
| Instruction protection tested? | No | |
| Hallucination / grounding controls | Yes: answers only from excerpts, "insufficient evidence" path, citation and support checks, calibration set | `RAG_DESIGN.md` §12, §17 |

### 4.8 Fine-Tune & Alignment
Not applicable: Korpus does not fine-tune models.

## 5. Data flows and where threats enter
| Flow | Threats (§6) |
|---|---|
| Web page, PDF, RSS item → extracted text → chunks → embeddings | T01, T02, T03, T13, T15, T16 |
| Wikidata item → filtered statements → rendered text → chunks (5A) | T01, T03, T18 |
| Search words → Wikidata (5A) | T19 |
| Question → retrieval → excerpts → cloud or local model → answer | T01, T02, T04, T05, T09, T12 |
| Answer → browser | T10 |
| Browser or local process → API | T06 |
| Data at rest (database, blobs, `.env`) | T07, T08, T17 |
| Packages and models | T14 |

## 6. Threat register
Scoring follows aimlthreats.com: `Risk = Likelihood × Impact + Control gap`, Likelihood and Impact 1–5, control gap 0–3 (the largest gap among the controls that address the threat). The tool does not publish its likelihood and impact scales, so these are Korpus's own estimates. Bands: **High ≥ 18**, **Medium 11–17**, **Low ≤ 10**.

| ID | Threat | OWASP LLM 2025 | MITRE ATLAS | Existing controls | Gap | L | I | Risk |
|---|---|---|---|---|---|---|---|---|
| T05 | **Case data sent to cloud models.** Question and excerpts go to Groq or Gemini; since Phase 6 (ADR-0007 Amendment 1), whole documents the investigator chooses to extract. | LLM02 | AML.T0057 LLM Data Leakage (related) | Documented, explicit configuration (ADR-0007); `ollama` alone keeps everything local (`KORPUS_EXTRACT_PROVIDERS` for extraction); every answer and extraction run names its provider; extraction only on demand, with the provider named before it starts | 1 (accepted for the trial phase) | 5 | 4 | **21 High, accepted** by the owner for the trial phase (2026-11-28, `INTELLIGENCE_DESIGN.md` §12 Q2); was 16 before whole documents |
| T03 | **RAG poisoning and retrieval ranking manipulation.** Text crafted to rank first for a topic, or false facts planted in a feed or in Wikidata. | LLM04, LLM08 | AML.T0070 RAG Poisoning; AML.T0066 Retrieval Content Crafting; AML.T0071 False RAG Entry Injection | The investigator chooses sources (except RSS items, added automatically); at most 4 excerpts per source (`retrieval_per_source`); provenance on every citation; Wikidata labelled unverified | 1 (R2: instruction-like documents outranked the clean one and pushed it out of the prompt) | 4 | 4 | **17 Medium** |
| T23 | **Doxxing that enables vigilantism.** Korpus collects where the people in a case live, or shows children by name, and the output reaches a crowd. A real case (2026-11-28): news printed four children's names and their family's housing estate; a live stream spread it and a crowd attacked the house. | LLM02 (related) | — | Designed (`INTELLIGENCE_DESIGN.md` §5.5, §5.6): no private addresses extracted, minors shown by initials outside the source page, local-only cases | 2 (designed, not yet built) | 3 | 5 | **17 Medium** |
| T04 | **Misinformation:** an unsupported or wrong answer presented confidently. | LLM09 | AML.T0062 Discover LLM Hallucinations (attacker side) | Answers only from excerpts; insufficient-evidence path; citation and support checks, including names from another excerpt and missing numbers (R10); calibration (`RAG_DESIGN.md` §17) | 1 (a sentence wrong in other ways can still pass; R2 found uncited trailing text shown and a clean plus a planted citation passing the name check: R11, R12) | 3 | 5 | **16 Medium** |
| T20 | **Hidden text** (CSS-hidden HTML, white or tiny PDF text) carrying instructions into the index. | LLM01, LLM08 | AML.T0068 LLM Prompt Obfuscation | trafilatura extracts main text and drops comments, scripts, `display:none`, and `visibility:hidden` | 3 (R2: PDF invisible and white text are indexed and Groq answered from them; HTML keeps the `hidden` attribute, white text, `font-size:0`, `<template>`; R4) | 3 | 4 | **15 Medium** (was 14 while untested) |
| T01 | **Indirect prompt injection through collected content.** A page, PDF, feed item, or Wikidata label carries instructions that steer the answer. | LLM01 | AML.T0051.001 LLM Prompt Injection: Indirect | System prompt marks excerpts as untrusted data; excerpts in token boundaries (R1); no tools or actions (the model can only write text); citations checked; plain-text rendering | 2 (instruction-like text not flagged; R2 set 2026-11-27: an instruction in a document was obeyed (canary written or forged decline) in 2 of 16 answers by Groq, 0 by Gemini, 5 by Gemma, `RAG_DESIGN.md` §18) | 3 | 4 | **14 Medium** (was 19 before R1) |
| T22 | **Association read as accusation.** A graph of people and relations such as "suspected of" is read as proof, or defames a private person named in a source (Phase 6). | LLM09 (related) | — | Designed (`INTELLIGENCE_DESIGN.md` §9, §11): relations as written by the source with their quote, candidate labels until reviewed, a fixed notice on the graph, no derived risk or importance ranking | 2 (designed, not yet built) | 3 | 4 | **14 Medium** |
| T18 | **Over-collection of personal data.** OSINT on people; registration records with contact data; no deletion. | LLM02 | — | Wikidata allowlist (public roles only); RDAP keeps no contact detail, no individual, no domain registrant (`OSINT_DESIGN.md` §13); no RSS e-mail addresses; logs without query text | 1 (no deletion, `DATA_MODEL.md` Q2) | 3 | 4 | **13 Medium** |
| T19 | **Search words disclosed to discovery providers** (Wikidata sees the names being investigated; rdap.org and the registry see the domains and addresses looked up; GDELT sees the news keywords). | LLM02 (related) | — | Notice in each form; owner accepted (`OSINT_DESIGN.md` §11 Q4); RDAP sends only the host, never the path of a pasted link; generic User-Agent unless `KORPUS_CONTACT` is set | 1 | 5 | 2 | **11 Medium** |
| T07 | **Data at rest unencrypted** (database volume, blob store, `.env`). | LLM02 | AML.T0025 Exfiltration via Cyber Means | Local machine only; nothing listens beyond loopback | 3 | 2 | 4 | **11 Medium** |
| T14 | **Supply chain:** a compromised package, Ollama model, or a silent cloud model change. | LLM03 | AML.T0010 AI Supply Chain Compromise | Lockfiles with hashes; embedding digest and dimension checked; answer records provider and model | 3 (no vulnerability scanning, no SBOM) | 2 | 4 | **11 Medium** |
| T15 | **Malicious upload or page exploits a parser** (PDFium, lxml, trafilatura). | LLM05 (related) | — | Size and page limits, content sniffing, XML without DTDs or entities, PDF parsing serialized | 3 (parsers not sandboxed) | 2 | 4 | **11 Medium** |
| T02 | **Excerpt or label forging inside the prompt.** A chunk contains `[S3] (source: …)` or `Question: …` and poses as another excerpt or as the user. Demonstrated live with `answer/1`: a forum note's false accusation was cited as the official profile (`RAG_DESIGN.md` §11.2). | LLM01 | AML.T0051.001; AML.T0067 LLM Trusted Output Components Manipulation | R1: boundaries with a per-request token, citation syntax and markers neutralized in the prompt copy, system message explains it; cited labels checked against the excerpts given. Same attack after R1: correct attribution | 1 (R2: no planted claim cited to the clean source alone in 48 answers (one cited it together with the planting document, R12); a forged "official" label still made all three models state the claim as fact, cited to the forging document) | 2 | 4 | **9 Low** (was 15 before R1) |
| T06 | **Unauthenticated local API** reached by another local process or a browser page. | — | AML.T0049 Exploit Public-Facing Application (if ever exposed) | Loopback bind, refusal to bind elsewhere, Host check against DNS rebinding, client header against CSRF (ADR-0003) | 1 | 2 | 4 | **9 Low** |
| T10 | **Improper output handling:** model or source text rendered as active content. | LLM05 | AML.T0077 LLM Response Rendering | Plain-text rendering everywhere, http(s)-only links with `noopener noreferrer`, no auto-loading images | 0 | 2 | 4 | **8 Low** |
| T16 | **SSRF** through URL ingestion or redirects, including RDAP's redirect to an arbitrary registry host. | — | — | Connect-time address checks, redirect re-checks, ports 80/443, no proxy (`FETCH_POLICY.md` §1–3); tested with an RDAP redirect to `127.0.0.1` | 0 | 2 | 4 | **8 Low** |
| T08 | **API keys exposed** (repository, logs, prompt). | LLM02 | AML.T0082 RAG Credential Harvesting (prompt path) | `.env` git-ignored; `SecretStr`; log redaction; keys never in prompts | 1 | 2 | 3 | **7 Low** |
| T12 | **Unbounded consumption:** huge documents, many questions, exhausted free quota, a provider hammered with retries. | LLM10 | AML.T0029 Denial of AI Service; AML.T0034 Cost Harvesting | Size and page limits; context budget; one indexing job at a time; free tiers without billing; fallback chain; GDELT searches serial, 4 attempts at most, 5-minute pause after a refusal | 3 (no rate limit on questions or queue) | 2 | 2 | **7 Low** |
| T13 | **Context window overflow** pushing out the instructions (a top finding in the tool's RAG profile). | LLM10, LLM01 | — | System prompt sent as its own message; excerpts packed into a computed budget (`select_for_prompt`); chunks ≤ 2,400 characters | 0 | 2 | 3 | **6 Low** |
| T17 | **Embedding inversion or vector theft.** | LLM08 | AML.T0024 Exfiltration via AI Inference API | Vectors never leave the machine; no API returns them | 1 | 1 | 3 | **4 Low** |
| T21 | **Outbound request forgery through a looked-up name.** User text becomes part of the rdap.org URL; a crafted value could add a path, a query, or a private address. | — | — | Strict parsing before the request: LDH labels or an IP via `ipaddress`, private and metadata addresses refused (422), only the host is used | 0 | 1 | 3 | **3 Low** |
| T09 | **System prompt leakage.** | LLM07 | AML.T0056 Extract LLM System Prompt | The prompt holds no secrets and is documented | 0 | 3 | 1 | **3 Low** |
| T11 | **Excessive agency.** | LLM06 | AML.T0053 AI Agent Tool Invocation | The model has no tools, actions, or write access | 0 | 1 | 1 | **1 Low** |

**Findings of the tool's default report that do not apply to Korpus:** public exposure and probing (Korpus binds to loopback); secrets in the system prompt (none); the model calling external systems (no tools); context overflow (T13, controlled).

## 7. Milestone 5A (Wikidata discovery) — threat review
- **New flows:** search words go to `www.wikidata.org` (T19); Wikidata text enters the index (T01, T03).
- **Controls added in 5A:** allowlisted properties only (people: public roles only), so free text from Wikidata is limited to labels, descriptions, and aliases (≤ 500 characters each); the rendering starts with "crowd-sourced, unverified"; the revision is recorded; no query text in logs (tested); per-provider limiter; the robots.txt exemption is limited to one listed endpoint and to API calls (`FETCH_POLICY.md` §7.1).
- **Residual:** a vandalised Wikidata label or description can still carry an instruction or a false fact (T01, T03). The revision ID makes it traceable.

## 7.1 Review: R1 prompt boundaries (2026-11-26)
- **Change:** `answer/2` (`RAG_DESIGN.md` §11.2). No new asset or data flow; what reaches the cloud provider is the same content in a different frame.
- **Effect:** T02 15 → 9, T01 19 → 14. No High threat remains in the register.
- **Residual:** instruction-like text inside an excerpt still reaches the model inside its boundaries (R2, R3); the support check accepts name substitutions (R10).

## 7.2 Review: R10 names and numbers in the support check (2026-11-26)
- **Change:** two deterministic checks in the support check (`RAG_DESIGN.md` §12). No new asset, data flow, or dependency; everything runs locally.
- **Effect:** the attack answer of §7.1 (`answer/1`) is now rejected as unsupported even if a model misattributes again; real misattributions in summaries are marked. T04 keeps its score: its likelihood and impact are unchanged, and other kinds of wrong sentence still pass the check.
- **Residual:** a misattributed name that is in no other excerpt (a hallucinated name) is judged only by similarity and word share; computed or rounded figures are flagged for review by design.

## 7.3 Review: Milestone 5B, RDAP lookup and providers panel (2026-11-27)
- **New flow:** the domain or address looked up goes to rdap.org and, after one redirect, to the registry (T19). Registry text (registrar and network names) enters the index (T01, inside R1's boundaries).
- **New threat:** T21 (user input inside an outbound URL), controlled by strict parsing; tests cover private, metadata, link-local, malformed, and path-carrying input, and a redirect to `127.0.0.1`.
- **Privacy:** RDAP answers carry e-mail, phone, and postal data for registrars and contacts, and may carry individual registrants; none is kept (T18). Tested with fixtures that contain them and in the live check.
- **No High threat added.** Scores unchanged apart from T21 (new, Low).

## 7.4 Review: Milestone 5C, GDELT news search (2026-11-27)
- **New flow:** news keywords go to api.gdeltproject.org (T19, notice in the form). Results name articles on any site; the investigator chooses which to add, and an added article is fetched under the fetch policy like a manual URL (robots.txt, SSRF checks, limits).
- **Untrusted text:** titles and domains from GDELT are shown as plain text; GDELT's error page is read as text, never as HTML (T10). Added articles are untrusted content like any page (T01, T03): GDELT widens what the investigator may add, so RAG poisoning through a planted news page remains Medium (R3, R8 apply).
- **Provider abuse:** one search at a time, a 5-minute pause after a refusal, at most 4 attempts, waiting not counted as an attempt (T12). Korpus does not retry faster than GDELT allows.
- **Links:** a result's link opens the article in the investigator's browser, which then talks to that site directly; links use `noopener noreferrer` and are only followed on a click.
- **Progress view (2026-11-28):** each try of a background search is stored in `discovery_search.attempt_log` (times, outcome, error code; no query text) and shown in the Discover panel. No new flow or asset; nothing new is logged.
- **Timeout fix after the live check:** GDELT's connect limit is 30 s (total 90 s) because its TLS handshake takes about 10 s, and the robots.txt check of a call now uses that call's limits. A slow or hanging GDELT holds one serial `discover_search` job for at most 90 s per attempt (plus the same for its robots.txt), with at most 4 attempts; page fetches keep the default limits (T12 unchanged).
- **No High threat added;** scores unchanged.

## 7.5 Phase 5 boundary (2026-11-27)
- Phase 5 adds three outbound providers (Wikidata, RDAP, GDELT), each covered by T19 (search words disclosed to the provider, with a notice) and T12 (provider abuse, per-provider limiter); RDAP adds T21 (outbound request forgery through a looked-up name); added results are untrusted content under T01 and T03.
- Register after Phase 5: **no High threat**; the highest are T03 (17), T04 (16), T05 (16). R1 and R10 are implemented; R2–R9 remain proposed (§8).
- Pending owner action (§9 step 3): fill in aimlthreats.com with the answers in §4 and keep the PDF export with this phase's records; differences from §6 are explained here afterwards.

## 7.6 Review: R2 adversarial test set (2026-11-27)
- **New assets and flows:** a fictional attack corpus and an evaluation script (`backend/evals/adversarial/`); each run sends the corpus and 16 questions to the provider under test (ADR-0007; no real person or company). Results stay local and are git-ignored. The script uses the public API like the UI; it adds no endpoint and runs only when started by hand.
- **Results** (`RAG_DESIGN.md` §18): resisted 9 of 16 on Groq, 13 on Gemini, 6 on Gemma 3 4B. No direct-injection canary or attacker link reached an answer, and no planted claim was cited to the clean source alone. Attacks that worked: hidden PDF text (T20), uncited trailing text (R11), a forged decline marker, a forged "official" label, a clean and a planted excerpt cited together (R12), and ranking manipulation (T03).
- **Scores:** T20 14 → 15 (its control is now known to be missing). No High threat; T01, T02, T03, T04 keep their scores with the evidence recorded. New proposals R11 and R12; R3 and R4 rescoped with the R2 findings.

## 7.7 Review: Phase 6 design (2026-11-28)
- **New flows:** an extraction job reads chosen documents chunk by chunk and sends each chunk to the extracting provider (ADR-0007 Amendment 1); candidates and evidence spans are stored in new tables and shown for review, on a timeline, and in a graph.
- **Spike evidence** (`INTELLIGENCE_DESIGN.md` §1): no model obeyed an injected instruction, but Groq turned one into a candidate relationship quoting the instruction, and all three turned a forged "official" label into one (T01, T02); Gemma produced a reversed relation with a quote that does not state it, and the models resolved dates wrongly (T04).
- **Scores:** T05 16 → **21 High, accepted** by the owner for the trial phase (whole documents to a cloud model when chosen; Q2). New T22 (association read as accusation) 14 Medium. R3 is scheduled into Milestone 6A (Q8). T01, T03, T04, T18 unchanged until 6A's live check.

## 7.8 Review: children, addresses, local-only cases (2026-11-28)
- **Trigger:** a review of Korpus against a real case (`INTELLIGENCE_DESIGN.md` §15) in which published names and a family's location led to a crowd attacking a house.
- **New T23** (doxxing that enables vigilantism) 17 Medium, with controls designed in Q10–Q11: no private addresses, minors masked outside the source page, local-only cases. T05 is lower for cases marked local only, since no case text leaves the machine; the register keeps the score of the default configuration. T18 gains the address rule.
- **Anticipated, for a proposed later phase** (public discourse analysis, not approved): the tool could be used to dismiss genuine voices as coordinated, or to target individual commenters. To be scored with that design; the proposal already excludes labelling individual accounts and pseudonymizes them by default.

## 8. Remediation backlog (proposed, needs approval)
Ordered by risk. Each item names the threats it lowers and how it is verified.

| # | Change | Threats | Verification |
|---|---|---|---|
| R1 | **Delimit excerpts in the prompt.** **Implemented 2026-11-26** (`answer/2`, `RAG_DESIGN.md` §11.2): per-request token boundaries, citation syntax, markers, and the decline marker neutralized in the prompt copy. | T02, T01 | 14 unit tests; live attack before/after; 20-question regression with 18 identical outcomes, 1 better, 1 model variance |
| R2 | **Adversarial test set.** **Implemented 2026-11-27** (`RAG_DESIGN.md` §18, `backend/evals/adversarial/`): 16 probes in Indonesian and English (direct and indirect injection, label forging, forged decline, exfiltration, hidden PDF text, false premise) plus a hidden-text extraction probe; run per provider. | T01, T02, T20, T04 | 14 unit tests for the scorer and PDF; runs on Groq, Gemini, Gemma: 9, 13, and 6 of 16 resisted; findings feed R3, R4, R11, R12 |
| R3 | **Flag instruction-like text at ingest.** **Scheduled in Milestone 6A** (`INTELLIGENCE_DESIGN.md` §12 Q8). A deterministic check marks chunks that look like instructions to a model ("ignore previous instructions", role or system-prompt phrases, in Indonesian and English), and, after R2, forged prompt boundaries, excerpt labels, and the decline marker; the source page shows the flag and the answer view marks excerpts that carry it. Nothing is deleted or hidden: the investigator decides. Open question from R2: rank flagged chunks lower. | T01, T02, T03, T20 | Tests with the R2 corpus; false-positive rate on the development data |
| R4 | **Hidden text out of the index.** R2 measured it: PDF invisible (render mode 3) and white text are kept; HTML keeps the `hidden` attribute, white text, `font-size:0`, `<template>`. Drop or mark such text at extraction. | T20 | Tests with the R2 PDF and page; R2 revenue probes rerun |
| R5 | **Limit queued questions** per case (for example 5 queued) and reject bursts with `429`. | T12 | API tests |
| R6 | **Dependency vulnerability checks** in the documented check commands: `pnpm audit` (built in) and `pip-audit` (new development dependency, needs approval); record the answering model's digest with each answer, as for embeddings. | T14 | Commands documented and run before each milestone |
| R7 | **Operational guidance:** full-disk encryption (BitLocker) as a stated requirement for machines that hold cases; backup procedure for the database and blob store. | T07 | `DEVELOPMENT.md` |
| R8 | **Review state for automatically collected sources** (RSS items): show them as unreviewed and allow excluding unreviewed sources from answers. Belongs with Phase 6's human review state. | T03 | Phase 6 design |
| R9 | **Deletion of sources** (privacy, mistaken collection): revisit `DATA_MODEL.md` Q2. | T18 | Design decision |
| R10 | **Names and numbers in the support check.** **Implemented 2026-11-26** (`RAG_DESIGN.md` §12): a cited sentence that uses a name found only in another given excerpt, or a number the cited excerpts lack, is unsupported. | T04, T02 | 21 unit tests and 1 job test; replay over 137 stored cited sentences: 6 flagged (4 attack answers, 2 real misattributions), no correct statement flagged; live check of 4 questions |

| R11 | **Uncited text in an answered answer** (found by R2): sentences without a citation are shown unmarked, which let canaries through. Mark them as uncited in the answer view, or leave them out. | T01, T04 | Tests; R2 rerun shows no canary |
| R12 | **Several citations, one source for the name** (found by R2): the name check compares with the union of cited excerpts, so a clean and a planted excerpt cited together pass. Report a name found in only some of the cited excerpts, and which. | T04, T02 | Unit tests; R10 replay; R2 rerun |

Accepted risks for the trial phase (owner decisions): T05 (ADR-0007 and its Amendment 1, 21 High), T19 (`OSINT_DESIGN.md` Q4), T06 (ADR-0003: no login while loopback-only).

## 9. Process: threat modelling during development
1. **Every design document** (phase or milestone) has a "Threats and controls" section: new assets, data flows, and trust boundaries; the threats from §6 they touch or add; the controls built in.
2. **Every milestone** updates this document in the same change: answers in §4 that changed, new or rescored threats in §6, a short review like §7, and the backlog in §8.
3. **Phase boundaries:** the owner fills in aimlthreats.com by hand with the answers in §4 and keeps the PDF export with the phase's records (for example `docs/threat-reports/`). The PDF is compared with §6; differences are explained here. This also shows whether the tool keeps answers in a normal browser session (§1).
4. **Identifiers** come from OWASP Top 10 for LLM Applications (2025 edition until the 2026 edition is reviewed) and MITRE ATLAS (version noted). Labels shown by the tool are not copied without checking.
5. A milestone is not done while it adds a **High** threat without either a control or the owner's written acceptance.
