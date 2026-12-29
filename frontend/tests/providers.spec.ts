import { test, expect } from '@playwright/test';
import type { Page } from '@playwright/test';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { root, startServer } from './server';

const shots = path.join(root, '.local/providers/screenshots');
const start = () => startServer(undefined, false, false, false, false, false, true);

async function connectClaude(page: Page) {
  await page.getByRole('button', { name: 'Providers', exact: true }).click();
  const card = page.getByRole('region', { name: 'Claude subscription' });
  await expect(card).toContainText('Not connected');
  await card.getByRole('button', { name: 'Connect Claude' }).click();
  await expect(card.getByRole('link', { name: 'Open the sign-in page' })).toHaveAttribute('href', 'https://claude.example/authorize?x=1');
  await card.getByLabel('If the page shows a code, paste it here').fill('good');
  await card.getByRole('button', { name: 'Submit code' }).click();
  await expect(card).toContainText('Connected');
  await expect(card).toContainText('Passed for this Claude Code version');
  return card;
}

async function useModel(page: Page, agent: string, model: string) {
  await page.getByLabel(`Provider for ${agent}`).selectOption('claude');
  await page.getByLabel(`Claude model for ${agent}`).selectOption(model);
  const use = page.getByRole('button', { name: `Use ${model} for ${agent}` });
  await expect(use).toBeDisabled();
  await page.getByRole('checkbox', { name: new RegExp(`^Send ${agent}’s conversation`) }).check();
  await use.click();
  await expect(page.getByText(`${agent} uses Claude / ${model}.`)).toBeVisible();
}

