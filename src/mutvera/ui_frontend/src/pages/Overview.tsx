import { useCallback, useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
  CheckCircle2,
  FlaskConical,
  FolderGit2,
  Plus,
  RefreshCw,
  ScanSearch,
  ShieldCheck,
  XCircle,
} from 'lucide-react';
import { healthApi, projectsApi, runsApi } from '@/lib/api';
import type { Health, ProjectInfo, Run } from '@/lib/types';
import { useUiSettings } from '@/lib/settings';
import { usePolling } from '@/lib/polling';
import { useI18n } from '@/lib/i18n';
import { baseName, fmtScore, scoreTone, shortRunId } from '@/lib/format';
import { survivedFindings } from '@/lib/derived';
import { useCompletedRunOutcomes } from '@/lib/runOutcomes';
import { PageHeader } from '@/components/PageHeader';
import { Card, CardBody, CardFooter, CardHeader } from '@/components/Card';
import { Metric } from '@/components/Metric';
import { Button } from '@/components/Button';
import { RunStatusBadge } from '@/components/StatusBadge';
import { EmptyState, ErrorState, LoadingState } from '@/components/States';

export function Overview() {
  const navigate = useNavigate();
  const { t } = useI18n();
  const [settings] = useUiSettings();
  const [health, setHealth] = useState<Health | null>(null);
  const [projects, setProjects] = useState<ProjectInfo[]>([]);
  const [runs, setRuns] = useState<Run[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setError(null);
      const [healthRes, projectsRes, runsRes] = await Promise.all([
        healthApi.get(),
        projectsApi.list(),
        runsApi.list(),
      ]);
      setHealth(healthRes);
      setProjects(projectsRes);
      setRuns([...runsRes].reverse());
    } catch (err) {
      setError(err instanceof Error ? err.message : t('common.loading'));
    } finally {
      setLoading(false);
    }
    // t captured at callback creation; translations update on next render cycle
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const anyRunActive = runs.some((run) => run.status === 'running' || run.status === 'cancelling');
  usePolling(settings.autoRefresh && anyRunActive, settings.pollIntervalSeconds, load);

  const { outcomesByRun } = useCompletedRunOutcomes(loading || error ? null : runs);

  if (loading) return <LoadingState label={t('common.loadingOverview')} />;
  if (error) {
    return (
      <ErrorState
        title={t('overview.loadErrorTitle')}
        desc={error}
        onRetry={() => {
          setLoading(true);
          void load();
        }}
      />
    );
  }

  const completed = runs.filter((run) => run.status === 'completed' && run.results);
  const latest = completed[0] ?? null;
  const latestScore = latest?.results?.mutation_score ?? null;
  const findings = survivedFindings(runs, outcomesByRun);
  const totalSurvived = completed.reduce((acc, run) => acc + (run.results?.real_survived ?? 0), 0);

  if (projects.length === 0 && runs.length === 0) {
    return (
      <>
        <PageHeader title={t('overview.title')} sub={t('overview.emptyShellSub')} />
        <GettingStarted />
      </>
    );
  }

  return (
    <>
      <PageHeader
        title={t('overview.title')}
        sub={
          <>
            {t('overview.subtitle')} <span className="faint">{t('overview.inMemory')}</span>
          </>
        }
        actions={
          <>
            <Button variant="ghost" size="sm" icon={<RefreshCw size={14} />} onClick={() => void load()}>
              {t('common.refresh')}
            </Button>
            <Button variant="secondary" size="sm" icon={<Plus size={14} />} onClick={() => navigate('/projects?add=1')}>
              {t('overview.addProject')}
            </Button>
            <Button variant="primary" size="sm" icon={<FlaskConical size={14} />} onClick={() => navigate('/runs')}>
              {t('overview.startCampaign')}
            </Button>
          </>
        }
      />

      <div className="stack">
        {/* Metric strip — only numbers the API can back */}
        <div className="metrics-grid">
          <Metric
            label={t('overview.projects')}
            icon={<FolderGit2 size={12} aria-hidden="true" />}
            value={projects.length}
            sub={projects.length === 0 ? t('overview.addFirstScope') : t('overview.registeredInSession')}
            onClick={() => navigate('/projects')}
          />
          <Metric
            label={t('overview.runs')}
            icon={<FlaskConical size={12} aria-hidden="true" />}
            value={runs.length}
            sub={runs.length === 0 ? t('overview.noRunsYet') : t('overview.completedInSession', { n: completed.length })}
            onClick={() => navigate('/runs')}
          />
          <Metric
            label={t('overview.latestScore')}
            icon={<ShieldCheck size={12} aria-hidden="true" />}
            value={fmtScore(latestScore) ?? '—'}
            tone={scoreTone(latestScore) === 'good' ? 'good' : scoreTone(latestScore) === 'warn' ? 'warn' : scoreTone(latestScore) === 'bad' ? 'bad' : 'default'}
            sub={latest ? t('overview.runInfo', { id: shortRunId(latest.id), project: baseName(latest.project_path) }) : t('overview.completeRunForScore')}
            tooltip={t('overview.scoreTooltip')}
            onClick={latest ? () => navigate(`/runs/${latest.id}`) : undefined}
          />
          <Metric
            label={t('overview.survived')}
            icon={<ScanSearch size={12} aria-hidden="true" />}
            value={totalSurvived}
            tone={totalSurvived > 0 ? 'bad' : 'default'}
            sub={totalSurvived > 0 ? t('overview.gapsFound', { n: totalSurvived }) : t('overview.noneSoFar')}
            tooltip={t('overview.survivedTooltip')}
            onClick={() => navigate('/findings')}
          />
        </div>

        <div className="grid-2">
          {/* Recent runs */}
          <Card>
            <CardHeader
              title={t('overview.recentRuns')}
              sub={t('overview.thisSession')}
              actions={
                <Link className="link small" to="/runs">
                  {t('common.viewAll')}
                </Link>
              }
            />
            <CardBody flush>
              {runs.length === 0 ? (
                <EmptyState
                  icon={<FlaskConical size={22} strokeWidth={1.5} />}
                  title={t('overview.noCampaigns')}
                  desc={t('overview.noCampaignsDesc')}
                  action={
                    <Button variant="secondary" size="sm" onClick={() => navigate('/runs')}>
                      {t('overview.goToRuns')}
                    </Button>
                  }
                />
              ) : (
                <RecentRunsTable runs={runs.slice(0, 6)} onOpen={(id) => navigate(`/runs/${id}`)} />
              )}
            </CardBody>
          </Card>

          {/* Server + findings column */}
          <div className="stack">
            <Card>
              <CardHeader title={t('overview.serverTitle')} sub={t('overview.serverSub')} />
              <CardBody>
                <dl className="kv-table">
                  <tbody>
                    <tr>
                      <td>{t('overview.statusLabel')}</td>
                      <td>
                        {health?.status === 'ok' ? (
                          <span className="row" style={{ gap: 6, color: 'var(--success)' }}>
                            <CheckCircle2 size={13} aria-hidden="true" /> ok
                          </span>
                        ) : (
                          <span className="row" style={{ gap: 6, color: 'var(--danger)' }}>
                            <XCircle size={13} aria-hidden="true" /> {health?.status ?? 'unknown'}
                          </span>
                        )}
                      </td>
                    </tr>
                    <tr>
                      <td>{t('overview.toolLabel')}</td>
                      <td className="mono">{health?.tool ?? '—'}</td>
                    </tr>
                    <tr>
                      <td>{t('overview.versionLabel')}</td>
                      <td className="mono">{health?.version ?? '—'}</td>
                    </tr>
                    <tr>
                      <td>{t('overview.addressLabel')}</td>
                      <td className="mono">{window.location.host}</td>
                    </tr>
                    <tr>
                      <td>{t('overview.bindingLabel')}</td>
                      <td>{t('overview.bindingValue')}</td>
                    </tr>
                  </tbody>
                </dl>
              </CardBody>
            </Card>

            <Card>
              <CardHeader
                title={t('overview.recentSurvived')}
                sub={t('overview.recentSurvivedSub')}
                actions={
                  <Link className="link small" to="/findings">
                    {t('common.viewAll')}
                  </Link>
                }
              />
              <CardBody flush>
                {findings.length === 0 ? (
                  <div className="card-body small muted">{t('overview.noSurvivedInSession')}</div>
                ) : (
                  <ul className="list-plain" style={{ padding: '10px 16px' }}>
                    {findings.slice(0, 5).map((finding) => (
                      <li key={finding.id} className="row-between" style={{ gap: 10 }}>
                        <div style={{ minWidth: 0 }}>
                          <div className="mono small">{finding.outcome.operator_id}</div>
                          <div className="cell-path" title={`${finding.outcome.file}:${finding.outcome.line}`}>
                            {finding.outcome.file}:{finding.outcome.line}
                          </div>
                        </div>
                        <Link className="link small" to={`/runs/${finding.runId}`}>
                          {shortRunId(finding.runId)}
                        </Link>
                      </li>
                    ))}
                  </ul>
                )}
              </CardBody>
              {findings.length > 0 ? <CardFooter>{t('overview.findingsFootnote')}</CardFooter> : null}
            </Card>
          </div>
        </div>
      </div>
    </>
  );
}

