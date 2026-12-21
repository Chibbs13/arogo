import { defineConfig } from '@playwright/test';
import base from './playwright.config';

export default defineConfig({ ...base, testMatch: '**/*.live.spec.ts', testIgnore: [],
  outputDir: 'test-results-live',
  timeout: 360000, expect: { timeout: 130000 } });
