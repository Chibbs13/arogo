import { test, expect } from '@playwright/test';
import { mkdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { root, startServer } from './server';

test.use({ extraHTTPHeaders: {} });
const token = 'test-only-local-operator-token-00000000';
const evidence = path.join(root, '.local/settings');

test('settings for the master and a new specialist take effect with a real local model', async ({ page }) => {
  test.setTimeout(900_000);
  const model = process.env.AROGO_LIVE_MODEL;
  if (!model) throw new Error('Set AROGO_LIVE_MODEL to an explicitly authorized installed local model.');
  const server = await startServer(model);
  try {
    const failures: string[] = [];
    page.on('pageerror', error => failures.push(error.message));
    const agents = async () => await (await page.request.get(`${server.url}/agents`)).json() as { id: string; name: string; instructions: string; limits: Record<string, number> }[];
    await page.goto(server.url);
    await page.getByLabel('Operator code').fill(token);
    await page.getByRole('button', { name: 'Unlock Arogo' }).click();

    // 1. The master's settings start at the new defaults and are editable.
    await page.getByLabel('About Arogo', { exact: true }).click();
    let settings = page.locator('.agent-settings');
    await settings.locator('> summary').click();
    await expect(settings.getByLabel('Tool calls per reply')).toHaveValue('20');
    await settings.getByLabel('Time limit per reply (seconds)').fill('300');
    await settings.getByRole('button', { name: 'Save settings' }).click();
    await expect(settings.getByRole('status')).toBeVisible();
    expect((await agents()).find(a => a.id === 'arogo')!.limits.timeout_seconds).toBe(300);
    await page.getByLabel('About Arogo', { exact: true }).click();

    // 2. The master proposes a specialist; the operator approves it in the UI.
    const creation = page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/agents/arogo/messages'), { timeout: 400_000 });
    await page.getByRole('textbox', { name: 'Message Arogo', exact: true }).fill(
      'Create a specialist named Quill, id quill, who drafts short release notes. It needs no tools or skills.');
    await page.getByRole('button', { name: 'Send message', exact: true }).click();
    const created = await creation;
    expect(created.status(), await created.text()).toBe(200);
    const card = page.getByRole('region', { name: 'Agent proposal: Quill' });
    await expect(card).toBeVisible();
    await card.getByRole('button', { name: 'Add Quill', exact: true }).click();
    await card.getByRole('button', { name: 'Open Quill', exact: true }).click();
    const proposed = (await agents()).find(a => a.id === 'quill')!;

    // 3. The operator edits the specialist's instructions, limits and model.
    await page.getByLabel('About Quill', { exact: true }).click();
    await page.getByLabel('Model for Quill').selectOption(`model:${model}`);
    settings = page.locator('.agent-settings');
    await settings.locator('> summary').click();
    const instructions = 'Write release notes as exactly three lines, each starting with "- ". No other text.';
    await settings.getByLabel('Instructions').fill(instructions);
    await settings.getByLabel('Model steps per reply').fill('3');
    await settings.getByLabel('Time limit per reply (seconds)').fill('240');
    await settings.getByRole('button', { name: 'Save settings' }).click();
    await expect(settings.getByRole('status')).toBeVisible();
    await page.getByLabel('About Quill', { exact: true }).click();
    const saved = (await agents()).find(a => a.id === 'quill')!;
    expect(saved.instructions).toBe(instructions);
    expect([saved.limits.max_steps, saved.limits.timeout_seconds]).toEqual([3, 240]);

    // 4. The next reply runs with exactly those settings.
    const reply = page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/agents/quill/messages'), { timeout: 300_000 });
    await page.getByRole('textbox', { name: 'Message Quill', exact: true }).fill(
      'Release notes: file edits now keep Windows line endings, and long chats no longer stop.');
    await page.getByRole('button', { name: 'Send message', exact: true }).click();
    const answered = await reply;
    expect(answered.status(), await answered.text()).toBe(200);
    const data = await answered.json();
    expect(data.run.selection.mode).toBe('model');
    expect(data.run.provider_calls.every((c: { model: string; cost_usd: number }) => c.model === model && c.cost_usd === 0)).toBe(true);
    expect(data.run.provider_calls.length).toBeLessThanOrEqual(3);
    await mkdir(evidence, { recursive: true });
    await page.screenshot({ path: path.join(evidence, 'live-quill.png'), fullPage: true, animations: 'disabled' });
    expect(failures).toEqual([]);
    const result = {
      model, master_timeout: 300, proposed_limits: proposed.limits, saved_limits: saved.limits,
      reply: data.response, bulleted_lines: data.response.split('\n').filter((l: string) => l.trim().startsWith('- ')).length,
      provider_calls: data.run.provider_calls.length, cost_usd: 0,
    };
    await writeFile(path.join(evidence, 'live-result.json'), JSON.stringify(result, null, 2));
    console.log(JSON.stringify(result));
  } finally { await server.close(); }
});