function RecentRunsTable({ runs, onOpen }: { runs: Run[]; onOpen: (id: string) => void }) {
  const { t } = useI18n();
  return (
    <div className="table-wrap">
      <table className="data">
        <thead>
          <tr>
            <th scope="col">{t('overview.colRun')}</th>
            <th scope="col">{t('overview.colStatus')}</th>
            <th scope="col">{t('overview.colScore')}</th>
            <th scope="col" className="num">{t('overview.colKilledSurvived')}</th>
          </tr>
        </thead>
        <tbody>
          {runs.map((run) => {
            const score = fmtScore(run.results?.mutation_score ?? null);
            return (
              <tr
                key={run.id}
                className="clickable"
                tabIndex={0}
                onClick={() => onOpen(run.id)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter' || event.key === ' ') {
                    event.preventDefault();
                    onOpen(run.id);
                  }
                }}
              >
                <td>
                  <span className="mono">{shortRunId(run.id)}</span>
                  <div className="cell-sub" title={run.project_path}>
                    {baseName(run.project_path)}
                  </div>
                </td>
                <td>
                  <RunStatusBadge status={run.status} />
                </td>
                <td className="mono">{score ?? '—'}</td>
                <td className="num">
                  {run.results ? `${run.results.real_killed} / ${run.results.real_survived}` : '—'}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function GettingStarted() {
  const navigate = useNavigate();
  const { t } = useI18n();
  return (
    <Card>
      <CardHeader title={t('overview.getStartedTitle')} sub={t('overview.getStartedSub')} />
      <CardBody>
        <div className="steps">
          <div className="step">
            <span className="step-num">1</span>
            <div className="step-title">{t('overview.step1Title')}</div>
            <div className="step-desc">{t('overview.step1Desc')}</div>
            <Button variant="secondary" size="sm" icon={<Plus size={13} />} onClick={() => navigate('/projects?add=1')}>
              {t('overview.step1Action')}
            </Button>
          </div>
          <div className="step">
            <span className="step-num">2</span>
            <div className="step-title">{t('overview.step2Title')}</div>
            <div className="step-desc">{t('overview.step2Desc')}</div>
            <Button variant="secondary" size="sm" icon={<FlaskConical size={13} />} onClick={() => navigate('/runs')}>
              {t('overview.step2Action')}
            </Button>
          </div>
          <div className="step">
            <span className="step-num">3</span>
            <div className="step-title">{t('overview.step3Title')}</div>
            <div className="step-desc">{t('overview.step3Desc')}</div>
            <Button variant="secondary" size="sm" icon={<ScanSearch size={13} />} onClick={() => navigate('/findings')}>
              {t('overview.step3Action')}
            </Button>
          </div>
        </div>
        <div className="divider" />
        <p className="small faint" style={{ margin: 0 }}>
          {t('overview.demoHint')}
        </p>
      </CardBody>
    </Card>
  );
}
