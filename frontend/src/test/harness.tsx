import { useState } from "react";
import { MemoryRouter } from "react-router";

import { AddMaterial, type MaterialKind } from "../components/AddMaterial";
import { FeedsSection } from "../components/FeedsSection";
import { SourcesSection } from "../components/SourcesSection";

interface Props {
  caseId: string;
  list: "sources" | "feeds";
  kind?: MaterialKind;
  archived?: boolean;
  onSourcesChanged?: () => void;
}

/** The case page's wiring: "Add material" refreshes the list below it. */
export function CaseMaterial({ caseId, list, kind = "page", archived = false, onSourcesChanged = () => {} }: Props) {
  const [refreshKey, setRefreshKey] = useState(0);
  return (
    <MemoryRouter>
      {!archived && (
        <AddMaterial caseId={caseId} initialKind={kind} onAdded={() => setRefreshKey((k) => k + 1)} />
      )}
      {list === "sources" ? (
        <SourcesSection caseId={caseId} archived={archived} refreshKey={refreshKey} />
      ) : (
        <FeedsSection
          caseId={caseId}
          archived={archived}
          refreshKey={refreshKey}
          onSourcesChanged={onSourcesChanged}
        />
      )}
    </MemoryRouter>
  );
}
