import type { RunStatus } from '@/lib/types';
import { useI18n } from '@/lib/i18n';

type BadgeTone = 'green' | 'red' | 'amber' | 'accent' | 'neutral';

const KIND_KEY: Record<string, 'status.kindKilled' | 'status.kindSurvived' | 'status.kindInvalid' | 'status.kindAmbiguous' | 'status.kindTimeout' | 'status.kindError' | 'status.kindControlSurvived' | 'status.kindControlKilled'> = {
  KILLED: 'status.kindKilled',
  SURVIVED: 'status.kindSurvived',
  INVALID: 'status.kindInvalid',
  AMBIGUOUS: 'status.kindAmbiguous',
  TIMEOUT: 'status.kindTimeout',
  ERROR: 'status.kindError',
  CONTROL_SURVIVED: 'status.kindControlSurvived',
  CONTROL_KILLED: 'status.kindControlKilled',
};

const KIND_TONE: Record<string, BadgeTone> = {
  KILLED: 'green',
  SURVIVED: 'red',
  INVALID: 'amber',
  AMBIGUOUS: 'amber',
  TIMEOUT: 'amber',
  ERROR: 'red',
  CONTROL_SURVIVED: 'neutral',
  CONTROL_KILLED: 'neutral',
};

function toneFor(status: RunStatus | string): BadgeTone {
  if (status === 'completed') return 'green';
  if (status === 'failed') return 'red';
  if (status === 'running') return 'accent';
  if (status === 'cancelling') return 'amber';
  return 'neutral';
}

const RUN_KEY: Record<string, 'status.completed' | 'status.running' | 'status.failed' | 'status.interrupted' | 'status.cancelling' | 'status.cancelled'> = {
  completed: 'status.completed',
  running: 'status.running',
  failed: 'status.failed',
  interrupted: 'status.interrupted',
  cancelling: 'status.cancelling',
  cancelled: 'status.cancelled',
};

export function RunStatusBadge({ status }: { status: RunStatus | string }) {
  const { t } = useI18n();
  const tone = toneFor(status);
  const key = RUN_KEY[status];
  return (
    <span className={`badge badge-${tone}`}>
      <span className="badge-dot" />
      {key ? t(key) : status}
    </span>
  );
}

export function OutcomeKindBadge({ kind }: { kind: string }) {
  const { t } = useI18n();
  const tone = KIND_TONE[kind] ?? 'neutral';
  const key = KIND_KEY[kind];
  return (
    <span className={`badge badge-${tone}`}>
      <span className="badge-dot" />
      {key ? t(key) : kind.replace(/_/g, ' ')}
    </span>
  );
}

export function BooleanBadge({
  value,
  trueKey,
  falseKey,
}: {
  value: boolean;
  trueKey: 'status.complete' | 'status.treeUnchanged' | 'status.valid';
  falseKey: 'status.incomplete' | 'status.treeChanged' | 'status.invalid';
}) {
  const { t } = useI18n();
  return (
    <span className={`badge badge-${value ? 'green' : 'amber'}`}>
      <span className="badge-dot" />
      {value ? t(trueKey) : t(falseKey)}
    </span>
  );
}
