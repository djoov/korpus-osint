# ADR-0007: Free cloud models answer questions, with the local model as fallback

- Status: Accepted (trial phase; to be reviewed before Korpus is used for real investigations)
- Date: 2026-11-17
- Deciders: Project owner

## Context
Answers come from Gemma 3 4B in a local Ollama (`RAG_DESIGN.md` §11). On the development laptop (GTX 1650 Ti, 4 GB) an answer takes 15–90 s: the model is loaded for each question because BGE-M3 and Gemma do not fit in VRAM together, and it writes about 9 tokens per second. A 4B model also follows the citation rules less reliably than larger models (§17).

Free cloud APIs serve much larger models much faster. The project owner asked for them, and decided (2026-11-17):
1. Cloud models may answer in every case. Korpus chooses local or cloud automatically.
2. During the trial phase there is no privacy restriction on what is sent. This is revisited when Korpus is used seriously or when asked.
3. Free tiers only.

`ENGINEERING_RULES.md` asks for local-first processing and for cloud use to be explicit, configured, and disclosed. This ADR records the trial-phase exception and keeps the second part: cloud use needs an API key in `.env`, the data sent is documented here, and every answer shows who wrote it.

## Decision
1. **Providers.** Groq and Google Gemini through their OpenAI-compatible chat APIs (`app/rag/cloud.py`), one adapter for both. Base URLs are fixed in code (`https://api.groq.com/openai/v1`, `https://generativelanguage.googleapis.com/v1beta/openai`), because the API key is sent to them.
2. **Automatic choice: a provider chain** (`app/rag/providers.py`). `KORPUS_LLM_PROVIDERS` sets the order, default `groq,gemini,ollama`. A cloud provider without an API key is left out, so without keys Korpus behaves as before. Each question goes to the first available provider. If it fails, the next one answers the same question. A failed cloud provider rests: as long as its `Retry-After` says (or 60 s) after a rate limit, 30 s when unreachable, 15 min after a refused key or missing model. The local model never rests and is the last resort; when every provider fails, the job is retried (ADR-0006).
3. **Defaults.** Groq `openai/gpt-oss-120b` with `reasoning_effort: low`, budget 8,000 tokens per request (Groq's free tier allows about 8,000 tokens per minute). Gemini `gemini-flash-lite-latest`, budget 32,768. Up to 2,048 output tokens for cloud models, since their reasoning counts toward it. Free-tier models and limits change often; the models are settings and `GET /api/system/generation` checks them against each provider's model list.
4. **What is sent** to the provider that answers: the system prompt (`answer/1`; `answer/2` since 2026-11-26, `RAG_DESIGN.md` §11.2), the question, and the excerpts given to the model (at most the 4–8 closest passages, with source title, publisher, date, and page). Not sent: whole documents, other chunks, embeddings, files. Retrieval, embeddings, the citation check, and the support check stay local.
5. **Disclosure.** Each inquiry records `llm_provider` (`ollama`, `groq`, `gemini`), the model, and the providers that failed before (`llm_attempts`). The UI names the provider on every answer and while it is written, and marks cloud answers.
6. **Reasoning.** When a provider returns the model's thinking (Groq's gpt-oss does), it is shown while the answer is written and stored with the inquiry (`inquiry.reasoning`), as model output like the answer: never evidence, never a citation.
7. **Secrets.** `KORPUS_GROQ_API_KEY` and `KORPUS_GEMINI_API_KEY` in `.env` only, read as secrets, never logged, removed from provider error messages if they appear.
8. **GPU.** Indexing pauses only while the local model generates; cloud answers leave the GPU to indexing.

## Alternatives considered
- **Local only:** keeps everything on the machine, but answers stay slow and weak on this hardware.
- **Per-case opt-in or a choice per question:** safer for real investigations; declined for the trial phase in favour of automatic choice (decision 1). The chain makes it easy to add later.
- **Local first, cloud as fallback:** keeps more data local, but the local model rarely fails, so the cloud would almost never answer and the speed and quality gain would be lost.
- **OpenRouter** (one key, many free models): free models there are routed to varying hosts with varying data terms; two direct providers are easier to describe.
- **Cerebras** (fast): its free tier became a 30-day trial that needs a card (2026). **Mistral**: trains on free-tier prompts unless turned off; could be added to the same adapter later.
- **Gemini first:** its free tier has generous tokens per minute but few requests per day on the stronger Flash models, and Google may use free-tier prompts to improve its products with human review. Groq is first; Gemini catches Groq's rate limits.

## Consequences
- Answers are much faster and come from larger models when a key is set; the local model still answers when the cloud is unavailable or out of quota.
- Questions and excerpts of every case go to Groq or Google when keys are set. On Gemini's free tier they may be used to improve Google's products and read by reviewers; Groq's free tier offers no data-processing agreement. Acceptable for public test material only. **Before real investigations, revisit decision 2** (for example: per-case opt-in, local-only cases, paid tiers with no-training terms).
- Answers can differ between providers for the same question; the provider is recorded so they can be compared.
- `KORPUS_LLM_PROVIDERS=ollama` restores local-only answering without removing keys.
- Migration `0009` adds `inquiry.llm_provider`, `llm_attempts`, `reasoning`.

## Amendment 1 (2026-11-28): extraction of candidate facts (Phase 6)
Accepted by the project owner with `INTELLIGENCE_DESIGN.md` §12 Q2.

- **What is sent, in addition to decision 4:** when the investigator starts an extraction of a source, every chunk of that document's latest capture goes, one chunk per request, to the extracting provider, with the system prompt `extract/1` and the source's title, publisher, and publication date. This is the whole document, not a few excerpts. Nothing is sent for sources the investigator does not choose.
- **Order:** its own setting `KORPUS_EXTRACT_PROVIDERS`, default `groq,gemini,ollama`, with the same chain, rests, and key handling as answering. `KORPUS_EXTRACT_PROVIDERS=ollama` keeps extraction local.
- **Disclosure:** before a run starts, the interface names the provider that will read the document and the number of chunks; each run records its provider and model, and each candidate its extraction method.
- **Unchanged:** quote location, support rules, dates, and every check run locally; the model's output is a candidate until a person reviews it. The trial-phase caveat of the Consequences applies with more weight, since whole documents leave the machine.

