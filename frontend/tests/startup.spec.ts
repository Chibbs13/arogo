import { test, expect } from '@playwright/test';
import { startServer } from './server';

test('a new installation opens without a provider and asks how Arogo should think', async ({ page }) => {
  const server = await startServer('');
  try {
    await page.goto(server.url);
    await expect(page.getByRole('heading', { name: 'How should Arogo think?' })).toBeVisible();
    await expect(page.getByRole('button', { name: /On this computer/ })).toBeVisible();
    await expect(page.getByRole('button', { name: /My ChatGPT plan/ })).toBeVisible();
    await expect(page.getByRole('button', { name: /An API key/ })).toBeVisible();
    await expect(page.getByText('Claude plan')).toHaveCount(0);  // Offered only where the host enables it.
    await expect(page.getByRole('alert')).toHaveCount(0);
    await expect(page.getByRole('textbox', { name: /Message/ })).toBeDisabled();
    // A program that is not installed is explained, not started.
    await page.getByRole('button', { name: /My ChatGPT plan/ }).click();
    await expect(page.getByText('which is not on this computer yet')).toBeVisible();
    await page.getByRole('button', { name: /Pip/ }).click();
    await page.getByRole('textbox', { name: /Message/ }).fill('Hello');
    await page.getByRole('button', { name: 'Send' }).click();
    await expect(page.getByText('Offline demo: Hello')).toBeVisible();
  } finally { await server.close(); }
});
