import { test, expect } from '@playwright/test';

/**
 * The outcomes cache:
 *  - caches successful (even empty) responses per run id,
 *  - does NOT cache failed responses — next call retries over the wire,
 *  - dedupes concurrent requests for the same run id.
 */

const SURVIVED_OUTCOME = {
  operator_id: 'SIG_COMPARE_EQ',
  role: 'signature_verifier',
  file: 'app/security.py',
  function: 'verify_signature',
  kind: 'SURVIVED',
  failing_tests: [],
  duration_seconds: 0.88,
  error_type: null,
  note: 'compares digests',
  unified_diff: '--- a/x\n+++ b/x\n',
  line: 61,
};

const RUN_ITEM = {
  id: 'run-mock003',
  project_path: '/home/dev/demo',
  status: 'completed',
  progress: 100,
  error: null,
  created_at: '2026-11-09T20:35:29.465101Z',
  finished_at: '2026-11-09T20:35:37.701411Z',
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
  },
};

test.beforeEach(async ({ page }) => {
  await page.route('**/health', (route) =>
    route.fulfill({ json: { status: 'ok', version: '0.0.1', tool: 'mutvera' } }),
  );
  await page.route('**/api/projects', (route) => route.fulfill({ json: [] }));
  await page.route('**/api/runs', (route) => route.fulfill({ json: [RUN_ITEM] }));
  await page.route('**/api/findings/', (route) => route.fulfill({ json: [] }));
});

test('failed outcomes fetch is NOT cached; retry hits the wire', async ({ page }) => {
  let attempt = 0;
  let wireRequests = 0;

  await page.route('**/api/runs/run-mock003/outcomes', (route) => {
    wireRequests += 1;
    attempt += 1;
    if (attempt === 1) {
      return route.fulfill({ status: 500, body: 'simulated server error' });
    }
    return route.fulfill({ json: [SURVIVED_OUTCOME] });
  });

  await page.goto('/#/findings');
  await page.waitForTimeout(700);
  expect(wireRequests).toBe(1);

  await page.locator('.sidebar').getByRole('link', { name: 'Прогоны' }).click();
  await page.waitForTimeout(400);
  await page.locator('.sidebar').getByRole('link', { name: 'Проблемы' }).click();
  await page.waitForTimeout(700);
  expect(wireRequests).toBe(2);
});

test('successful empty outcomes response IS cached (no refetch)', async ({ page }) => {
  let wireRequests = 0;

  await page.route('**/api/runs/run-mock003/outcomes', (route) => {
    wireRequests += 1;
    return route.fulfill({ json: [] });
  });

  await page.goto('/#/findings');
  await page.waitForTimeout(700);
  await page.locator('.sidebar').getByRole('link', { name: 'Обзор' }).click();
  await page.waitForTimeout(400);
  await page.locator('.sidebar').getByRole('link', { name: 'Проблемы' }).click();
  await page.waitForTimeout(500);
  expect(wireRequests).toBe(1);
});

test('failed outcomes fetch does not render survived mutants', async ({ page }) => {
  await page.route('**/api/runs/run-mock003/outcomes', (route) =>
    route.fulfill({ status: 500, body: 'simulated server error' }),
  );

  await page.goto('/#/findings');
  await page.waitForTimeout(700);
  await expect(page.locator('.content')).toContainText('SIG_COMPARE_EQ', { timeout: 500 }).catch(() => {});
  // Failure must NOT be reported as survived mutants.
  await expect(page.locator('.content')).not.toContainText('SIG_COMPARE_EQ');
});
