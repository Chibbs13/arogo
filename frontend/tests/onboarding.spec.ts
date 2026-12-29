import { test, expect } from '@playwright/test';
import type { Page } from '@playwright/test';
import { access, mkdir, readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { root, startServer } from './server';

const shots = path.join(root, '.local/onboarding/screenshots');
const start = () => startServer(undefined, false, false, false, false, false, false, true);
const shot = async (page: Page, name: string) => {
  await mkdir(shots, { recursive: true });
  await page.screenshot({ path: path.join(shots, `${name}.png`), animations: 'disabled' });
};

test('with a ChatGPT plan: first reply, a new agent on the same plan, and one folder', async ({ page }) => {
  const server = await start();
  try {
    await page.goto(server.url);
    await expect(page.getByRole('heading', { name: 'How should Arogo think?' })).toBeVisible();
    await shot(page, '01-first-run');
    await page.getByRole('button', { name: /My ChatGPT plan/ }).click();
    await page.getByRole('button', { name: 'Connect ChatGPT' }).click();
    const use = page.getByRole('button', { name: 'Use gpt-a for Arogo' });
    await expect(use).toBeDisabled({ timeout: 15000 });
    await page.getByRole('checkbox', { name: /^Send Arogo’s conversation/ }).check();
    await shot(page, '02-subscription');
    await use.click();
    await expect(page.getByRole('heading', { name: 'What shall we make?' })).toBeVisible();

    // Arogo proposes an agent without knowing which model it runs on; the host fills that in.
    const config = { id: 'ada', name: 'Ada', purpose: 'Keep notes tidy.', personality: 'Calm.',
      instructions: 'Tidy notes.', provider: 'none', model: 'none' };
    const state = path.join(server.directory, 'codex/state.json');
    await writeFile(state, JSON.stringify({ ...JSON.parse(await readFile(state, 'utf8')) as object, turns: [
      { calls: [['create_agent', { config }]] },
      { reply: 'Here is Ada.' }, { reply: 'Hello from Ada.' }] }));
    const box = page.getByRole('textbox', { name: 'Message Arogo' });
    await box.fill('Make an agent that keeps my notes tidy'); await box.press('Enter');
    const card = page.getByRole('region', { name: 'Agent proposal: Ada' });
    await expect(card).toContainText('Your ChatGPT plan');
    await expect(card).toContainText('added but cannot reply until you allow it');
    await card.getByRole('checkbox', { name: /^Send Ada’s conversation/ }).check();
    await shot(page, '03-new-agent');
    await card.getByRole('button', { name: 'Add Ada' }).click();
    await card.getByRole('button', { name: 'Open Ada' }).click();
    await expect(page.locator('.model-chip')).toHaveText('ChatGPT / gpt-a');

    await page.getByText('Share a folder with Ada').click();
    const folder = path.join(server.directory, 'home', 'Arogo Files', 'ada');
    await expect(page.getByText(`Ada may read and change files in ${folder}`)).toBeVisible();
    await page.getByRole('checkbox', { name: /Run programs/ }).check();
    await expect(page.getByText('wsl --install')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Allow Ada to use this folder' })).toBeDisabled();
    await shot(page, '04-programs');
    await page.getByRole('checkbox', { name: /Run programs/ }).uncheck();
    await shot(page, '05-folder');
    await expect(access(folder)).rejects.toThrow();
    await page.getByRole('button', { name: 'Allow Ada to use this folder' }).click();
    await expect(page.getByRole('button', { name: 'Hide workspace' })).toBeVisible();
    await access(folder);

    // The new access changed what was approved, so Ada asks again before anything is sent.
    await page.getByRole('group', { name: 'Approval needed' }).getByRole('button', { name: 'Review and approve' }).click();
    await page.getByRole('checkbox', { name: /^Send Ada’s conversation/ }).check();
    await page.getByRole('button', { name: 'Use gpt-a for Ada' }).click();
    await expect(page.getByRole('group', { name: 'Approval needed' })).toHaveCount(0);
    const ask = page.getByRole('textbox', { name: 'Message Ada' });
    await ask.fill('Hello'); await ask.press('Enter');
    await expect(page.getByText('Hello from Ada.')).toBeVisible();
  } finally { await server.close(); }
});

test('on this computer: Ollama is explained, and a download starts only after consent', async ({ page }) => {
  const server = await start();
  try {
    await page.goto(server.url);
    await page.getByRole('button', { name: /On this computer/ }).click();
    await expect(page.getByRole('link', { name: 'Download Ollama' })).toBeVisible();
    await writeFile(path.join(server.directory, 'ollama'), '');
    await page.getByRole('button', { name: 'Check again' }).click();
    const download = page.getByRole('button', { name: 'Download', exact: true });
    await expect(download).toBeDisabled();
    await expect(page.getByText('It is a 6.6 GB download.')).toBeVisible();
    await shot(page, '06-local');
    await page.getByRole('checkbox', { name: /Download 6.6 GB/ }).check();
    await download.click();
    await expect(page.getByRole('progressbar')).toBeVisible();
    await page.getByRole('button', { name: 'Use this model for Arogo' }).click({ timeout: 15000 });
    await expect(page.getByRole('heading', { name: 'What shall we make?' })).toBeVisible();
    // The choice can be reopened later, and leaving it changes nothing.
    await page.getByRole('button', { name: 'Providers', exact: true }).click();
    await page.getByRole('button', { name: 'Choose how Arogo thinks' }).click();
    await page.getByRole('button', { name: 'Keep things as they are' }).click();
    await expect(page.getByRole('heading', { name: 'What shall we make?' })).toBeVisible();
  } finally { await server.close(); }
});

test('with an API key: the key is never shown again and limits come before use', async ({ page }) => {
  const server = await start();
  try {
    await page.goto(server.url);
    await page.getByRole('button', { name: /An API key/ }).click();
    const key = 'test-key-SECRET-0123456789';
    await expect(page.getByRole('textbox', { name: 'OpenAI API key' })).toHaveAttribute('type', 'password');
    await page.getByRole('textbox', { name: 'OpenAI API key' }).fill(key);
    await page.getByRole('button', { name: 'Save key' }).click();
    await expect(page.getByText('Key saved')).toBeVisible();
    expect(await page.content()).not.toContain(key);
    expect(await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]))).not.toContain('SECRET');
    const use = page.getByRole('button', { name: 'Use gpt-6-luna for Arogo' });
    await page.getByLabel(/Most to spend in total/).fill('2');
    await page.getByLabel('Most for one reply (USD)').fill('0.001');
    await page.getByRole('checkbox', { name: /^Send Arogo’s conversation/ }).check();
    await expect(use).toBeDisabled();  // Less than one request can cost.
    await page.getByLabel('Most for one reply (USD)').fill('0.50');
    await expect(use).toBeDisabled();  // A changed limit needs a new tick.
    await page.getByRole('checkbox', { name: /^Send Arogo’s conversation/ }).check();
    await shot(page, '07-api-key');
    await use.click();
    await expect(page.locator('.model-chip')).toHaveText('OpenAI / gpt-6-luna');
    const spent = async () => (await (await page.request.get(`${server.url}/spending`)).json() as { limit_usd: string; spent_usd: string });
    expect(Number((await spent()).limit_usd)).toBe(2); expect(Number((await spent()).spent_usd)).toBe(0);

    // A new agent on the same provider needs its own consent and its own limit.
    const box = page.getByRole('textbox', { name: 'Message Arogo' });
    await box.fill('Make a writer'); await box.press('Enter');
    const card = page.getByRole('region', { name: 'Agent proposal: Moss' });
    await expect(card).toContainText('OpenAI, paid by you');
    const agree = card.getByRole('checkbox', { name: /^Send Moss’s conversation/ });
    await expect(agree).toBeDisabled();
    await card.getByLabel(/Most for one reply/).fill('0.25');
    await agree.check();
    await shot(page, '08-paid-agent');
    await card.getByRole('button', { name: 'Add Moss' }).click();
    await card.getByRole('button', { name: 'Open Moss' }).click();
    await page.getByRole('textbox', { name: 'Message Moss' }).fill('Hello');
    await page.getByRole('button', { name: 'Send message' }).click();
    await expect(page.getByText('Hello from Moss.')).toBeVisible();
    expect(Number((await spent()).spent_usd)).toBeGreaterThan(0);  // Metered from the stand-in's reply.
    await page.getByRole('button', { name: 'Chat with Arogo' }).click();
    await page.getByRole('button', { name: 'Providers', exact: true }).click();
    await page.getByText('API keys', { exact: true }).click();
    await page.getByRole('button', { name: 'Remove OpenAI key' }).click();
    await expect(page.getByRole('region', { name: 'OpenAI API key' })).toContainText('No key');
    await page.getByRole('dialog', { name: 'Providers' }).getByRole('button', { name: 'Close' }).click();
    await page.getByRole('textbox', { name: 'Message Arogo' }).fill('Hello');
    await page.getByRole('button', { name: 'Send message' }).click();
    await expect(page.getByRole('alert').last()).toContainText('is not set up here any more');
  } finally { await server.close(); }
});
