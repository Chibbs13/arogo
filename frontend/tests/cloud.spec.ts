import { test, expect } from '@playwright/test';
import { mkdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { root, startServer } from './server';

test('cloud consent, exact limits, explicit model choice and durable uncertain spending', async ({ page }) => {
  const server = await startServer(undefined, false, false, false, true);
  try {
    const errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(server.url);
    await page.getByLabel('About Arogo', { exact: true }).click();
    await page.locator('.cloud-controls > summary').click();
    const controls = page.locator('.cloud-controls');
    await expect(controls).toContainText('Cumulative budget $0');
    const selection = page.getByLabel('Model for Arogo');
    await expect(selection).toHaveValue('profile');
    await expect(selection.locator('option')).not.toContainText(['openai / mock-cloud (paid)']);
    await controls.getByLabel('Cumulative budget (USD)', { exact: true }).fill('1');
    await controls.getByRole('button', { name: 'Approve cumulative budget' }).click();
    await expect(controls).toContainText('Cumulative budget $1');
    await controls.getByLabel('Cloud model', { exact: true }).selectOption('openai/mock-cloud');
    await controls.getByLabel('Run limit (USD)', { exact: true }).fill('0.1');
    await expect(controls.getByRole('button', { name: 'Authorize cloud use', exact: true })).toBeDisabled();
    await controls.getByText('Review exact agent configuration', { exact: true }).click();
    expect(JSON.parse((await controls.locator('pre').textContent())!).provider).toBe('deterministic');
    await controls.getByRole('checkbox').check();
    await controls.getByRole('button', { name: 'Authorize cloud use', exact: true }).click();
    await expect(controls).toContainText('Authorized: openai / mock-cloud, up to $0.1 per run.');
    await expect(selection).toHaveValue('profile');
    await selection.selectOption('cloud:openai/mock-cloud');
    await expect(selection).toHaveValue('cloud:openai/mock-cloud');
    const directory = path.join(root, '.local/phase4c/screenshots');
    await mkdir(directory, { recursive: true });
    await page.screenshot({ path: path.join(directory, '01-cloud-approval.png'), fullPage: true, animations: 'disabled' });
    await page.getByLabel('About Arogo', { exact: true }).click();
    const message = page.getByRole('textbox', { name: /^Message / });
    await message.fill('A mocked cloud request'); await message.press('Enter');
    await expect(page.getByText('Mock cloud reply. No paid inference.', { exact: true })).toBeVisible();
    await page.locator('.run-details').last().locator('summary').click();
    await expect(page.locator('.run-details').last()).toContainText('$0.00012 metered; $0 held');

    // The reply shows a moment before the page has finished refreshing and can send again.
    await expect(page.getByRole('button', { name: 'Send message' })).toBeVisible();
    await writeFile(server.unavailable, 'offline');
    await message.fill('Provider outage'); await message.press('Enter');
    await expect(page.getByRole('alert').last()).toContainText('Billing may be uncertain; no retry');
    const before = await (await page.request.get(`${server.url}/spending`)).json();
    expect(before.held_usd).not.toBe(0);
    await server.restart(); await page.reload();
    await page.getByLabel('About Arogo', { exact: true }).click();
    await page.locator('.cloud-controls > summary').click();
    await expect(controls).toContainText(`held $${before.held_usd}`);
    await expect(selection).toHaveValue('cloud:openai/mock-cloud');
    await controls.getByRole('button', { name: 'Revoke cloud authorization' }).click();
    await expect(controls).toContainText('No cloud authorization for Arogo.');
    await expect(selection).toHaveValue('cloud:openai/mock-cloud');
    await selection.selectOption('auto');
    await expect(selection).toHaveValue('auto');
    const after = await (await page.request.get(`${server.url}/spending`)).json();
    expect(after.spent_usd).toBe(before.spent_usd);
    expect(after.held_usd).toBe(before.held_usd);
    expect(errors).toEqual([]);
    await page.screenshot({ path: path.join(directory, '02-held-after-restart.png'), fullPage: true, animations: 'disabled' });
  } finally { await server.close(); }
});

test('Stop preserves the reservation for an in-flight cloud request', async ({ page }) => {
  const server = await startServer(undefined, false, false, false, true);
  try {
    const state = await (await page.request.get(`${server.url}/spending`)).json();
    expect((await page.request.post(`${server.url}/spending/budget`, { data: {
      limit_usd: '1', expected_revision: state.revision, approve: true,
    } })).ok()).toBeTruthy();
    expect((await page.request.post(`${server.url}/agents/pip/cloud-authorization`, { data: {
      provider: 'openai', model: 'mock-cloud', profile_digest: state.profiles.pip,
      offer_digest: state.models[0].digest, run_limit_usd: '0.1', approve: true, share_context: true,
    } })).ok()).toBeTruthy();
    expect((await page.request.post(`${server.url}/agents/pip/model`, { data: {
      mode: 'model', provider: 'openai', model: 'mock-cloud',
    } })).ok()).toBeTruthy();
    await writeFile(server.pause, 'pause');
    await page.goto(`${server.url}/?agent=pip`);
    const field = page.getByRole('textbox', { name: 'Message Pip', exact: true });
    await field.fill('An in-flight mock request'); await field.press('Enter');
    await expect.poll(async () => (await (await page.request.get(`${server.url}/spending`)).json()).held_usd).not.toBe(0);
    await page.getByRole('button', { name: 'Stop reply', exact: true }).click();
    await expect(page.getByRole('alert')).toContainText('This reply was stopped');
    const spending = await (await page.request.get(`${server.url}/spending`)).json();
    expect(spending.spent_usd).toBe(0);
    expect(spending.held_usd).not.toBe(0);
    const history = await (await page.request.get(`${server.url}/agents/pip/messages`)).json();
    const run = await (await page.request.get(`${server.url}/runs/${history[0].run_id}`)).json();
    expect(run.status).toBe('cancelled');
    expect(run.cloud_attempts).toHaveLength(1);
    expect(run.cloud_attempts[0].status).toBe('uncertain');
    expect(run.provider_calls).toHaveLength(0);
  } finally { await server.close(); }
});
