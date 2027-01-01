import { useCallback, useEffect, useState, type ReactNode } from 'react';
import { Check, Copy, FileCode, FileJson, FileText, ScrollText } from 'lucide-react';
import { reportsApi } from '@/lib/api';
import type { ReportEntry } from '@/lib/types';
import { useToast } from '@/lib/toast';
import { useI18n } from '@/lib/i18n';
import { PageHeader } from '@/components/PageHeader';
import { Card, CardBody, CardHeader } from '@/components/Card';
import { Button } from '@/components/Button';
import { EmptyState, ErrorState, LoadingState } from '@/components/States';

const CLI_COMMANDS = [
  {
    id: 'prove',
    labelKey: 'reports.proveLabel' as const,
    command:
      'mutvera prove --scope mutvera.yaml --before <vulnerable-dir> --after <fixed-dir> --property WH-DEDUP-005 --out-dir <out-dir>',
    noteKey: 'reports.proveNote' as const,
  },
  {
    id: 'audit-suite',
    labelKey: 'reports.auditLabel' as const,
    command: 'mutvera audit-suite --scope mutvera.yaml --tests <tests-dir> --out-dir <out-dir>',
    noteKey: 'reports.auditNote' as const,
  },
];

export function Reports() {
  const { toast } = useToast();
  const { t } = useI18n();
  const [reports, setReports] = useState<ReportEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setReports(await reportsApi.list());
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load reports');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const copy = async (id: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(id);
      window.setTimeout(() => setCopied(null), 1600);
    } catch {
      toast(t('reports.clipboardError'), 'err');
    }
  };

  return (
    <>
      <PageHeader title={t('reports.title')} sub={t('reports.subtitle')} />

      <div className="stack">
        {/* What the CLI produces — real, documented commands */}
        <Card>
          <CardHeader
            title={t('reports.cliTitle')}
            sub={t('reports.cliSub')}
          />
          <CardBody>
            <div className="stack-sm">
              {CLI_COMMANDS.map((item) => (
                <div key={item.id} className="stack-sm">
                  <div className="small" style={{ fontWeight: 600 }}>
                    {t(item.labelKey)}
                  </div>
                  <div className="cmd">
                    <code>{item.command}</code>
                    <button
                      className="icon-btn"
                      onClick={() => void copy(item.id, item.command)}
                      aria-label={t('reports.copyAria')}
                      data-tooltip={copied === item.id ? t('common.copied') : t('common.copy')}
                    >
                      {copied === item.id ? <Check size={13} /> : <Copy size={13} />}
                    </button>
                  </div>
                  <div className="small faint">{t(item.noteKey)}</div>
                </div>
              ))}
            </div>
            <div className="notice" style={{ marginTop: 12 }}>
              <span className="notice-icon">
                <FileText size={14} />
              </span>
              <span>{t('reports.htmlReportNote')}</span>
            </div>
          </CardBody>
        </Card>

        {/* What the server lists — currently an honest empty state */}
        <Card>
          <CardHeader
            title={t('reports.serverTitle')}
            sub={t('reports.serverSub')}
            actions={
              <Button variant="ghost" size="sm" onClick={() => void load()}>
                {t('reports.refresh')}
              </Button>
            }
          />
          <CardBody flush>
            {loading ? (
              <LoadingState label={t('common.loadingReports')} />
            ) : error ? (
              <ErrorState title={t('reports.loadError')} desc={error} onRetry={() => void load()} />
            ) : reports.length === 0 ? (
              <EmptyState
                icon={<FileText size={24} strokeWidth={1.5} />}
                title={t('reports.emptyTitle')}
                desc={t('reports.emptyDesc')}
              />
            ) : (
              <div className="table-wrap">
                <table className="data">
                  <thead>
                    <tr>
                      <th scope="col">{t('reports.colReport')}</th>
                      <th scope="col">{t('reports.colType')}</th>
                      <th scope="col">{t('reports.colPath')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {reports.map((report) => (
                      <tr key={report.report_id}>
                        <td className="mono">{report.report_id}</td>
                        <td>
                          <span className="chip">{report.type}</span>
                        </td>
                        <td className="cell-path" title={report.path}>
                          {report.path}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </CardBody>
        </Card>

        {/* Output formats, factual */}
        <Card>
          <CardHeader title={t('reports.formatsTitle')} sub={t('reports.formatsSub')} />
          <CardBody>
            <div className="format-grid">
              <FormatCell icon={<FileJson size={16} />} name="report.json" desc={t('reports.jsonDesc')} />
              <FormatCell icon={<ScrollText size={16} />} name="report.md" desc={t('reports.mdDesc')} />
              <FormatCell icon={<FileCode size={16} />} name="report.html" desc={t('reports.htmlDesc')} />
              <FormatCell icon={<FileText size={16} />} name="report.sarif" desc={t('reports.sarifDesc')} />
            </div>
          </CardBody>
        </Card>
      </div>
    </>
  );
}

function FormatCell({ icon, name, desc }: { icon: ReactNode; name: string; desc: string }) {
  return (
    <div className="format-cell">
      <span className="format-icon">{icon}</span>
      <div>
        <div className="mono small" style={{ fontWeight: 600, color: 'var(--text-primary)' }}>{name}</div>
        <div className="small muted">{desc}</div>
      </div>
    </div>
  );
}
