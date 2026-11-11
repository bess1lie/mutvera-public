import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { Info, ScanSearch, ShieldCheck } from 'lucide-react';
import { findingsApi, runsApi } from '@/lib/api';
import type { Run } from '@/lib/types';
import { survivedFindings, type SurvivedFinding } from '@/lib/derived';
import { useCompletedRunOutcomes } from '@/lib/runOutcomes';
import { baseName, shortRunId } from '@/lib/format';
import { useToast } from '@/lib/toast';
import { useI18n } from '@/lib/i18n';
import { PageHeader } from '@/components/PageHeader';
import { Card, CardBody, CardHeader } from '@/components/Card';
import { Button } from '@/components/Button';
import { Field } from '@/components/Field';
import { EmptyState, ErrorState, LoadingState } from '@/components/States';
import { OutcomeDetail } from '@/components/OutcomeDetail';

const TRIAGE_VALUES = ['open', 'reviewing', 'resolved', 'accepted_risk'] as const;
type TriageStatus = (typeof TRIAGE_VALUES)[number];

const TRIAGE_LABEL_KEY: Record<TriageStatus, 'findings.statusOpen' | 'findings.statusReviewing' | 'findings.statusResolved' | 'findings.statusAcceptedRisk'> = {
  open: 'findings.statusOpen',
  reviewing: 'findings.statusReviewing',
  resolved: 'findings.statusResolved',
  accepted_risk: 'findings.statusAcceptedRisk',
};

const TRIAGE_CHIP_KEY: Record<TriageStatus, 'findings.chipOpen' | 'findings.chipReviewing' | 'findings.chipResolved' | 'findings.chipAcceptedRisk'> = {
  open: 'findings.chipOpen',
  reviewing: 'findings.chipReviewing',
  resolved: 'findings.chipResolved',
  accepted_risk: 'findings.chipAcceptedRisk',
};

/**
 * Findings = survived mutants from completed runs (real engine output).
 * The backend /api/findings registry is a stub that always returns [], so
 * this derived view is the only honest source of finding-like data in the UI.
 * Triage POSTs persist in the local SQLite database.
 */
