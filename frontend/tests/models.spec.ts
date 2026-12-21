import { test, expect } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import path from 'node:path';
import { root, startServer } from './server';

const screenshots = path.join(root, '.local/phase4b/screenshots');

test('choose automatic selection and inspect a run without leaving the conversation', async ({ page }) => {
  const server = await startServer();
  try {
    const errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(`${server.url}/?agent=pip`);
    await page.getByLabel('About Pip', { exact: true }).click();
    const select = page.getByLabel('Model for Pip');
    await expect(select).toHaveValue('profile');
    await expect(select.locator('option')).toHaveText(
      ['Profile model (deterministic-v1)', 'Automatic (local)', 'Always deterministic-v1']);
    await select.selectOption('auto');
    await expect(select).toHaveValue('auto');
    const preferences = await (await page.request.get(`${server.url}/models`)).json();
    expect(preferences.preferences.pip).toEqual({ mode: 'auto', model: null });
    await page.locator('.local-models summary').click();
    await expect(page.locator('.local-models')).toContainText('deterministic-v1');
    await page.getByLabel('About Pip', { exact: true }).click();

    const field = page.getByRole('textbox', { name: /^Message / });
    await field.fill('Hello Pip'); await field.press('Enter');
    const details = page.locator('.run-details').last();
    await expect(details.locator('summary')).toContainText('deterministic-v1 · Simple');
    await details.locator('summary').click();
    await expect(details).toContainText('Only compatible local model');
    await expect(details).toContainText('Tokens (measured)');
    await expect(details).toContainText('Input estimate (preflight bound)');
    await mkdir(screenshots, { recursive: true });
    await page.screenshot({ path: path.join(screenshots, '01-run-details.png'), fullPage: true, animations: 'disabled' });

    await page.reload();
    await expect(page.locator('.run-details summary').last()).toContainText('deterministic-v1 · Simple');
    expect(errors).toEqual([]);
  } finally { await server.close(); }
});
