import { test, expect } from '@playwright/test';
import type { Page } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import path from 'node:path';
import { root, startServer } from './server';

async function fakeDeviceVoices(page: Page) {
  await page.addInitScript(() => {
    const voices = [
      { name: 'Local Alder', voiceURI: 'local:alder', lang: 'en-US', localService: true },
      { name: 'Local Cedar', voiceURI: 'local:cedar', lang: 'en-US', localService: true },
      { name: 'Remote Voice', voiceURI: 'remote:never', lang: 'en-US', localService: false },
    ];
    const state = { calls: [] as { text: string; uri: string }[], cancels: 0, voices };
    Object.defineProperty(window, '__voiceTest', { value: state });
    const speaker = Object.assign(new EventTarget(), {
      getVoices: () => state.voices,
      cancel: () => { state.cancels++; },
      speak: (item: { text: string; voice: { voiceURI: string } }) => state.calls.push({ text: item.text, uri: item.voice.voiceURI }),
    });
    Object.defineProperty(window, 'speechSynthesis', { value: speaker });
    Object.defineProperty(window, 'SpeechSynthesisUtterance', { value: class { text: string; constructor(text: string) { this.text = text; } } });
  });
}

async function fakeMicrophone(page: Page, error?: string) {
  await page.addInitScript(errorName => {
    const state = { opened: 0, stopped: 0, chunks: 0 };
    Object.defineProperty(window, '__micTest', { value: state });
    const NativeRecorder = MediaRecorder;
    Object.defineProperty(window, 'MediaRecorder', { value: class extends NativeRecorder {
      constructor(stream: MediaStream, options?: MediaRecorderOptions) {
        super(stream, options); this.addEventListener('dataavailable', () => { state.chunks++; });
      }
    } });
    Object.defineProperty(navigator.mediaDevices, 'getUserMedia', { configurable: true, value: async () => {
      state.opened++;
      if (errorName) throw new DOMException('Test device failure', errorName);
      // A real MediaStream/MediaRecorder/AudioContext path with a synthetic tone;
      // the deterministic test decoder supplies words, never a speech recognition claim.
      const context = new AudioContext();
      const oscillator = context.createOscillator();
      const destination = context.createMediaStreamDestination();
      oscillator.connect(destination); oscillator.start();
      for (const track of destination.stream.getTracks()) {
        const stop = track.stop.bind(track);
        track.stop = () => { state.stopped++; stop(); oscillator.stop(); void context.close(); };
      }
      return destination.stream;
    } });
  }, error);
}

async function voiceState(page: Page) {
  return page.evaluate(() => (window as unknown as { __voiceTest: { calls: { text: string; uri: string }[]; cancels: number } }).__voiceTest);
}
async function micState(page: Page) {
  return page.evaluate(() => (window as unknown as { __micTest: { opened: number; stopped: number; chunks: number } }).__micTest);
}

test('record, stop, review and edit transcription before deliberately sending', async ({ page }) => {
  const server = await startServer(undefined, false, true);
  try {
    await fakeMicrophone(page);
    await page.goto(server.url);
    const field = page.getByRole('textbox', { name: 'Message Arogo', exact: true });
    await field.fill('Keep this typed draft.');
    await page.getByRole('button', { name: 'Record a message', exact: true }).click();
    await expect(page.getByRole('status')).toContainText('Recording');
    await expect(page.getByRole('button', { name: 'Send message', exact: true })).toBeDisabled();
    await field.fill('An edited typed draft.');
    await expect.poll(async () => (await micState(page)).chunks).toBeGreaterThan(0);
    await mkdir(path.join(root, '.local/phase31/screenshots'), { recursive: true });
    await page.screenshot({ path: path.join(root, '.local/phase31/screenshots/recording.png'), fullPage: true });
    await page.getByRole('button', { name: 'Stop recording', exact: true }).click();
    await expect(field).toHaveValue('An edited typed draft. One two three. A local message.');
    await page.screenshot({ path: path.join(root, '.local/phase31/screenshots/transcription-review.png'), fullPage: true });
    expect((await micState(page)).stopped).toBeGreaterThan(0);
    expect(await (await page.request.get(`${server.url}/agents/arogo/messages`)).json()).toEqual([]);
    await field.fill('My corrected transcription.');
    await page.getByRole('button', { name: 'Send message', exact: true }).click();
    await expect(page.getByText('My corrected transcription.', { exact: true })).toBeVisible();
    await expect(page.getByText('Hello. What would you like to make?', { exact: true })).toBeVisible();
  } finally { await server.close(); }
});

