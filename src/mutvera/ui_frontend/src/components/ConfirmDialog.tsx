import { useEffect, useRef, type ReactNode } from 'react';
import { AlertTriangle, X } from 'lucide-react';
import { Button } from './Button';
import { useI18n } from '@/lib/i18n';

/**
 * Confirmation dialog for destructive actions.
 * Escape closes, focus starts on the cancel button, backdrop click closes.
 */
export function ConfirmDialog({
  open,
  title,
  body,
  confirmLabel,
  danger = true,
  onConfirm,
  onCancel,
}: {
  open: boolean;
  title: string;
  body: ReactNode;
  confirmLabel?: string;
  danger?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const { t } = useI18n();
  const cancelRef = useRef<HTMLButtonElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    cancelRef.current?.focus();
    const onKey = (event: KeyboardEvent | globalThis.KeyboardEvent) => {
      if (event.key === 'Escape') onCancel();
      else if (event.key === 'Tab' && dialogRef.current) {
        // minimal focus trap
        const focusables = dialogRef.current.querySelectorAll<HTMLElement>('button, [href], input, select, textarea');
        if (focusables.length === 0) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onCancel]);

  if (!open) return null;

  return (
    <div className="overlay" role="presentation" onMouseDown={(event) => {
      if (event.target === event.currentTarget) onCancel();
    }}>
      <div
        className="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="confirm-dialog-title"
        ref={dialogRef}
      >
        <div className="dialog-head">
          <span className="dialog-icon">
            <AlertTriangle size={17} strokeWidth={1.8} />
          </span>
          <div className="dialog-title" id="confirm-dialog-title">
            {title}
          </div>
          <button className="icon-btn right" onClick={onCancel} aria-label={t('common.close')}>
            <X size={15} />
          </button>
        </div>
        <div className="dialog-body">{body}</div>
        <div className="dialog-foot">
          <Button variant="secondary" size="sm" onClick={onCancel} ref={cancelRef}>
            {t('common.cancel')}
          </Button>
          <Button variant={danger ? 'danger' : 'primary'} size="sm" onClick={onConfirm}>
            {confirmLabel ?? t('common.remove')}
          </Button>
        </div>
      </div>
    </div>
  );
}
