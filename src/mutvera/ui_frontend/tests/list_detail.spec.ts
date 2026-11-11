import { test, expect } from '@playwright/test';

/**
 * The list endpoint (GET /api/runs) returns headline metrics WITHOUT outcomes.
 * Detail endpoints (GET /api/runs/{id}/outcomes) carry full outcome data.
 * These tests pin that split at the UI level with mocked API routes.
 */

const RUN_LIST_ITEM = {
  id: 'run-mock001',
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
    // NOTE: no outcomes key on purpose — this is what the new list returns
  },
};

const RUN_OUTCOMES = [
  {
    operator_id: 'TS_DISABLE',
    role: 'timestamp_check',
    file: 'app/security.py',
    function: 'check_timestamp',
    kind: 'KILLED',
    failing_tests: ['tests.test_webhook::test_stale_timestamp_is_rejected'],
    duration_seconds: 0.95,
    error_type: 'assertion_failure',
    note: 'timestamp check is disabled',
    unified_diff: '--- a/app/security.py\n+++ b/app/security.py\n@@\n-x\n+y\n',
    line: 64,
  },
  {
    operator_id: 'SIG_COMPARE_EQ',
    role: 'signature_verifier',
    file: 'app/security.py',
    function: 'verify_signature',
    kind: 'SURVIVED',
    failing_tests: [],
    duration_seconds: 0.88,
    error_type: null,
    note: 'compares digests with ==',
    unified_diff: '--- a/app/security.py\n+++ b/app/security.py\n@@\n-cmp\n+eq\n',
    line: 61,
  },
];

test.beforeEach(async ({ page }) => {
  await page.route('**/health', (route) =>
    route.fulfill({ json: { status: 'ok', version: '0.0.1', tool: 'mutvera' } }),
  );
  await page.route('**/api/projects', (route) =>
    route.fulfill({ json: [] }),
  );
  await page.route('**/api/runs', (route) =>
    route.fulfill({ json: [RUN_LIST_ITEM] }),
  );
  await page.route('**/api/runs/run-mock001/outcomes', (route) =>
    route.fulfill({ json: RUN_OUTCOMES }),
  );
  await page.route('**/api/findings/', (route) =>
    route.fulfill({ json: [] }),
  );
});

test('Test Runs row shows metrics and duration from list payload only', async ({ page }) => {
  await page.goto('/#/runs');
  await expect(page.locator('tbody tr')).toHaveCount(1);
  await expect(page.locator('tbody')).toContainText('66,7');
  await expect(page.locator('tbody')).toContainText('4 / 2');
  // Σ time comes from duration_seconds_total, not from outcomes math
  await expect(page.locator('tbody')).toContainText('6,5');
});

test('Overview survived mutants come from the detail outcomes endpoint', async ({ page }) => {
  await page.goto('/#/');
  await expect(page.locator('.content')).toContainText('SIG_COMPARE_EQ');
  await expect(page.locator('.content')).toContainText('2\n');
});

test('Findings page lists survived mutants fetched via outcomes endpoint', async ({ page }) => {
  await page.goto('/#/findings');
  await expect(page.locator('.content')).toContainText('SIG_COMPARE_EQ');
  await expect(page.locator('.content')).toContainText('verify_signature');
});
