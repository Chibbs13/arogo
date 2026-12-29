import { test, expect } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import path from 'node:path';
import { root, startServer } from './server';

test.use({ extraHTTPHeaders: {} });
const token = 'test-only-local-operator-token-00000000';
const screenshots = path.join(root, '.local/settings/screenshots');

for (const [id, name] of [['pip', 'Pip'], ['arogo', 'Arogo']]) {
  test(`the operator edits ${name}'s instructions and limits`, async ({ page }) => {
    const server = await startServer();
    try {
      const errors: string[] = [];
      page.on('pageerror', e => errors.push(e.message));
      await page.goto(server.url);
      await page.getByLabel('Operator code').fill(token);
      await page.getByRole('button', { name: 'Unlock Arogo' }).click();
      if (id !== 'arogo') await page.getByRole('button', { name: `Chat with ${name}`, exact: true }).click();
      await page.getByLabel(`About ${name}`, { exact: true }).click();
      const settings = page.locator('.agent-settings');
      await settings.locator('> summary').click();
      await settings.getByLabel('Instructions').fill('Answer in one short paragraph.');
      await settings.getByLabel('Tool calls per reply').fill('30');
      await settings.getByLabel('Time limit per reply (seconds)').fill('900');
      await settings.getByRole('button', { name: 'Save settings' }).click();
      await expect(settings.getByRole('status')).toHaveText('Settings saved. They apply from the next reply.');
      const saved = (await (await page.request.get(`${server.url}/agents`)).json()).find((a: { id: string }) => a.id === id);
      expect(saved.instructions).toBe('Answer in one short paragraph.');
      expect([saved.limits.max_tool_calls, saved.limits.timeout_seconds]).toEqual([30, 900]);
      expect(saved.limits.max_cost_usd).toBe(0);

      await settings.getByLabel('Model steps per reply').fill('0');
      await settings.getByRole('button', { name: 'Save settings' }).click();
      await expect(settings.getByRole('alert')).toBeVisible();  // The server's schema refuses it.
      await page.reload();
      await page.getByLabel(`About ${name}`, { exact: true }).click();
      await page.locator('.agent-settings > summary').click();
      await expect(page.locator('.agent-settings').getByLabel('Tool calls per reply')).toHaveValue('30');
      if (id === 'arogo') {
        await mkdir(screenshots, { recursive: true });
        await page.locator('.profile-panel').screenshot({ path: path.join(screenshots, 'master-settings.png') });
      }
      expect(errors).toEqual([]);
    } finally { await server.close(); }
  });
}

test('unlocking a tab left open across an update loads the current interface', async ({ page }) => {
  const server = await startServer();
  try {
    await page.goto(server.url);
    await expect(page.getByLabel('Operator code')).toBeVisible();
    // Stands for the code of the version this tab was opened with.
    await page.evaluate(() => { document.documentElement.dataset.opened = 'before-update'; });
    await page.getByLabel('Operator code').fill(token);
    await page.getByRole('button', { name: 'Unlock Arogo' }).click();
    await expect(page.getByLabel('About Arogo', { exact: true })).toBeVisible();
    await expect(page.locator('html')).not.toHaveAttribute('data-opened', 'before-update');
  } finally { await server.close(); }
});

test('running a program is not a check: the warning stays until your check runs', async ({ page }) => {
  const server = await startServer(undefined, false, false, false, false, true);
  try {
    // What the backend reports when any program, even `ls` elsewhere, ran after the change.
    await page.route('**/agents/pip/messages*', async route => {
      const response = await route.fetch();
      const rows = await response.json() as { run_evidence: { verification: object | null } }[];
      await route.fulfill({ response, json: rows.map(row => ({ ...row, run_evidence: { ...row.run_evidence, executed_after_change: true } })) });
    });
    await page.goto(server.url);
    await page.getByLabel('Operator code').fill(token);
    await page.getByRole('button', { name: 'Unlock Arogo' }).click();
    const unverified = page.locator('.message-agent').filter({ hasText: 'All tests pass.' });
    await expect(unverified.locator('.evidence-note')).toHaveText('Files changed, but no check ran on them. Claims in this reply are not verified.');
    await page.unrouteAll({ behavior: 'wait' });
  } finally { await server.close(); }
});

test('answers show what actually ran, not what the model claimed', async ({ page }) => {
  const server = await startServer(undefined, false, false, false, false, true);
  try {
    await page.goto(server.url);
    await page.getByLabel('Operator code').fill(token);
    await page.getByRole('button', { name: 'Unlock Arogo' }).click();
    const unverified = page.locator('.message-agent').filter({ hasText: 'All tests pass.' });
    await expect(unverified.locator('.evidence-note')).toHaveText('Files changed, but no check ran on them. Claims in this reply are not verified.');
    const verified = page.locator('.message-agent').filter({ hasText: 'Fixed the area function.' });
    await expect(verified.locator('.evidence-note.passed summary')).toHaveText('Checked with python3 -m unittest: passed.');
    await expect(page.locator('.message-agent')).toHaveCount(2);  // Tool-call steps are not answers.
  } finally { await server.close(); }
});
