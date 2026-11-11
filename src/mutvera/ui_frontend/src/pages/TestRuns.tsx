import { FormEvent, useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { FlaskConical, Play, RefreshCw, Search, X } from 'lucide-react';
import { ApiError, runsApi } from '@/lib/api';
import type { Run, RunStatus } from '@/lib/types';
import { baseName, fmtDuration, fmtScore, shortRunId } from '@/lib/format';
import { useUiSettings } from '@/lib/settings';
import { usePolling } from '@/lib/polling';
import { useToast } from '@/lib/toast';
import { useI18n } from '@/lib/i18n';
import { PageHeader } from '@/components/PageHeader';
import { Card, CardBody, CardHeader } from '@/components/Card';
import { Button } from '@/components/Button';
import { Field } from '@/components/Field';
import { RunStatusBadge } from '@/components/StatusBadge';
import { EmptyState, ErrorState, LoadingState } from '@/components/States';

type StatusFilter = 'all' | RunStatus;

export function TestRuns() {
  const navigate = useNavigate();
  const { toast } = useToast();
  const { t } = useI18n();
  const [searchParams] = useSearchParams();
  const [settings] = useUiSettings();

  const [runs, setRuns] = useState<Run[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [query, setQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all');

  const [scopeFile, setScopeFile] = useState('');
  const [projectPath, setProjectPath] = useState(() => searchParams.get('project') ?? '');
  const [tests, setTests] = useState('');
  const [formError, setFormError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);

  const load = useCallback(async () => {
    try {
      const data = await runsApi.list();
      setRuns([...data].reverse());
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load runs');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const anyRunActive = runs.some((run) => run.status === 'running' || run.status === 'cancelling');
  usePolling(settings.autoRefresh && anyRunActive, settings.pollIntervalSeconds, load);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return runs.filter((run) => {
      if (statusFilter !== 'all' && run.status !== statusFilter) return false;
      if (!q) return true;
      return (
        run.id.toLowerCase().includes(q) ||
        run.project_path.toLowerCase().includes(q) ||
        baseName(run.project_path).toLowerCase().includes(q)
      );
    });
  }, [runs, query, statusFilter]);

  const statusCounts = useMemo(
    () => ({
      all: runs.length,
      running: runs.filter((r) => r.status === 'running').length,
      completed: runs.filter((r) => r.status === 'completed').length,
      failed: runs.filter((r) => r.status === 'failed').length,
      interrupted: runs.filter((r) => r.status === 'interrupted').length,
      cancelling: runs.filter((r) => r.status === 'cancelling').length,
      cancelled: runs.filter((r) => r.status === 'cancelled').length,
    }),
    [runs],
  );

  const startCampaign = async (event: FormEvent) => {
    event.preventDefault();
    const scope = scopeFile.trim();
    if (!scope) {
      setFormError(t('runs.scopeFileRequired'));
      return;
    }
    const testList = tests
      .split(',')
      .map((entry) => entry.trim())
      .filter(Boolean);
    setStarting(true);
    setFormError(null);
    try {
      const run = await runsApi.start({
        project_path: projectPath.trim(),
        tests: testList,
        scope_file: scope,
      });
      toast(t('runs.startedToast', { id: shortRunId(run.id) }), 'ok');
      setTests('');
      await load();
    } catch (err) {
      const message = err instanceof ApiError ? err.detail : err instanceof Error ? err.message : t('runs.startError');
      setFormError(message);
    } finally {
      setStarting(false);
    }
  };

  const statusLabel = (value: StatusFilter): string => {
    if (value === 'all') return t('runs.allStatuses');
    if (value === 'completed') return t('runs.completedCount');
    if (value === 'running') return t('runs.runningCount');
    if (value === 'interrupted') return t('runs.interruptedCount');
    if (value === 'cancelling') return t('runs.cancellingCount');
    if (value === 'cancelled') return t('runs.cancelledCount');
    return t('runs.failedCount');
  };

  return (
    <>
      <PageHeader
        title={t('runs.title')}
        sub={t('runs.subtitle')}
        actions={
          <Button variant="ghost" size="sm" icon={<RefreshCw size={14} />} onClick={() => void load()}>
            {t('runs.refresh')}
          </Button>
        }
      />

      {/* Start campaign */}
      <Card style={{ marginBottom: 14 }}>
        <CardHeader title={t('runs.startTitle')} sub={t('runs.startSub')} />
        <CardBody>
          <form onSubmit={startCampaign} className="form-row" noValidate>
            <div className="form-3col">
              <Field
                label={t('runs.scopeFileLabel')}
                htmlFor="scope-file"
                required
                error={formError}
                hint={t('runs.scopeFileHint')}
              >
                <input
                  id="scope-file"
                  className="input mono"
                  placeholder={t('runs.scopeFilePlaceholder')}
                  value={scopeFile}
                  onChange={(event) => {
                    setScopeFile(event.target.value);
                    setFormError(null);
                  }}
                  autoComplete="off"
                  spellCheck={false}
                  aria-invalid={formError ? true : undefined}
                />
              </Field>
              <Field label={t('runs.projectPathLabel')} htmlFor="project-path" hint={t('runs.projectPathHint')}>
                <input
                  id="project-path"
                  className="input mono"
                  placeholder={t('runs.projectPathPlaceholder')}
                  value={projectPath}
                  onChange={(event) => setProjectPath(event.target.value)}
                  autoComplete="off"
                  spellCheck={false}
                />
              </Field>
              <Field label={t('runs.testPathsLabel')} htmlFor="test-paths" hint={t('runs.testPathsHint')}>
                <input
                  id="test-paths"
                  className="input mono"
                  placeholder={t('runs.testPathsPlaceholder')}
                  value={tests}
                  onChange={(event) => setTests(event.target.value)}
                  autoComplete="off"
                  spellCheck={false}
                />
              </Field>
            </div>
            <div className="row-between wrap">
              <p className="form-note" style={{ margin: 0, maxWidth: 560 }}>
                <FlaskConical size={12} aria-hidden="true" style={{ flex: '0 0 auto', marginTop: 2 }} />
                <span>{t('runs.baselineNote')}</span>
              </p>
              <Button
                type="submit"
                variant="primary"
                icon={starting ? undefined : <Play size={14} />}
                loading={starting}
              >
                {starting ? t('runs.starting') : t('runs.start')}
              </Button>
            </div>
          </form>
        </CardBody>
      </Card>

      {/* Runs table */}
      {loading ? (
        <LoadingState label={t('common.loadingRuns')} />
      ) : error ? (
        <ErrorState title={t('runs.loadError')} desc={error} onRetry={() => void load()} />
      ) : runs.length === 0 ? (
        <EmptyState
          icon={<FlaskConical size={26} strokeWidth={1.5} />}
          title={t('runs.emptyTitle')}
          desc={t('runs.emptyDesc')}
        />
      ) : (
        <Card>
          <CardBody flush>
            <div className="filter-bar">
              <div className="search-box" role="search" style={{ flex: 1, minWidth: 180 }}>
                <Search size={14} aria-hidden="true" />
                <input
                  className="input search-input"
                  placeholder={t('runs.filterPlaceholder')}
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  aria-label={t('runs.filterAria')}
                />
                {query ? (
                  <button className="icon-btn search-clear" onClick={() => setQuery('')} aria-label={t('common.clearFilter')}>
                    <X size={13} />
                  </button>
                ) : null}
              </div>
              <div className="segmented" role="group" aria-label={t('runs.statusFilterAria')}>
                {(['all', 'running', 'completed', 'failed', 'interrupted', 'cancelled'] as StatusFilter[]).map((value) => (
                  <button
                    key={value}
                    className={`segment${statusFilter === value ? ' active' : ''}`}
                    aria-pressed={statusFilter === value}
                    onClick={() => setStatusFilter(value)}
                  >
                    {statusLabel(value)}
                    <span className="segment-count">{statusCounts[value]}</span>
                  </button>
                ))}
              </div>
            </div>

            {filtered.length === 0 ? (
              <div className="card-body small muted">{t('runs.noMatch')}</div>
            ) : (
              <div className="table-wrap">
                <table className="data">
                  <thead>
                    <tr>
                      <th scope="col">{t('runs.colRun')}</th>
                      <th scope="col">{t('runs.colStatus')}</th>
                      <th scope="col" style={{ width: 150 }}>{t('runs.colProgress')}</th>
                      <th scope="col">{t('runs.colScore')}</th>
                      <th scope="col" className="num">{t('runs.colApplicable')}</th>
                      <th scope="col" className="num">{t('runs.colKilledSurvived')}</th>
                      <th scope="col" className="num">{t('runs.colTotalTime')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {filtered.map((run) => (
                      <tr
                        key={run.id}
                        className="clickable"
                        tabIndex={0}
                        onClick={() => navigate(`/runs/${run.id}`)}
                        onKeyDown={(event) => {
                          if (event.key === 'Enter' || event.key === ' ') {
                            event.preventDefault();
                            navigate(`/runs/${run.id}`);
                          }
                        }}
                      >
                        <td>
                          <span className="mono">{shortRunId(run.id)}</span>
                          <div className="cell-sub" title={run.project_path}>
                            {shortPathLabel(run.project_path)}
                          </div>
                        </td>
                        <td>
                          <RunStatusBadge status={run.status} />
                          {run.status === 'failed' && run.error ? (
                            <div className="cell-sub" style={{ color: 'var(--danger)', maxWidth: 240 }} title={run.error}>
                              {run.error.length > 80 ? `${run.error.slice(0, 80)}…` : run.error}
                            </div>
                          ) : null}
                        </td>
                        <td>
                          {run.status === 'running' ? (
                            <div className="row" style={{ gap: 8 }}>
                              <div className="progress" style={{ flex: 1 }} aria-hidden="true">
                                <span style={{ width: `${run.progress}%` }} />
                              </div>
                              <span className="cell-sub mono">{run.progress}%</span>
                            </div>
                          ) : (
                            <span className="cell-sub">—</span>
                          )}
                        </td>
                        <td className="mono">{fmtScore(run.results?.mutation_score ?? null) ?? '—'}</td>
                        <td className="num">{run.results?.real_applicable ?? '—'}</td>
                        <td className="num">
                          {run.results ? `${run.results.real_killed} / ${run.results.real_survived}` : '—'}
                        </td>
                        <td className="num">
                          {fmtDuration(run.duration_seconds_total)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <div style={{ padding: '8px 12px', borderTop: '1px solid var(--border)' }}>
              <span className="cell-sub">
                {t('runs.footerNote', { shown: filtered.length, total: runs.length })}
                <Link className="link" to="/settings">
                  {t('runs.autoRefreshLink')}
                </Link>{' '}
                {settings.autoRefresh
                  ? t('runs.autoRefreshOn', { n: settings.pollIntervalSeconds })
                  : t('runs.autoRefreshOff')}
              </span>
            </div>
          </CardBody>
        </Card>
      )}
    </>
  );
}

function shortPathLabel(path: string): string {
  const parts = path.replace(/\/+$/, '').split('/');
  return parts.slice(-2).join('/');
}
