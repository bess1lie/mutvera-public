/**
 * UI preferences stored in the browser (localStorage), not on the server.
 * Everything here actually changes frontend behavior; nothing is decorative.
 */

import { useEffect, useState } from 'react';

export type UiSettings = {
  /** Poll the runs list / run detail while a campaign is active. */
  autoRefresh: boolean;
  /** Poll interval in seconds. */
  pollIntervalSeconds: number;
};

const KEY = 'mutvera.ui.settings.v1';
const EVENT = 'mutvera:ui-settings';

export const DEFAULT_SETTINGS: UiSettings = {
  autoRefresh: true,
  pollIntervalSeconds: 3,
};

export function loadUiSettings(): UiSettings {
  try {
    const raw = window.localStorage.getItem(KEY);
    if (!raw) return { ...DEFAULT_SETTINGS };
    const parsed = JSON.parse(raw) as Partial<UiSettings>;
    return {
      autoRefresh: typeof parsed.autoRefresh === 'boolean' ? parsed.autoRefresh : DEFAULT_SETTINGS.autoRefresh,
      pollIntervalSeconds:
        typeof parsed.pollIntervalSeconds === 'number' && parsed.pollIntervalSeconds >= 2 && parsed.pollIntervalSeconds <= 30
          ? parsed.pollIntervalSeconds
          : DEFAULT_SETTINGS.pollIntervalSeconds,
    };
  } catch {
    return { ...DEFAULT_SETTINGS };
  }
}

export function saveUiSettings(next: UiSettings): void {
  window.localStorage.setItem(KEY, JSON.stringify(next));
  window.dispatchEvent(new CustomEvent<UiSettings>(EVENT, { detail: next }));
}

/** Reactive hook — re-renders every subscriber on change. */
export function useUiSettings(): [UiSettings, (next: UiSettings) => void] {
  const [settings, setSettings] = useState<UiSettings>(() => loadUiSettings());

  useEffect(() => {
    const handler = (event: Event) => {
      const custom = event as CustomEvent<UiSettings>;
      if (custom.detail) setSettings(custom.detail);
      else setSettings(loadUiSettings());
    };
    const storage = (event: StorageEvent) => {
      if (event.key === KEY) setSettings(loadUiSettings());
    };
    window.addEventListener(EVENT, handler);
    window.addEventListener('storage', storage);
    return () => {
      window.removeEventListener(EVENT, handler);
      window.removeEventListener('storage', storage);
    };
  }, []);

  const update = (next: UiSettings) => {
    saveUiSettings(next);
    setSettings(next);
  };
  return [settings, update];
}
