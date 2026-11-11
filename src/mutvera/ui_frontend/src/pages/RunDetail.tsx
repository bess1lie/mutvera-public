import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { ArrowLeft, Ban, RefreshCw, Search, ShieldCheck, X } from 'lucide-react';
import { runsApi } from '@/lib/api';
import type { Run, RunOutcome } from '@/lib/types';
import { fmtDuration, fmtScore, scoreTone, shortRunId, sumOutcomeDuration } from '@/lib/format';
import { useUiSettings } from '@/lib/settings';
import { usePolling } from '@/lib/polling';
import { useI18n } from '@/lib/i18n';
import { PageHeader } from '@/components/PageHeader';
import { Card, CardBody, CardHeader } from '@/components/Card';
import { Button } from '@/components/Button';
import { Metric } from '@/components/Metric';
import { DataTable, type Column } from '@/components/DataTable';
import { OutcomeKindBadge, RunStatusBadge, BooleanBadge } from '@/components/StatusBadge';
import { ErrorState, LoadingState } from '@/components/States';
import { Tabs, TabPanel } from '@/components/Tabs';
import { OutcomeDetail } from '@/components/OutcomeDetail';
import { ConfirmDialog } from '@/components/ConfirmDialog';

type TabId = 'all' | 'survived' | 'killed' | 'other';

const OTHER_KINDS = new Set(['INVALID', 'AMBIGUOUS', 'TIMEOUT', 'ERROR']);

