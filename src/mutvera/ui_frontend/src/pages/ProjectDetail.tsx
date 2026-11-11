import { useCallback, useEffect, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { ArrowLeft, FlaskConical, Trash2 } from 'lucide-react';
import { projectsApi, runsApi } from '@/lib/api';
import type { ProjectInfo, Run } from '@/lib/types';
import { fmtScore, shortPath, shortRunId } from '@/lib/format';
import { useToast } from '@/lib/toast';
import { useI18n } from '@/lib/i18n';
import { PageHeader } from '@/components/PageHeader';
import { Card, CardBody, CardHeader } from '@/components/Card';
import { Button } from '@/components/Button';
import { RunStatusBadge } from '@/components/StatusBadge';
import { ErrorState, LoadingState } from '@/components/States';
import { ConfirmDialog } from '@/components/ConfirmDialog';

export function ProjectDetail() {
  const { projectId } = useParams<{ projectId: string }>();
  const navigate = useNavigate();
  const { toast } = useToast();
  const { t } = useI18n();

  const [project, setProject] = useState<ProjectInfo | null>(null);
  const [runs, setRuns] = useState<Run[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const id = projectId ? decodeURIComponent(projectId) : '';

  const load = useCallback(async () => {
    if (!id) return;
    setLoading(true);
    setError(null);
    try {
      const [p, allRuns] = await Promise.all([projectsApi.get(id), runsApi.list()]);
      setProject(p);
      setRuns(allRuns.filter((run) => run.project_path === p.path).reverse());
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load project');
    } finally {
      setLoading(false);
    }
  }, [id]);

  useEffect(() => {
    void load();
  }, [load]);

  const remove = async () => {
    if (!project) return;
    setDeleting(true);
    try {
      await projectsApi.remove(project.name);
      toast(t('projects.deletedToast', { name: project.name }), 'ok');
      navigate('/projects');
    } catch (err) {
      toast(err instanceof Error ? err.message : t('projects.deleteError'), 'err');
      setDeleting(false);
      setConfirmOpen(false);
    }
  };

  if (loading) return <LoadingState label={t('common.loadingProject')} />;
  if (error || !project) {
    return (
      <ErrorState
        title={t('projectDetail.loadError')}
        desc={error ? <span className="mono">{error}</span> : t('projectDetail.loadErrorSession')}
        onRetry={() => void load()}
      />
    );
  }

  return (
    <>
      <PageHeader
        title={project.name}
        sub={
          <span className="mono" style={{ overflowWrap: 'anywhere' }}>
            {project.path}
          </span>
        }
        actions={
          <>
            <Button variant="ghost" size="sm" icon={<ArrowLeft size={14} />} onClick={() => navigate('/projects')}>
              {t('projectDetail.projectsBack')}
            </Button>
            <Button
              variant="primary"
              size="sm"
              icon={<FlaskConical size={14} />}
              onClick={() => navigate(`/runs?project=${encodeURIComponent(project.path)}`)}
            >
              {t('projectDetail.startCampaign')}
            </Button>
          </>
        }
      />

      <div className="stack">
        <div className="grid-2">
          <Card>
            <CardHeader title={t('projectDetail.scopeCardTitle')} sub={t('projectDetail.scopeCardSub')} />
            <CardBody>
              <dl className="kv">
                <dt>{t('projectDetail.projectId')}</dt>
                <dd className="mono">{project.project_id ?? project.name}</dd>
                <dt>{t('projectDetail.projectRoot')}</dt>
                <dd className="mono" style={{ overflowWrap: 'anywhere' }}>{project.path}</dd>
                <dt>{t('projectDetail.timeoutPerMutant')}</dt>
                <dd>{t('projectDetail.timeoutValue', { n: project.timeout_seconds })}</dd>
                <dt>{t('projectDetail.maxCopy')}</dt>
                <dd>{t('projectDetail.maxCopyValue', { n: project.max_copy_mb })}</dd>
                <dt>{t('projectDetail.rolesConfigured')}</dt>
                <dd>{t('projectDetail.rolesCount', { n: Object.keys(project.roles).length })}</dd>
              </dl>
            </CardBody>
          </Card>

          <Card>
            <CardHeader title={t('projectDetail.rolesCardTitle')} sub={t('projectDetail.rolesCardSub')} />
            <CardBody flush>
              <table className="kv-table" style={{ padding: '4px 16px 12px', display: 'table' }}>
                <tbody>
                  {Object.entries(project.roles).map(([role, target]) => (
                    <tr key={role}>
                      <td className="mono">{role}</td>
                      <td className="mono" style={{ overflowWrap: 'anywhere' }}>
                        {target}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </CardBody>
          </Card>
        </div>

        <Card>
          <CardHeader
            title={t('projectDetail.relatedTitle')}
            sub={t('projectDetail.relatedSub')}
            actions={
              <Link className="link small" to={`/runs?project=${encodeURIComponent(project.path)}`}>
                {t('projectDetail.openInRuns')}
              </Link>
            }
          />
          <CardBody flush>
            {runs.length === 0 ? (
              <div className="card-body small muted">{t('projectDetail.noRuns')}</div>
            ) : (
              <div className="table-wrap">
                <table className="data">
                  <thead>
                    <tr>
                      <th scope="col">{t('projectDetail.relatedColRun')}</th>
                      <th scope="col">{t('projectDetail.relatedColStatus')}</th>
                      <th scope="col">{t('projectDetail.relatedColScore')}</th>
                      <th scope="col" className="num">{t('projectDetail.relatedColKilled')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {runs.map((run) => (
                      <tr
                        key={run.id}
                        className="clickable"
                        tabIndex={0}
                        onClick={() => navigate(`/runs/${run.id}`)}
                        onKeyDown={(event) => {
                          if (event.key === 'Enter' || event.key === ' ') {
                            event.preventDefault();
                            navigate(`/runs/${run.id}`);
                          }
                        }}
                      >
                        <td className="mono">{shortRunId(run.id)}</td>
                        <td>
                          <RunStatusBadge status={run.status} />
                        </td>
                        <td className="mono">{fmtScore(run.results?.mutation_score ?? null) ?? '—'}</td>
                        <td className="num">
                          {run.results ? `${run.results.real_killed} / ${run.results.real_survived}` : '—'}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </CardBody>
        </Card>

        <Card>
          <CardHeader title={t('projectDetail.dangerTitle')} sub={t('projectDetail.dangerSub')} />
          <CardBody>
            <div className="row-between wrap">
              <div className="small muted" style={{ maxWidth: 520 }}>
                {t('projectDetail.dangerDesc')}
              </div>
              <Button variant="danger" size="sm" icon={<Trash2 size={14} />} onClick={() => setConfirmOpen(true)}>
                {t('projectDetail.dangerAction')}
              </Button>
            </div>
          </CardBody>
        </Card>
      </div>

      <ConfirmDialog
        open={confirmOpen}
        title={t('projects.deleteTitle')}
        body={
          <>
            {t('projects.deleteBodyName', { name: project.name })}{' '}
            <code>{shortPath(project.path, 48)}</code>
          </>
        }
        confirmLabel={deleting ? t('common.removing') : t('common.remove')}
        onConfirm={() => void remove()}
        onCancel={() => !deleting && setConfirmOpen(false)}
      />
    </>
  );
}
