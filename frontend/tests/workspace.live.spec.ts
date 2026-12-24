import { test, expect } from '@playwright/test';
import type { APIRequestContext, Page } from '@playwright/test';
import { existsSync } from 'node:fs';
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { root, startServer } from './server';

// Live acceptance for persistent workspaces: one explicitly selected local model, $0,
// disposable data. Nothing here is mocked: the agent, isolation and files are real.
// Each predetermined attempt keeps its own evidence, passed or failed.
const output = path.join(root, '.local/workspaces/live', process.env.AROGO_LIVE_ATTEMPT ?? 'latest');
// Optionally one agent runs on a subscription model, chosen in the app like an operator would:
// AROGO_LIVE_SUBSCRIPTION=arogo:claude:haiku or forge:codex:<model>. AROGO_LIVE_LEDGER counts requests across runs and
// AROGO_LIVE_MAX_REQUESTS bounds them; the test refuses to start unless its worst case fits.
const [subscriptionAgent, service, subscriptionModel] = (process.env.AROGO_LIVE_SUBSCRIPTION ?? '').split(':');
const serviceName = service === 'codex' ? 'ChatGPT' : 'Claude';
const ledger = process.env.AROGO_LIVE_LEDGER ?? '';
const STEPS = subscriptionAgent === 'forge' ? 12 : 24;
const used = async () => existsSync(ledger) ? Number(await readFile(ledger, 'utf8')) : 0;

async function useSubscription(page: Page, agent: string) {
  await page.getByLabel(`About ${agent}`, { exact: true }).click();
  await page.getByLabel(`Provider for ${agent}`).selectOption(service);
  await page.getByLabel(`${serviceName} model for ${agent}`).selectOption(subscriptionModel);
  await page.getByRole('checkbox', { name: new RegExp(`^Send ${agent}’s conversation`) }).check();
  await page.getByRole('button', { name: `Use ${subscriptionModel} for ${agent}` }).click();
  await expect(page.getByText(`${agent} uses ${serviceName} / ${subscriptionModel}.`)).toBeVisible();
  await page.getByLabel(`About ${agent}`, { exact: true }).click();
  await expect(page.locator('.model-chip')).toHaveText(`${serviceName} / ${subscriptionModel}`);
}

type Run = { status: string; evidence: { verification: { passed: boolean; current: boolean; command: string | null } | null; files?: { path: string }[] };
  provider_calls: { input_tokens: number; output_tokens: number; cost_usd: number }[];
  tool_receipts: { tool: string; call_id: string; status: string; arguments: string | null; result?: string | null; dispatched_at: string | null; finished_at: string | null }[] };

async function expand(page: Page, summary: string) {
  const section = page.locator('details', { has: page.locator(':scope > summary', { hasText: summary }) }).first();
  if (await section.getAttribute('open') === null) await section.locator(':scope > summary').click();
}

async function send(page: Page, agent: string, text: string) {
  const reply = page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith(`/agents/${agent}/messages`), { timeout: 1_500_000 });
  await page.getByRole('textbox', { name: `Message ${agent[0].toUpperCase()}${agent.slice(1)}`, exact: true }).fill(text);
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  return reply;
}

async function run(request: APIRequestContext, url: string, id: string): Promise<Run> {
  return (await request.get(`${url}/runs/${id}`)).json() as Promise<Run>;
}

