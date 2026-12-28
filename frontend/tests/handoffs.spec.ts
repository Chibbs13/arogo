import { test, expect } from '@playwright/test';
import type { Page } from '@playwright/test';
import { rm, writeFile, mkdir } from 'node:fs/promises';
import path from 'node:path';
import { root, startServer } from './server';

const shots = path.join(root, '.local/handoffs/screenshots');
async function ask(page: Page, text = '/handoff') {
  const field = page.getByRole('textbox', { name: 'Message Arogo', exact: true });
  await field.fill(text); await field.press('Enter');
}
const card = (page: Page) => page.getByRole('region', { name: 'Task for Pip' });
const agent = (page: Page) => page.getByRole('button', { name: 'Chat with Pip', exact: true });

test('approve a task by keyboard, follow it, survive a reload and accept it', async ({ page }) => {
  const server = await startServer();
  try {
    const errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(server.url);
    await ask(page);
    await expect(card(page).locator('.eyebrow')).toHaveText('A task to approve');
    await expect(card(page)).toContainText('Add 2 and 3.');
    await expect(card(page)).toContainText('No check set');
    await expect(card(page)).toContainText('Approving adds no access.');
    // The model claimed the task had started; the claim is folded away and nothing has run.
    await expect(page.getByText('The task has started.')).not.toBeVisible();

    await writeFile(server.pause, '');
    await card(page).getByRole('button', { name: 'Approve' }).focus();
    await page.keyboard.press('Enter');
    await expect(card(page).locator('.eyebrow')).toHaveText('Working');
    await expect(agent(page).locator('.robot--working')).toBeVisible();  // Never opened here.
    await expect(page.getByRole('textbox', { name: 'Message Arogo', exact: true })).toBeEnabled();
    await page.reload();
    await expect(card(page).locator('.eyebrow')).toHaveText('Working');
    await expect(card(page).getByRole('button', { name: 'Stop Pip' })).toBeVisible();
    await rm(server.pause);

    await expect(card(page).locator('.eyebrow')).toHaveText('Finished, waiting for you');
    await expect(card(page)).toContainText('No check is set for Pip. Not verified.');
    await expect(card(page)).toContainText('Pip’s own words');
    await expect(card(page)).toContainText('The sum is 5.');
    await card(page).getByRole('button', { name: 'Accept anyway' }).click();
    await expect(card(page).locator('.eyebrow')).toHaveText('Result accepted');
    await expect(card(page).getByRole('button', { name: 'Ask for changes' })).toHaveCount(0);

    await card(page).getByRole('button', { name: 'Open Pip' }).click();
    await expect(page.getByText('Handed off by Arogo, approved by you')).toBeVisible();
    await expect(page.getByText('not sent with later messages to Pip')).toBeVisible();
    expect(errors).toEqual([]);
  } finally { await server.close(); }
});

test('decline a task, and stop one that is running', async ({ page }) => {
  const server = await startServer();
  try {
    await page.goto(server.url);
    await ask(page);
    await card(page).getByRole('button', { name: 'Decline' }).click();
    await expect(card(page).locator('.eyebrow')).toHaveText('Task declined');
    await expect(card(page).getByRole('button', { name: 'Approve' })).toHaveCount(0);
    await ask(page);
    const second = card(page).nth(1);
    await expect(second.getByRole('button', { name: 'Approve' })).toBeVisible();
    await writeFile(server.pause, '');
    await second.getByRole('button', { name: 'Approve' }).click();
    await second.getByRole('button', { name: 'Stop Pip' }).click();
    await expect(second.locator('.eyebrow')).toHaveText('Stopped');
    await expect(second).toContainText('Nothing was retried');
    await expect(second.getByRole('button', { name: /Accept/ })).toHaveCount(0);
    await expect(second.getByRole('button', { name: 'Ask for changes' })).toBeVisible();
  } finally { await server.close(); }
});

