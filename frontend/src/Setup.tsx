import { useCallback, useEffect, useState } from 'react';
import { errorText, request } from './api';
import type { Agent, CloudId, CloudKeys, LocalSetup, ModelCatalog, Spending, SubscriptionId } from './api';
import { SubscriptionModel } from './ModelDetails';
import { cloudNames, isCloud, isSubscription, KeyCard, services, SubscriptionCard } from './Providers';
import Robot from './Robot';
import usePolling from './usePolling';

const size = (bytes: number) => `${(bytes / 1e9).toFixed(1)} GB`;
const path = (agent: Agent) => `/agents/${encodeURIComponent(agent.id)}`;
type Step = { agent: Agent; onDone: () => Promise<unknown> };

function useAction() {
  const [state, setState] = useState<{ pending: boolean; error?: string }>({ pending: false });
  const run = useCallback(async (action: () => Promise<unknown>) => {
    setState({ pending: true });
    try { await action(); setState({ pending: false }); }
    catch (error) { setState({ pending: false, error: errorText(error) }); }
  }, []);
  return [state, run] as const;
}

function Local({ agent, onDone }: Step) {
  const [found, setFound] = useState<LocalSetup | null>(null);
  const [model, setModel] = useState('');
  const [agreed, setAgreed] = useState(false);
  const [action, run] = useAction();
  const load = useCallback(() => request<LocalSetup>('/local-setup').then(setFound), []);
  useEffect(() => { void run(load); }, [load, run]);
  const active = found?.download?.state === 'downloading' ? found.download : null;
  usePolling(Boolean(active), load);
  if (!found) return action.error ? <p className="inline-error" role="alert">{action.error}</p> : <p role="status">Looking for local models…</p>;
  if (!found.running) return <>
    <p>Local models run in Ollama, a free program. Arogo did not find it on this computer.</p>
    <ol><li><a href="https://ollama.com/download/windows" target="_blank" rel="noreferrer">Download Ollama</a> and install it.</li>
      <li>Open Ollama, then come back here.</li></ol>
    <button className="primary" disabled={action.pending} onClick={() => { void run(load); }}>Check again</button>
  </>;
  const { recommended, download } = found;
  const chosen = model || (recommended.installed ? recommended.model : found.models[0]?.model ?? '');
  const offer = <>
    <p><strong>{recommended.model}</strong> is the model Arogo was tested with. It is a {size(recommended.size_bytes)} download.</p>
    <p className="provider-note">Tested on a computer with a 12 GB graphics card and 32 GB of memory
      {found.memory_bytes ? `; this one has ${Math.round(found.memory_bytes / 1024 ** 3)} GB of memory` : ''}. It may be slow on a basic laptop.</p>
    {active ? <>
      <progress max={recommended.size_bytes} value={active.completed} aria-label="Download progress" />
      <p role="status">{size(active.completed)} of {size(recommended.size_bytes)}</p>
      <button className="quiet" onClick={() => { void run(() => request<LocalSetup>('/local-setup/download', undefined, 'DELETE').then(setFound)); }}>Stop download</button>
    </> : <>
      {download?.error && <p className="inline-error" role="alert">{download.error}</p>}
      <label className="consent"><input type="checkbox" checked={agreed} onChange={event => setAgreed(event.target.checked)} />
        Download {size(recommended.size_bytes)} to this computer.</label>
      <button className="primary" disabled={!agreed || action.pending} onClick={() => { void run(() => request<LocalSetup>('/local-setup/download',
        { model: recommended.model, size_bytes: recommended.size_bytes, approve: true }).then(setFound)); }}>Download</button></>}
  </>;
  return <>
    {found.models.length > 0 ? <>
      <label>Model on this computer<select value={chosen} onChange={event => setModel(event.target.value)}>
        {found.models.map(m => <option key={m.model} value={m.model}>{m.model} ({size(m.size_bytes)})</option>)}</select></label>
      <button className="primary" disabled={action.pending} onClick={() => { void run(async () => {
        await request(`${path(agent)}/local-model`, { model: chosen }); await onDone(); }); }}>
        {action.pending ? 'Checking the model…' : `Use this model for ${agent.name}`}</button>
      {!recommended.installed && <details><summary>Get the recommended model</summary>{offer}</details>}
    </> : offer}
    {action.error && <p className="inline-error" role="alert">{action.error}</p>}
  </>;
}

function Subscription({ agent, id, catalog, spending, onChanged, onDone }: Step & {
  id: SubscriptionId; catalog: ModelCatalog | null; spending: Spending | null; onChanged: () => Promise<unknown>;
}) {
  return <>
    <SubscriptionCard id={id} spending={spending} users={[]} onChanged={onChanged} />
    {catalog?.models.some(m => m.provider === id && m.available) &&
      <SubscriptionModel agent={agent} id={id} catalog={catalog} spending={spending} suggest onSaved={onDone} />}
  </>;
}

// The most one request can cost: Arogo sets this aside before sending and settles the real cost afterwards.
function reserve(offer: Spending['models'][number], agent: Agent) {
  const { output, ...input } = offer.rates_usd_per_million;
  return (offer.input_bound * Math.max(...Object.values(input).map(Number)) +
    Math.min(agent.limits.max_output_tokens, offer.max_output_tokens) * Number(output)) / 1e6;
}
const cents = (usd: number) => (Math.ceil(usd * 100) / 100).toFixed(2);

