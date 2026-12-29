import { useCallback, useEffect, useState } from 'react';
import { errorText, request } from './api';
import type { Agent } from './api';
import { CopyCommand } from './Providers';

type Missing = 'ready' | 'wsl' | 'packages' | 'systemd' | 'blocked';

// Windows runs agents' programs inside WSL. Arogo only shows the steps; it never runs them.
function ProgramSetup({ onReady }: { onReady: () => void }) {
  const [state, setState] = useState<Missing | null>(null);
  const [error, setError] = useState('');
  const check = useCallback(() => request<{ available: boolean }>('/execution/verify', {}).then(async verified => {
    if (verified.available) onReady();
    else setState((await request<{ state: Missing }>('/execution/setup')).state);
  }).catch(error => { setError(errorText(error)); }), [onReady]);
  useEffect(() => { void check(); }, [check]);
  if (error) return <p className="inline-error" role="alert">{error}</p>;
  if (!state) return <p role="status">Checking whether programs can run safely here…</p>;
  return <div className="provider-card">
    <h3>Running programs needs one more part</h3>
    {state === 'wsl' && <><p>Agents’ programs run in WSL, a free part of Windows, so they stay away from the rest of your computer.</p>
      <ol><li>Right-click the Start button and choose Terminal (Admin).</li>
        <li>Paste this and press Enter: <CopyCommand text="wsl --install" /></li>
        <li>Restart the computer. Ubuntu asks for a new user name and password.</li><li>Open Arogo and come back here.</li></ol></>}
    {state === 'packages' && <><p>WSL is ready. It still needs two small packages.</p>
      <ol><li>Open Terminal from the Start menu.</li>
        <li>Paste this and press Enter: <CopyCommand text={'wsl -u root sh -c "apt-get update && apt-get install -y bubblewrap python3"'} /></li></ol></>}
    {state === 'systemd' && <p>WSL is ready, but its systemd setting is off.{' '}
      <a href="https://learn.microsoft.com/windows/wsl/systemd" target="_blank" rel="noreferrer">Turn it on with Microsoft’s steps</a>.</p>}
    {(state === 'blocked' || state === 'ready') && <p>Everything is installed, but Arogo’s safety check did not pass, so programs stay off.</p>}
    <button className="quiet" onClick={() => { setState(null); void check(); }}>Check again</button>
    <p className="provider-note">You can share the folder without this and add it later.</p>
  </div>;
}

// One confirmation. The backend still checks and records the folder and the agent's access separately.
export default function Folder({ agent, onSaved }: { agent: Agent; onSaved: () => Promise<unknown> }) {
  const [options, setOptions] = useState<{ suggested: string; programs: boolean } | null>(null);
  const [existing, setExisting] = useState(false);
  const [typed, setTyped] = useState('');
  const [write, setWrite] = useState(true);
  const [run, setRun] = useState(false);
  const [state, setState] = useState<{ pending: boolean; error?: string; shared?: string }>({ pending: false });
  const load = useCallback(() => request<{ suggested: string; programs: boolean }>(`/agents/${encodeURIComponent(agent.id)}/folder`)
    .then(setOptions).catch(error => setState({ pending: false, error: errorText(error) })), [agent.id]);
  useEffect(() => { void load(); }, [load]);
  const path = existing ? typed.trim() : options?.suggested ?? '';
  const programs = run && Boolean(options?.programs);
  async function share() {
    setState({ pending: true });
    try {
      const shared = await request<{ path: string }>(`/agents/${encodeURIComponent(agent.id)}/folder`, { path, create: !existing, approve: true,
        access: ['read', ...(write ? ['write'] : []), ...(programs ? ['run'] : [])] });
      setState({ pending: false, shared: shared.path });
      await onSaved();
    } catch (error) { setState({ pending: false, error: errorText(error) }); }
  }
  if (state.shared) return <p role="status">{agent.name} can now use {state.shared}.</p>;
  const can = ['read', ...(write ? ['change'] : [])].join(' and ') + ' files' + (programs ? ', and run programs,' : '');
  return <div className="folder-form">
    <fieldset disabled={state.pending}><legend>Which folder?</legend>
      <label><input type="radio" name={`folder-${agent.id}`} checked={!existing} onChange={() => setExisting(false)} /> A new, empty folder</label>
      <label><input type="radio" name={`folder-${agent.id}`} checked={existing} onChange={() => setExisting(true)} /> A folder I already have</label>
      {existing && <label>Folder path<input value={typed} placeholder="C:\Users\you\Projects\site" onChange={event => setTyped(event.target.value)} />
        <small>In File Explorer, right-click the folder, choose Copy as path, and paste it here.</small></label>}</fieldset>
    <fieldset disabled={state.pending}><legend>What may {agent.name} do there?</legend>
      <label><input type="checkbox" checked disabled /> Look at files</label>
      <label><input type="checkbox" checked={write} onChange={event => { setWrite(event.target.checked); if (!event.target.checked) setRun(false); }} /> Create and change files</label>
      <label><input type="checkbox" checked={run} disabled={!write} onChange={event => setRun(event.target.checked)} /> Run programs, isolated and offline</label></fieldset>
    {run && options && !options.programs && <ProgramSetup onReady={load} />}
    {path && <p>{agent.name} may {can} in <strong>{path}</strong> and its subfolders, and nowhere else. You can take this back under About.</p>}
    <button className="primary" disabled={!path || state.pending || (run && !programs)} onClick={() => { void share(); }}>
      {state.pending ? 'Sharing…' : `Allow ${agent.name} to use this folder`}</button>
    {state.error && <p className="inline-error" role="alert">{state.error}</p>}
  </div>;
}
