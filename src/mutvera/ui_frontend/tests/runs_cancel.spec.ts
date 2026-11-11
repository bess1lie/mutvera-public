import { test, expect, type Page, type Route } from '@playwright/test';

/**
 * Cancellation flow at the UI level (Stage 2.2).
 *
 * API traffic is mocked with page.route() against the real dev server on
 * 127.0.0.1:8000 — the server itself is never restarted or mutated.
 */

const RUNNING_RUN = {
  id: 'run-mock100',
  project_path: '/home/dev/demo',
  status: 'running',
  progress: 0,
  error: null,
  results: null,
  created_at: '2026-11-10T10:00:00Z',
  finished_at: null,
  duration_seconds_total: null,
};

const CANCELLING_RUN = { ...RUNNING_RUN, status: 'cancelling' };
const CANCELLED_RUN = {
  ...RUNNING_RUN,
  status: 'cancelled',
  error: 'cancelled by user',
  finished_at: '2026-11-10T10:05:00Z',
};

const COMPLETED_RUN = {
  ...RUNNING_RUN,
  status: 'completed',
  progress: 100,
  finished_at: '2026-11-10T10:05:00Z',
  duration_seconds_total: 6.5,
  results: {
    baseline_status: 'PASS',
    baseline_cases: 6,
    total_candidates: 7,
    real_applicable: 6,
    real_killed: 4,
    real_survived: 2,
    invalid: 0,
    ambiguous: 0,
    timeout: 0,
    error: 0,
    mutation_score: '66.66666666666666666666666667',
    completeness: true,
    control_status: 'CONTROL_SURVIVED',
    original_unchanged: true,
    outcomes: [],
  },
};

function mockCommon(page: Page) {
  void page.route('**/health', (route: Route) =>
    route.fulfill({ json: { status: 'ok', version: '0.0.1', tool: 'mutvera' } }),
  );
  void page.route('**/api/projects', (route: Route) => route.fulfill({ json: [] }));
}

test.beforeEach(async ({ page }) => {
  // Fast, deterministic polling for the tests that wait for a terminal state.
  await page.addInitScript(() => {
    window.localStorage.setItem(
      'mutvera.ui.settings.v1',
      JSON.stringify({ autoRefresh: true, pollIntervalSeconds: 2 }),
    );
  });
  mockCommon(page);
});

test('Cancel button is visible only for a running run', async ({ page }) => {
  await page.route('**/api/runs/run-mock100', (route) => route.fulfill({ json: RUNNING_RUN }));
  await page.goto('/#/runs/run-mock100');
  await expect(page.getByRole('button', { name: /отменить прогон|Cancel run/i })).toBeVisible();
});

for (const status of ['cancelling', 'cancelled', 'failed', 'interrupted', 'completed'] as const) {
  test(`Cancel button is hidden for status=${status}`, async ({ page }) => {
    const run =
      status === 'completed'
        ? COMPLETED_RUN
        : {
            ...RUNNING_RUN,
            status,
            error: status === 'failed' ? 'boom' : status === 'cancelled' ? 'cancelled by user' : null,
            results: null,
            finished_at: status === 'cancelling' ? null : '2026-11-10T10:05:00Z',
          };
    await page.route('**/api/runs/run-mock100', (route) => route.fulfill({ json: run }));
    if (status === 'completed') {
      await page.route('**/api/runs/run-mock100/outcomes', (route) => route.fulfill({ json: [] }));
    }
    await page.goto('/#/runs/run-mock100');
    await expect(
      page.getByRole('button', { name: /отменить прогон|Cancel run/i }),
    ).toHaveCount(0);
  });
}