export function Findings() {
  const { toast } = useToast();
  const { t } = useI18n();
  const [searchParams, setSearchParams] = useSearchParams();

  const [runs, setRuns] = useState<Run[] | null>(null);
  const [backendCount, setBackendCount] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [pending, setPending] = useState<{ status: TriageStatus; comment: string }>({ status: 'open', comment: '' });
  const [savingTriage, setSavingTriage] = useState(false);
  /** Triage saved during this page session (server memory + local echo). */
  const [triageLocal, setTriageLocal] = useState<Record<string, TriageStatus>>({});

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [runsData, backend] = await Promise.all([runsApi.list(), findingsApi.list()]);
      setRuns(runsData);
      setBackendCount(Array.isArray(backend) ? backend.length : 0);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load findings');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const { outcomesByRun } = useCompletedRunOutcomes(runs);
  const findings = useMemo(() => (runs ? survivedFindings(runs, outcomesByRun) : []), [runs, outcomesByRun]);

  const selectedId = searchParams.get('id');
  const selected = useMemo(
    () => findings.find((finding) => finding.id === selectedId) ?? findings[0] ?? null,
    [findings, selectedId],
  );

  useEffect(() => {
    if (selected && selected.id !== selectedId) {
      setSearchParams({ id: selected.id }, { replace: true });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selected?.id]);

  // Reset the pending triage form whenever the selection changes
  useEffect(() => {
    setPending({ status: selected ? triageLocal[selected.id] ?? 'open' : 'open', comment: '' });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selected?.id]);

  const saveTriage = async () => {
    if (!selected) return;
    setSavingTriage(true);
    try {
      await findingsApi.triage(selected.id, pending.status, pending.comment.trim());
      setTriageLocal((prev) => ({ ...prev, [selected.id]: pending.status }));
      toast(t('findings.savedToast'), 'ok');
    } catch (err) {
      toast(err instanceof Error ? err.message : t('findings.saveError'), 'err');
    } finally {
      setSavingTriage(false);
    }
  };

  if (loading) return <LoadingState label={t('common.loadingFindings')} />;
  if (error) {
    return <ErrorState title={t('findings.loadError')} desc={error} onRetry={() => void load()} />;
  }

  return (
    <>
      <PageHeader
        title={t('findings.title')}
        sub={t('findings.subtitle')}
        actions={
          <Button variant="ghost" size="sm" onClick={() => void load()}>
            {t('findings.refresh')}
          </Button>
        }
      />

      <div className="notice notice-accent" style={{ marginBottom: 14 }}>
        <span className="notice-icon">
          <Info size={15} />
        </span>
        <span>
          <strong>{t('findings.noticeTitle')}</strong>{' '}
          {t('findings.noticeBody', { countPart: backendCount != null ? t('findings.countPart', { n: backendCount }) : '' })}
        </span>
      </div>

      {findings.length === 0 ? (
        <EmptyState
          icon={<ShieldCheck size={26} strokeWidth={1.5} />}
          title={t('findings.emptyTitle')}
          desc={t('findings.emptyDesc')}
          action={
            <Link to="/runs">
              <Button variant="primary" size="sm" icon={<ScanSearch size={14} />}>
                {t('findings.emptyAction')}
              </Button>
            </Link>
          }
        />
      ) : (
        <div className="master-detail">
          {/* List */}
          <Card>
            <CardHeader
              title={t('findings.survivedListTitle', { n: findings.length })}
              sub={t('findings.survivedListSub')}
            />
            <CardBody flush>
              <div className="detail-list" role="listbox" aria-label={t('findings.listAria')}>
                {findings.map((finding) => (
                  <FindingRow
                    key={finding.id}
                    finding={finding}
                    selected={selected?.id === finding.id}
                    triage={triageLocal[finding.id]}
                    onSelect={() => setSearchParams({ id: finding.id }, { replace: true })}
                  />
                ))}
              </div>
            </CardBody>
          </Card>

          {/* Detail */}
          <div className="detail-panel stack">
            {selected ? (
              <>
                <Card>
                  <CardHeader
                    title={selected.outcome.operator_id}
                    sub={
                      <>
                        {t('findings.fromRun')}{' '}
                        <Link className="link" to={`/runs/${selected.runId}`}>
                          {shortRunId(selected.runId)}
                        </Link>{' '}
                        · {baseName(selected.projectPath)}
                      </>
                    }
                  />
                  <CardBody>
                    <OutcomeDetail outcome={selected.outcome} />
                  </CardBody>
                </Card>

                {/* Triage — honest about persistence */}
                <Card>
                  <CardHeader
                    title={t('findings.triageTitle')}
                    sub={t('findings.triageSub')}
                  />
                  <CardBody>
                    <div className="stack-sm">
                      <Field label={t('findings.statusLabel')} htmlFor="triage-status">
                        <select
                          id="triage-status"
                          className="select"
                          value={pending.status}
                          onChange={(event) => setPending((prev) => ({ ...prev, status: event.target.value as TriageStatus }))}
                        >
                          {TRIAGE_VALUES.map((value) => (
                            <option key={value} value={value}>
                              {t(TRIAGE_LABEL_KEY[value])}
                            </option>
                          ))}
                        </select>
                      </Field>
                      <Field label={t('findings.commentLabel')} htmlFor="triage-comment" hint={t('findings.commentHint')}>
                        <input
                          id="triage-comment"
                          className="input"
                          placeholder={t('findings.commentPlaceholder')}
                          value={pending.comment}
                          onChange={(event) => setPending((prev) => ({ ...prev, comment: event.target.value }))}
                          autoComplete="off"
                        />
                      </Field>
                      <div className="row-between">
                        <span className="small faint">{t('findings.lostOnRestart')}</span>
                        <Button variant="primary" size="sm" loading={savingTriage} onClick={() => void saveTriage()}>
                          {t('findings.saveTriage')}
                        </Button>
                      </div>
                    </div>
                  </CardBody>
                </Card>
              </>
            ) : null}
          </div>
        </div>
      )}
    </>
  );
}

function FindingRow({
  finding,
  selected,
  triage,
  onSelect,
}: {
  finding: SurvivedFinding;
  selected: boolean;
  triage: TriageStatus | undefined;
  onSelect: () => void;
}) {
  const { t } = useI18n();
  const { outcome } = finding;
  return (
    <button
      className={`detail-item${selected ? ' selected' : ''}`}
      role="option"
      aria-selected={selected}
      id={finding.id}
      onClick={onSelect}
    >
      <div className="detail-item-top">
        <span className="detail-item-op">{outcome.operator_id}</span>
        <span className="row" style={{ gap: 6 }}>
          {triage ? <span className="chip">{t(TRIAGE_CHIP_KEY[triage])}</span> : null}
          <span className="cell-sub mono">{shortRunId(finding.runId)}</span>
        </span>
      </div>
      <span className="detail-item-path" title={`${outcome.file}:${outcome.line} · ${outcome.function}`}>
        {outcome.file}:{outcome.line} — {outcome.function}
      </span>
      <span className="cell-sub">{t('findings.noCatch')}</span>
    </button>
  );
}