test('a changed agent, a busy agent and a failure are explained on the card', async ({ page }) => {
  const server = await startServer();
  try {
    await page.goto(server.url);
    await ask(page);
    const approve = card(page).getByRole('button', { name: 'Approve' });
    await expect(approve).toBeVisible();
    // Another tab changes Pip after this card was drawn.
    const headers = { Authorization: 'Bearer test-only-local-operator-token-00000000' };
    const pip = (await (await page.request.get(`${server.url}/agents`, { headers })).json() as { id: string }[]).find(a => a.id === 'pip') as unknown as
      { purpose: string; personality: string; limits: Record<string, number> };
    const limits = Object.fromEntries(Object.entries(pip.limits).filter(([name]) => name !== 'max_cost_usd'));
    const saved = await page.request.post(`${server.url}/agents/pip/profile`, { headers,
      data: { purpose: pip.purpose, personality: pip.personality, instructions: 'Changed.', limits: { ...limits, timeout_seconds: 20 } } });
    expect(saved.ok()).toBe(true);
    await approve.click();
    await expect(card(page).getByRole('alert')).toContainText('changed. Review the handoff again');
    await expect(card(page)).toContainText('20 seconds');

    await writeFile(server.pause, '');
    const other = page.request.post(`${server.url}/agents/pip/messages`, { headers, data: { content: 'Hello' } });
    await expect.poll(async () => ((await (await page.request.get(`${server.url}/agents/pip/messages`, { headers })).json()) as unknown[]).length).toBeGreaterThan(0);
    await approve.click();
    await expect(card(page).getByRole('alert')).toContainText('still working');
    await rm(server.pause); await other;

    await writeFile(server.unavailable, '');
    await approve.click();
    await expect(card(page).locator('.eyebrow')).toHaveText('Failed');
    await expect(card(page)).toContainText('unavailable');
  } finally { await server.close(); }
});

test('ask for changes and get one revised task to approve', async ({ page }) => {
  const server = await startServer();
  try {
    await page.goto(server.url);
    await ask(page);
    await card(page).getByRole('button', { name: 'Approve' }).click();
    await card(page).getByRole('button', { name: 'Ask for changes' }).click();
    const submit = card(page).getByRole('button', { name: 'Ask Arogo', exact: true });
    await expect(submit).toBeDisabled();
    await card(page).getByLabel('What should change?').fill('Do it again.');
    await submit.click();
    await expect(card(page)).toHaveCount(2);
    await expect(card(page).first().locator('.eyebrow')).toHaveText('Changes requested');
    await expect(card(page).nth(1).locator('.eyebrow')).toHaveText('A task to approve');
    await expect(card(page).nth(1)).toContainText('Add 2 and 3 again.');
    await expect(page.getByText('Ask for changes to Pip’s work.')).toBeVisible();
  } finally { await server.close(); }
});

