import { useEffect, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { ChevronRight, Menu, Moon, Sun } from 'lucide-react';
import { projectsApi, runsApi } from '@/lib/api';
import { useI18n } from '@/lib/i18n';
import { useTheme } from '@/lib/theme';
import { baseName, shortRunId } from '@/lib/format';

type Crumb = { label: string; to?: string };

/** Breadcrumbs derived from the URL; dynamic segments resolve via the API. */
function useCrumbs(): Crumb[] {
  const { pathname } = useLocation();
  const { t } = useI18n();
  const [crumbs, setCrumbs] = useState<Crumb[]>([{ label: t('crumb.overview'), to: '/' }]);

  useEffect(() => {
    const parts = pathname.split('/').filter(Boolean);
    let cancelled = false;

    const section = parts[0];
    const rest = parts.slice(1);
    const base: Crumb[] = [{ label: t('crumb.overview'), to: '/' }];
    let dynamic = true;

    switch (section) {
      case 'projects':
        base.push({ label: t('crumb.projects'), to: '/projects' });
        break;
      case 'runs':
        base.push({ label: t('crumb.runs'), to: '/runs' });
        break;
      case 'findings':
        base.push({ label: t('crumb.findings'), to: '/findings' });
        break;
      case 'reports':
        base.push({ label: t('crumb.reports') });
        dynamic = false;
        break;
      case 'settings':
        base.push({ label: t('crumb.settings') });
        dynamic = false;
        break;
      case undefined:
        setCrumbs([{ label: t('crumb.overview') }]);
        return;
      default:
        base.push({ label: section });
        dynamic = false;
    }

    const id = rest[0];
    if (!dynamic || !id) {
      if (id) base.push({ label: decodeURIComponent(id) });
      setCrumbs(base);
      return;
    }

    if (section === 'runs') {
      runsApi
        .get(id)
        .then((run) => {
          if (!cancelled) {
            setCrumbs([...base, { label: `${shortRunId(run.id)} · ${baseName(run.project_path)}` }]);
          }
        })
        .catch(() => !cancelled && setCrumbs([...base, { label: shortRunId(id) }]));
    } else if (section === 'projects') {
      projectsApi
        .get(decodeURIComponent(id))
        .then((project) => !cancelled && setCrumbs([...base, { label: project.name }]))
        .catch(() => !cancelled && setCrumbs([...base, { label: decodeURIComponent(id) }]));
    }

    return () => {
      cancelled = true;
    };
    // t is stable enough for crumb rendering (locale switch re-derives labels anyway)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pathname, t]);

  return crumbs;
}

function ThemeToggle() {
  const { resolved, toggle } = useTheme();
  const { t } = useI18n();
  const isDark = resolved === 'dark';
  return (
    <button
      className="icon-btn theme-toggle"
      onClick={toggle}
      aria-label={isDark ? t('topbar.themeTooltipLight') : t('topbar.themeTooltipDark')}
      data-tooltip={isDark ? t('topbar.lightTheme') : t('topbar.darkTheme')}
    >
      {isDark ? <Sun size={16} strokeWidth={1.8} /> : <Moon size={16} strokeWidth={1.8} />}
    </button>
  );
}

export function Topbar({ onMenu }: { onMenu: () => void }) {
  const crumbs = useCrumbs();
  const { t } = useI18n();

  return (
    <header className="topbar">
      <button className="hamburger" onClick={onMenu} aria-label={t('nav.openMenu')}>
        <Menu size={18} />
      </button>
      <nav className="breadcrumbs" aria-label={t('nav.breadcrumb')}>
        {crumbs.map((crumb, index) => {
          const isLast = index === crumbs.length - 1;
          return (
            <span key={`${crumb.label}-${index}`} className="row" style={{ minWidth: 0 }}>
              {index > 0 ? (
                <span className="sep" aria-hidden="true">
                  <ChevronRight size={13} />
                </span>
              ) : null}
              {crumb.to && !isLast ? (
                <Link to={crumb.to} className="crumb">
                  {crumb.label}
                </Link>
              ) : (
                <span className="crumb current" aria-current="page">
                  {crumb.label}
                </span>
              )}
            </span>
          );
        })}
      </nav>
      <div className="topbar-spacer" />
      <div className="topbar-meta">
        <span className="topbar-health" title={t('nav.serverOkTitle')}>
          {t('nav.localOnly')}
        </span>
        <ThemeToggle />
        <a className="link small" href="/docs" target="_blank" rel="noreferrer">
          {t('nav.apiDocs')}
        </a>
      </div>
    </header>
  );
}
