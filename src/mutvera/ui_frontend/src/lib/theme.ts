/**
 * Theme state: 'dark' | 'light' | 'system'.
 * Resolved theme is applied to <html data-theme> and mirrored to
 * color-scheme. Persisted in localStorage; first visit follows the OS.
 */

import { useEffect, useState } from 'react';

export type ThemeMode = 'system' | 'dark' | 'light';
export type ResolvedTheme = 'dark' | 'light';

const KEY = 'mutvera.ui.theme';
const EVENT = 'mutvera:theme';

export function getThemeMode(): ThemeMode {
  try {
    const raw = window.localStorage.getItem(KEY);
    if (raw === 'dark' || raw === 'light' || raw === 'system') return raw;
  } catch {
    /* storage unavailable — fall through */
  }
  return 'system';
}

export function resolveTheme(mode: ThemeMode): ResolvedTheme {
  if (mode === 'system') {
    return typeof window !== 'undefined' && window.matchMedia('(prefers-color-scheme: light)').matches
      ? 'light'
      : 'dark';
  }
  return mode;
}

export function applyTheme(mode: ThemeMode): ResolvedTheme {
  const resolved = resolveTheme(mode);
  const root = document.documentElement;
  root.dataset.theme = resolved;
  root.style.colorScheme = resolved;
  return resolved;
}

export function setThemeMode(mode: ThemeMode): ResolvedTheme {
  try {
    if (mode === 'system') window.localStorage.removeItem(KEY);
    else window.localStorage.setItem(KEY, mode);
  } catch {
    /* storage unavailable — theme still applies for this session */
  }
  const resolved = applyTheme(mode);
  window.dispatchEvent(new CustomEvent<ResolvedTheme>(EVENT, { detail: resolved }));
  return resolved;
}

/** Reactive theme state shared by the toggle in the topbar and Settings. */
export function useTheme(): { mode: ThemeMode; resolved: ResolvedTheme; setMode: (m: ThemeMode) => void; toggle: () => void } {
  const [mode, setMode] = useState<ThemeMode>(() => getThemeMode());
  const [resolved, setResolved] = useState<ResolvedTheme>(() => resolveTheme(getThemeMode()));

  useEffect(() => {
    const onChange = () => {
      setMode(getThemeMode());
      setResolved(resolveTheme(getThemeMode()));
    };
    const onStorage = (event: StorageEvent) => {
      if (event.key === KEY) onChange();
    };
    const media = window.matchMedia('(prefers-color-scheme: light)');
    const onMedia = () => {
      if (getThemeMode() === 'system') {
        setResolved(applyTheme('system'));
      }
    };
    window.addEventListener(EVENT, onChange);
    window.addEventListener('storage', onStorage);
    media.addEventListener('change', onMedia);
    return () => {
      window.removeEventListener(EVENT, onChange);
      window.removeEventListener('storage', onStorage);
      media.removeEventListener('change', onMedia);
    };
  }, []);

  const set = (next: ThemeMode) => {
    setMode(next);
    setResolved(setThemeMode(next));
  };
  const toggle = () => set(resolved === 'dark' ? 'light' : 'dark');

  return { mode, resolved, setMode: set, toggle };
}
