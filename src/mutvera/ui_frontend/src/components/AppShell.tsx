import { useEffect, useState } from 'react';
import { Link, Outlet, useLocation } from 'react-router-dom';
import {
  ExternalLink,
  FileText,
  FlaskConical,
  FolderGit2,
  LayoutDashboard,
  ScanSearch,
  Settings,
  X,
} from 'lucide-react';
import { usePolling } from '@/lib/polling';
import { useUiSettings } from '@/lib/settings';
import { healthApi } from '@/lib/api';
import { useI18n } from '@/lib/i18n';
import { Topbar } from './Topbar';

const WORKSPACE_NAV = [
  { to: '/', key: 'nav.overview', icon: LayoutDashboard, end: true },
  { to: '/projects', key: 'nav.projects', icon: FolderGit2, end: false },
  { to: '/runs', key: 'nav.runs', icon: FlaskConical, end: false },
  { to: '/findings', key: 'nav.findings', icon: ScanSearch, end: false },
  { to: '/reports', key: 'nav.reports', icon: FileText, end: false },
] as const;

const SYSTEM_NAV = [{ to: '/settings', key: 'nav.settings', icon: Settings, end: false }] as const;

export function AppShell() {
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const location = useLocation();
  const { t } = useI18n();

  // Close the drawer on navigation and on Escape.
  useEffect(() => {
    setSidebarOpen(false);
  }, [location.pathname]);
  useEffect(() => {
    if (!sidebarOpen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setSidebarOpen(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [sidebarOpen]);

  const isActive = (to: string, end: boolean) =>
    end ? location.pathname === to : location.pathname === to || location.pathname.startsWith(`${to}/`);

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">
        {t('nav.skipToContent')}
      </a>

      <aside className={`sidebar${sidebarOpen ? ' open' : ''}`} aria-label={t('nav.workspace')}>
        <div className="sidebar-brand">
          <Logo />
          <span className="brand-name">Mutvera</span>
          <VersionChip />
          <button className="hamburger nav-close" onClick={() => setSidebarOpen(false)} aria-label={t('nav.closeMenu')}>
            <X size={17} />
          </button>
        </div>

        <nav className="sidebar-nav">
          <div className="nav-label">{t('nav.workspace')}</div>
          {WORKSPACE_NAV.map(({ to, key, icon: Icon, end }) => (
            <Link
              key={to}
              to={to}
              className={`nav-item${isActive(to, end) ? ' active' : ''}`}
              aria-current={isActive(to, end) ? 'page' : undefined}
            >
              <Icon size={16} strokeWidth={1.8} aria-hidden="true" />
              {t(key)}
            </Link>
          ))}
          <div className="nav-label">{t('nav.system')}</div>
          {SYSTEM_NAV.map(({ to, key, icon: Icon, end }) => (
            <Link
              key={to}
              to={to}
              className={`nav-item${isActive(to, end) ? ' active' : ''}`}
              aria-current={isActive(to, end) ? 'page' : undefined}
            >
              <Icon size={16} strokeWidth={1.8} aria-hidden="true" />
              {t(key)}
            </Link>
          ))}
        </nav>

        <div className="sidebar-foot">
          <ServerStatus />
          <LanguageSwitch />
          <a className="server-docs" href="/docs" target="_blank" rel="noreferrer">
            {t('nav.apiDocs')}
            <ExternalLink size={11} aria-hidden="true" />
          </a>
        </div>
      </aside>

      {sidebarOpen ? <div className="backdrop open" aria-hidden="true" onClick={() => setSidebarOpen(false)} /> : null}

      <div className="main-col">
        <Topbar onMenu={() => setSidebarOpen(true)} />
        <main className="content" id="main-content" tabIndex={-1}>
          <Outlet />
        </main>
      </div>
    </div>
  );
}

function LanguageSwitch() {
  const { locale, setLocale, t } = useI18n();
  return (
    <div className="lang-switch" role="group" aria-label={t('nav.language')}>
      <button
        className={`lang-btn${locale === 'ru' ? ' active' : ''}`}
        aria-pressed={locale === 'ru'}
        onClick={() => setLocale('ru')}
        title={t('nav.russian')}
      >
        RU
      </button>
      <span className="lang-sep" aria-hidden="true">/</span>
      <button
        className={`lang-btn${locale === 'en' ? ' active' : ''}`}
        aria-pressed={locale === 'en'}
        onClick={() => setLocale('en')}
        title={t('nav.english')}
      >
        EN
      </button>
    </div>
  );
}

function ServerStatus() {
  const [health, setHealth] = useState<'up' | 'down' | 'unknown'>('unknown');
  const [settings] = useUiSettings();
  const { t } = useI18n();

  const check = () => {
    healthApi
      .get()
      .then((h) => setHealth(h.status === 'ok' ? 'up' : 'down'))
      .catch(() => setHealth('down'));
  };
  useEffect(check, []);
  usePolling(settings.autoRefresh, 30, check);

  const title = health === 'up' ? t('nav.serverOkTitle') : health === 'down' ? t('nav.serverDownTitle') : t('nav.serverUnknownTitle');

  return (
    <div className="server-line" title={title}>
      <span className={`status-dot ${health === 'up' ? 'ok' : health === 'down' ? 'err' : ''}`} aria-hidden="true" />
      <span>{health === 'down' ? t('nav.serverDown') : t('nav.localServer')}</span>
      <span className="mono">{window.location.host}</span>
    </div>
  );
}

function VersionChip() {
  const [version, setVersion] = useState<string | null>(null);
  useEffect(() => {
    healthApi
      .get()
      .then((h) => setVersion(h.version))
      .catch(() => setVersion(null));
  }, []);
  if (!version) return null;
  return <span className="brand-version">v{version}</span>;
}

function Logo() {
  return (
    <svg width="24" height="24" viewBox="0 0 32 32" role="img" aria-label="Mutvera">
      <rect width="32" height="32" rx="7" className="logo-mark-bg" />
      <path d="M9 22V10h3.4l3.6 7.4 3.6-7.4H23v12h-2.6v-7.6l-3.1 6.6h-2.6l-3.1-6.6V22H9z" className="logo-mark-fg" />
    </svg>
  );
}
