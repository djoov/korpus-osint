import { apiRequest } from "./client";

export type CaseStatus = "active" | "archived";

export interface Case {
  id: string;
  title: string;
  description: string | null;
  objective: string | null;
  scope: string | null;
  status: CaseStatus;
  created_at: string;
  updated_at: string;
  archived_at: string | null;
}

export interface CaseList {
  items: Case[];
  total: number;
  limit: number;
  offset: number;
}

/** Editable fields. On update, omitted keys stay unchanged and `null` clears a field. */
export interface CaseFields {
  title: string;
  description: string | null;
  objective: string | null;
  scope: string | null;
}

export const TITLE_MAX = 200;
export const TEXT_MAX = 10_000;

export function listCases(
  status: CaseStatus | "all",
  page: { limit?: number; offset?: number } = {},
  signal?: AbortSignal,
): Promise<CaseList> {
  return apiRequest<CaseList>("/cases", { query: { status, ...page }, signal });
}

export function getCase(id: string, signal?: AbortSignal): Promise<Case> {
  return apiRequest<Case>(`/cases/${encodeURIComponent(id)}`, { signal });
}

export function createCase(fields: CaseFields): Promise<Case> {
  return apiRequest<Case>("/cases", { method: "POST", body: fields });
}

export function updateCase(id: string, fields: Partial<CaseFields>): Promise<Case> {
  return apiRequest<Case>(`/cases/${encodeURIComponent(id)}`, { method: "PATCH", body: fields });
}

export function archiveCase(id: string): Promise<Case> {
  return apiRequest<Case>(`/cases/${encodeURIComponent(id)}/archive`, { method: "POST" });
}

export function reopenCase(id: string): Promise<Case> {
  return apiRequest<Case>(`/cases/${encodeURIComponent(id)}/reopen`, { method: "POST" });
}
