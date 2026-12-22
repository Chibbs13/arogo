import { test, expect } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import path from 'node:path';
import { root, startServer } from './server';

test.use({ extraHTTPHeaders: {} });
const token = 'test-only-local-operator-token-00000000';

test('operator unlock, cookie request protection, expiry and restart', async ({ page }) => {
  const server = await startServer();
  try {
    await page.goto(server.url);
    await expect(page.getByText('Unlock your local workspace.')).toBeVisible();
    expect((await page.request.get(`${server.url}/agents`)).status()).toBe(401);
    await page.getByLabel('Operator code').fill(token);
    await page.getByRole('button', { name: 'Unlock Arogo' }).click();
    await expect(page.getByRole('heading', { name: 'What shall we make?' })).toBeVisible();
    expect((await page.request.post(`${server.url}/agents/arogo/messages`, { data: { content: 'unprotected' } })).status()).toBe(403);
    const message = page.getByRole('textbox', { name: 'Message Arogo', exact: true });
    await message.fill('Hello securely'); await message.press('Enter');
    await expect(page.getByText('Hello. What would you like to make?', { exact: true })).toBeVisible();
    expect(await page.evaluate(() => Object.keys(localStorage))).not.toContain('arogo-token');
    const cookies = await page.context().cookies();
    expect(cookies.find(c => c.name === 'arogo_session')?.httpOnly).toBe(true);
    await server.restart(); await page.reload();
    await expect(page.getByLabel('Operator code')).toBeVisible();
    await page.getByLabel('Operator code').fill(token);
    await page.getByRole('button', { name: 'Unlock Arogo' }).click();
    await expect(page.getByText('Hello securely', { exact: true })).toBeVisible();
  } finally { await server.close(); }
});

test('inspect tools, propose exact grant, approve, use, inspect receipt and revoke', async ({ page }) => {
  const server = await startServer();
  try {
    const errors: string[] = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.goto(server.url);
    await page.getByLabel('Operator code').fill(token);
    await page.getByRole('button', { name: 'Unlock Arogo' }).click();
    await page.getByRole('button', { name: 'Chat with Pip', exact: true }).click();
    await page.getByLabel('About Pip', { exact: true }).click();
    const panel = page.locator('.capabilities');
    await panel.locator('> summary').click();
    await panel.getByText('Propose an additional capability', { exact: true }).click();
    await panel.getByLabel('Capability tool').selectOption('memory_put');
    await panel.getByLabel('Responsibilities and justification').fill('Remember operator-approved study notes with provenance.');
    await panel.getByRole('button', { name: 'Review capability proposal' }).click();
    await expect(panel.getByRole('status')).toContainText('Proposal ready');
    await page.getByLabel('About Pip', { exact: true }).click();
    const card = page.getByRole('region', { name: 'Capability proposal: Pip' });
    await card.getByText('Exact configuration and limits', { exact: true }).click();
    const profile = JSON.parse((await card.locator('.configuration pre').textContent())!);
    expect(profile.tool_grants[0].tool).toBe('memory_put');
    expect(profile.tool_grants[0].resources).toEqual({});
    expect(profile.limits.max_cost_usd).toBe(0);
    const directory = path.join(root, '.local/phase5a/screenshots');
    await mkdir(directory, { recursive: true });
    await page.screenshot({ path: path.join(directory, 'capability-approval.png'), fullPage: true });
    await card.getByRole('button', { name: 'Approve capabilities', exact: true }).click();
    await expect(card).toContainText('Capabilities approved');
    const message = page.getByRole('textbox', { name: 'Message Pip', exact: true });
    await message.fill('/remember'); await message.press('Enter');
    await expect(page.getByText('Knowledge stored with provenance.', { exact: true })).toBeVisible();
    await page.locator('.run-details > summary').click();
    await page.getByText('memory_put: succeeded', { exact: true }).click();
    await expect(page.locator('.tool-receipts')).toContainText('operator browser test');
    await page.screenshot({ path: path.join(directory, 'tool-receipt.png'), fullPage: true });
    await server.restart(); await page.reload();
    await page.getByLabel('Operator code').fill(token);
    await page.getByRole('button', { name: 'Unlock Arogo' }).click();
    await expect(page.getByText('Knowledge stored with provenance.', { exact: true })).toBeVisible();
    await page.getByLabel('About Pip', { exact: true }).click();
    await panel.locator('> summary').click();
    await panel.getByRole('button', { name: 'Revoke memory_put', exact: true }).click();
    await expect(panel.getByRole('button', { name: 'Revoke memory_put', exact: true })).toHaveCount(0);
    expect(errors).toEqual([]);
  } finally { await server.close(); }
});

