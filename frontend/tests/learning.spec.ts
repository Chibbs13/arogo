import { test, expect } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import path from 'node:path';
import { root, startServer } from './server';

const start = () => startServer(undefined, false, false, false, false, true);

test('learn a skill from a verified reply, review it and see its results', async ({ page }) => {
  const server = await start();
  try {
    const errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(server.url);
    // Arogo's own replies offer no lesson, verified or not.
    await expect(page.getByText('Fixed the area function.')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Learn from this' })).toHaveCount(0);

    await page.getByRole('button', { name: 'Chat with Pip', exact: true }).click();
    const reply = page.locator('.message-agent').filter({ hasText: 'Fixed the area function.' });
    await reply.getByRole('button', { name: 'Learn from this' }).click();
    // The work happens in Arogo's conversation, shown as the operator's request.
    await expect(page.getByRole('heading', { name: 'Arogo', level: 1 })).toBeVisible();
    await expect(page.getByText('Learn from Pip’s verified reply.')).toBeVisible();
    const skill = page.getByRole('region', { name: 'Skill proposal: geometry-rules (revision 1)' });
    await expect(skill).toContainText('Learned fromPip’s verified reply: “Fix the geometry bug”');
    await expect(skill).toContainText('Would have loaded on 0 of 0 other recent requests to Pip');
    const assignment = page.getByRole('region', { name: 'Skill assignment: geometry-rules (revision 1) for Pip' });
    await expect(assignment.getByRole('button', { name: 'Approve assignment' })).toBeDisabled();
    const directory = path.join(root, '.local/learning/screenshots');
    await mkdir(directory, { recursive: true });
    await page.screenshot({ path: path.join(directory, 'lesson.png'), fullPage: true, animations: 'disabled' });

    await skill.getByRole('button', { name: 'Approve skill' }).click();
    await assignment.getByRole('button', { name: 'Approve assignment' }).click();
    await expect(assignment.getByText('Pip has this skill')).toBeVisible();
    await page.getByRole('button', { name: 'Chat with Pip', exact: true }).click();
    await expect(reply).toContainText('Arogo has looked for a lesson in this reply.');
    await expect(page.getByRole('button', { name: 'Learn from this' })).toHaveCount(0);
    const about = page.getByLabel('About Pip', { exact: true });
    await about.click();
    await expect(page.locator('.skill-list')).toContainText('Not used yet');
    await about.click();
    const field = page.getByRole('textbox', { name: 'Message Pip', exact: true });
    await field.fill('One more geometry question'); await field.press('Enter');
    await expect(page.getByText('Used skill: geometry-rules (revision 1)')).toBeVisible();
    await about.click();
    await expect(page.locator('.skill-list')).toContainText('Loaded in 1 recent reply; none checked');
    expect(errors).toEqual([]);
  } finally { await server.close(); }
});

test('sending another agent’s work to an external provider needs its own confirmation', async ({ page }) => {
  const server = await start();
  try {
    // The backend enforces this itself; here only the choice of provider is simulated.
    await page.route('**/models', async route => {
      const response = await route.fetch();
      const body = await response.json() as { preferences: Record<string, unknown> };
      body.preferences.arogo = { mode: 'model', provider: 'claude', model: 'sonnet' };
      await route.fulfill({ response, json: body });
    });
    const sent: unknown[] = [];
    page.on('request', request => { if (request.url().endsWith('/learn')) sent.push(request.postDataJSON()); });
    await page.goto(server.url);
    await page.getByRole('button', { name: 'Chat with Pip', exact: true }).click();
    await page.getByRole('button', { name: 'Learn from this' }).click();
    const confirm = page.getByRole('group', { name: 'Confirm sending to Claude' });
    await expect(confirm).toContainText('Learning sends it Pip’s request, steps, errors, check output and edit excerpts');
    await confirm.getByRole('button', { name: 'Cancel' }).click();
    expect(sent).toEqual([]);
    await page.getByRole('button', { name: 'Learn from this' }).click();
    await confirm.getByRole('button', { name: 'Send to Claude and learn' }).click();
    await expect.poll(() => sent).toEqual([{ share_with: 'claude' }]);
    // The page may be refreshing its models; let that finish before the server stops.
    await page.unrouteAll({ behavior: 'wait' });
  } finally { await server.close(); }
});