test('recording stops at the duration limit and cancelled transcription cannot overwrite a draft', async ({ page }) => {
  const server = await startServer(undefined, false, true);
  try {
    await fakeMicrophone(page); await page.goto(server.url); await page.clock.install();
    await page.getByRole('button', { name: 'Record a message', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Stop recording', exact: true })).toBeVisible();
    await expect.poll(async () => (await micState(page)).chunks).toBeGreaterThan(0);
    let release: (() => void) | undefined;
    await page.route('**/speech/transcriptions', async route => {
      await new Promise<void>(resolve => { release = resolve; });
      await route.fulfill({ json: { text: 'Discard this cancelled result.' } }).catch(() => {});
    });
    await page.clock.fastForward(60000);
    await expect(page.getByRole('status')).toContainText('Transcribing on this device');
    await expect.poll(() => Boolean(release)).toBe(true);
    await page.getByRole('button', { name: 'Cancel recording', exact: true }).click();
    const field = page.getByRole('textbox', { name: 'Message Arogo', exact: true });
    await field.fill('Keep this draft.'); release!();
    await expect(field).toHaveValue('Keep this draft.');
    expect((await micState(page)).stopped).toBe(1);
    await expect(page.getByRole('button', { name: 'Stop recording', exact: true })).toHaveCount(0);
  } finally { await server.close(); }
});

test('a saved remote or missing voice never falls back to cloud synthesis', async ({ page }) => {
  const server = await startServer();
  try {
    await page.request.post(`${server.url}/agents/arogo/voice`, { data: { voice_uri: 'remote:never', auto_read: true } });
    await fakeDeviceVoices(page); await page.goto(server.url);
    await page.getByRole('textbox', { name: 'Message Arogo', exact: true }).fill('Hello with an unavailable saved voice');
    await page.getByRole('button', { name: 'Send message', exact: true }).click();
    await expect(page.getByText('Hello. What would you like to make?', { exact: true })).toBeVisible();
    await expect(page.getByRole('alert')).toContainText('available local voice');
    expect((await voiceState(page)).calls).toEqual([]);
  } finally { await server.close(); }
});

test('cancel recording or switch agents without uploading or retaining audio', async ({ page }) => {
  const server = await startServer(undefined, false, true);
  try {
    await fakeMicrophone(page);
    let uploads = 0;
    page.on('request', request => { if (request.url().endsWith('/speech/transcriptions')) uploads++; });
    await page.goto(server.url);
    await page.getByRole('button', { name: 'Record a message', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Stop recording', exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Cancel recording', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Stop recording', exact: true })).toHaveCount(0);
    await page.getByRole('button', { name: 'Record a message', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Stop recording', exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Chat with Pip', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Stop recording', exact: true })).toHaveCount(0);
    expect((await micState(page)).stopped).toBe(2);
    expect(uploads).toBe(0);
    await expect(page.getByRole('textbox', { name: 'Message Pip', exact: true })).toHaveValue('');
    await page.getByRole('button', { name: 'Record a message', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Stop recording', exact: true })).toBeVisible();
    await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pagehide')));
    await expect(page.getByRole('button', { name: 'Stop recording', exact: true })).toHaveCount(0);
    expect((await micState(page)).stopped).toBe(3);
    await page.evaluate(() => {
      const original = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
      Object.defineProperty(navigator.mediaDevices, 'getUserMedia', { value: async (constraints: MediaStreamConstraints) => {
        const stream = await original(constraints);
        return new Promise<MediaStream>(resolve => {
          Object.defineProperty(window, '__finishPermission', { value: () => resolve(stream) });
        });
      } });
    });
    await page.getByRole('button', { name: 'Record a message', exact: true }).click();
    await expect(page.getByRole('status')).toContainText('Allow microphone access');
    await page.getByRole('button', { name: 'Cancel recording', exact: true }).click();
    await page.evaluate(() => (window as unknown as { __finishPermission: () => void }).__finishPermission());
    await expect.poll(async () => (await micState(page)).stopped).toBe(4);
    expect(uploads).toBe(0);
  } finally { await server.close(); }
});

for (const [failure, message] of [['NotAllowedError', 'permission was denied'], ['NotFoundError', 'No microphone'], ['NotReadableError', 'could not be opened']]) {
  test(`microphone ${failure} leaves text chat usable`, async ({ page }) => {
    const server = await startServer(undefined, false, true);
    try {
      await fakeMicrophone(page, failure); await page.goto(server.url);
      await page.getByRole('button', { name: 'Record a message', exact: true }).click();
      await expect(page.getByRole('alert')).toContainText(message);
      await page.getByRole('textbox', { name: 'Message Arogo', exact: true }).fill('I can still type.');
      await page.getByRole('button', { name: 'Send message', exact: true }).click();
      await expect(page.getByText('Hello. What would you like to make?', { exact: true })).toBeVisible();
    } finally { await server.close(); }
  });
}

test('a delayed settings read cannot overwrite an assigned voice after switching agents', async ({ page }) => {
  const server = await startServer();
  try {
    await fakeDeviceVoices(page); await page.goto(server.url);
    await page.getByLabel('About Arogo', { exact: true }).click();
    await expect(page.getByLabel('Voice', { exact: true })).toHaveValue('local:alder');
    await page.getByLabel('About Arogo', { exact: true }).click();
    let release!: () => void;
    const gate = new Promise<void>(resolve => { release = resolve; });
    let readReady!: () => void;
    const read = new Promise<void>(resolve => { readReady = resolve; });
    await page.route('**/speech', async route => {
      const response = await route.fetch();
      readReady();
      await gate;
      await route.fulfill({ response });
    });
    await page.route('**/agents/pip/voice', async route => { await read; await route.continue(); });
    const assigned = page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/agents/pip/voice'));
    await page.getByRole('button', { name: 'Chat with Pip', exact: true }).click();
    await assigned;
    await page.getByLabel('About Pip', { exact: true }).click();
    await expect(page.getByLabel('Voice', { exact: true })).toHaveValue('local:cedar');
    const saved = page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/agents/pip/voice'));
    await page.getByLabel('Voice', { exact: true }).selectOption('local:alder');
    await saved;
    await expect(page.getByLabel('Voice', { exact: true })).toBeEnabled();
    const stale = page.waitForResponse(r => r.request().method() === 'GET' && r.url().endsWith('/speech'));
    release();
    await stale;
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    await expect(page.getByLabel('Voice', { exact: true })).toHaveValue('local:alder');
    expect((await (await page.request.get(`${server.url}/speech`)).json()).preferences.pip.voice_uri).toBe('local:alder');
  } finally { await server.close(); }
});

test('local voices are distinct, persisted, previewable and never read history automatically', async ({ page }) => {
  const server = await startServer();
  try {
    await fakeDeviceVoices(page); await page.goto(server.url);
    expect(await page.locator('.wordmark').textContent()).toBe('arogo');
    await expect(page.locator('.brand-mark')).toHaveCount(0);
    await expect(page.getByText('A conversation, at your pace.', { exact: true })).toHaveCount(0);
    await page.getByLabel('About Arogo', { exact: true }).click();
    const select = page.getByLabel('Voice', { exact: true });
    await expect(select).toHaveValue('local:alder');
    await expect(select.getByRole('option', { name: /Remote Voice/ })).toHaveCount(0);
    await page.getByRole('button', { name: 'Preview voice', exact: true }).click();
    expect((await voiceState(page)).calls).toEqual([{ text: "Hello, I'm Arogo.", uri: 'local:alder' }]);
    await page.getByRole('button', { name: 'Stop preview', exact: true }).click();
    await page.getByLabel('Read new replies', { exact: true }).click();
    await expect(page.getByLabel('Read new replies', { exact: true })).toBeChecked();
    await expect(select).toBeEnabled();
    await page.getByLabel('About Arogo', { exact: true }).click();
    await page.getByRole('textbox', { name: 'Message Arogo', exact: true }).fill('Hello for automatic reading');
    await page.getByRole('button', { name: 'Send message', exact: true }).click();
    await expect(page.getByText('Hello. What would you like to make?', { exact: true })).toBeVisible();
    await expect.poll(async () => (await voiceState(page)).calls.length).toBe(2);
    const cancels = (await voiceState(page)).cancels;
    await page.getByRole('button', { name: 'Chat with Pip', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Stop speech', exact: true })).toHaveCount(0);
    expect((await voiceState(page)).cancels).toBeGreaterThan(cancels);
    await page.getByLabel('About Pip', { exact: true }).click();
    await expect(select).toHaveValue('local:cedar');
    await select.selectOption('local:alder'); await expect(select).toBeEnabled();
    await server.restart(); await page.reload();
    expect((await voiceState(page)).calls).toEqual([]);
    const preferences = (await (await page.request.get(`${server.url}/speech`)).json()).preferences;
    expect(preferences.arogo).toEqual({ voice_uri: 'local:alder', auto_read: true });
    expect(preferences.pip).toEqual({ voice_uri: 'local:alder', auto_read: false });
    await page.getByRole('button', { name: 'Chat with Arogo', exact: true }).click();
    await expect(page.getByText('Hello for automatic reading', { exact: true })).toBeVisible();
    expect((await voiceState(page)).calls).toEqual([]);
    await page.getByRole('button', { name: 'Read reply aloud', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Stop reading reply', exact: true })).toBeVisible();
    expect((await voiceState(page)).calls[0].uri).toBe('local:alder');
    await page.getByRole('button', { name: 'Stop reading reply', exact: true }).click();
    await page.getByLabel('About Arogo', { exact: true }).click();
    await select.selectOption(''); await expect(select).toBeEnabled();
    await expect(page.getByLabel('Read new replies', { exact: true })).not.toBeChecked();
    expect((await (await page.request.get(`${server.url}/speech`)).json()).preferences.arogo).toEqual({ voice_uri: null, auto_read: false });
    await page.getByLabel('About Arogo', { exact: true }).click();
    await mkdir(path.join(root, '.local/phase31/screenshots'), { recursive: true });
    await page.screenshot({ path: path.join(root, '.local/phase31/screenshots/chat-light.png'), fullPage: true });
    await page.getByRole('button', { name: 'Switch to dark theme' }).click();
    await page.screenshot({ path: path.join(root, '.local/phase31/screenshots/chat-dark.png'), fullPage: true });
  } finally { await server.close(); }
});