test('approve a read-only workspace, review its exact scope and revoke it', async ({ page }) => {
  const server = await startServer();
  const directory = path.join(path.dirname(server.unavailable), 'scope');
  await mkdir(directory);
  try {
    await page.goto(server.url);
    await page.getByLabel('Operator code').fill(token);
    await page.getByRole('button', { name: 'Unlock Arogo' }).click();
    await page.getByRole('button', { name: 'Chat with Pip', exact: true }).click();
    await page.getByLabel('About Pip', { exact: true }).click();
    const panel = page.locator('.capabilities');
    await panel.locator('> summary').click();
    await panel.getByText('Approve a resource', { exact: true }).click();
    await panel.getByLabel('Resource identifier').fill('documents');
    await panel.getByLabel('Absolute directory').fill(directory);
    await expect(panel.getByRole('button', { name: 'Approve resource', exact: true })).toBeDisabled();
    await expect(panel.getByLabel('Read only', { exact: true })).toBeChecked();
    await panel.getByRole('checkbox', { name: 'I approve access to this exact directory and mode.' }).check();
    await panel.getByRole('button', { name: 'Approve resource', exact: true }).click();
    await expect(panel.getByRole('status')).toContainText('Resource approved.');
    await panel.getByText('Propose an additional capability', { exact: true }).click();
    await panel.getByLabel('Capability tool').selectOption('file_read');
    await panel.getByRole('checkbox', { name: /documents/ }).check();
    await panel.getByLabel('Responsibilities and justification').fill('Read only the approved documents for summaries.');
    await panel.getByRole('button', { name: 'Review capability proposal' }).click();
    await expect(panel.getByRole('status')).toContainText('Proposal ready');
    await page.getByLabel('About Pip', { exact: true }).click();
    const card = page.getByRole('region', { name: 'Capability proposal: Pip' });
    await card.getByText('Scope documents', { exact: true }).click();
    const scope = JSON.parse((await card.locator('.capability-list pre').textContent())!);
    expect(scope.config.read_only).toBe(true);
    expect(scope.config.path).toBe(directory);
    await card.getByRole('button', { name: 'Approve capabilities', exact: true }).click();
    await expect(card).toContainText('Capabilities approved');
    await page.getByLabel('About Pip', { exact: true }).click();
    await panel.getByText('Tool catalog and resource scopes', { exact: true }).click();
    await panel.getByText('documents (workspace, approved)', { exact: true }).click();
    await panel.getByRole('button', { name: 'Revoke resource documents', exact: true }).click();
    await expect(panel.getByText('Definition or scope changed. Review a fresh proposal before use.', { exact: true })).toBeVisible();
    await expect(panel.getByRole('button', { name: 'Revoke resource documents', exact: true })).toHaveCount(0);
  } finally { await server.close(); }
});

test('Arogo proposes an existing agent grant through the shared engine without activating it', async ({ page }) => {
  const server = await startServer();
  try {
    await page.goto(server.url);
    await page.getByLabel('Operator code').fill(token);
    await page.getByRole('button', { name: 'Unlock Arogo' }).click();
    const message = page.getByRole('textbox', { name: 'Message Arogo', exact: true });
    await message.fill('/grant-memory'); await message.press('Enter');
    const card = page.getByRole('region', { name: 'Capability proposal: Pip' });
    await expect(card).toContainText('memory_search');
    await expect(page.getByText("Pip's permissions are enabled.", { exact: true })).not.toBeVisible();
    const people = await (await page.request.get(`${server.url}/agents`)).json();
    expect(people.find((a: { id: string }) => a.id === 'pip').allowed_tools).not.toContain('memory_search');
    await card.getByRole('button', { name: 'Decline capabilities', exact: true }).click();
    await expect(card).toContainText('Capabilities declined');
    const proposals = await (await page.request.get(`${server.url}/tool-proposals`)).json();
    expect(proposals[0].status).toBe('rejected');
    await page.reload();
    await expect(page.getByRole('region', { name: 'Capability proposal: Pip' })).toHaveCount(0);
  } finally { await server.close(); }
});

