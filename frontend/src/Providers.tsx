import { useCallback, useEffect, useRef, useState } from 'react';
import { errorText, localTimes, request } from './api';
import type { Agent, CloudId, CloudKeys, ModelCatalog, Spending, SubscriptionId, SubscriptionStatus } from './api';

export const services: Record<SubscriptionId, { name: string; program: string }> = {
  claude: { name: 'Claude', program: 'Claude Code' },
  codex: { name: 'ChatGPT', program: 'Codex' },
};
export const isSubscription = (id: string | null | undefined): id is SubscriptionId => id === 'claude' || id === 'codex';

export const cloudNames: Record<CloudId, string> = { openai: 'OpenAI', anthropic: 'Anthropic' };
const keyPages: Record<CloudId, string> = { openai: 'https://platform.openai.com/api-keys', anthropic: 'https://platform.claude.com/settings/keys' };
export const isCloud = (id: string | null | undefined): id is CloudId => id === 'openai' || id === 'anthropic';
export const isOutside = (id: string | null | undefined) => isSubscription(id) || isCloud(id);
export const providerName = (id: string) => isSubscription(id) ? services[id].name : isCloud(id) ? cloudNames[id] : id;

export function CopyCommand({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  return <span className="copy-command"><code>{text}</code>
    <button type="button" className="quiet" onClick={() => { void navigator.clipboard.writeText(text).then(() => setCopied(true)); }}>{copied ? 'Copied' : 'Copy'}</button></span>;
}

// The key goes to the backend once and is never shown or kept in the page again.
export function KeyCard({ id, keys, onKeys }: { id: CloudId; keys: CloudKeys; onKeys: (keys: CloudKeys) => Promise<unknown> }) {
  const [key, setKey] = useState('');
  const [state, setState] = useState<{ pending: boolean; error?: string }>({ pending: false });
  const name = cloudNames[id];
  const source = keys.providers[id];
  async function act(body?: { key: string }) {
    setState({ pending: true }); setKey('');
    try { await onKeys(await request<CloudKeys>(`/cloud-keys/${id}`, body, body ? undefined : 'DELETE')); setState({ pending: false }); }
    catch (error) { setState({ pending: false, error: errorText(error) }); }
  }
  return <section className="provider-card" aria-label={`${name} API key`}>
    <h3>{name} <span className={`provider-state${source ? ' connected' : ''}`}>{source ? 'Key saved' : 'No key'}</span></h3>
    {source === 'host' ? <p>This key is set up outside Arogo.</p> : source === 'saved' ? <>
      <p>Kept in Windows Credential Manager. It is checked the first time an agent uses it.</p>
      <button className="quiet" disabled={state.pending} onClick={() => { void act(); }}>Remove {name} key</button></> :
      !keys.storage ? <p>Windows Credential Manager is not available here, so Arogo cannot keep a key safely.</p> :
        <form onSubmit={event => { event.preventDefault(); void act({ key: key.trim() }); }}>
          <label>{name} API key<input type="password" autoComplete="off" value={key} onChange={event => setKey(event.target.value)} /></label>
          <p className="provider-note"><a href={keyPages[id]} target="_blank" rel="noreferrer">Create a key on {name}’s page</a>. Arogo keeps it in
            Windows Credential Manager. Saving it spends nothing.</p>
          <button className="primary" disabled={state.pending || !key.trim()}>{state.pending ? 'Saving…' : 'Save key'}</button></form>}
    {state.error && <p className="inline-error" role="alert">{state.error}</p>}
  </section>;
}

function limitText(limit: SubscriptionStatus['limit']) {
  if (!limit) return 'Not reported yet';
  const reset = limit.resets_at ? `; resets ${new Date(limit.resets_at).toLocaleString()}` : '';
  const used = limit.used_percent == null ? '' : `${limit.used_percent}% used`;
  const state = limit.blocked === 'paid_usage' ? 'Stopped to avoid paid usage' : limit.blocked ? 'Limit reached' : used || 'Available';
  return state + (limit.blocked && used ? `, ${used}` : '') + reset;
}

export function SubscriptionCard({ id, spending, users, onChanged }: {
  id: SubscriptionId; spending: Spending | null; users: string[]; onChanged: () => Promise<unknown>;
}) {
  const { name, program } = services[id];
  const [status, setStatus] = useState<SubscriptionStatus | null>(null);
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const [code, setCode] = useState('');
  const load = useCallback(() => request<SubscriptionStatus>(`/subscriptions/${id}`)
    .then(value => { setStatus(value); setError(''); }).catch(error => { setError(errorText(error)); }), [id]);
  useEffect(() => { void load(); }, [load]);
  const waiting = status?.signin?.state === 'waiting';
  const connected = status?.account?.connected ?? false;
  useEffect(() => {
    if (!waiting) return;
    const timer = window.setInterval(() => { void load(); }, 2000);
    return () => window.clearInterval(timer);
  }, [waiting, load]);
  // A new connection can change which models are offered.
  useEffect(() => { if (connected) void onChanged().catch(() => undefined); }, [connected, onChanged]);
  async function act(path: string, body: unknown = {}) {
    setPending(true); setError('');
    try { await request(`/subscriptions/${id}/${path}`, body); await load(); }
    catch (error) { setError(errorText(error)); }
    finally { setPending(false); }
  }
  const usage = spending?.subscriptions?.[id];
  return <section className="provider-card" aria-label={`${name} subscription`}>
    <h3>{name} <span className={`provider-state${connected ? ' connected' : ''}`}>{!status ? 'Checking…' : !status.installed ? 'Not installed' :
      connected ? 'Connected' : waiting ? 'Waiting for sign-in' : 'Not connected'}</span></h3>
    {status && !status.installed && <><p>This uses {program}, {name}’s own free program, which is not on this computer yet.</p>
      {id === 'codex' && <ol><li>Open Terminal from the Start menu.</li>
        <li>Paste OpenAI’s <a href="https://github.com/openai/codex#installing-and-running-codex-cli" target="_blank" rel="noreferrer">install command</a> and press Enter:{' '}
          <CopyCommand text={'powershell -ExecutionPolicy ByPass -c "irm https://chatgpt.com/codex/install.ps1 | iex"'} /></li></ol>}
      <button className="primary" disabled={pending} onClick={() => { void load(); }}>Check again</button></>}
    {status?.installed && <dl>
      <dt>Safety check</dt><dd>{status.safety_check === 'passed' ? `Passed for this ${program} version` : status.safety_check === 'failed' ? 'Failed; Arogo will not use it' : 'Not run'}</dd>
      {connected && <><dt>Plan</dt><dd>{status.account?.plan ?? 'Not reported'}</dd>
        <dt>Plan limit</dt><dd>{limitText(status.limit)}</dd></>}
      {usage && <><dt>Used through Arogo</dt><dd>{usage.requests.toLocaleString()} {usage.requests === 1 ? 'request' : 'requests'}, {usage.input_tokens.toLocaleString()} tokens in, {usage.output_tokens.toLocaleString()} out
        {usage.unknown_usage > 0 && ` (${usage.unknown_usage} stopped or failed, tokens unknown)`}</dd></>}
      {users.length > 0 && <><dt>Used by</dt><dd>{users.join(', ')}</dd></>}
    </dl>}
    {waiting && <div className="provider-signin">
      <p>Finish signing in on {name}’s own page.{id === 'claude' && ' It should have opened in your browser.'}</p>
      {status?.signin?.url && <a href={status.signin.url} target="_blank" rel="noreferrer">Open the sign-in page</a>}
      {id === 'claude' && <form onSubmit={event => { event.preventDefault(); void act('code', { code: code.trim() }); setCode(''); }}>
        <label>If the page shows a code, paste it here<input value={code} autoComplete="off" onChange={event => setCode(event.target.value)} /></label>
        <button className="quiet" disabled={pending || !code.trim()}>Submit code</button></form>}
    </div>}
    {status?.signin?.state === 'failed' && !connected && <p role="alert">Sign-in did not finish. Connect to try again.</p>}
    {status?.installed && (connected || waiting ?
      <button className="quiet" disabled={pending} onClick={() => { void act('disconnect'); }}>{waiting ? 'Cancel sign-in' : `Disconnect ${name}`}</button> :
      <button className="primary" disabled={pending} onClick={() => { void act('connect'); }}>{pending ? 'Opening…' : `Connect ${name}`}</button>)}
    {(error || (status?.error && status.error.code !== 'provider_login')) && <p className="inline-error" role="alert">{error || localTimes(status?.error?.message ?? '')}</p>}
  </section>;
}

export default function Providers({ enabled, agents, catalog, spending, onChanged, onSetup, onClose }: {
  enabled: string[]; agents: Agent[]; catalog: ModelCatalog | null; spending: Spending | null;
  onChanged: () => Promise<unknown>; onSetup: () => void; onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [keys, setKeys] = useState<CloudKeys | null>(null);
  useEffect(() => {
    dialog.current?.showModal();
    request<CloudKeys>('/cloud-keys').then(setKeys).catch(() => undefined);
  }, []);
  const available = enabled.filter(isSubscription);
  const usedBy = (id: string) => agents.filter(a => (catalog?.preferences[a.id]?.provider ?? a.provider) === id).map(a => a.name);
  return <dialog className="providers" ref={dialog} aria-labelledby="providers-title" onClose={onClose}>
    <header><h2 id="providers-title">Providers</h2>
      <button className="quiet" onClick={() => dialog.current?.close()}>Close</button></header>
    <p>Each agent uses the model you choose for it. Arogo never switches provider by itself.</p>
    <button className="primary" onClick={onSetup}>Choose how Arogo thinks</button>
    {available.map(id => <SubscriptionCard key={id} id={id} spending={spending} users={usedBy(id)} onChanged={onChanged} />)}
    {available.length > 0 ? <p className="provider-note">Subscription use counts against your plan’s limits, shared with your other use of it. Turn off paid extra
      usage in your account settings: Arogo stops when it is reported, which can be after one reply. Connecting creates a separate
      sign-in for Arogo; the provider’s own program keeps the credentials.</p> :
      <p>Subscriptions are turned off on this computer.</p>}
    {keys && <details><summary>API keys</summary>{(Object.keys(cloudNames) as CloudId[]).map(id =>
      <KeyCard key={id} id={id} keys={keys} onKeys={async value => { setKeys(value); await onChanged(); }} />)}</details>}
  </dialog>;
}
