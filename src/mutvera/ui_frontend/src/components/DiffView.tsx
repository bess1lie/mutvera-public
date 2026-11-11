import { useMemo, useState } from 'react';
import { Check, Copy, FileCode2 } from 'lucide-react';
import { useI18n } from '@/lib/i18n';

/** Renders a unified diff with sign-aware rows and a copy-to-clipboard action. */
export function DiffView({ diff, path }: { diff: string; path?: string | null }) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);
  const lines = useMemo(() => (diff ? diff.split('\n') : []), [diff]);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(diff);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      // clipboard unavailable (permissions) — leave button state unchanged
    }
  };

  if (!diff.trim()) {
    return (
      <div className="notice">
        <span className="notice-icon"><FileCode2 size={14} /></span>
        <span>{t('outcomeDetail.noDiff')}</span>
      </div>
    );
  }

  return (
    <div className="diff">
      <div className="diff-head">
        <span className="mono" style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
          {path ?? 'unified diff'}
        </span>
        <button className="icon-btn" style={{ width: 24, height: 24 }} onClick={copy} aria-label={t('common.copy')} data-tooltip={copied ? t('common.copied') : t('common.copy')}>
          {copied ? <Check size={13} /> : <Copy size={13} />}
        </button>
      </div>
      <div className="diff-body">
        {lines.map((line, i) => {
          let cls = 'diff-line';
          if (line.startsWith('+')) cls += ' diff-add';
          else if (line.startsWith('-')) cls += ' diff-del';
          else if (line.startsWith('@@')) cls += ' diff-hunk';
          else if (/^(diff |index |--- |\+\+\+ )/.test(line)) cls += ' diff-meta';
          return (
            <div key={i} className={cls}>
              {line || ' '}
            </div>
          );
        })}
      </div>
    </div>
  );
}