export function RunDetail() {
  const { runId } = useParams<{ runId: string }>();
  const navigate = useNavigate();
  const { t, locale } = useI18n();
  const [settings] = useUiSettings();

  const [run, setRun] = useState<Run | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [tab, setTab] = useState<TabId>('survived');
  const [query, setQuery] = useState('');
  const [selected, setSelected] = useState(0);
  const [cancelDialogOpen, setCancelDialogOpen] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const cancellingRef = useRef(false);

  const load = useCallback(async () => {
    if (!runId) return;
    try {
      setError(null);
      const data = await runsApi.get(runId);
      setRun(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load the run');
    } finally {
      setLoading(false);
    }
  }, [runId]);

  useEffect(() => {
    setLoading(true);
    void load();
  }, [load]);

  const requestCancel = useCallback(async () => {
    if (!runId) return;
    if (cancellingRef.current) return; // duplicate-click protection
    cancellingRef.current = true;
    setCancelling(true);
    try {
      const updated = await runsApi.cancel(runId);
      setRun(updated);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to cancel the run');
    } finally {
      cancellingRef.current = false;
      setCancelling(false);
      setCancelDialogOpen(false);
    }
  }, [runId]);

  const isActive = run?.status === 'running' || run?.status === 'cancelling';
  usePolling(settings.autoRefresh && isActive, Math.min(settings.pollIntervalSeconds, 5), load);

  const isCompleted = run?.status === 'completed' && run.results != null;
  const results = isCompleted ? run.results : null;

  const outcomes: RunOutcome[] = useMemo(() => results?.outcomes ?? [], [results]);

  const counts = useMemo(() => {
    const killed = outcomes.filter((o) => o.kind === 'KILLED').length;
    const survived = outcomes.filter((o) => o.kind === 'SURVIVED').length;
    const other = outcomes.filter((o) => OTHER_KINDS.has(o.kind)).length;
    const control = outcomes.filter((o) => o.kind.startsWith('CONTROL_')).length;
    return { killed, survived, other, control };
  }, [outcomes]);

  const survivedTabMeaningless = counts.survived === 0;
  useEffect(() => {
    if (survivedTabMeaningless && tab === 'survived') setTab('all');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [survivedTabMeaningless]);

  const tabRows = useMemo(() => {
    const byTab = outcomes.filter((o) => {
      if (tab === 'survived') return o.kind === 'SURVIVED';
      if (tab === 'killed') return o.kind === 'KILLED';
      if (tab === 'other') return OTHER_KINDS.has(o.kind) || o.kind.startsWith('CONTROL_');
      return true;
    });
    const q = query.trim().toLowerCase();
    if (!q) return byTab;
    return byTab.filter((o) =>
      [o.operator_id, o.file, o.function, o.role, o.kind].join(' ').toLowerCase().includes(q),
    );
  }, [outcomes, tab, query]);

  const clampedSelected = tabRows.length === 0 ? 0 : Math.min(selected, tabRows.length - 1);
  const selectedOutcome = tabRows[clampedSelected] ?? null;
  useEffect(() => {
    setSelected(0);
  }, [tab, query]);

  const outcomeColumns = useMemo<Column<{ outcome: RunOutcome; index: number }>[]>(
    () => [
      {
        key: 'operator',
        header: t('runDetail.colOperator'),
        sortValue: ({ outcome }) => outcome.operator_id,
        render: ({ outcome }) => <span className="mono small">{outcome.operator_id}</span>,
      },
      {
        key: 'location',
        header: t('runDetail.colLocation'),
        sortValue: ({ outcome }) => outcome.file,
        render: ({ outcome }) => (
          <span className="cell-path" title={`${outcome.file}:${outcome.line}`}>
            {outcome.file}:{outcome.line}
          </span>
        ),
      },
      {
        key: 'function',
        header: t('runDetail.colFunction'),
        sortValue: ({ outcome }) => outcome.function,
        render: ({ outcome }) => <span className="mono small">{outcome.function}</span>,
      },
      {
        key: 'kind',
        header: t('runDetail.colKind'),
        sortValue: ({ outcome }) => outcome.kind,
        render: ({ outcome }) => <OutcomeKindBadge kind={outcome.kind} />,
      },
      {
        key: 'failing_tests',
        header: t('runDetail.colFailing'),
        align: 'right',
        sortValue: ({ outcome }) => outcome.failing_tests.length,
        render: ({ outcome }) => (
          <span title={outcome.failing_tests.slice(0, 8).join('\n') || '—'}>{outcome.failing_tests.length}</span>
        ),
      },
      {
        key: 'duration',
        header: t('runDetail.colTime'),
        align: 'right',
        sortValue: ({ outcome }) => outcome.duration_seconds ?? 0,
        render: ({ outcome }) => fmtDuration(outcome.duration_seconds),
      },
    ],
    [t],
  );

  if (loading) return <LoadingState label={t('common.loadingRun')} />;
  if (error) {
    const notFound = /404|not found/i.test(error);
    return (
      <ErrorState
        title={notFound ? t('runDetail.notFound') : t('runDetail.loadError')}
        desc={notFound ? t('runDetail.notFoundSession') : error}
        onRetry={notFound ? undefined : () => void load()}
      />
    );
  }
  if (!run) {
    return <ErrorState title={t('runDetail.notFound')} desc={t('runDetail.notFoundSession')} onRetry={() => void load()} />;
  }

  const killedShare = results && results.real_applicable > 0 ? (results.real_killed / results.real_applicable) * 100 : null;
  const excluded = results ? results.invalid + results.ambiguous + results.timeout + results.error : 0;
  const totalTime = sumOutcomeDuration(outcomes);

  return (
    <>
      <PageHeader
        title={`${t('runDetail.runTitle')} ${shortRunId(run.id)}`}
        sub={
          <span className="mono" style={{ overflowWrap: 'anywhere' }}>
            {run.project_path}
          </span>
        }
        actions={
          <>
            {run.status === 'running' ? (
              <Button
                variant="danger"
                size="sm"
                icon={<Ban size={14} />}
                loading={cancelling}
                onClick={() => setCancelDialogOpen(true)}
              >
                {t('runDetail.cancelButton')}
              </Button>
            ) : null}
            <Button variant="ghost" size="sm" icon={<ArrowLeft size={14} />} onClick={() => navigate('/runs')}>
              {t('runDetail.allRuns')}
            </Button>
            <Button variant="ghost" size="sm" icon={<RefreshCw size={14} />} onClick={() => void load()}>
              {t('runDetail.refresh')}
            </Button>
          </>
        }
      />

      {run.status === 'running' ? (
        <Card style={{ marginBottom: 14 }}>
          <CardBody>
            <div className="row-between" style={{ marginBottom: 10 }}>
              <div className="row">
                <RunStatusBadge status="running" />
                <span className="muted small">{t('runDetail.runningNotice')}</span>
              </div>
              <span className="mono small faint">{run.progress}%</span>
            </div>
            <div
              className="progress"
              role="progressbar"
              aria-valuenow={run.progress}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-label={t('runs.colProgress')}
            >
              <span style={{ width: `${run.progress}%` }} />
            </div>
          </CardBody>
        </Card>
      ) : null}

      {run.status === 'cancelling' ? (
        <Card style={{ marginBottom: 14 }} aria-live="polite">
          <CardBody>
            <div className="row-between" style={{ marginBottom: 10 }}>
              <div className="row">
                <RunStatusBadge status="cancelling" />
                <span className="muted small">{t('runDetail.cancellingNotice')}</span>
              </div>
            </div>
          </CardBody>
        </Card>
      ) : null}

      {run.status === 'cancelled' ? (
        <Card style={{ marginBottom: 14 }}>
          <CardBody>
            <div className="row" style={{ marginBottom: 8 }}>
              <RunStatusBadge status="cancelled" />
              <span className="small" style={{ color: 'var(--warning)' }}>{t('runDetail.cancelledTitle')}</span>
            </div>
            <div className="notice notice-warn" style={{ marginBottom: 10 }}>
              <span className="notice-icon"><X size={14} /></span>
              <span style={{ overflowWrap: 'anywhere' }}>{t('runDetail.cancelledNote')}</span>
            </div>
            <ul className="list-plain small muted">
              <li>· {t('runDetail.cancelledHint')}</li>
            </ul>
          </CardBody>
        </Card>
      ) : null}

      {run.status === 'failed' ? (
        <Card style={{ marginBottom: 14 }}>
          <CardBody>
            <div className="row" style={{ marginBottom: 8 }}>
              <RunStatusBadge status="failed" />
              <span className="small" style={{ color: 'var(--danger)' }}>{t('runDetail.failedTitle')}</span>
            </div>
            <div className="notice notice-warn" style={{ marginBottom: 10 }}>
              <span className="notice-icon"><X size={14} /></span>
              <span className="mono" style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>
                {run.error ?? t('runDetail.failedNote')}
              </span>
            </div>
            <ul className="list-plain small muted">
              <li>· {t('runDetail.failureBaselineHint')}</li>
              <li>· {t('runDetail.failureScopeHint')}</li>
              <li>· {t('runDetail.failureEngineHint')}</li>
            </ul>
          </CardBody>
        </Card>
      ) : null}

      {run.status === 'interrupted' ? (
        <Card style={{ marginBottom: 14 }}>
          <CardBody>
            <div className="row" style={{ marginBottom: 8 }}>
              <RunStatusBadge status="interrupted" />
              <span className="small" style={{ color: 'var(--warning)' }}>{t('runDetail.interruptedTitle')}</span>
            </div>
            <div className="notice notice-warn" style={{ marginBottom: 10 }}>
              <span className="notice-icon"><X size={14} /></span>
              <span style={{ overflowWrap: 'anywhere' }}>{run.error ?? t('runDetail.interruptedNote')}</span>
            </div>
            <ul className="list-plain small muted">
              <li>· {t('runDetail.interruptedHint')}</li>
            </ul>
          </CardBody>
        </Card>
      ) : null}

      {isCompleted && results ? (
        <>
          {/* Meta strip — scalar facts from the engine */}
          <div className="meta-strip" aria-label={t('runDetail.mutantsTitle')}>
            <span className="meta-item">
              {t('runDetail.baselineLabel')}{' '}
              <span
                className="mono"
                style={{ color: results.baseline_status.toUpperCase() === 'PASS' ? 'var(--success)' : 'var(--warning)' }}
              >
                {results.baseline_status}
              </span>
              <span className="faint">· {t('runDetail.baselineCases', { n: results.baseline_cases })}</span>
            </span>
            <span className="meta-sep" aria-hidden="true" />
            <span className="meta-item">
              {t('runDetail.candidatesLabel')} <span className="mono">{results.total_candidates}</span>
            </span>
            <span className="meta-sep" aria-hidden="true" />
            <span className="meta-item">
              {t('runDetail.controlLabel')} <span className="mono">{results.control_status || '—'}</span>
            </span>
            <span className="meta-sep" aria-hidden="true" />
            <span className="meta-item">
              <BooleanBadge value={results.completeness} trueKey="status.complete" falseKey="status.incomplete" />
            </span>
            <span className="meta-sep" aria-hidden="true" />
            <span className="meta-item">
              <BooleanBadge value={results.original_unchanged} trueKey="status.treeUnchanged" falseKey="status.treeChanged" />
            </span>
            <span className="meta-sep" aria-hidden="true" />
            <span className="meta-item">
              {t('runDetail.sumTime')} <span className="mono">{fmtDuration(totalTime)}</span>
            </span>
          </div>

          {/* Score + headline counts */}
          <div className="metrics-grid metrics-5" style={{ marginBottom: 14 }}>
            <Metric
              label={t('runDetail.scoreLabel')}
              icon={<ShieldCheck size={12} aria-hidden="true" />}
              value={fmtScore(results.mutation_score) ?? '—'}
              tone={scoreTone(results.mutation_score) === 'good' ? 'good' : scoreTone(results.mutation_score) === 'warn' ? 'warn' : scoreTone(results.mutation_score) === 'bad' ? 'bad' : 'default'}
              sub={t('runDetail.scoreSub')}
              tooltip={t('runDetail.scoreTooltip')}
            />
            <Metric label={t('runDetail.applicableLabel')} value={results.real_applicable} sub={t('runDetail.applicableSub')} />
            <Metric
              label={t('runDetail.killedLabel')}
              value={results.real_killed}
              tone="good"
              sub={t('runDetail.killedSub')}
              onClick={() => setTab('killed')}
              tooltip={t('runDetail.killedTooltip')}
            />
            <Metric
              label={t('runDetail.survivedLabel')}
              value={results.real_survived}
              tone={results.real_survived > 0 ? 'bad' : 'default'}
              sub={t('runDetail.survivedSub')}
              onClick={() => setTab('survived')}
              tooltip={t('runDetail.survivedTooltip')}
            />
            <Metric
              label={t('runDetail.excludedLabel')}
              value={excluded}
              tone={excluded > 0 ? 'warn' : 'default'}
              sub={t('runDetail.excludedSub')}
              onClick={() => setTab('other')}
              tooltip={t('runDetail.excludedTooltip')}
            />
          </div>

          {/* Kill/survive distribution — real counts only */}
          {results.real_applicable > 0 ? (
            <div style={{ marginBottom: 16, maxWidth: 520 }}>
              <div className="row-between small" style={{ marginBottom: 5 }}>
                <span className="faint">{t('runDetail.killedVsSurvived')}</span>
                <span className="mono muted">{t('runDetail.killedPercent', { n: killedShare != null ? killedShare.toFixed(1).replace('.', locale === 'ru' ? ',' : '.') : '—' })}</span>
              </div>
              <div
                className="split-bar"
                role="img"
                aria-label={`${results.real_killed} / ${results.real_survived} / ${results.real_applicable}`}
              >
                <div className="killed" style={{ width: `${(results.real_killed / results.real_applicable) * 100}%` }} />
                <div className="survived" style={{ width: `${(results.real_survived / results.real_applicable) * 100}%` }} />
              </div>
              <div className="split-legend">
                <span><i className="legend-killed" />{t('runDetail.killedLegend', { n: results.real_killed })}</span>
                <span><i className="legend-survived" />{t('runDetail.survivedLegend', { n: results.real_survived })}</span>
                <span className="faint">{t('runDetail.controlNote')}</span>
              </div>
            </div>
          ) : null}

          {/* Outcomes: stats → table → detail */}
          <Card>
            <CardHeader title={t('runDetail.mutantsTitle')} sub={t('runDetail.mutantsSub')} />
            <CardBody flush>
              <Tabs
                ariaLabel={t('runDetail.mutantsTitle')}
                items={[
                  { id: 'all', label: t('runDetail.tabAll'), count: outcomes.length },
                  { id: 'survived', label: t('runDetail.tabSurvived'), count: counts.survived },
                  { id: 'killed', label: t('runDetail.tabKilled'), count: counts.killed },
                  { id: 'other', label: t('runDetail.tabOther'), count: counts.other + counts.control },
                ]}
                active={tab}
                onChange={(id) => setTab(id as TabId)}
              />
              <TabPanel id={tab} active={tab}>
                <div className="filter-bar" style={{ borderTop: 'none' }}>
                  <div className="search-box" role="search" style={{ flex: 1, minWidth: 160 }}>
                    <Search size={14} aria-hidden="true" />
                    <input
                      className="input search-input"
                      placeholder={t('runDetail.filterPlaceholder')}
                      value={query}
                      onChange={(event) => setQuery(event.target.value)}
                      aria-label={t('runDetail.filterAria')}
                    />
                    {query ? (
                      <button className="icon-btn search-clear" onClick={() => setQuery('')} aria-label={t('common.clearFilter')}>
                        <X size={13} />
                      </button>
                    ) : null}
                  </div>
                  <span className="cell-sub">{t('runDetail.shown', { n: tabRows.length })}</span>
                </div>

                {tabRows.length === 0 ? (
                  <div className="card-body small muted">
                    {query ? t('runDetail.noMatchInGroup', { q: query }) : t('runDetail.emptyGroup')}
                  </div>
                ) : (
                  <div className="master-detail" style={{ padding: 12 }}>
                    <div className="outcomes-table">
                      <DataTable
                        columns={outcomeColumns}
                        rows={tabRows.map((outcome, index) => ({ outcome, index }))}
                        rowId={({ index }) => String(index)}
                        selectedId={selectedOutcome ? String(clampedSelected) : null}
                        onRowClick={({ index }) => setSelected(index)}
                      />
                    </div>
                    <div className="detail-panel" aria-label={t('runDetail.mutantsTitle')}>
                      {selectedOutcome ? (
                        <Card>
                          <CardHeader
                            title={selectedOutcome.operator_id}
                            sub={selectedOutcome.kind.startsWith('CONTROL_') ? t('runDetail.controlBadge') : undefined}
                          />
                          <CardBody>
                            <OutcomeDetail outcome={selectedOutcome} />
                          </CardBody>
                        </Card>
                      ) : null}
                    </div>
                  </div>
                )}
              </TabPanel>
            </CardBody>
          </Card>
        </>
      ) : null}

      <ConfirmDialog
        open={cancelDialogOpen}
        title={t('runDetail.cancelButton')}
        body={t('runDetail.cancelConfirm')}
        confirmLabel={t('runDetail.cancelButton')}
        danger
        onConfirm={() => void requestCancel()}
        onCancel={() => setCancelDialogOpen(false)}
      />
    </>
  );
}
