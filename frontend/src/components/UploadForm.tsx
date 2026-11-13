import { type ChangeEvent, type FormEvent, useRef, useState } from "react";
import { Link } from "react-router";

import { ApiError } from "../api/client";
import {
  type SourceSubmission,
  UPLOAD_ACCEPT,
  UPLOAD_MAX_PDF_BYTES,
  UPLOAD_MAX_TEXT_BYTES,
  sourceLabel,
  uploadFile,
} from "../api/sources";
import { describeError } from "./ErrorMessage";

const MB = 1024 * 1024;

/** Early feedback only; the server checks the bytes themselves. */
function precheck(file: File): string | null {
  const name = file.name.toLowerCase();
  const isPdf = name.endsWith(".pdf") || file.type === "application/pdf";
  const isText = name.endsWith(".txt") || file.type === "text/plain";
  if (!isPdf && !isText) return "Only PDF files and plain-text (.txt) files can be uploaded.";
  if (file.size === 0) return "The file is empty.";
  const limit = isPdf ? UPLOAD_MAX_PDF_BYTES : UPLOAD_MAX_TEXT_BYTES;
  if (file.size > limit) return `The file is larger than ${limit / MB} MB.`;
  return null;
}

function rejection(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.code === "unsupported_content_type") {
      return "This file is not a PDF or plain-text file (Korpus checks the content, not only the name).";
    }
    if (error.code === "too_large") return "The file is larger than the upload limit.";
  }
  return describeError(error);
}

interface Props {
  caseId: string;
  onSubmitted: (result: SourceSubmission) => void;
}

export function UploadForm({ caseId, onSubmitted }: Props) {
  const input = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [duplicate, setDuplicate] = useState<SourceSubmission | null>(null);

  function handleChange(event: ChangeEvent<HTMLInputElement>) {
    const chosen = event.target.files?.[0] ?? null;
    setFile(chosen);
    setDuplicate(null);
    setError(chosen ? precheck(chosen) : null);
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (!file || busy) return;
    const problem = precheck(file);
    if (problem) {
      setError(problem);
      return;
    }
    setBusy(true);
    setError(null);
    setDuplicate(null);
    try {
      const result = await uploadFile(caseId, file);
      if (result.duplicate) setDuplicate(result);
      setFile(null);
      if (input.current) input.current.value = "";
      onSubmitted(result);
    } catch (e) {
      setError(rejection(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="add-url" onSubmit={handleSubmit}>
      <label htmlFor="upload-input">Upload a document</label>
      <div className="add-url__row">
        <input
          id="upload-input"
          ref={input}
          type="file"
          accept={UPLOAD_ACCEPT}
          onChange={handleChange}
        />
        <button type="submit" disabled={busy || !file || error !== null}>
          {busy ? "Uploading…" : "Upload"}
        </button>
      </div>
      <p className="hint">
        PDF (up to {UPLOAD_MAX_PDF_BYTES / MB} MB) or plain text (up to{" "}
        {UPLOAD_MAX_TEXT_BYTES / MB} MB). The original is kept; text is extracted in the
        background. Scanned PDFs without a text layer show "No text found".
      </p>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {duplicate && (
        <p className="notice" role="status">
          This file is already in the case:{" "}
          <Link to={`/cases/${caseId}/sources/${duplicate.source.id}`}>
            {sourceLabel(duplicate.source)}
          </Link>
        </p>
      )}
    </form>
  );
}
