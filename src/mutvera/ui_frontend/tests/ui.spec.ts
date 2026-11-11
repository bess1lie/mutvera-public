import { test, expect } from '@playwright/test';

/**
 * Smoke coverage for the local UI against the real FastAPI backend on :8000.
 * Mutvera must be running (`mutvera ui` or equivalent) for these to pass.
 */

test.describe('navigation & shell', () => {
  test('all main pages render without console errors', async ({ page }) => {
    const errors: string[] = [];
    page.on('pageerror', (err) => errors.push(err.message));
    page.on('console', (msg) => {
      if (msg.type() === 'error') errors.push(msg.text());
    });

    const routes = ['/', '/projects', '/runs', '/findings', '/reports', '/settings'];
    for (const route of routes) {
      await page.goto(`/#${route}`);
      await expect(page.locator('.content')).toBeVisible();
    }
    expect(errors).toEqual([]);
  });

  test('sidebar navigates between pages', async ({ page }) => {
    await page.goto('/#/');
    await page.getByRole('link', { name: /Проекты|Projects/ }).first().click();
    await expect(page).toHaveURL(/#\/projects/);
  });

  test('unknown route shows 404 state', async ({ page }) => {
    await page.goto('/#/no-such-page');
    await expect(page.locator('.content')).toContainText(/Page not found|Страница не найдена/i);
  });
});

test.describe('localization', () => {
  test('default locale is Russian and persists across reload', async ({ page }) => {
    await page.goto('/#/settings');
    await expect(page.locator('html')).toHaveAttribute('lang', 'ru');
    await expect(page.locator('.content')).toContainText('Внешний вид');
    await page.reload();
    await expect(page.locator('.content')).toContainText('Внешний вид');
  });

  test('English switch changes UI without reload and persists', async ({ page }) => {
    await page.goto('/#/settings');
    await page.locator('.segmented [role="radio"]', { hasText: 'English' }).click();
    await expect(page.locator('.content')).toContainText('Appearance');
    await expect(page.locator('html')).toHaveAttribute('lang', 'en');
    await page.reload();
    await expect(page.locator('.content')).toContainText('Appearance');
  });
});

test.describe('theme', () => {
  test('dark/light toggle persists across reload', async ({ page }) => {
    await page.goto('/#/settings');
    const initial = await page.evaluate(() => document.documentElement.dataset.theme);
    await page.locator('.theme-toggle').click();
    const toggled = await page.evaluate(() => document.documentElement.dataset.theme);
    expect(toggled).not.toEqual(initial);
    await page.reload();
    const after = await page.evaluate(() => document.documentElement.dataset.theme);
    expect(after).toEqual(toggled);
  });
});

test.describe('projects flow', () => {
  test('add form opens via ?add=1 and rejects invalid scope', async ({ page }) => {
    await page.goto('/#/projects?add=1');
    await expect(page.locator('#scope-path')).toBeVisible();
    await page.locator('#scope-path').fill('/definitely/not/a/real/mutvera.yaml');
    await page.locator('button[type="submit"]').click();
    await expect(page.locator('.field-error')).toBeVisible();
  });
});
