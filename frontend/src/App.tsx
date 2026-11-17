import { Link, Route, Routes } from "react-router";

import { Shell } from "./components/Shell";
import { CaseDetailPage } from "./pages/CaseDetailPage";
import { CasesPage } from "./pages/CasesPage";
import { SourceDetailPage } from "./pages/SourceDetailPage";
import { SystemPage } from "./pages/SystemPage";

function NotFound() {
  return (
    <section className="empty">
      <h2>Page not found</h2>
      <p>
        <Link to="/">Go to the overview</Link>
      </p>
    </section>
  );
}

export default function App() {
  return (
    <Shell>
      <Routes>
        <Route path="/" element={<CasesPage />} />
        <Route path="/system" element={<SystemPage />} />
        <Route path="/cases/:caseId" element={<CaseDetailPage />} />
        <Route path="/cases/:caseId/sources/:sourceId" element={<SourceDetailPage />} />
        <Route path="*" element={<NotFound />} />
      </Routes>
    </Shell>
  );
}
