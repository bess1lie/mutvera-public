/**
 * Cached loader for per-run outcomes.
 *
 * The runs LIST endpoint returns headline metrics only; full outcomes are
 * fetched per run through GET /api/runs/{id}/outcomes. This module caches
 * responses by run id (outcomes are immutable once a run completes) and
 * deduplicates concurrent requests so pages never issue duplicate calls
 * during polling or initial load.
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import { runsApi } from './api';
import type { Run, RunOutcome } from './types';

const cache = new Map<string, RunOutcome[]>();
const inflight = new Map<string, Promise<RunOutcome[]>>();
const failed = new Set<string>();

export function getRunOutcomesCached(runId: string): Promise<RunOutcome[]> {
  const hit = cache.get(runId);
  if (hit) return Promise.resolve(hit);
  const pending = inflight.get(runId);
  if (pending) return pending;
  const request = runsApi
    .getOutcomes(runId)
    .then((outcomes) => {
      const list = outcomes ?? [];
      cache.set(runId, list);
      failed.delete(runId);
      return list;
    })
    .catch(() => {
      failed.add(runId);
      return [] as RunOutcome[];
    })
    .finally(() => {
      inflight.delete(runId);
    });
  inflight.set(runId, request);
  return request;
}

/** Outcome fetch has not been completed successfully yet for this run. */
export function outcomeMissing(runId: string): boolean {
  return !cache.has(runId) || failed.has(runId);
}

/** Test hook: drop cached outcomes (playwright / devtools). Not for prod use. */
export function _clearOutcomesCacheForTests(): void {
  cache.clear();
  inflight.clear();
}

export function useCompletedRunOutcomes(runs: Run[] | null): {
  outcomesByRun: Map<string, RunOutcome[]>;
  loading: boolean;
} {
  const completed = useMemo(() => (runs ?? []).filter((run) => run.status === 'completed'), [runs]);
  const key = useMemo(() => completed.map((run) => run.id).join(','), [completed]);
  const [outcomesByRun, setOutcomesByRun] = useState<Map<string, RunOutcome[]>>(() => new Map());
  const [loading, setLoading] = useState(false);
  const loadedKey = useRef<string>('');

  useEffect(() => {
    if (key === loadedKey.current) return;
    loadedKey.current = key;

    const missing = completed.filter((run) => outcomeMissing(run.id));
    if (missing.length === 0) {
      const next = new Map<string, RunOutcome[]>();
      for (const run of completed) next.set(run.id, cache.get(run.id) ?? []);
      setOutcomesByRun(next);
      return;
    }

    let cancelled = false;
    setLoading(true);
    Promise.allSettled(missing.map((run) => getRunOutcomesCached(run.id))).then(() => {
      if (cancelled) return;
      const next = new Map<string, RunOutcome[]>();
      for (const run of completed) next.set(run.id, cache.get(run.id) ?? []);
      setOutcomesByRun(next);
      setLoading(false);
    });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  return { outcomesByRun, loading };
}