test('grant grouped workspace access with read, write and execute kept distinct', async ({ page }) => {
  const server = await startServer();
  const base = path.dirname(server.unavailable);
  await mkdir(path.join(base, 'project')); await mkdir(path.join(base, 'docs'));
  try {
    await page.goto(server.url);
    await page.getByLabel('Operator code').fill(token);
    await page.getByRole('button', { name: 'Unlock Arogo' }).click();
    await page.getByRole('button', { name: 'Chat with Pip', exact: true }).click();
    await page.getByLabel('About Pip', { exact: true }).click();
    const panel = page.locator('.capabilities');
    const expand = async (summary: string) => {
      const section = page.locator('details', { has: page.locator(':scope > summary', { hasText: summary }) }).first();
      if (await section.getAttribute('open') === null) await section.locator(':scope > summary').click();
    };
    await expand('Capabilities and integrations');
    await expand('Approve a resource');
    for (const [id, readOnly] of [['project', false], ['docs', true]] as const) {
      await panel.getByLabel('Resource identifier').fill(id);
      await panel.getByLabel('Absolute directory').fill(path.join(base, id));
      await panel.getByLabel('Read only', { exact: true }).setChecked(readOnly);
      await panel.getByRole('checkbox', { name: 'I approve access to this exact directory and mode.' }).check();
      await panel.getByRole('button', { name: 'Approve resource', exact: true }).click();
      await expect(panel.getByRole('status')).toContainText('Resource approved.');
    }
    await expand('Grant workspace access');
    const level = (name: string) => panel.locator('.access-levels').getByRole('checkbox', { name: new RegExp(`^${name}:`) });
    await panel.getByLabel('Access workspace').selectOption('docs');
    await expect(level('Read')).toBeEnabled();
    await expect(level('Write')).toBeDisabled();
    await expect(level('Execute')).toBeDisabled();
    await expect(panel.locator('.access-levels')).toContainText('approved for reads only');
    await panel.getByLabel('Access workspace').selectOption('project');
    await expect(level('Write')).toBeEnabled();
    await expect(level('Execute')).toBeDisabled(); // Isolation is not verified in browser tests.
    await expect(panel.locator('.access-levels')).toContainText('OS isolation');
    await level('Read').check(); await level('Write').check();
    await panel.getByLabel('Workspace access justification').fill('Maintain the project source.');
    await panel.getByRole('button', { name: 'Review workspace access', exact: true }).click();
    await expect(panel.getByRole('status')).toContainText('Workspace access proposal ready');
    await page.getByLabel('About Pip', { exact: true }).click();
    const card = page.getByRole('region', { name: 'Capability proposal: Pip' });
    const proposed = card.getByRole('table', { name: 'Workspace access after approval' });
    await expect(proposed.getByRole('row', { name: /project/ })).toHaveText(/projectAllowedAllowedNot allowed/);
    await card.getByText('Exact configuration and limits', { exact: true }).click();
    const profile = JSON.parse((await card.locator('.configuration pre').textContent())!);
    expect(profile.tool_grants.map((g: { tool: string }) => g.tool).sort()).toEqual(['file_create', 'file_edit', 'file_list', 'file_read', 'file_search']);
    expect(profile.tool_grants.every((g: { resources: object }) => Object.keys(g.resources).join() === 'project')).toBe(true);
    await card.getByRole('button', { name: 'Approve capabilities', exact: true }).click();
    await expect(card).toContainText('Capabilities approved');

    // Adding read access to a second workspace keeps the first one's scopes.
    await page.getByLabel('About Pip', { exact: true }).click();
    await expand('Capabilities and integrations');
    await expand('Grant workspace access');
    await panel.getByLabel('Access workspace').selectOption('docs');
    await level('Read').check();
    await panel.getByLabel('Workspace access justification').fill('Read the reference documents.');
    await panel.getByRole('button', { name: 'Review workspace access', exact: true }).click();
    await expect(panel.getByRole('status')).toContainText('Workspace access proposal ready');
    await page.getByLabel('About Pip', { exact: true }).click();
    const second = page.getByRole('region', { name: 'Capability proposal: Pip' }).filter({ hasText: 'Read the reference documents.' });
    await expect(second.getByRole('table', { name: 'Workspace access after approval' }).getByRole('row', { name: /project/ })).toHaveText(/projectAllowedAllowedNot allowed/);
    await second.getByRole('button', { name: 'Approve capabilities', exact: true }).click();
    await expect(second).toContainText('Capabilities approved');
    await page.getByLabel('About Pip', { exact: true }).click();
    await expand('Capabilities and integrations');
    const access = panel.getByRole('table', { name: 'Workspace access' });
    await expect(access.getByRole('row', { name: /project/ })).toHaveText(/projectAllowedAllowedNot allowed/);
    await expect(access.getByRole('row', { name: /docs/ })).toHaveText(/docsAllowedNot allowedNot allowed/);

    // Levels remain individual grants: revoking one tool narrows only that level.
    await panel.getByRole('button', { name: 'Revoke file_edit', exact: true }).click();
    await expect(access.getByRole('row', { name: /project/ })).toHaveText(/projectAllowedPartly: file_createNot allowed/);
    const directory = path.join(root, '.local/permissions/screenshots');
    await mkdir(directory, { recursive: true });
    await page.screenshot({ path: path.join(directory, 'workspace-access.png'), fullPage: true });
  } finally { await server.close(); }
});
