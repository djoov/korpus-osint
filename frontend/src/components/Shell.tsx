import { type ReactNode, type RefObject, useCallback, useEffect, useRef, useState } from "react";
import { Link, NavLink, useLocation, useNavigate } from "react-router";

import { type Case, type CaseStatus, listCases } from "../api/cases";
import { type BackendStatus, checkBackend } from "../api/health";
import { formatRelative } from "../format";
import { Icon } from "./Icon";

/** The console frame: an icon rail, a sidebar with the cases, and the workspace.
 * Ctrl/⌘+B shows or hides the sidebar; Ctrl/⌘+K jumps to the case search. */

export const CASES_CHANGED = "korpus:cases-changed";

/** Tell the sidebar that a case was created, renamed, archived or reopened. */
export function announceCasesChanged(): void {
  window.dispatchEvent(new Event(CASES_CHANGED));
}

type Theme = "dark" | "light";
const THEME_KEY = "korpus-theme";
const HEALTH_EVERY_MS = 15_000;

function storedTheme(): Theme {
  try {
    return localStorage.getItem(THEME_KEY) === "light" ? "light" : "dark";
  } catch {
    return "dark";
  }
}

function useTheme(): [Theme, () => void] {
  const [theme, setTheme] = useState<Theme>(storedTheme);
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try {
      localStorage.setItem(THEME_KEY, theme);
    } catch {
      // private window: the choice lasts for this visit only
    }
  }, [theme]);
  return [theme, () => setTheme((t) => (t === "dark" ? "light" : "dark"))];
}

/** Backend health, checked now and every 15 s. */
function useBackend(): [BackendStatus, () => void] {
  const [status, setStatus] = useState<BackendStatus>({ state: "checking" });
  const check = useCallback(() => {
    void checkBackend().then(setStatus);
  }, []);
  useEffect(() => {
    check();
    const timer = setInterval(check, HEALTH_EVERY_MS);
    return () => clearInterval(timer);
  }, [check]);
  return [status, check];
}

function Connection({ backend, casesFailed, onRecheck }: { backend: BackendStatus; casesFailed: boolean; onRecheck: () => void }) {
  const state =
    backend.state === "checking"
      ? "checking"
      : backend.state === "offline"
        ? "offline"
        : casesFailed
          ? "degraded"
          : "online";
  const label = {
    checking: "Connecting…",
    online: "Connected",
    degraded: "Database unreachable",
    offline: "Backend unreachable",
  }[state];
  return (
    <div className={`connection connection--${state}`} role="status">
      <span className="connection__dot" aria-hidden="true" />
      <Link to="/system" className="connection__label" title={backend.state === "offline" ? backend.reason : undefined}>
        {label}
      </Link>
      {state !== "online" && state !== "checking" && (
        <button type="button" className="quiet" onClick={onRecheck}>
          Recheck
        </button>
      )}
    </div>
  );
}

