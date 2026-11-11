/**
 * Centralised i18n. RU is the default locale; EN is the fallback.
 * Keys are typed against the RU dictionary; missing keys fall back to EN,
 * then to the key itself (never a crash).
 *
 * Usage: const { t, locale, setLocale, formatLocale } = useI18n();
 */

import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react';
import { ru, type Messages } from './locales/ru';
import { en } from './locales/en';
import { setFormatLocale } from './format';

export type Locale = 'ru' | 'en';

const KEY = 'mutvera.ui.locale';
const EVENT = 'mutvera:locale';
void EVENT;
const DICTIONARIES: Record<Locale, Messages> = { ru, en };

/** Flatten nested dictionary to dot-paths with string leaves. */
type Leaf = string;
type Paths<T> = T extends Leaf
  ? never
  : {
      [K in keyof T & string]: T[K] extends Leaf ? K : `${K}.${Paths<T[K]>}`;
    }[keyof T & string];
export type MessageKey = Paths<Messages>;

function resolve(dict: Messages, key: string): string | undefined {
  let node: unknown = dict;
  for (const part of key.split('.')) {
    if (node == null || typeof node !== 'object') return undefined;
    node = (node as Record<string, unknown>)[part];
  }
  return typeof node === 'string' ? node : undefined;
}

function readLocale(): Locale {
  try {
    const raw = window.localStorage.getItem(KEY);
    if (raw === 'ru' || raw === 'en') return raw;
  } catch {
    /* storage unavailable — RU default */
  }
  return 'ru';
}

export function detectInitialLocale(): Locale {
  return readLocale();
}

export function persistLocale(locale: Locale): void {
  try {
    window.localStorage.setItem(KEY, locale);
  } catch {
    /* storage unavailable — locale still applies for the session */
  }
}

function interpolate(template: string, params?: Record<string, string | number>): string {
  if (!params) return template;
  return template.replace(/\{(\w+)\}/g, (match, name) =>
    name in params ? String(params[name]) : match,
  );
}

export function translate(locale: Locale, key: MessageKey, params?: Record<string, string | number>): string {
  const primary = resolve(DICTIONARIES[locale], key);
  const fallback = primary ?? resolve(DICTIONARIES.en, key);
  return interpolate(fallback ?? String(key), params);
}

type I18nContextValue = {
  locale: Locale;
  setLocale: (locale: Locale) => void;
  t: (key: MessageKey, params?: Record<string, string | number>) => string;
  formatLocale: string;
};

const I18nContext = createContext<I18nContextValue | null>(null);

export function LocaleProvider({ children, initialLocale }: { children: ReactNode; initialLocale?: Locale }) {
  const [locale, setLocaleState] = useState<Locale>(() => initialLocale ?? readLocale());

  useEffect(() => {
    document.documentElement.lang = locale;
    setFormatLocale(locale);
    try {
      window.localStorage.setItem(KEY, locale);
    } catch {
      /* storage unavailable — locale applies for the session */
    }
    window.dispatchEvent(new CustomEvent(EVENT, { detail: locale }));
  }, [locale]);

  const value = useMemo<I18nContextValue>(() => {
    const setLocale = (next: Locale) => setLocaleState(next);
    const formatLocale = locale === 'ru' ? 'ru-RU' : 'en-US';
    return {
      locale,
      setLocale,
      formatLocale,
      t: (key, params) => translate(locale, key, params),
    };
  }, [locale]);

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): I18nContextValue {
  const ctx = useContext(I18nContext);
  if (!ctx) throw new Error('useI18n must be used inside <LocaleProvider>');
  return ctx;
}
