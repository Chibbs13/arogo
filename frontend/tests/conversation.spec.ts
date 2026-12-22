import { test, expect } from '@playwright/test';
import { mkdir, unlink, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { root, startServer } from './server';

const screenshots = path.join(root, '.local/phase4b1/screenshots');

test('a conversation longer than the context keeps working and keeps its history', async ({ page }) => {
  const server = await startServer(undefined, false, false, true);
  try {
    await page.goto(`${server.url}/?agent=pip`);
    const before = (await (await page.request.get(`${server.url}/agents/pip/messages`)).json()).length;
    const field = page.getByRole('textbox', { name: /^Message / });
    await field.fill('Hi'); await field.press('Enter');
    await expect(page.getByText('Hello. What would you like to make?')).toBeVisible();
    await expect(page.getByRole('alert')).toHaveCount(0);
    await page.reload();
    await expect(page.getByText(/Long note 0:/)).toBeVisible();  // Left out of context, not deleted.
    const rows = await (await page.request.get(`${server.url}/agents/pip/messages`)).json() as { left_out: number }[];
    expect(rows.length).toBe(before + 2);
    // Never silent: the reply says how many earlier messages it did not send.
    const leftOut = rows[rows.length - 1].left_out;
    expect(leftOut).toBeGreaterThan(0);
    await expect(page.getByText(`Sent without the ${leftOut} oldest earlier messages to fit its context; they stay here.`)).toBeVisible();
  } finally { await server.close(); }
});

test('the operator starts a new conversation and the boundary stays visible', async ({ page }) => {
  const server = await startServer(undefined, false, false, true);
  try {
    const errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(`${server.url}/?agent=pip`);
    const before = (await (await page.request.get(`${server.url}/agents/pip/messages`)).json()).length;
    await page.getByRole('button', { name: 'New conversation', exact: true }).click();
    const confirm = page.getByRole('group', { name: 'Confirm new conversation' });
    await expect(confirm).toContainText('Earlier messages stay here but are not sent to Pip.');
    await confirm.getByRole('button', { name: 'Cancel' }).click();
    expect(await (await page.request.get(`${server.url}/conversation-starts`)).json()).toEqual({});

    await page.getByRole('button', { name: 'New conversation', exact: true }).click();
    await page.getByRole('button', { name: 'Start new conversation' }).click();
    const divider = page.getByRole('separator', { name: 'Earlier messages are not sent to Pip' });
    await expect(divider).toBeVisible();
    const field = page.getByRole('textbox', { name: /^Message / });
    await field.fill('Fresh start'); await field.press('Enter');
    await expect(page.getByText('Hello. What would you like to make?')).toBeVisible();
    await expect(page.getByRole('alert')).toHaveCount(0);

    await page.reload();
    await expect(divider).toBeVisible();
    await expect(page.getByText(/Long note 0:/)).toBeVisible();
    const history = await (await page.request.get(`${server.url}/agents/pip/messages`)).json();
    expect(history.length).toBe(before + 2);
    await mkdir(screenshots, { recursive: true });
    await divider.scrollIntoViewIfNeeded();
    await page.screenshot({ path: path.join(screenshots, '02-boundary-desktop.png'), animations: 'disabled' });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.screenshot({ path: path.join(screenshots, '01-new-conversation-mobile.png'), animations: 'disabled' });
    expect(errors).toEqual([]);
  } finally { await server.close(); }
});

test('Stop cancels the reply in progress once, without a retry', async ({ page }) => {
  const server = await startServer();
  try {
    await page.goto(`${server.url}/?agent=pip`);
    await writeFile(server.pause, 'pause');
    const field = page.getByRole('textbox', { name: /^Message / });
    await field.fill('Please wait'); await field.press('Enter');
    const stop = page.getByRole('button', { name: 'Stop reply' });
    await expect(stop).toBeVisible();
    await expect(page.getByRole('button', { name: 'Send message' })).toHaveCount(0);
    await stop.click();
    await expect(page.getByRole('alert').filter({ hasText: 'This reply was stopped. Nothing was retried.' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Send message' })).toBeVisible();
    await unlink(server.pause);
    const history = await (await page.request.get(`${server.url}/agents/pip/messages`)).json();
    expect(history.at(-1).run_status).toBe('cancelled');
    const run = await (await page.request.get(`${server.url}/runs/${history.at(-1).run_id}`)).json();
    expect(run.provider_calls).toEqual([]);
    await page.waitForTimeout(800);  // A retry would have produced a new run by now.
    expect((await (await page.request.get(`${server.url}/agents/pip/messages`)).json()).length).toBe(history.length);
    await field.fill('Now answer'); await field.press('Enter');
    await expect(page.getByText('Hello. What would you like to make?')).toBeVisible();
  } finally { await server.close(); }
});