test('connect Claude, choose it for Arogo and independently for a specialist, entirely in the app', async ({ page }) => {
  const server = await start();
  try {
    const errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    await mkdir(shots, { recursive: true });
    await page.goto(server.url);

    // Before connecting, choosing the subscription explains what to do and changes nothing.
    await page.getByLabel('About Arogo', { exact: true }).click();
    await page.getByLabel('Provider for Arogo').selectOption('claude');
    await page.getByText('Claude is not connected.').getByRole('button', { name: 'Open Providers' }).click();
    await page.getByRole('dialog', { name: 'Providers' }).getByRole('button', { name: 'Close' }).click();

    const card = await connectClaude(page);
    await page.screenshot({ path: path.join(shots, '01-connected.png'), animations: 'disabled' });
    await page.getByRole('dialog', { name: 'Providers' }).getByRole('button', { name: 'Close' }).click();
    await page.screenshot({ path: path.join(shots, '02-choose-model.png'), animations: 'disabled' });
    await useModel(page, 'Arogo', 'sonnet');
    await page.screenshot({ path: path.join(shots, '03-arogo-on-claude.png'), animations: 'disabled' });
    await page.getByLabel('About Arogo', { exact: true }).click();
    await expect(page.locator('.model-chip')).toHaveText('Claude / sonnet');

    // The specialist keeps its own local model until it is changed separately.
    const preferences = async () => (await (await page.request.get(`${server.url}/models`)).json() as { preferences: Record<string, unknown> }).preferences;
    expect(await preferences()).toEqual({ arogo: { mode: 'model', model: 'sonnet', provider: 'claude' } });
    await page.getByRole('button', { name: 'Chat with Pip', exact: true }).click();
    await page.getByLabel('About Pip', { exact: true }).click();
    await expect(page.getByLabel('Provider for Pip')).toHaveValue('local');
    await useModel(page, 'Pip', 'haiku');
    await page.getByLabel('About Pip', { exact: true }).click();

    const message = page.getByRole('textbox', { name: 'Message Pip', exact: true });
    await message.fill('Hello'); await message.press('Enter');
    await expect(page.getByText('Hello from the stand-in program.', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Providers', exact: true }).click();
    await expect(card).toContainText('1 request, 70 tokens in, 7 out');
    await expect(card).toContainText('Arogo, Pip');
    await page.getByRole('dialog', { name: 'Providers' }).getByRole('button', { name: 'Close' }).click();

    // A changed agent needs fresh approval; then the choice survives a restart and can go back to local.
    await page.getByLabel('About Pip', { exact: true }).click();
    await page.locator('.agent-settings > summary').click();
    await page.getByLabel('Purpose').fill('A changed purpose.');
    await page.getByRole('button', { name: 'Save settings' }).click();
    await expect(page.getByText('Pip changed since you approved this.')).toBeVisible();
    await page.getByRole('checkbox', { name: /^Send Pip’s conversation/ }).check();
    await page.getByRole('button', { name: 'Use haiku for Pip' }).click();
    await expect(page.getByText('Pip uses Claude / haiku.')).toBeVisible();
    await server.restart();
    // An agent already using its subscription does not start the provider's program just to be shown.
    const checks: string[] = [];
    page.on('request', request => { if (request.url().includes('/subscriptions/')) checks.push(request.url()); });
    await page.reload();
    await page.getByLabel('About Pip', { exact: true }).click();
    await expect(page.getByText('Pip uses Claude / haiku.')).toBeVisible();
    expect(checks).toEqual([]);
    await page.getByLabel('Provider for Pip').selectOption('local');
    await expect(page.getByLabel('Model for Pip', { exact: true })).toHaveValue('');
    await page.getByLabel('Model for Pip', { exact: true }).selectOption('profile');
    await expect(page.getByLabel('Model for Pip', { exact: true })).toHaveValue('profile');
    expect(await preferences()).toMatchObject({ arogo: { provider: 'claude' }, pip: { mode: 'profile' } });
    expect(errors).toEqual([]);
  } finally { await server.close(); }
});

test('limits, an expired sign-in and disconnecting are explained without switching provider', async ({ page }) => {
  const server = await start();
  try {
    await page.goto(`${server.url}/?agent=pip`);
    await connectClaude(page);
    await page.getByRole('dialog', { name: 'Providers' }).getByRole('button', { name: 'Close' }).click();
    await page.getByLabel('About Pip', { exact: true }).click();
    await useModel(page, 'Pip', 'haiku');
    await page.getByLabel('About Pip', { exact: true }).click();
    const state = path.join(server.directory, 'claude/state.json');
    const set = async (changes: object) => writeFile(state, JSON.stringify({ ...JSON.parse(await readFile(state, 'utf8')) as object, ...changes }));
    const message = page.getByRole('textbox', { name: 'Message Pip', exact: true });

    await set({ turns: [{ error: 'authentication_failed' }] });
    await message.fill('One'); await message.press('Enter');
    await expect(page.getByRole('alert').last()).toContainText('sign-in is missing or expired');

    await set({ turns: [{ error: 'rate_limit', limit: { status: 'rejected', resetsAt: 4_000_000_000 } }] });
    await message.fill('Two'); await message.press('Enter');
    await expect(page.getByRole('alert').last()).toContainText('Your Claude plan limit is reached. It resets at');
    await expect(page.getByRole('alert').last()).not.toContainText('+00:00');

    await page.getByRole('button', { name: 'Providers', exact: true }).click();
    const card = page.getByRole('region', { name: 'Claude subscription' });
    await expect(card).toContainText('Limit reached');
    await page.screenshot({ path: path.join(shots, '04-limit.png'), animations: 'disabled' });
    await card.getByRole('button', { name: 'Disconnect Claude' }).click();
    await expect(card).toContainText('Not connected');
    const preferences = (await (await page.request.get(`${server.url}/models`)).json() as { preferences: Record<string, unknown> }).preferences;
    expect(preferences.pip).toEqual({ mode: 'model', model: 'haiku', provider: 'claude' });
  } finally { await server.close(); }
});

test('ChatGPT lists its own models and shows its limit after sign-in', async ({ page }) => {
  const server = await start();
  try {
    await page.goto(server.url);
    await page.getByRole('button', { name: 'Providers', exact: true }).click();
    const card = page.getByRole('region', { name: 'ChatGPT subscription' });
    await card.getByRole('button', { name: 'Connect ChatGPT' }).click();
    await expect(card).toContainText('Connected', { timeout: 15000 });
    await expect(card).toContainText('40% used; resets');
    await page.getByRole('dialog', { name: 'Providers' }).getByRole('button', { name: 'Close' }).click();
    await page.getByLabel('About Arogo', { exact: true }).click();
    await page.getByLabel('Provider for Arogo').selectOption('codex');
    await expect(page.getByLabel('ChatGPT model for Arogo').locator('option')).toHaveText(['Choose a ChatGPT model', 'gpt-a', 'gpt-b']);
  } finally { await server.close(); }
});

test('a reply stopped at the cutoff says what happened, what to change and that usage is unknown', async ({ page }) => {
  const server = await start();
  try {
    await page.goto(`${server.url}/?agent=pip`);
    await page.getByRole('button', { name: 'Providers', exact: true }).click();
    const service = page.getByRole('region', { name: 'ChatGPT subscription' });
    await service.getByRole('button', { name: 'Connect ChatGPT' }).click();
    await expect(service).toContainText('Connected', { timeout: 15000 });
    await page.getByRole('dialog', { name: 'Providers' }).getByRole('button', { name: 'Close' }).click();
    await page.getByLabel('About Pip', { exact: true }).click();
    await page.getByLabel('Provider for Pip').selectOption('codex');
    await page.getByLabel('ChatGPT model for Pip').selectOption('gpt-a');
    await page.getByRole('checkbox', { name: /^Send Pip’s conversation/ }).check();
    await page.getByRole('button', { name: 'Use gpt-a for Pip' }).click();
    await expect(page.getByText('Pip uses ChatGPT / gpt-a.')).toBeVisible();

    // As in the pilot: the reply outgrows the limit before Codex reports any usage.
    const state = path.join(server.directory, 'codex/state.json');
    const long = { method: 'item/agentMessage/delta', params: { delta: 'x'.repeat(20_000) } };
    await writeFile(state, JSON.stringify({ ...JSON.parse(await readFile(state, 'utf8')) as object,
      turns: [{ usage: 'after', events: [long], reply: 'Never shown.' }] }));
    await page.goto(server.url);
    const message = page.getByRole('textbox', { name: 'Message Arogo', exact: true });
    await message.fill('/handoff'); await message.press('Enter');
    const task = page.getByRole('region', { name: 'Task for Pip' });
    await task.getByRole('button', { name: /^Approve and send to/ }).click();
    await expect(task.locator('.eyebrow')).toHaveText('Failed', { timeout: 20000 });
    await expect(task).toContainText('stopped this reply after it passed 16,384 bytes, its safety cutoff for the 2,048 output tokens');
    await expect(task).toContainText('The incomplete reply was discarded and nothing was retried.');
    await expect(task).toContainText('raise “Output tokens per model call” in this agent’s settings');
    await expect(task).toContainText('1 request with unknown usage');
    await expect(task).not.toContainText('0 tokens');
    await page.screenshot({ path: path.join(shots, '05-cutoff-card.png'), animations: 'disabled' });

    await task.getByRole('button', { name: 'Open Pip' }).click();
    await expect(page.getByRole('alert').last()).toContainText('safety cutoff');
    await page.locator('.run-details').last().locator('summary').first().click();
    await expect(page.locator('.run-details').last()).toContainText('1 attempted, 1 with unknown usage');
    await page.screenshot({ path: path.join(shots, '06-cutoff-details.png'), animations: 'disabled' });
  } finally { await server.close(); }
});
