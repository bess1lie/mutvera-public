import type { Run, RunOutcome } from './types';

export type SurvivedFinding = {
  /** Stable synthetic id: runId::operator_id::file::line::function */
  id: string;
  runId: string;
  projectPath: string;
  outcome: RunOutcome;
};

export function completedRuns(runs: Run[]): Run[] {
  return runs.filter((run) => run.status === 'completed' && run.results);
}

/**
 * Findings derived from survived mutants across all completed runs in this
 * server session. The backend /api/findings registry is a stub (returns []),
 * so this is the only honest source of finding-like data available to the UI.
 */
export function survivedFindings(
  runs: Run[],
  outcomesByRun: Map<string, RunOutcome[]>,
): SurvivedFinding[] {
  const findings: SurvivedFinding[] = [];
  for (const run of completedRuns(runs)) {
    for (const outcome of outcomesByRun.get(run.id) ?? []) {
      if (outcome.kind !== 'SURVIVED') continue;
      findings.push({
        id: `${run.id}::${outcome.operator_id}::${outcome.file}::${outcome.line}::${outcome.function}`,
        runId: run.id,
        projectPath: run.project_path,
        outcome,
      });
    }
  }
  return findings;
}