function CaseSidebar({
  searchRef,
  backend,
  onRecheck,
}: {
  searchRef: RefObject<HTMLInputElement | null>;
  backend: BackendStatus;
  onRecheck: () => void;
}) {
  const location = useLocation();
  const [status, setStatus] = useState<CaseStatus>("active");
  const [cases, setCases] = useState<Case[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [query, setQuery] = useState("");
  const [version, setVersion] = useState(0);

  useEffect(() => {
    const bump = () => setVersion((v) => v + 1);
    window.addEventListener(CASES_CHANGED, bump);
    return () => window.removeEventListener(CASES_CHANGED, bump);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    listCases(status, {}, controller.signal).then(
      (list) => {
        setCases(Array.isArray(list.items) ? list.items : []);
        setFailed(false);
      },
      () => {
        if (!controller.signal.aborted) setFailed(true);
      },
    );
    return () => controller.abort();
  }, [status, version, backend.state]);

  const needle = query.trim().toLowerCase();
  const shown = (cases ?? []).filter((c) => !needle || c.title.toLowerCase().includes(needle));

  return (
    <aside className="sidebar" aria-label="Cases">
      <div className="sidebar__head">
        <span className="sidebar__title">Cases</span>
        <Link to="/?new=1" className="sidebar__new" title="New case">
          <Icon name="plus" size={16} /> New
        </Link>
      </div>
      <label className="sidebar__search">
        <Icon name="search" size={16} />
        <input
          ref={searchRef}
          type="search"
          placeholder="Search cases  (Ctrl+K)"
          aria-label="Search cases"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
      </label>
      <div className="segmented sidebar__filter" role="group" aria-label="Show cases">
        {(["active", "archived"] as const).map((value) => (
          <button key={value} type="button" aria-pressed={status === value} onClick={() => setStatus(value)}>
            {value === "active" ? "Active" : "Archived"}
          </button>
        ))}
      </div>
      <nav className="sidebar__list" aria-label="Case list">
        {cases === null && !failed && <p className="sidebar__note">Loading…</p>}
        {failed && <p className="sidebar__note">Cases cannot be loaded right now.</p>}
        {cases !== null && shown.length === 0 && (
          <p className="sidebar__note">
            {needle ? "No case matches." : status === "active" ? "No active cases yet." : "No archived cases."}
          </p>
        )}
        {shown.map((c) => (
          <NavLink
            key={c.id}
            to={`/cases/${c.id}`}
            className={({ isActive }) =>
              isActive || location.pathname.startsWith(`/cases/${c.id}/`) ? "case-link case-link--active" : "case-link"
            }
          >
            <Icon name="folder" size={16} />
            <span className="case-link__text">
              <span className="case-link__title">{c.title}</span>
              <span className="case-link__meta">Updated {formatRelative(c.updated_at)}</span>
            </span>
          </NavLink>
        ))}
      </nav>
      <Connection backend={backend} casesFailed={failed && backend.state === "online"} onRecheck={onRecheck} />
    </aside>
  );
}

export function Shell({ children }: { children: ReactNode }) {
  const [theme, toggleTheme] = useTheme();
  const [backend, recheck] = useBackend();
  const [sidebar, setSidebar] = useState(() => window.innerWidth >= 900);
  const searchRef = useRef<HTMLInputElement>(null);
  const location = useLocation();
  const navigate = useNavigate();

  // On a narrow screen the sidebar is a drawer: close it after choosing a page.
  useEffect(() => {
    if (window.innerWidth < 900) setSidebar(false);
  }, [location.pathname]);

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (!(event.ctrlKey || event.metaKey)) return;
      const key = event.key.toLowerCase();
      if (key === "b") {
        event.preventDefault();
        setSidebar((open) => !open);
      } else if (key === "k") {
        event.preventDefault();
        setSidebar(true);
        setTimeout(() => searchRef.current?.focus(), 0);
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <div className={sidebar ? "console" : "console console--collapsed"}>
      <nav className="rail" aria-label="Main">
        <Link to="/" className="rail__logo" aria-label="Korpus overview">
          <img src="/korpus.png" alt="" width={36} height={36} />
        </Link>
        <NavLink to="/" end className="rail__btn" aria-label="Overview" title="Overview">
          <Icon name="home" />
        </NavLink>
        <button type="button" className="rail__btn rail__btn--accent" aria-label="New case" title="New case" onClick={() => navigate("/?new=1")}>
          <Icon name="plus" />
        </button>
        <NavLink to="/system" className="rail__btn" aria-label="System status" title="System status">
          <Icon name="pulse" />
        </NavLink>
        <span className="rail__spacer" />
        <button
          type="button"
          className="rail__btn"
          aria-label={sidebar ? "Hide case list" : "Show case list"}
          aria-pressed={sidebar}
          title="Case list (Ctrl+B)"
          onClick={() => setSidebar((open) => !open)}
        >
          <Icon name="panel" />
        </button>
        <button
          type="button"
          className="rail__btn"
          aria-label={theme === "dark" ? "Use light theme" : "Use dark theme"}
          title={theme === "dark" ? "Light theme" : "Dark theme"}
          onClick={toggleTheme}
        >
          <Icon name={theme === "dark" ? "sun" : "moon"} />
        </button>
        <Link
          to="/system"
          className={`rail__status rail__status--${backend.state}`}
          aria-label={`Backend ${backend.state}`}
          title={backend.state === "online" ? "Backend online" : backend.state === "offline" ? "Backend unreachable" : "Checking…"}
        />
      </nav>
      {sidebar && <CaseSidebar searchRef={searchRef} backend={backend} onRecheck={recheck} />}
      {sidebar && <button type="button" className="scrim" aria-label="Close case list" onClick={() => setSidebar(false)} />}
      <main className="workspace">{children}</main>
    </div>
  );
}
