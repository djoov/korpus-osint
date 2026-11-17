import { type ChangeEvent, type DragEvent, type FormEvent, useRef, useState } from "react";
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
import { formatBytes } from "../format";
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
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [duplicate, setDuplicate] = useState<SourceSubmission | null>(null);
  const [uploaded, setUploaded] = useState<string | null>(null);

  function choose(chosen: File | null) {
    setFile(chosen);
    setDuplicate(null);
    setUploaded(null);
    setError(chosen ? precheck(chosen) : null);
  }

  function handleChange(event: ChangeEvent<HTMLInputElement>) {
    choose(event.target.files?.[0] ?? null);
  }

  function handleDrop(event: DragEvent) {
    event.preventDefault();
    setDragging(false);
    const files = event.dataTransfer.files;
    if (files.length > 1) {
      setError("Drop one file at a time.");
      return;
    }
    choose(files[0] ?? null);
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
      else setUploaded(file.name);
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
    <form className="intake-form" onSubmit={handleSubmit}>
      <div
        className={dragging ? "dropzone dropzone--active" : "dropzone"}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={handleDrop}
      >
        <label htmlFor="upload-input">Upload a document</label>
        <p className="dropzone__text">
          {file ? (
            <>
              <strong>{file.name}</strong> <span className="muted">({formatBytes(file.size)})</span>
            </>
          ) : (
            "Drop a PDF or .txt file here, or choose one."
          )}
        </p>
        <div className="intake-form__row">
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
      </div>
      <p className="hint">
        PDF up to {UPLOAD_MAX_PDF_BYTES / MB} MB, plain text up to {UPLOAD_MAX_TEXT_BYTES / MB} MB.
        Korpus keeps the original and extracts the text in the background. Scanned PDFs without a
        text layer end as "No text found".
      </p>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {uploaded && (
        <p className="success" role="status">
          Uploaded {uploaded}. It appears in the sources below.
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