function Cloud({ agent, used, spending, onChanged, onDone }: Step & { used?: string; spending: Spending | null; onChanged: () => Promise<unknown> }) {
  const [provider, setProvider] = useState<CloudId>(isCloud(used) ? used : 'openai');
  const [keys, setKeys] = useState<CloudKeys | null>(null);
  const [model, setModel] = useState('');
  // Limits approved before are shown again; the first ones are always the operator's own.
  const [total, setTotal] = useState(Number(spending?.limit_usd) ? String(spending?.limit_usd) : '');
  const [each, setEach] = useState(Number(agent.limits.max_cost_usd) ? String(agent.limits.max_cost_usd) : '');
  const [consent, setConsent] = useState<string | null>(null);
  const [action, run] = useAction();
  useEffect(() => { void run(() => request<CloudKeys>('/cloud-keys').then(setKeys)); }, [run]);
  const offers = spending?.models.filter(m => m.provider === provider && m.current) ?? [];
  const offer = offers.find(m => m.model === model) ?? offers[0];
  const least = offer ? reserve(offer, agent) : 0;
  const digest = spending?.profiles[agent.id];
  const scope = JSON.stringify([provider, offer?.digest, digest, total, each]);
  const valid = Number(each) >= least && Number(total) >= Number(each);
  async function use() {
    if (!offer || !spending) return;
    if (Number(spending.limit_usd) !== Number(total))
      await request('/spending/budget', { limit_usd: total, expected_revision: spending.revision, approve: true });
    await request(`${path(agent)}/cloud-authorization`, { provider, model: offer.model, run_limit_usd: each,
      profile_digest: digest, offer_digest: offer.digest, approve: true, share_context: true });
    await request(`${path(agent)}/model`, { mode: 'model', provider, model: offer.model });
    await onDone();
  }
  return <>
    <label>Provider<select value={provider} onChange={event => { setProvider(event.target.value as CloudId); setModel(''); }}>
      {(Object.keys(cloudNames) as CloudId[]).map(id => <option key={id} value={id}>{cloudNames[id]}</option>)}</select></label>
    {keys && <KeyCard key={provider} id={provider} keys={keys} onKeys={async value => { setKeys(value); await onChanged(); }} />}
    {keys?.providers[provider] && offer && <>
      <label>Model<select value={offer.model} onChange={event => setModel(event.target.value)}>
        {offers.map(m => <option key={m.model} value={m.model}>
          {m.model} (${m.rates_usd_per_million.input} in, ${m.rates_usd_per_million.output} out per million tokens)</option>)}</select></label>
      <label>Most to spend in total, for all agents (USD)<input inputMode="decimal" value={total} placeholder="0.00" onChange={event => setTotal(event.target.value)} /></label>
      <label>Most for one reply (USD)<input inputMode="decimal" value={each} placeholder="0.00" onChange={event => setEach(event.target.value)} /></label>
      <p className="provider-note">One reply needs at least ${cents(least)}. Arogo sets that aside before sending, then counts the real cost, which is
        usually much lower. Already counted: ${cents(Number(spending?.spent_usd) + Number(spending?.held_usd))}.</p>
      <label className="consent"><input type="checkbox" checked={consent === scope} onChange={event => setConsent(event.target.checked ? scope : null)} />
        Send {agent.name}’s conversation, instructions, skills and tool results to {cloudNames[provider]}, and spend up to these limits.</label>
      <button className="primary" disabled={!valid || consent !== scope || action.pending} onClick={() => { void run(use); }}>
        {action.pending ? 'Saving…' : `Use ${offer.model} for ${agent.name}`}</button>
    </>}
    {action.error && <p className="inline-error" role="alert">{action.error}</p>}
  </>;
}

// First run, and later changes: one question, then only the steps the answer needs.
export default function Setup({ agent, used, enabled, catalog, spending, onChanged, onDone, onCancel }: {
  agent: Agent; used?: string; enabled: string[]; catalog: ModelCatalog | null; spending: Spending | null;
  onChanged: () => Promise<unknown>; onDone: () => Promise<unknown>; onCancel?: () => void;
}) {
  const [choice, setChoice] = useState<SubscriptionId | 'local' | 'cloud' | null>(isSubscription(used) ? used : isCloud(used) ? 'cloud' : null);
  const choices = [
    { id: 'local' as const, title: 'On this computer', text: 'Private and free. Best with a strong graphics card.' },
    ...enabled.filter(isSubscription).map(id => ({ id, title: `My ${services[id].name} plan`,
      text: 'Uses a plan you already pay for. Works on any computer.' })),
    { id: 'cloud' as const, title: 'An API key', text: 'Pay only for what you use, up to a limit you set. Works on any computer.' },
  ];
  const step = { agent, onDone };
  return <section className="setup" aria-label={`Set up ${agent.name}`}>
    <Robot id={agent.id} size={84} />
    <h2>How should {agent.name} think?</h2>
    {!choice ? <>
      <p className="setup-lead">Choose where the AI runs. You can change this at any time.</p>
      <div className="setup-choices">{choices.map(({ id, title, text }) =>
        <button key={id} onClick={() => setChoice(id)}><strong>{title}</strong><span>{text}</span></button>)}</div>
      {onCancel && <button className="quiet" onClick={onCancel}>Keep things as they are</button>}
    </> : <>
      <div className="setup-step"><h3>{choices.find(c => c.id === choice)?.title}</h3>
        {choice === 'local' ? <Local {...step} /> : choice === 'cloud' ? <Cloud {...step} used={used} spending={spending} onChanged={onChanged} /> :
          <Subscription {...step} id={choice} catalog={catalog} spending={spending} onChanged={onChanged} />}</div>
      <button className="quiet" onClick={() => setChoice(null)}>Back</button>
    </>}
    <p className="provider-note">Nothing is sent, downloaded or paid for until you say so.</p>
  </section>;
}
