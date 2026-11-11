/**
 * Wire types for the Mutvera local backend.
 * Mirrors src/mutvera/api/*.py exactly — do not add fields the API does not send.
 */

export type ProjectInfo = {
  name: string;
  path: string;
  scope_valid: boolean;
  roles: Record<string, string>;
  timeout_seconds: number;
  max_copy_mb: number;
  project_id: string | null;
};

export type OutcomeKind =
  | 'KILLED'
  | 'SURVIVED'
  | 'INVALID'
  | 'AMBIGUOUS'
  | 'TIMEOUT'
  | 'ERROR'
  | 'CONTROL_SURVIVED'
  | 'CONTROL_KILLED';

export type RunOutcome = {
  operator_id: string;
  role: string;
  file: string;
  function: string;
  kind: OutcomeKind | string;
  failing_tests: string[];
  duration_seconds: number;
  error_type?: string | null;
  note?: string;
  unified_diff?: string;
  line: number;
};

export type RunResults = {
  baseline_status: string;
  baseline_cases: number;
  total_candidates: number;
  real_applicable: number;
  real_killed: number;
  real_survived: number;
  invalid: number;
  ambiguous: number;
  timeout: number;
  error: number;
  /** Decimal serialized as string, e.g. "87.50"; null when undefined. */
  mutation_score: string | null;
  completeness: boolean;
  control_status: string;
  original_unchanged: boolean;
  /** Omitted on list responses (headline metrics only); present on detail. */
  outcomes?: RunOutcome[];
};

export type RunStatus = 'running' | 'completed' | 'failed' | 'interrupted' | 'cancelling' | 'cancelled';

export type Run = {
  id: string;
  project_path: string;
  status: RunStatus;
  progress: number;
  error: string | null;
  results: RunResults | null;
  created_at?: string | null;
  finished_at?: string | null;
  /** Sum of outcome durations, computed server-side from the database. */
  duration_seconds_total?: number | null;
};

export type Health = { status: string; version: string; tool: string };

export type ReportEntry = { report_id: string; path: string; type: string };

export type TriageResult = { finding_id: string; status: string; comment: string };
