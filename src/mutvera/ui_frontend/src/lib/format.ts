/** Display formatters. No invented data — every value comes from the API.
 *  Numbers and durations follow the active locale (ru uses comma decimals). */

let currentLocale: 'ru' | 'en' = 'ru';

export function setFormatLocale(locale: 'ru' | 'en'): void {
  currentLocale = locale;
}

const decimalSep = () => (currentLocale === 'ru' ? ',' : '.');
const toLocaleTag = () => (currentLocale === 'ru' ? 'ru-RU' : 'en-US');

export function fmtDuration(totalSeconds: number | null | undefined): string {
  if (totalSeconds == null || Number.isNaN(totalSeconds)) return '—';
  const s = Math.max(0, totalSeconds);
  if (s < 1) return `${Math.round(s * 1000)} ${currentLocale === 'ru' ? 'мс' : 'ms'}`;
  if (s < 60) {
    const rendered = s.toFixed(1).replace('.', decimalSep());
    return `${rendered} ${currentLocale === 'ru' ? 'с' : 's'}`;
  }
  const m = Math.floor(s / 60);
  const rem = Math.round(s % 60);
  return currentLocale === 'ru'
    ? `${m} мин ${rem.toString().padStart(2, '0')} с`
    : `${m}m ${rem.toString().padStart(2, '0')}s`;
}

export function sumOutcomeDuration(outcomes: { duration_seconds?: number }[]): number {
  return outcomes.reduce((acc, o) => acc + (o.duration_seconds ?? 0), 0);
}

/** mutation_score arrives as a string like "87.50" or null. */
export function fmtScore(score: string | null | undefined): string | null {
  if (score == null) return null;
  const n = Number(score);
  if (Number.isNaN(n)) return score;
  const rendered = n.toFixed(n % 1 === 0 ? 0 : 1).replace('.', decimalSep());
  return currentLocale === 'ru' ? `${rendered} %` : `${rendered}%`;
}

export function scoreTone(score: string | null | undefined): 'good' | 'warn' | 'bad' | 'none' {
  if (score == null) return 'none';
  const n = Number(score);
  if (Number.isNaN(n)) return 'none';
  if (n >= 80) return 'good';
  if (n >= 50) return 'warn';
  return 'bad';
}

export function fmtInt(n: number | null | undefined): string {
  if (n == null || Number.isNaN(n)) return '—';
  return n.toLocaleString(toLocaleTag());
}

/** Middle truncation for long absolute paths. */
export function shortPath(p: string, max = 64): string {
  if (p.length <= max) return p;
  const keep = max - 1;
  const head = Math.floor(keep * 0.38);
  const tail = keep - head;
  return `${p.slice(0, head)}…${p.slice(p.length - tail)}`;
}

export function baseName(p: string): string {
  const parts = p.replace(/\/+$/, '').split('/');
  return parts[parts.length - 1] || p;
}

export function shortRunId(id: string): string {
  return id.length > 10 ? `#${id.slice(4)}` : `#${id}`;
}
