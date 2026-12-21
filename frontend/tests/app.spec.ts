import { test, expect } from '@playwright/test';
import type { Page } from '@playwright/test';
import { mkdir, writeFile, unlink } from 'node:fs/promises';
import path from 'node:path';
import { screenshots, startServer } from './server';

async function send(page: Page, text: string, twice = false) {
  const field = page.getByRole('textbox', { name: /^Message / });
  await field.fill(text); await field.press('Enter');
  if (twice) await field.press('Enter');
}
async function screenshot(page: Page, name: string) {
  await mkdir(screenshots, { recursive: true });
  await page.screenshot({ path: path.join(screenshots, name), fullPage: true, animations: 'disabled' });
}

test('create, inspect, approve, chat, switch and recover two distinct characters', async ({ page }) => {
  const server = await startServer();
  try {
    const errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(server.url);
    await expect(page.getByRole('heading', { name: 'Arogo', exact: true })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'What shall we make?' })).toBeVisible();
    await screenshot(page, '01-welcome-light.png');
    await send(page, 'Hello Arogo');
    await expect(page.getByText('Hello. What would you like to make?', { exact: true })).toBeVisible();
    let submissions = 0;
    page.on('request', req => { if (req.method() === 'POST' && req.url().endsWith('/agents/arogo/messages')) submissions++; });
    await writeFile(server.pause, 'pause');
    await send(page, 'Create a mathematics tutor named Euclid.', true);
    await expect(page.getByRole('status').filter({ hasText: 'Arogo is working' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Chat with Arogo', exact: true }).locator('svg')).toHaveClass(/robot--working/);
    await unlink(server.pause);
    const card = page.getByRole('region', { name: 'Agent proposal: Euclid' });
    await expect(card).toBeVisible();
    await expect(page.getByRole('button', { name: 'Chat with Euclid', exact: true })).toHaveCount(0);
    await card.getByText('Full configuration', { exact: true }).click();
    const exact = JSON.parse((await card.locator('pre').textContent())!);
    const proposals = await (await page.request.get(`${server.url}/agent-proposals`)).json();
    expect(exact).toEqual(proposals[0].config);
    await card.getByText('Full configuration', { exact: true }).click();
    await screenshot(page, '02-approval-light.png');
    await card.getByRole('button', { name: 'Add Euclid', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Chat with Euclid', exact: true })).toBeVisible();
    expect(submissions).toBe(1);
    await card.getByRole('button', { name: 'Open Euclid', exact: true }).click();
    await expect(page.getByRole('heading', { name: 'Meet Euclid.' })).toBeVisible();
    const look = await page.getByRole('button', { name: 'Chat with Euclid', exact: true }).locator('svg').getAttribute('data-appearance');
    await send(page, 'What is 2 + 2?');
    await expect(page.getByText('2 + 2 = 4.', { exact: true })).toBeVisible();
    await expect(page.getByText('Hello Arogo', { exact: true })).toHaveCount(0);
    await screenshot(page, '03-euclid-light.png');
    await page.getByRole('button', { name: 'Switch to dark theme' }).click();
    await screenshot(page, '04-euclid-dark.png');
    await page.getByRole('button', { name: 'New agent', exact: true }).click();
    await send(page, 'Create a writing partner named Moss.');
    const moss = page.getByRole('region', { name: 'Agent proposal: Moss' });
    await moss.getByRole('button', { name: 'Add Moss' }).click();
    await moss.getByRole('button', { name: 'Open Moss' }).click();
    await send(page, 'My word is cedar.');
    await expect(page.getByText('Cedar is a lovely word. What would you like to write?', { exact: true })).toBeVisible();
    await expect(page.getByText('What is 2 + 2?', { exact: true })).toHaveCount(0);
    const mossLook = await page.getByRole('button', { name: 'Chat with Moss', exact: true }).locator('svg').getAttribute('data-appearance');
    expect(mossLook).not.toBe(look);
    await page.getByRole('button', { name: 'Chat with Euclid', exact: true }).click();
    await expect(page.getByText('2 + 2 = 4.', { exact: true })).toBeVisible();
    await expect(page.getByText('My word is cedar.', { exact: true })).toHaveCount(0);
    await server.restart(); await page.reload();
    await expect(page.getByText('2 + 2 = 4.', { exact: true })).toBeVisible();
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
    await expect(page.getByRole('button', { name: 'Chat with Euclid', exact: true }).locator('svg')).toHaveAttribute('data-appearance', look!);
    await expect(page.getByRole('button', { name: 'Chat with Moss', exact: true })).toBeVisible();
    expect(errors).toEqual([]);
  } finally { await server.close(); }
});

test('provider failure is visible, durable and recoverable without losing conversations', async ({ page }) => {
  const server = await startServer();
  try {
    await page.goto(server.url);
    await send(page, 'Hello before outage');
    await expect(page.getByText('Hello. What would you like to make?', { exact: true })).toBeVisible();
    await writeFile(server.unavailable, 'offline');
    await send(page, 'Are you available?');
    await expect(page.getByRole('alert')).toContainText('Your local model is unavailable');
    await expect(page.getByRole('heading', { name: 'Arogo', exact: true })).toBeVisible();
    await screenshot(page, '05-provider-error.png');
    await page.reload();
    await expect(page.getByRole('alert')).toContainText('Your local model is unavailable');
    await expect(page.getByText('Hello before outage', { exact: true })).toBeVisible();
    await unlink(server.unavailable);
    await send(page, 'Hello after recovery');
    await expect(page.getByText('Hello. What would you like to make?', { exact: true })).toHaveCount(2);
    await expect(page.getByRole('alert')).toHaveCount(0);
  } finally { await server.close(); }
});

test('mobile keyboard input, reduced motion and untrusted markdown remain usable', async ({ page }) => {
  const server = await startServer();
  try {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.emulateMedia({ reducedMotion: 'reduce' });
    const external: string[] = [];
    await page.route('**/*', route => {
      if (!route.request().url().startsWith(server.url)) { external.push(route.request().url()); return route.abort(); }
      return route.continue();
    });
    await page.goto(server.url);
    const input = page.getByRole('textbox', { name: 'Message Arogo', exact: true });
    await input.fill('Hello Arogo'); await input.press('Shift+Enter');
    await input.pressSequentially('Can we make an agent?');
    await expect(input).toHaveValue('Hello Arogo\nCan we make an agent?');
    await input.press('Enter');
    await expect(page.getByText('Hello. What would you like to make?', { exact: true })).toBeVisible();
    await screenshot(page, '06-mobile.png');
    await input.fill('/markup'); await input.press('Enter');
    await expect(page.getByText('A safe reply.', { exact: true })).toBeVisible();
    expect(external).toEqual([]);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await input.focus(); await input.press('Tab');
    await expect(page.getByRole('button', { name: 'Send message', exact: true })).toBeDisabled();
    expect(await page.locator('.robot-eyes').first().evaluate(el => getComputedStyle(el).animationName)).toBe('none');
  } finally { await server.close(); }
});

test('declining never activates an agent and a failed submission keeps its draft', async ({ page }) => {
  const server = await startServer();
  try {
    await page.goto(server.url);
    await send(page, 'Create a mathematics tutor named Euclid.');
    const card = page.getByRole('region', { name: 'Agent proposal: Euclid' });
    await card.getByRole('button', { name: 'Decline', exact: true }).click();
    await expect(card.getByText('Proposal declined', { exact: true })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Chat with Euclid', exact: true })).toHaveCount(0);
    await page.reload();
    await expect(page.getByText('Proposal declined', { exact: true })).toBeVisible();
    await page.route('**/agents/arogo/messages', route => route.request().method() === 'POST' ? route.abort() : route.continue());
    await send(page, 'Keep this draft safe.');
    await expect(page.getByRole('alert')).toContainText('Refresh the conversation');
    await expect(page.getByRole('textbox', { name: 'Message Arogo', exact: true })).toHaveValue('Keep this draft safe.');
    await page.unroute('**/agents/arogo/messages');
    await page.getByRole('button', { name: 'Refresh conversation', exact: true }).click();
    const sent = page.waitForResponse(response => response.request().method() === 'POST' && response.url().endsWith('/agents/arogo/messages'));
    await page.getByRole('textbox', { name: 'Message Arogo', exact: true }).press('Enter');
    await expect(page.getByText('Keep this draft safe.', { exact: true })).toBeVisible();
    expect((await sent).status()).toBe(200);
    const history = await (await page.request.get(`${server.url}/agents/arogo/messages`)).json();
    expect(history.filter((row: { payload: { content: string } }) => row.payload.content === 'Keep this draft safe.')).toHaveLength(1);
  } finally { await server.close(); }
});

test('latest history opens first and earlier messages can be recovered', async ({ page }) => {
  const server = await startServer(undefined, true);
  try {
    await page.goto(server.url);
    await expect(page.getByText('Earlier answer 64', { exact: true })).toBeVisible();
    await expect(page.getByText('Earlier question 0', { exact: true })).toHaveCount(0);
    await page.getByRole('button', { name: 'Earlier messages' }).click();
    await expect(page.getByText('Earlier question 0', { exact: true })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Earlier messages' })).toHaveCount(0);
  } finally { await server.close(); }
});

test('an interrupted request stops animating when the app is unreachable and recovers after restart', async ({ page }) => {
  const server = await startServer();
  try {
    await page.goto(server.url);
    await writeFile(server.pause, 'pause');
    await send(page, 'An interrupted question');
    await expect(page.getByRole('status').filter({ hasText: 'Arogo is working' })).toBeVisible();
    await page.reload();
    await expect(page.getByRole('status').filter({ hasText: 'Arogo is working' })).toBeVisible();
    await server.stop();
    await expect(page.getByRole('alert')).toContainText('unreachable');
    await expect(page.getByRole('status').filter({ hasText: 'Arogo is working' })).toHaveCount(0);
    await server.restart(); await page.reload();
    await expect(page.getByRole('alert')).toContainText('app restarted before this reply finished');
    await expect(page.getByText('An interrupted question', { exact: true })).toBeVisible();
    await unlink(server.pause);
    await send(page, 'Hello after restart');
    await expect(page.getByText('Hello. What would you like to make?', { exact: true })).toBeVisible();
  } finally { await server.close(); }
});