test('the task’s workspace, wider access and an external provider are shown apart', async ({ page }) => {
  const server = await startServer();
  try {
    // The backend enforces all of this itself; only what the card displays is simulated here.
    await page.route('**/handoffs', async route => {
      const response = await route.fetch();
      const rows = await response.json() as Record<string, unknown>[];
      await route.fulfill({ response, json: rows.map(row => ({ ...row, provider: 'claude', model: 'sonnet', external: true, workspace: 'shop',
        workspaces: { notes: { access: ['read'] }, shop: { access: ['read', 'write', 'run programs'] } },
        check_covers_task: false, verification: { workspace: 'notes', command: 'python3 check.py' } })) });
    });
    const sent: unknown[] = [];
    await page.route('**/decision', async route => { sent.push(route.request().postDataJSON()); await route.abort(); });
    await page.goto(server.url);
    await ask(page);
    const access = card(page).getByRole('list', { name: 'Workspaces Pip is authorized to use' });
    await expect(access).toContainText('notes: read');
    await expect(access).toContainText('shop: read, write, run programs (this task)');
    await expect(card(page)).toContainText('that is an instruction, not a limit');
    await expect(card(page)).toContainText('It does not cover this task’s workspace.');
    await mkdir(shots, { recursive: true });
    await page.screenshot({ path: path.join(shots, 'approve.png'), fullPage: true, animations: 'disabled' });
    await page.setViewportSize({ width: 390, height: 900 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    const box = await card(page).boundingBox();
    expect(box!.x + box!.width).toBeLessThanOrEqual(390);
    await card(page).getByRole('button', { name: 'Approve and send to Claude' }).click();
    await expect.poll(() => sent).toEqual([expect.objectContaining({ approve: true, share_with: 'claude' })]);
    await page.unrouteAll({ behavior: 'wait' });
  } finally { await server.close(); }
});

test('a pass after the agent changed the tests is not shown as verified', async ({ page }) => {
  const server = await startServer();
  try {
    // test_handoffs.py proves the backend state; this covers how the card and the chat show it.
    const verification = { command: 'python3 -m unittest', workspace: 'work', passed: true, verdict: 'altered', return_code: 0, output: 'OK',
      altered: ['work/test_app.py'], unchecked: [] };
    await page.route('**/handoffs', async route => {
      const response = await route.fetch();
      const rows = await response.json() as { run: { evidence: object } | null }[];
      await route.fulfill({ response, json: rows.map(row => ({ ...row,
        run: row.run && { ...row.run, check: 'altered', evidence: { ...row.run.evidence, verification } } })) });
    });
    await page.route('**/agents/pip/messages*', async route => {
      const response = await route.fetch();
      const rows = await response.json() as { run_evidence?: object }[];
      await route.fulfill({ response, json: rows.map(row => row.run_evidence ?
        { ...row, run_evidence: { ...row.run_evidence, verification } } : row) });
    });
    await page.goto(server.url);
    await ask(page);
    await card(page).getByRole('button', { name: 'Approve' }).click();
    const note = card(page).locator('.evidence-note');
    await expect(note).toContainText('files that decide its result changed during this task or an attempt it revises: work/test_app.py.');
    await expect(note).toContainText('Not independently verified.');
    await expect(note).not.toHaveClass(/passed/);
    await expect(card(page).getByRole('button', { name: 'Accept anyway' })).toBeVisible();
    await mkdir(shots, { recursive: true });
    await page.screenshot({ path: path.join(shots, 'altered.png'), fullPage: true, animations: 'disabled' });
    await card(page).getByRole('button', { name: 'Open Pip' }).click();
    await expect(page.locator('.evidence-note').first()).toContainText('Not independently verified.');
    await expect(page.locator('.evidence-note.passed')).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Learn from this' })).toHaveCount(0);
    await page.unrouteAll({ behavior: 'wait' });
  } finally { await server.close(); }
});

for (const [verdict, cardText, chatText] of [
  ['unchecked', 'Your check passed in work, but it did not look at the changes in extra. Not verified.', 'files also changed where it did not look: extra. Not verified.'],
  ['outside', 'Your check passed in work, but the task named shop. Not verified for this task.', 'files changed outside the workspace this task named: extra. Not verified for this task.'],
]) test(`a pass that is ${verdict} is explained and can still be accepted`, async ({ page }) => {
  const server = await startServer();
  try {
    // test_handoffs.py proves the verdicts; here every file listed is in place, so only the backend's answer can warn.
    const files = Array.from({ length: 20 }, (_, i) => ({ workspace: 'shop', path: `n${i}.txt` }));
    const evidence = { changed_files: true, executed_after_change: true, files, omitted_files: 1, changed_workspaces: ['shop', 'extra'], outside: ['extra'],
      verification: { command: 'python3 check.py', workspace: 'work', passed: true, verdict, return_code: 0, output: 'OK',
        altered: [], unchecked: verdict === 'unchecked' ? ['extra'] : [] } };
    await page.route('**/handoffs', async route => {
      const response = await route.fetch();
      const rows = await response.json() as { run: object | null }[];
      await route.fulfill({ response, json: rows.map(row => ({ ...row, workspace: 'shop', run: row.run && { ...row.run, check: verdict, evidence } })) });
    });
    await page.route('**/agents/pip/messages*', async route => {
      const response = await route.fetch();
      const rows = await response.json() as object[];
      await route.fulfill({ response, json: rows.map(row => ({ ...row, run_evidence: evidence })) });
    });
    await page.goto(server.url);
    await ask(page);
    await card(page).getByRole('button', { name: 'Approve' }).click();
    const note = card(page).locator('.evidence-note');
    await expect(note).toHaveText(cardText);
    await expect(note).not.toHaveClass(/passed/);
    await expect(card(page).getByRole('alert')).toContainText('an earlier one: extra');
    await expect(card(page)).toContainText('Showing 20 of 21 files.');
    await mkdir(shots, { recursive: true });
    await page.screenshot({ path: path.join(shots, `${verdict}.png`), fullPage: true, animations: 'disabled' });
    await card(page).getByRole('button', { name: 'Open Pip' }).click();
    await expect(page.locator('.evidence-note summary').first()).toContainText(chatText);
    await expect(page.locator('.evidence-note.passed')).toHaveCount(0);
    await expect(page.getByText('and 1 more')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Learn from this' })).toHaveCount(0);
    await page.getByRole('button', { name: 'Chat with Arogo', exact: true }).click();
    await card(page).getByRole('button', { name: 'Accept anyway' }).click();
    await expect(card(page).locator('.eyebrow')).toHaveText('Result accepted');
    await page.unrouteAll({ behavior: 'wait' });
  } finally { await server.close(); }
});
