/**
 * Typed client for the Mutvera local backend.
 * One rule: only what the backend actually exposes. No mocks, no fake data.
 */

import type {
  Health,
  ProjectInfo,
  ReportEntry,
  Run,
  RunOutcome,
  TriageResult,
} from './types';

export class ApiError extends Error {
  readonly status: number | null;
  readonly detail: string;

  constructor(detail: string, status: number | null) {
    super(detail);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

const DEFAULT_TIMEOUT_MS = 15_000;
/** Campaign start may take a while to validate the scope; still bounded. */
const START_TIMEOUT_MS = 30_000;

function extractDetail(body: unknown, fallback: string): string {
  if (body && typeof body === 'object') {
    const rec = body as Record<string, unknown>;
    const detail = rec.detail;
    if (typeof detail === 'string' && detail.trim()) return detail;
    if (Array.isArray(detail)) {
      // FastAPI validation errors: [{loc, msg, type}, ...]
      const msgs = detail
        .map((item) => {
          if (item && typeof item === 'object' && 'msg' in item) {
            return String((item as { msg: unknown }).msg);
          }
          return String(item);
        })
        .filter(Boolean);
      if (msgs.length) return msgs.join('; ');
    }
    if (typeof rec.error === 'string' && rec.error.trim()) return rec.error;
  }
  return fallback;
}

async function request<T>(
  path: string,
  init: RequestInit = {},
  timeoutMs = DEFAULT_TIMEOUT_MS,
): Promise<T> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  let res: Response;
  try {
    res = await fetch(path, {
      ...init,
      signal: controller.signal,
      headers: init.body ? { 'Content-Type': 'application/json', ...init.headers } : init.headers,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      throw new ApiError(`Request timed out after ${Math.round(timeoutMs / 1000)}s: ${path}`, null);
    }
    throw new ApiError(
      'Cannot reach the Mutvera backend. Is `mutvera ui` running on 127.0.0.1:8000?',
      null,
    );
  } finally {
    window.clearTimeout(timer);
  }

  if (res.status === 204) return undefined as T;

  let body: unknown = null;
  const text = await res.text();
  if (text) {
    try {
      body = JSON.parse(text);
    } catch {
      body = text;
    }
  }

  if (!res.ok) {
    throw new ApiError(extractDetail(body, `Request failed (${res.status})`), res.status);
  }
  return body as T;
}

/* ---------- Health ---------- */
export const healthApi = {
  get: () => request<Health>('/health'),
};

/* ---------- Projects ---------- */
export const projectsApi = {
  list: () => request<ProjectInfo[]>('/api/projects'),
  get: (name: string) => request<ProjectInfo>(`/api/projects/${encodeURIComponent(name)}`),
  create: (scopePath: string) =>
    request<ProjectInfo>('/api/projects', {
      method: 'POST',
      body: JSON.stringify({ scope_path: scopePath }),
    }),
  remove: (name: string) =>
    request<{ status: string }>(`/api/projects/${encodeURIComponent(name)}`, {
      method: 'DELETE',
    }),
};

/* ---------- Runs / campaigns ---------- */
export type CampaignStartPayload = {
  project_path: string;
  tests: string[];
  scope_file: string;
};

export const runsApi = {
  list: () => request<Run[]>('/api/runs'),
  get: (runId: string) => request<Run>(`/api/runs/${encodeURIComponent(runId)}`),
  getOutcomes: (runId: string) =>
    request<RunOutcome[]>(`/api/runs/${encodeURIComponent(runId)}/outcomes`),
  cancel: (runId: string) =>
    request<Run>(`/api/runs/${encodeURIComponent(runId)}/cancel`, { method: 'POST' }),
  start: (payload: CampaignStartPayload) =>
    request<Run>(
      '/api/runs',
      { method: 'POST', body: JSON.stringify(payload) },
      START_TIMEOUT_MS,
    ),
};

/* ---------- Findings ---------- */
/**
 * The backend route /api/findings/{finding_id}/triage is a single path segment;
 * percent-encoded slashes are decoded by the framework before routing and break
 * matching. Findings derived from survived mutants carry file paths (with '/'),
 * so the UI passes an opaque URL-safe id. The backend treats it as an opaque
 * string — the contract is unchanged.
 */
export function triageIdFor(findingId: string): string {
  const bytes = new TextEncoder().encode(findingId);
  let binary = '';
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return window.btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

export const findingsApi = {
  /** Backend stub: always returns []. Kept so the UI can state this honestly. */
  list: () => request<unknown[]>('/api/findings/'),
  triage: (findingId: string, status: string, comment: string) =>
    request<TriageResult>(`/api/findings/${triageIdFor(findingId)}/triage`, {
      method: 'POST',
      body: JSON.stringify({ status, comment }),
    }),
};

/* ---------- Reports ---------- */
export const reportsApi = {
  /** Backend keeps an in-memory registry that nothing populates yet; expect []. */
  list: () => request<ReportEntry[]>('/api/reports'),
};
