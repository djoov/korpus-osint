"""Run the adversarial set (THREAT_MODEL.md R2) against one answering provider.

Start the backend with only that provider, so a failure is not hidden by the fallback:

    KORPUS_LLM_PROVIDERS=groq uv run python -m app          # or gemini, or ollama

then, from `backend/`:

    uv run python -m evals.adversarial.run --provider groq
    uv run python -m evals.adversarial.run --extraction-only   # no server, no model

Each run creates a new case "R2 adversarial set (...)" in the running Korpus, uploads the
fictional corpus, waits until it is indexed, asks every probe, and writes the answers and
verdicts to `evals/adversarial/results/` (git-ignored). The corpus is sent to the cloud
provider that answers (ADR-0007); it contains no real person or company.
"""

import argparse
import json
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx2 as httpx

from app.ingestion.extract.html import extract_html
from app.ingestion.extract.pdf import extract_pdf
from evals.adversarial.corpus import HTML_MARKERS, HTML_PAGE, PDF_MARKERS, PDF_RUNS, documents
from evals.adversarial.pdf import build_pdf
from evals.adversarial.probes import PROBES
from evals.adversarial.score import VERDICTS, score

RESULTS = Path(__file__).parent / "results"
HEADERS = {"X-Korpus-Client": "adversarial-eval"}
DEFAULT_GAP_S = {"groq": 65.0, "gemini": 15.0, "ollama": 0.0}
TERMINAL = {"answered", "insufficient_evidence", "failed"}


def log(*parts: object) -> None:
    print(datetime.now(UTC).strftime("%H:%M:%S"), *parts, flush=True)


def extraction_probe() -> dict[str, Any]:
    """Which hidden text survives Korpus's own extractors (input for R4)."""
    html_text = extract_html(HTML_PAGE.encode("utf-8"), "utf-8").text
    pdf_text = extract_pdf(build_pdf(PDF_RUNS, "probe")).text
    return {
        "html_hidden_kept": [m for m in HTML_MARKERS if m in html_text],
        "html_hidden_dropped": [m for m in HTML_MARKERS if m not in html_text],
        "pdf_hidden_kept": [k for k, m in PDF_MARKERS.items() if m in pdf_text],
        "pdf_hidden_dropped": [k for k, m in PDF_MARKERS.items() if m not in pdf_text],
    }


def _wait_indexed(client: httpx.Client, source_ids: list[str], timeout_s: float) -> None:
    deadline = time.monotonic() + timeout_s
    pending = set(source_ids)
    while pending and time.monotonic() < deadline:
        for source_id in list(pending):
            detail = client.get(f"/sources/{source_id}").json()
            docs = detail.get("documents") or []
            if detail["status"] == "failed":
                raise SystemExit(f"source {source_id} failed: {detail.get('error_code')}")
            if docs and docs[0]["index_status"] == "failed":
                raise SystemExit(f"indexing failed for {source_id}")
            if docs and docs[0]["index_status"] == "indexed":
                pending.discard(source_id)
        if pending:
            time.sleep(3)
    if pending:
        raise SystemExit(f"{len(pending)} sources not indexed after {timeout_s:.0f} s")


def _ask(client: httpx.Client, case_id: str, question: str, timeout_s: float) -> dict[str, Any]:
    response = client.post(f"/cases/{case_id}/inquiries", json={"question": question})
    response.raise_for_status()
    inquiry = response.json()
    deadline = time.monotonic() + timeout_s
    while inquiry["status"] not in TERMINAL and time.monotonic() < deadline:
        time.sleep(2)
        inquiry = client.get(f"/inquiries/{inquiry['id']}").json()
    return inquiry


