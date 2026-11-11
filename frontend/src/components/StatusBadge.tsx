import type { JobStatus, ParseStatus, SourceStatus } from "../api/sources";

type Tone = "neutral" | "busy" | "ok" | "warn" | "bad";

const SOURCE: Record<SourceStatus, [string, Tone]> = {
  pending: ["Pending", "busy"],
  fetching: ["Fetching", "busy"],
  captured: ["Captured", "ok"],
  failed: ["Failed", "bad"],
};

const PARSE: Record<ParseStatus, [string, Tone]> = {
  pending: ["Text pending", "busy"],
  parsed: ["Text extracted", "ok"],
  empty: ["No text found", "warn"],
  failed: ["Text extraction failed", "bad"],
};

const JOB: Record<JobStatus, [string, Tone]> = {
  queued: ["Queued", "busy"],
  running: ["Running", "busy"],
  succeeded: ["Succeeded", "ok"],
  failed: ["Failed", "bad"],
};

function Badge({ label, tone }: { label: string; tone: Tone }) {
  return <span className={`badge badge--${tone}`}>{label}</span>;
}

export function SourceStatusBadge({ status }: { status: SourceStatus }) {
  const [label, tone] = SOURCE[status];
  return <Badge label={label} tone={tone} />;
}

export function ParseStatusBadge({ status }: { status: ParseStatus }) {
  const [label, tone] = PARSE[status];
  return <Badge label={label} tone={tone} />;
}

export function JobStatusBadge({ status }: { status: JobStatus }) {
  const [label, tone] = JOB[status];
  return <Badge label={label} tone={tone} />;
}
