import { useState } from "react";

import { AddFeedForm } from "./AddFeedForm";
import { AddUrlForm } from "./AddUrlForm";
import { UploadForm } from "./UploadForm";

export type MaterialKind = "page" | "file" | "feed";

const KINDS: { kind: MaterialKind; label: string }[] = [
  { kind: "page", label: "Web page" },
  { kind: "file", label: "File" },
  { kind: "feed", label: "Feed" },
];

interface Props {
  caseId: string;
  /** Called after anything was added, with the kind, so the page can refresh and show it. */
  onAdded: (kind: MaterialKind) => void;
  initialKind?: MaterialKind;
}

/** One place to bring material into a case: a public web page, a file, or a feed. */
export function AddMaterial({ caseId, onAdded, initialKind = "page" }: Props) {
  const [kind, setKind] = useState<MaterialKind>(initialKind);
  return (
    <section className="intake" aria-labelledby="intake-heading">
      <div className="intake__head">
        <h3 id="intake-heading">Add material</h3>
        <div className="segmented" role="group" aria-label="What to add">
          {KINDS.map((k) => (
            <button
              key={k.kind}
              type="button"
              aria-pressed={kind === k.kind}
              onClick={() => setKind(k.kind)}
            >
              {k.label}
            </button>
          ))}
        </div>
      </div>
      {kind === "page" && <AddUrlForm caseId={caseId} onSubmitted={() => onAdded("page")} />}
      {kind === "file" && <UploadForm caseId={caseId} onSubmitted={() => onAdded("file")} />}
      {kind === "feed" && <AddFeedForm caseId={caseId} onAdded={() => onAdded("feed")} />}
    </section>
  );
}
