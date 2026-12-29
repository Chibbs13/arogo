import { test, expect } from '@playwright/test';
import { startServer } from './server';

test('a new installation opens without a provider and says so plainly', async ({ page }) => {
  const server = await startServer('');
  try {
    await page.goto(server.url);
    await expect(page.getByText(/Arogo has no model yet, so it cannot reply/)).toBeVisible();
    await expect(page.getByText(/Ollama is running/)).toHaveCount(0);
    await page.getByText('About', { exact: true }).click();
    await expect(page.getByLabel('Model for Arogo')).toContainText('No model chosen');
    await page.keyboard.press('Escape');
    await page.getByRole('button', { name: /Pip/ }).click();
    await page.getByRole('textbox', { name: /Message/ }).fill('Hello');
    await page.getByRole('button', { name: 'Send' }).click();
    await expect(page.getByText('Offline demo: Hello')).toBeVisible();
  } finally { await server.close(); }
});
