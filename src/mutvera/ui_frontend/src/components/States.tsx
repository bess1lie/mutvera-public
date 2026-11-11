import type { ReactNode } from 'react';
import { AlertTriangle, Inbox, Loader2 } from 'lucide-react';
import { Button } from './Button';
import { useI18n } from '@/lib/i18n';

export function LoadingState({ label }: { label?: string }) {
  const { t } = useI18n();
  const text = label ?? t('common.loading');
  return (
    <div className="state" role="status" aria-live="polite">
      <span className="state-icon">
        <Loader2 size={26} className="spinner" strokeWidth={1.5} />
      </span>
      <div className="state-title">{text}</div>
    </div>
  );
}

export function EmptyState({
  icon,
  title,
  desc,
  action,
}: {
  icon?: ReactNode;
  title: string;
  desc?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="state">
      <span className="state-icon">{icon ?? <Inbox size={26} strokeWidth={1.5} />}</span>
      <div className="state-title">{title}</div>
      {desc ? <div className="state-desc">{desc}</div> : null}
      {action ? <div className="state-action">{action}</div> : null}
    </div>
  );
}

export function ErrorState({
  title,
  desc,
  onRetry,
}: {
  title?: string;
  desc?: ReactNode;
  onRetry?: () => void;
}) {
  const { t } = useI18n();
  const retryLabel = t('common.retry');
  return (
    <div className="state state-error" role="alert">
      <span className="state-icon">
        <AlertTriangle size={26} strokeWidth={1.5} />
      </span>
      <div className="state-title">{title}</div>
      {desc ? <div className="state-desc">{desc}</div> : null}
      {onRetry ? (
        <div className="state-action">
          <Button variant="secondary" size="sm" onClick={onRetry}>
            {retryLabel}
          </Button>
        </div>
      ) : null}
    </div>
  );
}
