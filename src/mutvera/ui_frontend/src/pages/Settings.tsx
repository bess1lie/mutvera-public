import { useCallback, useEffect, useState } from 'react';
import { CheckCircle2, ExternalLink, Monitor, Moon, Sun, XCircle } from 'lucide-react';
import { healthApi } from '@/lib/api';
import type { Health } from '@/lib/types';
import { useUiSettings } from '@/lib/settings';
import { useTheme, type ThemeMode } from '@/lib/theme';
import { useI18n, type Locale } from '@/lib/i18n';
import { PageHeader } from '@/components/PageHeader';
import { Card, CardBody, CardHeader } from '@/components/Card';
import { Field } from '@/components/Field';
import { useToast } from '@/lib/toast';

const THEME_OPTIONS: { value: ThemeMode; icon: typeof Sun }[] = [
  { value: 'dark', icon: Moon },
  { value: 'light', icon: Sun },
  { value: 'system', icon: Monitor },
];

const LANGUAGE_OPTIONS: { value: Locale; label: string }[] = [
  { value: 'ru', label: 'Русский' },
  { value: 'en', label: 'English' },
];

export function Settings() {
  const [health, setHealth] = useState<Health | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [settings, update] = useUiSettings();
  const { mode, setMode } = useTheme();
  const { t, locale, setLocale } = useI18n();
  const { toast } = useToast();

  const check = useCallback(() => {
    healthApi
      .get()
      .then((h) => {
        setHealth(h);
        setHealthError(null);
      })
      .catch((err: unknown) => {
        setHealth(null);
        setHealthError(err instanceof Error ? err.message : 'Backend unreachable');
      });
  }, []);

  useEffect(() => {
    check();
  }, [check]);

  const themeLabel = (value: ThemeMode): string =>
    value === 'dark' ? t('settings.themeDark') : value === 'light' ? t('settings.themeLight') : t('settings.themeSystem');

  return (
    <>
      <PageHeader title={t('settings.title')} sub={t('settings.subtitle')} />

      <div className="stack">
        {/* Language */}
        <Card>
          <CardHeader
            title={t('settings.languageTitle')}
            sub={t('settings.languageSub')}
          />
          <CardBody>
            <div className="setting-row">
              <div>
                <div className="toggle-label" id="locale-group-label">
                  {t('settings.languageLabel')}
                </div>
                <div className="toggle-desc">{t('settings.languageDesc')}</div>
              </div>
              <div className="segmented" role="radiogroup" aria-labelledby="locale-group-label">
                {LANGUAGE_OPTIONS.map(({ value, label }) => (
                  <button
                    key={value}
                    role="radio"
                    aria-checked={locale === value}
                    className={`segment${locale === value ? ' active' : ''}`}
                    onClick={() => {
                      setLocale(value);
                      toast(value === 'ru' ? t('settings.russianToast') : t('settings.englishToast'), 'info');
                    }}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>
          </CardBody>
        </Card>

        {/* Appearance */}
        <Card>
          <CardHeader
            title={t('settings.appearanceTitle')}
            sub={t('settings.appearanceSub')}
          />
          <CardBody>
            <div className="setting-row">
              <div>
                <div className="toggle-label" id="theme-group-label">
                  {t('settings.themeLabel')}
                </div>
                <div className="toggle-desc">{t('settings.themeDesc')}</div>
              </div>
              <div className="segmented" role="radiogroup" aria-labelledby="theme-group-label">
                {THEME_OPTIONS.map(({ value, icon: Icon }) => (
                  <button
                    key={value}
                    role="radio"
                    aria-checked={mode === value}
                    className={`segment${mode === value ? ' active' : ''}`}
                    onClick={() => {
                      setMode(value);
                      toast(value === 'dark' ? t('settings.darkToast') : value === 'light' ? t('settings.lightToast') : t('settings.systemToast'), 'info');
                    }}
                  >
                    <Icon size={13} aria-hidden="true" />
                    {themeLabel(value)}
                  </button>
                ))}
              </div>
            </div>
          </CardBody>
        </Card>

        {/* Interface preferences */}
        <Card>
          <CardHeader
            title={t('settings.interfaceTitle')}
            sub={t('settings.interfaceSub')}
          />
          <CardBody>
            <div className="stack-sm">
              <div className="setting-row">
                <div>
                  <label className="toggle-label" htmlFor="auto-refresh">
                    {t('settings.autoRefreshLabel')}
                  </label>
                  <div className="toggle-desc">{t('settings.autoRefreshDesc')}</div>
                </div>
                <label className="toggle">
                  <input
                    id="auto-refresh"
                    type="checkbox"
                    checked={settings.autoRefresh}
                    onChange={(event) => {
                      update({ ...settings, autoRefresh: event.target.checked });
                      toast(event.target.checked ? t('settings.autoRefreshOnToast') : t('settings.autoRefreshOffToast'), 'info');
                    }}
                  />
                  <span className="toggle-track" aria-hidden="true" />
                </label>
              </div>

              <Field label={t('settings.pollIntervalLabel')} htmlFor="poll-interval" hint={t('settings.pollIntervalHint')}>
                <select
                  id="poll-interval"
                  className="select"
                  style={{ maxWidth: 200 }}
                  value={settings.pollIntervalSeconds}
                  disabled={!settings.autoRefresh}
                  onChange={(event) => update({ ...settings, pollIntervalSeconds: Number(event.target.value) })}
                >
                  {[2, 3, 5, 10, 15, 30].map((seconds) => (
                    <option key={seconds} value={seconds}>
                      {t('settings.pollEvery', { n: seconds })}
                    </option>
                  ))}
                </select>
              </Field>
            </div>
          </CardBody>
        </Card>

        {/* Server facts — read-only */}
        <Card>
          <CardHeader
            title={t('settings.serverTitle')}
            sub={t('settings.serverSub')}
            actions={
              <button className="link small" style={{ background: 'none', border: 'none', cursor: 'pointer' }} onClick={check}>
                {t('settings.recheck')}
              </button>
            }
          />
          <CardBody>
            {healthError ? (
              <div className="notice notice-warn" style={{ marginBottom: 12 }}>
                <span className="notice-icon"><XCircle size={14} /></span>
                <span>{healthError}</span>
              </div>
            ) : null}
            <dl className="kv-table">
              <tbody>
                <tr>
                  <td>{t('settings.statusLabel')}</td>
                  <td>
                    {health ? (
                      <span className="row" style={{ gap: 6, color: 'var(--success)' }}>
                        <CheckCircle2 size={13} aria-hidden="true" /> {health.status}
                      </span>
                    ) : (
                      '—'
                    )}
                  </td>
                </tr>
                <tr>
                  <td>{t('settings.toolLabel')}</td>
                  <td className="mono">{health?.tool ?? '—'}</td>
                </tr>
                <tr>
                  <td>{t('settings.versionLabel')}</td>
                  <td className="mono">{health?.version ?? '—'}</td>
                </tr>
                <tr>
                  <td>{t('settings.addressLabel')}</td>
                  <td className="mono">{window.location.host}</td>
                </tr>
                <tr>
                  <td>{t('settings.apiReference')}</td>
                  <td>
                    <a className="link" href="/docs" target="_blank" rel="noreferrer">
                      <span className="row" style={{ gap: 4 }}>
                        {t('settings.swaggerUi')} <ExternalLink size={11} aria-hidden="true" />
                      </span>
                    </a>
                  </td>
                </tr>
              </tbody>
            </dl>
          </CardBody>
        </Card>

        {/* Trust model — factual, from the documentation */}
        <Card>
          <CardHeader
            title={t('settings.trustTitle')}
            sub={t('settings.trustSub')}
          />
          <CardBody>
            <ul className="list-plain small muted" style={{ lineHeight: 1.7 }}>
              <li>· {t('settings.trust1')}</li>
              <li>· {t('settings.trust2')}</li>
              <li>· {t('settings.trust3')}</li>
              <li>· {t('settings.trust4')}</li>
              <li>· {t('settings.trust5')}</li>
              <li>· {t('settings.trust6')}</li>
            </ul>
          </CardBody>
        </Card>

        {/* What does not exist yet */}
        <Card>
          <CardHeader title={t('settings.notYetTitle')} sub={t('settings.notYetSub')} />
          <CardBody>
            <ul className="list-plain small muted" style={{ lineHeight: 1.7 }}>
              <li>· {t('settings.notYet1')}</li>
              <li>· {t('settings.notYet2')}</li>
              <li>· {t('settings.notYet3')}</li>
            </ul>
          </CardBody>
        </Card>
      </div>
    </>
  );
}
