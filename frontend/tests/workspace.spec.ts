import { test, expect } from '@playwright/test';
import type { Page } from '@playwright/test';
import { mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { root, startServer } from './server';

test.use({ extraHTTPHeaders: {} });
const token = 'test-only-local-operator-token-00000000';

async function expand(page: Page, summary: string) {
  const section = page.locator('details', { has: page.locator(':scope > summary', { hasText: summary }) }).first();
  if (await section.getAttribute('open') === null) await section.locator(':scope > summary').click();
}

test('an agent builds files that the workspace panel shows and previews in isolation', async ({ page }) => {
  const server = await startServer();
  const base = path.dirname(server.unavailable);
  const work = path.join(base, 'work');
  await mkdir(work);
  try {
    const errors: string[] = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.goto(server.url);
    await page.getByLabel('Operator code').fill(token);
    await page.getByRole('button', { name: 'Unlock Arogo' }).click();
    await page.getByRole('button', { name: 'Chat with Pip', exact: true }).click();
    // An ordinary conversation has no workspace panel.
    await expect(page.getByRole('complementary', { name: 'Workspace' })).toHaveCount(0);

    await page.getByLabel('About Pip', { exact: true }).click();
    await expand(page, 'Capabilities and integrations');
    await expand(page, 'Approve a resource');
    const panel = page.locator('.capabilities');
    await panel.getByLabel('Resource identifier').fill('work');
    await panel.getByLabel('Absolute directory').fill(work);
    await panel.getByLabel('Read only', { exact: true }).uncheck();
    await panel.getByRole('checkbox', { name: 'I approve access to this exact directory and mode.' }).check();
    await panel.getByRole('button', { name: 'Approve resource', exact: true }).click();
    await expect(panel.getByRole('status')).toContainText('Resource approved.');
    await expand(page, 'Grant workspace access');
    await panel.getByLabel('Access workspace').selectOption('work');
    const level = (name: string) => panel.locator('.access-levels').getByRole('checkbox', { name: new RegExp(`^${name}:`) });
    await level('Read').check(); await level('Write').check();
    await panel.getByLabel('Workspace access justification').fill('Build small web pages.');
    await panel.getByRole('button', { name: 'Review workspace access', exact: true }).click();
    await expect(panel.getByRole('status')).toContainText('Workspace access proposal ready');
    await page.getByLabel('About Pip', { exact: true }).click();
    const card = page.getByRole('region', { name: 'Capability proposal: Pip' });
    await card.getByRole('button', { name: 'Approve capabilities', exact: true }).click();
    await expect(card).toContainText('Capabilities approved');

    // Give the agent the budget the task needs (three file writes).
    await page.getByLabel('About Pip', { exact: true }).click();
    await expand(page, 'Instructions and limits');
    await page.getByLabel('Tool calls per reply').fill('6');
    await page.getByRole('button', { name: 'Save settings' }).click();
    await expect(page.getByText('Settings saved. They apply from the next reply.')).toBeVisible();
    await page.getByLabel('About Pip', { exact: true }).click();

    const workspace = page.getByRole('complementary', { name: 'Workspace' });
    await expect(workspace).toBeVisible();
    await expect(workspace.getByRole('tree', { name: 'Workspace files' })).toHaveCount(0);
    await expect(workspace).toContainText('This workspace is empty.');

    // Hold the model so the live progress of the real run is visible.
    const pause = path.join(base, 'pause');
    await writeFile(pause, '');
    const message = page.getByRole('textbox', { name: 'Message Pip', exact: true });
    await message.fill('/build'); await message.press('Enter');
    const progress = page.getByRole('status', { name: 'Pip progress' });
    await expect(progress).toContainText('Pip is working with deterministic-v1');
    // Execution steps are labelled by the program's own outcome, not by the receipt
    // status (which only says the call completed). Receipts in the server's shape are
    // added to the real run's response while it is held.
    const receipt = (id: number, callId: string, status: string, returnCode: number) => ({
      id, call_id: callId, tool: 'execution_run', status: 'succeeded', version: '1', effects: 'execute',
      arguments: JSON.stringify({ workspace: 'work', kind: 'terminal', program: 'python3 -m pytest -q' }), resources: null,
      result: JSON.stringify({ data: { status, return_code: returnCode, output: '' } }),
      dispatched_at: '2026-12-22T10:00:00.000Z', finished_at: '2026-12-22T10:00:01.000Z' });
    await page.route('**/runs/*', async route => {
      const response = await route.fetch();
      const body = await response.json() as { tool_receipts: unknown[] };
      body.tool_receipts.push(receipt(9001, 'model-call', 'succeeded', 0), receipt(9002, 'verify-1', 'failed', 1));
      await route.fulfill({ response, json: body });
    });
    await expect(progress.locator('li.step')).toHaveText([/^Passed\s*execution_run/, /^Failed\s*Operator check/]);
    await page.unroute('**/runs/*');
    await rm(pause);
    await expect(page.getByText('I built a small habit page in work.', { exact: true })).toBeVisible();

    // Generated artifacts are the real files on disk, listed from the run's receipts.
    const changed = page.getByLabel('Files changed in this reply');
    await expect(changed.getByRole('button')).toHaveText(['index.html', 'app.js', 'styles/site.css']);
    expect(await readFile(path.join(work, 'styles', 'site.css'), 'utf8')).toContain('rgb(63, 94, 68)');
    await changed.getByRole('button', { name: 'app.js' }).click();
    await expect(workspace.getByRole('region', { name: 'File app.js' })).toContainText("checks.push('api blocked')");
    const tree = workspace.getByRole('tree', { name: 'Workspace files' });
    await tree.getByRole('button', { name: /styles/ }).click();
    await tree.getByRole('button', { name: /site\.css/ }).click();
    await expect(workspace.getByRole('region', { name: 'File styles/site.css' })).toContainText('rgb(63, 94, 68)');

    await workspace.getByRole('tab', { name: 'Terminal' }).click();
    await expect(workspace).toContainText('No programs have run in isolation yet.');

    await workspace.getByRole('tab', { name: 'Preview' }).click();
    const frame = page.frameLocator('iframe[title="Preview of index.html"]');
    await expect(frame.getByRole('heading', { name: 'Habit tracker' })).toBeVisible();
    await expect(frame.getByRole('listitem')).toHaveText(['Read', 'Walk']);
    await expect(frame.getByRole('heading')).toHaveCSS('color', 'rgb(63, 94, 68)');
    // The generated page runs, but cannot reach Arogo, its storage or its parent page.
    await expect(frame.locator('#checks')).toHaveText('parent blocked, storage blocked, api blocked');
    expect(await page.locator('iframe').getAttribute('sandbox')).toBe('allow-scripts allow-forms allow-modals');

    const directory = path.join(root, '.local/workspaces/screenshots');
    await mkdir(directory, { recursive: true });
    await page.screenshot({ path: path.join(directory, 'workspace-preview.png') });

    await page.getByRole('button', { name: 'Hide workspace' }).click();
    await expect(workspace).toHaveCount(0);
    await page.getByRole('button', { name: 'Workspace', exact: true }).click();
    await expect(workspace).toBeVisible();
    await page.getByRole('button', { name: 'Chat with Arogo', exact: true }).click();
    await expect(page.getByRole('complementary', { name: 'Workspace' })).toHaveCount(0);
    expect(errors).toEqual([]);
  } finally { await server.close(); }
});
