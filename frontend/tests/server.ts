import { spawn } from 'node:child_process';
import type { ChildProcess } from 'node:child_process';
import { once } from 'node:events';
import { mkdtemp, rm } from 'node:fs/promises';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';

export const root = path.resolve(import.meta.dirname, '../..');
export const screenshots = path.join(root, '.local/phase3/screenshots');
export async function startServer(liveModel?: string, history = false, speech = false, full = false, cloud = false, evidence = false, subscription = false, onboarding = false) {
  const base = path.resolve(os.tmpdir());
  const directory = await mkdtemp(path.join(base, 'arogo-browser-'));
  const socket = net.createServer();
  socket.listen(0, '127.0.0.1'); await once(socket, 'listening');
  const port = (socket.address() as net.AddressInfo).port;
  await new Promise<void>(resolve => socket.close(() => resolve()));
  const python = process.env.AROGO_PYTHON ?? 'python';
  const unavailable = path.join(directory, 'unavailable');
  let child: ChildProcess | undefined;
  const url = `http://127.0.0.1:${port}`;
  // An empty model starts the real launcher with no provider, as on a new installation.
  const args = liveModel !== undefined ? ['-m', 'arogo', ...(liveModel ? ['--model', liveModel] : []), '--port', String(port)] :
    [path.join(root, 'tests/browser_server.py'), '--db', path.join(directory, 'state.sqlite3'),
      '--unavailable', unavailable, '--port', String(port), ...(history ? ['--history'] : []),
      ...(speech ? ['--speech-test'] : []), ...(full ? ['--full'] : []), ...(cloud ? ['--cloud-test'] : []),
      ...(evidence ? ['--evidence'] : []), ...(subscription ? ['--subscription-test'] : []), ...(onboarding ? ['--onboarding'] : [])];
  async function stop() {
    if (!child || child.exitCode !== null) return;
    const processToStop = child;
    const closed = once(processToStop, 'close');
    processToStop.kill();
    const timer = setTimeout(() => processToStop.kill('SIGKILL'), 5000);
    try { await closed; } finally {
      clearTimeout(timer);
      if (child === processToStop) child = undefined;
    }
  }
  async function start() {
    let stderr = '';
    const env: NodeJS.ProcessEnv = { ...process.env, AROGO_DB_PATH: path.join(directory, 'state.sqlite3'), AROGO_OPERATOR_TOKEN: 'test-only-local-operator-token-00000000' };
    // Never the developer's own models, keys or programs.
    for (const name of ['AROGO_OLLAMA_MODEL', 'AROGO_CLOUD_MODELS_PATH', 'AROGO_SUBSCRIPTIONS']) delete env[name];
    env.AROGO_CODEX_PATH = '';
    child = spawn(python, args, { cwd: root, env, stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true });
    child.stderr?.on('data', data => { stderr = (stderr + String(data)).slice(-6000); });
    let launchError: Error | undefined;
    child.on('error', error => { launchError = error; });
    for (let attempt = 0; attempt < 150; attempt++) {
      if (launchError) throw launchError;
      if (child.exitCode !== null) throw new Error(`Backend exited: ${stderr}`);
      try { if ((await fetch(`${url}/health`)).ok) return; } catch { /* wait for readiness */ }
      await new Promise(resolve => setTimeout(resolve, 100));
    }
    throw new Error(`Backend did not become ready: ${stderr}`);
  }
  async function close() {
    await stop();
    if (path.dirname(directory) !== base || !path.basename(directory).startsWith('arogo-browser-'))
      throw new Error('Unexpected temporary directory');
    await rm(directory, { recursive: true, force: true, maxRetries: 5, retryDelay: 100 });
  }
  try { await start(); } catch (error) { await close(); throw error; }
  return { url, directory, unavailable, pause: path.join(directory, 'pause'),
    restart: async () => { await stop(); await start(); }, stop, close };
}
