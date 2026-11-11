import { useEffect } from 'react';

/**
 * Interval polling with cleanup. Calls `fn` immediately when `active` turns true.
 * Defaults-off pattern: pass active=false to suspend entirely.
 */
export function usePolling(active: boolean, intervalSeconds: number, fn: () => void): void {
  useEffect(() => {
    if (!active) return;
    fn();
    const id = window.setInterval(fn, Math.max(2, intervalSeconds) * 1000);
    return () => window.clearInterval(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, intervalSeconds]);
}
