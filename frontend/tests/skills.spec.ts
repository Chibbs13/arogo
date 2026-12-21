import { test, expect } from '@playwright/test';
import type { Page } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import path from 'node:path';
import { root, startServer } from './server';

const screenshots = path.join(root, '.local/phase4a/screenshots');
async function send(page: Page, text: string) {
  const field = page.getByRole('textbox', { name: /^Message / });
  await field.fill(text); await field.press('Enter');
}
async function screenshot(page: Page, name: string) {
  await mkdir(screenshots, { recursive: true });
  await page.screenshot({ path: path.join(screenshots, name), fullPage: true, animations: 'disabled' });
}

test('review, approve, use and remove a persistent skill', async ({ page }) => {
  const server = await startServer();
  try {
    const errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(server.url);
    await send(page, 'Create a mathematics tutor named Euclid.');
    await page.getByRole('region', { name: 'Agent proposal: Euclid' }).getByRole('button', { name: 'Add Euclid' }).click();
    await expect(page.getByRole('button', { name: 'Chat with Euclid', exact: true })).toBeVisible();

    await send(page, 'Give Euclid a proof skill.');
    const skill = page.getByRole('region', { name: 'Skill proposal: proof-steps (revision 1)' });
    const assignment = page.getByRole('region', { name: 'Skill assignment: proof-steps (revision 1) for Euclid' });
    await expect(skill).toBeVisible();
    await expect(skill.getByText('#proof-steps, proof, prove')).toBeVisible();
    await expect(skill.getByText('None. Skills cannot grant tools.')).toBeVisible();
    await skill.getByText('Instructions', { exact: true }).click();
    await expect(skill.locator('pre')).toHaveText('Number every proof step and justify each one.');
    await expect(assignment.getByRole('button', { name: 'Approve assignment' })).toBeDisabled();
    let agents = await (await page.request.get(`${server.url}/agents`)).json();
    expect(agents.find((a: { id: string }) => a.id === 'euclid').skills).toEqual([]);
    await screenshot(page, '01-skill-review.png');

    await skill.getByRole('button', { name: 'Approve skill' }).click();
    await expect(skill.getByText('Skill approved')).toBeVisible();
    await assignment.getByRole('button', { name: 'Approve assignment' }).click();
    await expect(assignment.getByText('Euclid has this skill')).toBeVisible();
    agents = await (await page.request.get(`${server.url}/agents`)).json();
    const euclid = agents.find((a: { id: string }) => a.id === 'euclid');
    expect(euclid.skills).toEqual(['proof-steps@1']);
    expect(euclid.allowed_tools).toEqual([]);

    await page.getByRole('button', { name: 'Chat with Euclid', exact: true }).click();
    await send(page, 'Hello Euclid');
    await expect(page.getByText('2 + 2 = 4.', { exact: true })).toBeVisible();
    await send(page, 'Please prove that 2 + 2 = 4.');
    await expect(page.getByText('Step 1. State the claim. Step 2. Justify it.')).toBeVisible();
    await expect(page.getByText('Used skill: proof-steps (revision 1)')).toHaveCount(1);
    await page.getByLabel('About Euclid', { exact: true }).click();
    await expect(page.getByText('proof-steps (revision 1)', { exact: true })).toBeVisible();
    await screenshot(page, '02-skill-used.png');

    await page.getByRole('button', { name: 'Remove skill proof-steps' }).click();
    await expect(page.locator('.profile-panel').getByText('None', { exact: true }).last()).toBeVisible();
    agents = await (await page.request.get(`${server.url}/agents`)).json();
    expect(agents.find((a: { id: string }) => a.id === 'euclid').skills).toEqual([]);
    const catalog = await (await page.request.get(`${server.url}/skills`)).json();
    expect(catalog.revisions[0].status).toBe('approved');

    await page.reload();
    await expect(page.getByText('Used skill: proof-steps (revision 1)')).toHaveCount(1);
    expect(errors).toEqual([]);
  } finally { await server.close(); }
});
