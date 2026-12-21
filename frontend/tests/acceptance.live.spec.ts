import { test, expect } from '@playwright/test';
import { mkdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { screenshots, startServer } from './server';

test('bounded local Ollama creation, approval, conversation and restart in the real browser', async ({ page }) => {
  const model = process.env.AROGO_LIVE_MODEL;
  if (!model) throw new Error('Set AROGO_LIVE_MODEL to an explicitly authorized installed local model.');
  const server = await startServer(model);
  try {
    const failures: string[] = [];
    page.on('pageerror', error => failures.push(error.message));
    await page.goto(server.url);
    await expect(page.getByRole('heading', { name: 'What shall we make?' })).toBeVisible();
    await page.getByRole('textbox', { name: 'Message Arogo', exact: true }).fill('Hello Arogo.');
    const greeting = page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/agents/arogo/messages'));
    await page.getByRole('button', { name: 'Send message', exact: true }).click();
    const greeted = await greeting;
    expect(greeted.status()).toBe(200);
    const greetedData = await greeted.json();
    await expect(page.locator('.message-agent')).toHaveCount(1);
    const creation = page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/agents/arogo/messages'));
    await page.getByRole('textbox', { name: 'Message Arogo', exact: true }).fill(
      'Create a mathematics tutor named Euclid. Give Euclid a 120-second reply deadline for this local model.');
    await page.getByRole('button', { name: 'Send message', exact: true }).click();
    const created = await creation;
    expect(created.status(), await created.text()).toBe(200);
    const createdData = await created.json();
    const card = page.getByRole('region', { name: 'Agent proposal: Euclid' });
    await expect(card).toBeVisible();
    await expect(page.getByRole('button', { name: 'Chat with Euclid', exact: true })).toHaveCount(0);
    await card.getByText('Full configuration', { exact: true }).click();
    const exact = JSON.parse((await card.locator('pre').textContent())!);
    const proposals = await (await page.request.get(`${server.url}/agent-proposals`)).json();
    expect(exact).toEqual(proposals[0].config);
    expect(exact.provider).toBe('ollama'); expect(exact.model).toBe(model);
    expect(exact.limits.max_cost_usd).toBe(0);
    expect(exact.limits.timeout_seconds).toBe(120);
    expect(exact.allowed_tools.every((name: string) => name === 'add')).toBe(true);
    expect(exact.skills).toEqual([]);
    await card.getByText('Full configuration', { exact: true }).click();
    await mkdir(screenshots, { recursive: true });
    await page.screenshot({ path: path.join(screenshots, '07-live-approval.png'), fullPage: true, animations: 'disabled' });
    await card.getByRole('button', { name: 'Add Euclid', exact: true }).click();
    await card.getByRole('button', { name: 'Open Euclid', exact: true }).click();
    await expect(page.getByRole('heading', { name: 'Meet Euclid.' })).toBeVisible();
    const look = await page.getByRole('button', { name: 'Chat with Euclid', exact: true }).locator('svg').getAttribute('data-appearance');
    const answerRequest = page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/agents/euclid/messages'));
    await page.getByRole('textbox', { name: 'Message Euclid', exact: true }).fill('What is 2 + 2? Explain briefly.');
    await page.getByRole('button', { name: 'Send message', exact: true }).click();
    const answered = await answerRequest;
    expect(answered.status(), await answered.text()).toBe(200);
    const answeredData = await answered.json();
    await expect(page.locator('.agent-prose')).toContainText('4');
    await expect(page.getByText('Hello Arogo.', { exact: true })).toHaveCount(0);
    const before = await (await page.request.get(`${server.url}/agents/euclid/messages`)).json();
    await page.screenshot({ path: path.join(screenshots, '08-live-euclid-light.png'), fullPage: true, animations: 'disabled' });
    await page.getByRole('button', { name: 'Switch to dark theme' }).click();
    await page.screenshot({ path: path.join(screenshots, '09-live-euclid-dark.png'), fullPage: true, animations: 'disabled' });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.screenshot({ path: path.join(screenshots, '10-live-mobile.png'), fullPage: true, animations: 'disabled' });
    await server.restart(); await page.reload();
    await expect(page.locator('.agent-prose')).toContainText('4');
    expect(await (await page.request.get(`${server.url}/agents/euclid/messages`)).json()).toEqual(before);
    await expect(page.getByRole('button', { name: 'Chat with Euclid', exact: true }).locator('svg')).toHaveAttribute('data-appearance', look!);
    expect(failures).toEqual([]);
    const calls = [];
    for (const response of [greetedData, createdData, answeredData]) calls.push(...response.run.provider_calls);
    const result = { result: 'PASS', model, provider_calls: calls.length,
      input_tokens: calls.reduce((sum, call) => sum + call.input_tokens, 0),
      output_tokens: calls.reduce((sum, call) => sum + call.output_tokens, 0),
      cost_usd: calls.reduce((sum, call) => sum + call.cost_usd, 0),
      restart: true, permission_review: true };
    await writeFile(path.join(screenshots, '../live-result.json'), JSON.stringify(result, null, 2));
    console.log(JSON.stringify(result));
  } finally { await server.close(); }
});
