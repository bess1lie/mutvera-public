import { FormEvent, useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { FolderGit2, Plus, RefreshCw, Search, ShieldCheck, Trash2, X } from 'lucide-react';
import { ApiError, projectsApi } from '@/lib/api';
import type { ProjectInfo } from '@/lib/types';
import { shortPath } from '@/lib/format';
import { useI18n } from '@/lib/i18n';
import { useToast } from '@/lib/toast';
import { PageHeader } from '@/components/PageHeader';
import { Card, CardBody, CardHeader } from '@/components/Card';
import { Button } from '@/components/Button';
import { Field } from '@/components/Field';
import { DataTable, type Column } from '@/components/DataTable';
import { EmptyState, ErrorState, LoadingState } from '@/components/States';
import { ConfirmDialog } from '@/components/ConfirmDialog';
import { BooleanBadge } from '@/components/StatusBadge';

export function Projects() {
  const navigate = useNavigate();
  const { t } = useI18n();
  const { toast } = useToast();
  const [searchParams] = useSearchParams();

  const [projects, setProjects] = useState<ProjectInfo[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState('');

  const [formOpen, setFormOpen] = useState(searchParams.get('add') === '1');
  const [scopePath, setScopePath] = useState('');
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const [pendingDelete, setPendingDelete] = useState<ProjectInfo | null>(null);
  const [deleting, setDeleting] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setProjects(await projectsApi.list());
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load projects');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return projects;
    return projects.filter((p) => p.name.toLowerCase().includes(q) || p.path.toLowerCase().includes(q));
  }, [projects, query]);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const value = scopePath.trim();
    if (!value) {
      setFormError(t('projects.scopePathRequired'));
      return;
    }
    if (!/\.(ya?ml)$/i.test(value)) {
      setFormError(t('projects.scopePathFormat'));
      return;
    }
    setSubmitting(true);
    setFormError(null);
    try {
      const created = await projectsApi.create(value);
      toast(t('projects.addedToast', { name: created.name }), 'ok');
      setScopePath('');
      setFormOpen(false);
      await load();
    } catch (err) {
      const message = err instanceof ApiError ? err.detail : err instanceof Error ? err.message : t('projects.addError');
      setFormError(message);
    } finally {
      setSubmitting(false);
    }
  };

  const confirmDelete = async () => {
    if (!pendingDelete) return;
    setDeleting(true);
    try {
      await projectsApi.remove(pendingDelete.name);
      toast(t('projects.deletedToast', { name: pendingDelete.name }), 'ok');
      setPendingDelete(null);
      await load();
    } catch (err) {
      toast(err instanceof Error ? err.message : t('projects.deleteError'), 'err');
    } finally {
      setDeleting(false);
    }
  };

  const columns: Column<ProjectInfo>[] = [
    {
      key: 'name',
      header: t('projects.colProject'),
      sortValue: (p) => p.name.toLowerCase(),
      width: '140px',
      render: (p) => (
        <button className="link project-link" onClick={() => navigate(`/projects/${encodeURIComponent(p.name)}`)}>
          {p.name}
        </button>
      ),
    },
    {
      key: 'path',
      header: t('projects.colPath'),
      render: (p) => (
        <span className="cell-path" title={p.path}>
          {shortPath(p.path, 58)}
        </span>
      ),
    },
    {
      key: 'roles',
      header: t('projects.colRoles'),
      width: '240px',
      render: (p) => (
        <div className="roles-cell">
          {Object.entries(p.roles).map(([role, target]) => (
            <span key={role} className="chip" title={target}>
              {role}
            </span>
          ))}
        </div>
      ),
    },
    {
      key: 'timeout_seconds',
      header: t('projects.colTimeout'),
      width: '110px',
      align: 'right',
      sortValue: (p) => p.timeout_seconds,
      render: (p) => `${p.timeout_seconds}s`,
    },
    {
      key: 'scope_valid',
      header: t('projects.colScope'),
      width: '125px',
      render: (p) => <BooleanBadge value={p.scope_valid} trueKey="status.valid" falseKey="status.invalid" />,
    },
    {
      key: 'actions',
      header: '',
      width: '165px',
      render: (p) => (
        <div className="row" style={{ gap: 4, justifyContent: 'flex-end' }}>
          <Button size="sm" variant="ghost" onClick={() => navigate(`/runs?project=${encodeURIComponent(p.path)}`)}>
            {t('projects.runsAction')}
          </Button>
          <button
            className="icon-btn danger"
            onClick={() => setPendingDelete(p)}
            aria-label={t('projects.removeAria', { name: p.name })}
            data-tooltip={t('projects.removeTooltip')}
          >
            <Trash2 size={14} />
          </button>
        </div>
      ),
    },
  ];

  return (
    <>
      <PageHeader
        title={t('projects.title')}
        sub={t('projects.subtitle')}
        actions={
          <>
            <Button variant="ghost" size="sm" icon={<RefreshCw size={14} />} onClick={() => void load()}>
              {t('projects.refresh')}
            </Button>
            <Button
              variant={formOpen ? 'secondary' : 'primary'}
              size="sm"
              icon={formOpen ? <X size={14} /> : <Plus size={14} />}
              onClick={() => setFormOpen((open) => !open)}
              aria-expanded={formOpen}
            >
              {formOpen ? t('projects.close') : t('projects.add')}
            </Button>
          </>
        }
      />

      {formOpen ? (
        <Card className="stack-sm" style={{ marginBottom: 14 }}>
          <CardHeader title={t('projects.formTitle')} sub={t('projects.formSub')} />
          <CardBody>
            <form onSubmit={submit} className="stack-sm" noValidate>
              <Field
                label={t('projects.scopePathLabel')}
                htmlFor="scope-path"
                required
                error={formError}
                hint={t('projects.scopePathHint')}
              >
                <input
                  id="scope-path"
                  className="input mono"
                  placeholder={t('projects.scopePathPlaceholder')}
                  value={scopePath}
                  onChange={(event) => {
                    setScopePath(event.target.value);
                    setFormError(null);
                  }}
                  autoComplete="off"
                  spellCheck={false}
                  aria-invalid={formError ? true : undefined}
                  autoFocus
                />
              </Field>
              <div className="row" style={{ justifyContent: 'flex-end' }}>
                <Button type="button" variant="ghost" size="sm" onClick={() => setFormOpen(false)}>
                  {t('common.cancel')}
                </Button>
                <Button
                  type="submit"
                  variant="primary"
                  size="sm"
                  loading={submitting}
                  icon={submitting ? undefined : <ShieldCheck size={14} />}
                >
                  {submitting ? t('projects.adding') : t('projects.validateAdd')}
                </Button>
              </div>
            </form>
          </CardBody>
        </Card>
      ) : null}

      {loading ? (
        <LoadingState label={t('common.loadingProjects')} />
      ) : error ? (
        <ErrorState title={t('projects.loadError')} desc={error} onRetry={() => void load()} />
      ) : projects.length === 0 ? (
        <EmptyState
          icon={<FolderGit2 size={26} strokeWidth={1.5} />}
          title={t('projects.emptyTitle')}
          desc={t('projects.emptyDesc')}
          action={
            <Button variant="primary" size="sm" icon={<Plus size={14} />} onClick={() => setFormOpen(true)}>
              {t('projects.emptyAction')}
            </Button>
          }
        />
      ) : (
        <Card>
          <CardBody flush>
            <div style={{ padding: '10px 12px 0' }}>
              <div className="search-box" role="search">
                <Search size={14} aria-hidden="true" />
                <input
                  className="input search-input"
                  placeholder={t('projects.searchPlaceholder')}
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  aria-label={t('projects.filterAria')}
                />
                {query ? (
                  <button className="icon-btn search-clear" onClick={() => setQuery('')} aria-label={t('common.clearFilter')}>
                    <X size={13} />
                  </button>
                ) : null}
              </div>
            </div>
            {filtered.length === 0 ? (
              <div className="card-body small muted">{t('projects.noMatch', { q: query })}</div>
            ) : (
              <DataTable
                columns={columns}
                rows={filtered}
                rowId={(p) => p.name}
                caption={t('projects.caption', { shown: filtered.length, total: projects.length })}
                fixed
              />
            )}
          </CardBody>
        </Card>
      )}

      <ConfirmDialog
        open={pendingDelete !== null}
        title={t('projects.deleteTitle')}
        body={<>{t('projects.deleteBody', { name: pendingDelete?.name ?? '' })}</>}
        confirmLabel={deleting ? t('common.removing') : t('common.remove')}
        onConfirm={() => void confirmDelete()}
        onCancel={() => !deleting && setPendingDelete(null)}
      />
    </>
  );
}
