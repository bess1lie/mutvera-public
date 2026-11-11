import { FileCode2, FunctionSquare, ListChecks } from 'lucide-react';
import type { RunOutcome } from '@/lib/types';
import { fmtDuration } from '@/lib/format';
import { useI18n } from '@/lib/i18n';
import { OutcomeKindBadge } from './StatusBadge';
import { DiffView } from './DiffView';

/** Evidence panel for a single mutation outcome: identity, failing tests, diff. */
export function OutcomeDetail({ outcome }: { outcome: RunOutcome }) {
  const { t } = useI18n();
  return (
    <div className="stack-sm">
      <div className="row-between">
        <div className="row" style={{ minWidth: 0 }}>
          <FileCode2 size={14} className="faint" aria-hidden="true" />
          <span className="mono small" style={{ overflowWrap: 'anywhere' }}>
            {outcome.file}
            {outcome.line ? `:${outcome.line}` : ''}
          </span>
        </div>
        <OutcomeKindBadge kind={outcome.kind} />
      </div>

      <dl className="kv">
        <dt>{t('outcomeDetail.operator')}</dt>
        <dd className="mono">{outcome.operator_id}</dd>
        <dt>{t('outcomeDetail.functionLabel')}</dt>
        <dd className="mono"><FunctionSquare size={11} aria-hidden="true" style={{ verticalAlign: '-1px', marginRight: 5 }} />{outcome.function}</dd>
        <dt>{t('outcomeDetail.targetRole')}</dt>
        <dd className="mono">{outcome.role}</dd>
        <dt>{t('outcomeDetail.duration')}</dt>
        <dd>{fmtDuration(outcome.duration_seconds)}</dd>
        {outcome.error_type ? (
          <>
            <dt>{t('outcomeDetail.errorType')}</dt>
            <dd className="mono">{outcome.error_type}</dd>
          </>
        ) : null}
        {outcome.note ? (
          <>
            <dt>{t('outcomeDetail.note')}</dt>
            <dd>{outcome.note}</dd>
          </>
        ) : null}
      </dl>

      <div>
        <div className="row small faint" style={{ marginBottom: 4 }}>
          <ListChecks size={12} aria-hidden="true" />
          {t('outcomeDetail.failingTests', { n: outcome.failing_tests.length })}
        </div>
        {outcome.failing_tests.length > 0 ? (
          <ul className="list-plain">
            {outcome.failing_tests.map((test) => (
              <li key={test} className="mono small" style={{ overflowWrap: 'anywhere', color: 'var(--text-secondary)' }}>
                {test}
              </li>
            ))}
          </ul>
        ) : (
          <div className="small faint">
            {outcome.kind === 'SURVIVED' ? t('outcomeDetail.noTestsSurvived') : t('outcomeDetail.noTestsRecorded')}
          </div>
        )}
      </div>

      <DiffView diff={outcome.unified_diff ?? ''} path={outcome.file} />
    </div>
  );
}