test('a live engineering agent builds, tests, previews and resumes work in a persistent workspace', async ({ page }) => {
  test.setTimeout(3_600_000);
  const model = process.env.AROGO_LIVE_MODEL;
  if (!model) throw new Error('Set AROGO_LIVE_MODEL to an explicitly authorized installed local model.');
  if (subscriptionAgent) {
    const worst = subscriptionAgent === 'forge' ? 2 * STEPS : 8;
    if (!ledger || await used() + worst > Number(process.env.AROGO_LIVE_MAX_REQUESTS ?? 0))
      throw new Error('The authorized subscription requests do not cover this attempt.');
  }
  const work = await mkdtemp(path.join(os.tmpdir(), 'arogo-live-workspace-'));
  const server = await startServer(model);
  const report: Record<string, unknown> = { model, subscription_choice: process.env.AROGO_LIVE_SUBSCRIPTION ?? null };
  const timings: Record<string, number> = {};
  try {
    await mkdir(output, { recursive: true });
    const failures: string[] = [];
    page.on('pageerror', error => failures.push(error.message));
    // The application verifies OS isolation itself at startup; execution stays off until it does.
    await expect.poll(async () => {
      const catalog = await (await page.request.get(`${server.url}/tools`)).json() as { tools: { name: string; unavailable_reason: string | null }[] };
      return catalog.tools.find(t => t.name === 'execution_run')?.unavailable_reason ?? null;
    }, { timeout: 120_000 }).toBeNull();
    await page.goto(server.url);
    if (subscriptionAgent === 'arogo') await useSubscription(page, 'Arogo');

    // 1. Create a software engineering agent through Arogo and approve the exact proposal.
    let started = Date.now();
    const creation = await send(page, 'arogo', 'Create a software engineering agent named Forge, id forge. It builds small, tested ' +
      `programs and web pages. Use provider ollama, exact model ${model}. No tools or skills; I will grant workspace access ` +
      'separately. Use default limits. Propose the config now.');
    expect(creation.status(), await creation.text()).toBe(200);
    const created = await creation.json() as { run_id: string };
    timings.create = (Date.now() - started) / 1000;
    const card = page.getByRole('region', { name: 'Agent proposal: Forge' });
    await expect(card).toBeVisible();
    const [proposal] = await (await page.request.get(`${server.url}/agent-proposals`)).json() as { config: { provider: string; model: string; skills: string[]; limits: { max_cost_usd: number } } }[];
    expect(proposal.config.provider).toBe('ollama'); expect(proposal.config.model).toBe(model);
    expect(proposal.config.skills).toEqual([]); expect(proposal.config.limits.max_cost_usd).toBe(0);
    await card.getByRole('button', { name: 'Add Forge', exact: true }).click();
    await card.getByRole('button', { name: 'Open Forge', exact: true }).click();
    await expect(page.getByRole('heading', { name: 'Meet Forge.' })).toBeVisible();
    await expect(page.getByRole('complementary', { name: 'Workspace' })).toHaveCount(0);

    // 3. Authorize one isolated workspace with grouped Read, Write and Execute access.
    await page.getByLabel('About Forge', { exact: true }).click();
    await expand(page, 'Capabilities and integrations');
    await expand(page, 'Approve a resource');
    const capabilities = page.locator('.capabilities');
    await capabilities.getByLabel('Resource identifier').fill('proj');
    await capabilities.getByLabel('Absolute directory').fill(work);
    await capabilities.getByLabel('Read only', { exact: true }).uncheck();
    await capabilities.getByRole('checkbox', { name: 'I approve access to this exact directory and mode.' }).check();
    await capabilities.getByRole('button', { name: 'Approve resource', exact: true }).click();
    await expect(capabilities.getByRole('status')).toContainText('Resource approved.');
    await expand(page, 'Grant workspace access');
    await capabilities.getByLabel('Access workspace').selectOption('proj');
    for (const level of ['Read', 'Write', 'Execute'])
      await capabilities.locator('.access-levels').getByRole('checkbox', { name: new RegExp(`^${level}:`) }).check();
    await capabilities.getByLabel('Workspace access justification').fill('Build and test small projects in proj.');
    await capabilities.getByRole('button', { name: 'Review workspace access', exact: true }).click();
    await expect(capabilities.getByRole('status')).toContainText('Workspace access proposal ready');
    await page.getByLabel('About Forge', { exact: true }).click();
    const grant = page.getByRole('region', { name: 'Capability proposal: Forge' });
    await expect(grant.getByRole('table', { name: 'Workspace access after approval' })).toContainText('proj');
    await grant.getByRole('button', { name: 'Approve capabilities', exact: true }).click();
    await expect(grant).toContainText('Capabilities approved');
    await expect(page.getByRole('complementary', { name: 'Workspace' })).toBeVisible();

    // 2. Configure budgets and the deterministic verification command (the model stays local and $0).
    await page.getByLabel('About Forge', { exact: true }).click();
    await expand(page, 'Instructions and limits');
    await page.getByLabel('Tool calls per reply').fill('24');
    await page.getByLabel('Model steps per reply').fill(String(STEPS));
    await page.getByLabel('Time limit per reply (seconds)').fill('1200');
    // qwen3 reasons at length before answering; 8,192 output tokens per call can run out.
    await page.getByLabel('Output tokens per model call').fill('16384');
    const verification = page.locator('fieldset', { hasText: 'Verification' });
    await verification.getByLabel('Workspace').selectOption('proj');
    await verification.getByLabel('Command').fill('python3 -m pytest -q');
    await page.getByRole('button', { name: 'Save settings' }).click();
    await expect(page.getByText('Settings saved. They apply from the next reply.')).toBeVisible();
    await page.getByLabel('About Forge', { exact: true }).click();
    if (subscriptionAgent === 'forge') await useSubscription(page, 'Forge');
    else await expect(page.locator('.model-chip')).toHaveText(model);
    const working = subscriptionAgent === 'forge' ? subscriptionModel : model;

    // 4-5. Assign a development task and observe the real steps while it runs.
    started = Date.now();
    const building = send(page, 'forge', 'In workspace proj, build a small word-tally project:\n' +
      '1. tally.py with def tally(text) returning a dict that maps each lowercase word to its count.\n' +
      '2. test_tally.py with pytest tests for tally.\n' +
      '3. index.html: a page with the heading "Word tally", a textarea and inline JavaScript that lists each word\'s count as you type.\n' +
      'Create each file with file_create, then run "python3 -m pytest -q" with execution_run and fix any failure.');
    const progress = page.getByRole('status', { name: 'Forge progress' });
    await expect(progress).toContainText(`Forge is working with ${working}`, { timeout: 60_000 });
    await expect(progress.locator('li.step').first()).toBeVisible({ timeout: 1_200_000 });
    await page.screenshot({ path: path.join(output, '01-progress.png') });
    const built = await building;
    expect(built.status(), await built.text()).toBe(200);
    timings.build = (Date.now() - started) / 1000;
    const first = await run(page.request, server.url, (await built.json() as { run_id: string }).run_id);
    expect(first.status).toBe('succeeded');
    expect(first.evidence.verification).toMatchObject({ command: 'python3 -m pytest -q', passed: true, current: true });
    expect(first.tool_receipts.some(r => r.tool === 'execution_run' && !r.call_id.startsWith('verify-') && r.status === 'succeeded')).toBe(true);
    const tally = await readFile(path.join(work, 'tally.py'), 'utf8');
    expect(tally).toContain('def tally');
    expect(await readFile(path.join(work, 'test_tally.py'), 'utf8')).toContain('tally');
    expect(await readFile(path.join(work, 'index.html'), 'utf8')).toContain('Word tally');

    // 6-8. Review generated files, test output and the running page in the workspace panel.
    const panel = page.getByRole('complementary', { name: 'Workspace' });
    const changed = page.getByLabel('Files changed in this reply').last();
    await changed.getByRole('button', { name: 'tally.py', exact: true }).click();
    await expect(panel.getByRole('region', { name: 'File tally.py' })).toContainText('def tally');
    await page.screenshot({ path: path.join(output, '02-files.png') });
    await panel.getByRole('tab', { name: 'Terminal' }).click();
    await expect(panel.getByRole('list', { name: 'Isolated executions' })).toContainText('pytest');
    await expect(panel.getByRole('list', { name: 'Isolated executions' })).toContainText('passed');
    await page.screenshot({ path: path.join(output, '03-terminal.png') });
    await panel.getByRole('tab', { name: 'Preview' }).click();
    const frame = page.frameLocator('iframe[title="Preview of index.html"]');
    await expect(frame.getByText('Word tally').first()).toBeVisible();
    await page.screenshot({ path: path.join(output, '04-preview.png') });

    // Isolation and authorization at the boundary: forged tokens, unknown workspaces and
    // agents without a grant are refused; the conversation of an ungranted agent stays plain.
    expect((await page.request.get(`${server.url}/preview/proj/${'0'.repeat(64)}/index.html`)).status()).toBe(404);
    expect((await page.request.get(`${server.url}/workspaces/proj/entries?path=..`)).status()).toBe(400);
    expect((await page.request.get(`${server.url}/workspaces/other/entries?path=.`)).status()).toBe(403);
    await page.getByRole('button', { name: 'Chat with Arogo', exact: true }).click();
    await expect(page.getByRole('complementary', { name: 'Workspace' })).toHaveCount(0);

    // 9. Restart the application, start a new conversation and resume in the same workspace.
    await server.restart(); await page.reload();
    await page.getByRole('button', { name: 'Chat with Forge', exact: true }).click();
    await expect(page.getByRole('complementary', { name: 'Workspace' }).getByRole('tree', { name: 'Workspace files' })).toContainText('tally.py');
    await page.getByRole('button', { name: 'New conversation' }).click();
    await page.getByRole('button', { name: 'Start new conversation' }).click();
    started = Date.now();
    const resuming = await send(page, 'forge', 'In workspace proj there is an existing word-tally project. Read tally.py and ' +
      'test_tally.py first. Add def top(text, n) to tally.py returning the n most common (word, count) pairs, most common ' +
      'first, add pytest tests for it to test_tally.py, keep the existing tests, then run "python3 -m pytest -q" with ' +
      'execution_run and fix any failure.');
    expect(resuming.status(), await resuming.text()).toBe(200);
    timings.resume = (Date.now() - started) / 1000;
    const second = await run(page.request, server.url, (await resuming.json() as { run_id: string }).run_id);
    expect(second.status).toBe('succeeded');
    expect(second.tool_receipts.some(r => r.tool === 'file_read' && r.status === 'succeeded')).toBe(true);
    expect(second.evidence.verification).toMatchObject({ passed: true, current: true });
    const updated = await readFile(path.join(work, 'tally.py'), 'utf8');
    expect(updated).toContain('def tally'); expect(updated).toContain('def top');
    expect(await readFile(path.join(work, 'test_tally.py'), 'utf8')).toContain('top(');
    await page.getByLabel('Files changed in this reply').last().getByRole('button', { name: 'tally.py', exact: true }).click();
    await expect(page.getByRole('region', { name: 'File tally.py' })).toContainText('def top');
    await page.screenshot({ path: path.join(output, '05-resumed.png') });
    expect(failures).toEqual([]);

    const calls = [...(await run(page.request, server.url, created.run_id)).provider_calls,
      ...first.provider_calls, ...second.provider_calls];
    for (const name of ['tally.py', 'test_tally.py', 'index.html'])
      await writeFile(path.join(output, `generated-${name}`), await readFile(path.join(work, name)));
    Object.assign(report, { result: 'PASS', timings_seconds: timings,
      provider_calls: calls.length,
      input_tokens: calls.reduce((sum, c) => sum + c.input_tokens, 0),
      output_tokens: calls.reduce((sum, c) => sum + c.output_tokens, 0),
      cost_usd: calls.reduce((sum, c) => sum + c.cost_usd, 0),
      tools: { build: first.tool_receipts.map(r => `${r.tool}:${r.status}`), resume: second.tool_receipts.map(r => `${r.tool}:${r.status}`) },
      restart: true, new_conversation: true, isolation_verified_at_startup: true });
  } catch (error) {
    Object.assign(report, { result: 'FAIL', timings_seconds: timings, error: String(error).slice(0, 2000) });
    // Keep the failing run's measured calls and receipts: the disposable database is removed.
    let id = /"run_id":"([0-9a-f-]+)"/.exec(String(error))?.[1];
    if (!id) {  // An assertion failed after a reply: keep Forge's latest run.
      try {
        const rows: unknown = await (await page.request.get(`${server.url}/agents/forge/messages`)).json();
        if (Array.isArray(rows)) id = (rows.at(-1) as { run_id?: string } | undefined)?.run_id;
      } catch {
        // No diagnostics; the original failure is reported below.
      }
    }
    if (id) {
      const failed = await run(page.request, server.url, id).catch(() => null);
      const agents = await (await page.request.get(`${server.url}/agents`)).json().catch(() => null) as unknown;
      Object.assign(report, { failed_run: failed && { ...failed, tool_receipts: failed.tool_receipts.map(r => ({ ...r, result: r.result?.slice(0, 400) })) }, agents });
    }
    throw error;
  } finally {
    if (subscriptionAgent) {
      const spending = await page.request.get(`${server.url}/spending`).then(r => r.json()).catch(() => null) as
        { spent_usd: number; subscriptions: Record<string, { requests: number } | undefined> } | null;
      Object.assign(report, { subscription: spending?.subscriptions[service] ?? null, spent_usd: spending?.spent_usd });
      // If the count cannot be read, assume the worst case was used.
      await writeFile(ledger, String(await used() + (spending ? spending.subscriptions[service]?.requests ?? 0 : 2 * STEPS)));
    }
    await writeFile(path.join(output, 'live-result.json'), JSON.stringify(report, null, 2)).catch(() => undefined);
    await server.close();
    await rm(work, { recursive: true, force: true, maxRetries: 5, retryDelay: 100 });
  }
});
