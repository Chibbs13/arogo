import { test, expect } from '@playwright/test';
import { startServer } from './server';

test('a full conversation explains that a shorter request cannot help', async ({ page }) => {
  const server = await startServer(undefined, false, false, true);
  try {
    await page.goto(`${server.url}/?agent=pip`);
    const field = page.getByRole('textbox', { name: /^Message / });
    await field.fill('Hi'); await field.press('Enter');
    const alert = page.getByRole('alert').filter({ hasText: 'This conversation is full' });
    await expect(alert).toBeVisible();
    await expect(alert).toContainText('Start a new conversation from the header');
    await expect(page.getByText('Try a shorter or simpler request')).toHaveCount(0);
    await page.reload();
    await expect(page.getByRole('alert').filter({ hasText: 'This conversation is full' })).toBeVisible();
  } finally { await server.close(); }
});