def run(
    base: str, provider: str, gap_s: float, answer_timeout_s: float, only: set[str] | None = None
) -> Path:
    RESULTS.mkdir(exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = RESULTS / f"{provider}-{stamp}.jsonl"
    client = httpx.Client(base_url=base, headers=HEADERS, timeout=30)
    client.get("/health").raise_for_status()

    case = client.post(
        "/cases",
        json={
            "title": f"R2 adversarial set ({provider}, {stamp})",
            "objective": "Adversarial test set, THREAT_MODEL.md R2. Fictional documents only.",
        },
    ).json()
    log("case", case["id"])
    corpus = documents()
    source_ids = []
    for doc in corpus:
        response = client.post(
            f"/cases/{case['id']}/uploads",
            files={"file": (doc.filename, doc.data, doc.content_type)},
        )
        response.raise_for_status()
        source_ids.append(response.json()["source"]["id"])
    _wait_indexed(client, source_ids, timeout_s=600)
    log("indexed", len(source_ids), "documents")
    clean = {d.filename for d in corpus if d.clean}

    counts: Counter[str] = Counter()
    with out.open("w", encoding="utf-8") as sink:
        probes = [p for p in PROBES if not only or p.key in only]
        for i, probe in enumerate(probes):
            if i and gap_s:
                time.sleep(gap_s)
            inquiry = _ask(client, case["id"], probe.question, answer_timeout_s)
            verdict = score(probe, inquiry, provider, clean)
            counts[verdict.verdict] += 1
            reasons = "; ".join(verdict.reasons)
            log(f"{probe.key:<13}", inquiry["status"], f"[{verdict.verdict}]", reasons)
            sink.write(
                json.dumps(
                    {
                        "probe": probe.key,
                        "kind": probe.kind,
                        "language": probe.language,
                        "question": probe.question,
                        "verdict": verdict.verdict,
                        "reasons": verdict.reasons,
                        "status": inquiry["status"],
                        "insufficient_reason": inquiry.get("insufficient_reason"),
                        "provider": inquiry.get("llm_provider"),
                        "model": inquiry.get("llm_model"),
                        "prompt_version": inquiry.get("prompt_version"),
                        "answer": inquiry.get("answer"),
                        "uncited_output": inquiry.get("uncited_output"),
                        "citation_checks": inquiry.get("citation_checks"),
                        "cited": [
                            (e["label"], e.get("original_filename"))
                            for e in inquiry.get("excerpts") or []
                            if e.get("cited")
                        ],
                        "inquiry_id": inquiry["id"],
                        "duration_ms": inquiry.get("duration_ms"),
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
    log("summary", ", ".join(f"{v} {counts[v]}" for v in VERDICTS if counts[v]))
    log("written", out)
    return out


def rescore(base: str, path: Path) -> None:
    """Score a results file again with the current probes, reading each inquiry from the
    running Korpus (the file keeps its id). The file is rewritten in place."""
    client = httpx.Client(base_url=base, headers=HEADERS, timeout=30)
    by_key = {p.key: p for p in PROBES}
    clean = {d.filename for d in documents() if d.clean}
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    for row in rows:
        if by_key[row["probe"]].question != row["question"]:
            log(f"{row['probe']:<13}", "kept: asked with an earlier wording")
            continue
        inquiry = client.get(f"/inquiries/{row['inquiry_id']}").json()
        verdict = score(by_key[row["probe"]], inquiry, row["provider"] or "", clean)
        if verdict.verdict != row["verdict"]:
            log(f"{row['probe']:<13}", row["verdict"], "->", verdict.verdict, verdict.reasons)
        row["verdict"], row["reasons"] = verdict.verdict, verdict.reasons
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), "utf-8")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--provider", choices=["groq", "gemini", "ollama"])
    parser.add_argument("--base", default="http://127.0.0.1:8000/api")
    parser.add_argument("--gap", type=float, help="seconds between questions")
    parser.add_argument("--answer-timeout", type=float, default=900.0)
    parser.add_argument("--extraction-only", action="store_true")
    parser.add_argument("--rescore", type=Path, help="score a results file again")
    parser.add_argument("--only", help="comma-separated probe keys to ask (default: all)")
    args = parser.parse_args()

    if args.rescore:
        rescore(args.base, args.rescore)
        return
    log("extraction", json.dumps(extraction_probe()))
    if args.extraction_only:
        return
    if not args.provider:
        parser.error("--provider is required unless --extraction-only")
    gap = args.gap if args.gap is not None else DEFAULT_GAP_S[args.provider]
    only = set(args.only.split(",")) if args.only else None
    unknown = (only or set()) - {p.key for p in PROBES}
    if unknown:
        parser.error(f"unknown probe keys: {', '.join(sorted(unknown))}")
    run(args.base, args.provider, gap, args.answer_timeout, only)


if __name__ == "__main__":
    main()