test('After 202 the UI shows cancelling immediately, then lands on cancelled without outcomes', async ({
  page,
}) => {
  // Detail endpoint phase driven by the test, not by request counts.
  let detailState: 'running' | 'cancelling' | 'cancelled' = 'running';
  let outcomesRequests = 0;
  let cancelPosts = 0;
  await page.route('**/api/runs/run-mock100/outcomes', (route) => {
    outcomesRequests += 1;
    return route.fulfill({ json: [] });
  });
  await page.route('**/api/runs/run-mock100/cancel', (route) => {
    cancelPosts += 1;
    detailState = 'cancelling';
    return route.fulfill({ status: 202, json: CANCELLING_RUN });
  });
  await page.route('**/api/runs/run-mock100', (route) => {
    const body =
      detailState === 'running'
        ? RUNNING_RUN
        : detailState === 'cancelling'
          ? CANCELLING_RUN
          : CANCELLED_RUN;
    return route.fulfill({ json: body });
  });

  await page.goto('/#/runs/run-mock100');
  await page.getByRole('button', { name: /отменить прогон|Cancel run/i }).click();

  // Confirm in the dialog (double-guarded by the ref on the client).
  const dialog = page.locator('.dialog');
  await expect(dialog).toBeVisible();
  await dialog.getByRole('button', { name: /отменить прогон|Cancel run/i }).click();

  // Immediate feedback from the 202 response — not from polling.
  await expect(page.locator('.badge', { hasText: /останавливается|cancelling/i })).toBeVisible({
    timeout: 3000,
  });
  expect(cancelPosts).toBe(1);

  // Server confirms the cancellation; polling lands on the terminal state.
  detailState = 'cancelled';
  await expect(page.locator('.badge', { hasText: /отменён|cancelled/i })).toBeVisible({
    timeout: 15000,
  });
  await expect(page.getByText(/прогон отменён|run cancelled/i).first()).toBeVisible();

  // No fake mutation score or outcomes for a cancelled run.
  await expect(page.locator('.content')).not.toContainText('MUTATION SCORE');
  expect(outcomesRequests).toBe(0);
});

test('Duplicate clicks on the confirm button send exactly one POST', async ({ page }) => {
  let cancelPosts = 0;
  let releaseCancel!: () => void;
  const cancelGate = new Promise<void>((resolve) => {
    releaseCancel = resolve;
  });
  await page.route('**/api/runs/run-mock100/cancel', async (route) => {
    cancelPosts += 1;
    await cancelGate; // hold the request in flight
    return route.fulfill({ status: 202, json: CANCELLING_RUN });
  });
  await page.route('**/api/runs/run-mock100', (route) => route.fulfill({ json: RUNNING_RUN }));

  await page.goto('/#/runs/run-mock100');
  await page.getByRole('button', { name: /отменить прогон|Cancel run/i }).click();
  const dialog = page.locator('.dialog');
  await expect(dialog).toBeVisible();
  const confirm = dialog.getByRole('button', { name: /отменить прогон|Cancel run/i });
  await confirm.click();
  await confirm.click();
  await confirm.click();
  releaseCancel();
  await expect(page.locator('.badge', { hasText: /останавливается|cancelling/i })).toBeVisible({
    timeout: 5000,
  });
  expect(cancelPosts).toBe(1);
});

test('Cancelled state survives a page reload and shows no outcomes', async ({ page }) => {
  let outcomesRequests = 0;
  await page.route('**/api/runs/run-mock100/outcomes', (route) => {
    outcomesRequests += 1;
    return route.fulfill({ json: [] });
  });
  await page.route('**/api/runs/run-mock100', (route) => route.fulfill({ json: CANCELLED_RUN }));

  await page.goto('/#/runs/run-mock100');
  await expect(page.locator('.badge', { hasText: /отменён|cancelled/i })).toBeVisible();
  await expect(page.getByText(/прогон отменён|run cancelled/i).first()).toBeVisible();

  // Reload — status comes from the (mocked) persisted record again.
  await page.reload();
  await expect(page.locator('.badge', { hasText: /отменён|cancelled/i })).toBeVisible();
  await expect(page.locator('.content')).not.toContainText('MUTATION SCORE');
  expect(outcomesRequests).toBe(0);
});

test('RU and EN copy both render the cancellation state', async ({ page }) => {
  await page.route('**/api/runs/run-mock100', (route) => route.fulfill({ json: RUNNING_RUN }));

  // RU (default locale on this dev server build)
  await page.goto('/#/runs/run-mock100');
  await expect(page.getByRole('button', { name: 'Отменить прогон' })).toBeVisible();

  // Switch to EN via Settings
  await page.goto('/#/settings');
  await page.getByRole('radio', { name: 'English' }).click();
  await page.goto('/#/runs/run-mock100');
  await expect(page.getByRole('button', { name: 'Cancel run' })).toBeVisible();

  // Switch back to RU
  await page.goto('/#/settings');
  await page.getByRole('radio', { name: 'Русский' }).click();
  await page.goto('/#/runs/run-mock100');
  await expect(page.getByRole('button', { name: 'Отменить прогон' })).toBeVisible();
});

test('Completed run cancel flow: button hidden, results visible', async ({ page }) => {
  await page.route('**/api/runs/run-mock100/outcomes', (route) => route.fulfill({ json: [] }));
  await page.route('**/api/runs/run-mock100', (route) => route.fulfill({ json: COMPLETED_RUN }));
  await page.goto('/#/runs/run-mock100');
  await expect(page.getByRole('button', { name: /отменить прогон|Cancel run/i })).toHaveCount(0);
  await expect(page.locator('.content')).toContainText('MUTATION SCORE');
});
