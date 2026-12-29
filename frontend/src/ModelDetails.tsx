import { useCallback, useEffect, useState } from 'react';
import { errorText, request } from './api';
import type { Agent, HistoryRow, LocalModel, ModelCatalog, ModelPreference, Spending, SubscriptionId, SubscriptionStatus, ToolReceipt } from './api';
import { isCloud, isOutside, isSubscription, providerName, services } from './Providers';
import usePolling from './usePolling';

const label = (value: string) => value.charAt(0).toUpperCase() + value.slice(1);
const count = (value: number | null | undefined) => value == null ? 'not reported' : value.toLocaleString();
const gigabytes = (bytes: number | null) => bytes == null ? 'unknown' : `${(bytes / 1024 ** 3).toFixed(1)} GB`;

// What the run actually did, from receipts; shown beside the answer so claims can be checked.
export function EvidenceNote({ evidence }: { evidence: HistoryRow['run_evidence'] }) {
  const check = evidence.verification;
  if (check) {
    const failed = check.return_code == null ? 'could not run' : `failed (exit ${check.return_code})`;
    const text = {
      passed: `Checked with ${check.command}: passed.`,
      failed: `Check ${check.command} ${failed}. Claims in this reply are not verified.`,
      not_run: `Check ${check.command} ${failed}. Claims in this reply are not verified.`,
      outdated: `Files changed after the last check (${check.command}, ${check.passed ? 'passed' : failed}); not verified.`,
      unchecked: `Check ${check.command} passed in ${check.workspace}, but files also changed where it did not look: ${check.unchecked.join(', ')}. Not verified.`,
      outside: `Check ${check.command} passed, but files changed outside the workspace this task named: ${evidence.outside.join(', ')}. Not verified for this task.`,
      altered: `Check ${check.command} passed, but its own tests or setup changed: ${check.altered.join(', ')}. Not independently verified.`,
    }[check.verdict];
    return <details className={`evidence-note${check.verdict === 'passed' ? ' passed' : ''}`}><summary>{text}</summary>
      <pre>{check.output}</pre></details>;
  }
  if (evidence.changed_workspaces.length)
    return <p className="evidence-note">Files changed, but no check ran on them. Claims in this reply are not verified.</p>;
  return null;
}

function target(receipt: ToolReceipt) {
  try {
    const args = JSON.parse(receipt.arguments ?? '{}') as Record<string, unknown>;
    const value = args.program ?? args.path ?? args.query ?? args.url;
    return typeof value === 'string' ? value : '';
  } catch { return ''; }
}

// A receipt's "succeeded" means the call completed; an execution reports its own outcome.
function stepState(step: ToolReceipt) {
  if (step.status === 'running') return 'Running';
  if (step.tool !== 'execution_run' || step.status !== 'succeeded') return step.status;
  try {
    const data = (JSON.parse(step.result ?? '') as { data?: { status?: string } }).data;
    return data?.status === 'succeeded' ? 'Passed' : 'Failed';
  } catch { return 'Failed'; }
}

// Live steps of a running reply, straight from its tool receipts; nothing is inferred.
export function RunProgress({ runId, name }: { runId: string; name: string }) {
  const [run, setRun] = useState<{ selection: HistoryRow['run_selection']; tool_receipts: ToolReceipt[] } | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const load = useCallback(() => request<{ selection: HistoryRow['run_selection']; tool_receipts: ToolReceipt[] }>(`/runs/${runId}`)
    .then(setRun).catch(() => undefined).finally(() => setNow(Date.now())), [runId]);
  useEffect(() => { void load(); }, [load]);
  usePolling(true, load);
  const steps = run?.tool_receipts ?? [];
  return <div className="run-progress" role="status" aria-label={`${name} progress`}>
    <p>{name} is working{run?.selection ? ` with ${run.selection.model}` : ''}<span className="working-dots" aria-hidden="true">…</span></p>
    {steps.length > 0 && <ol>{steps.map(step => {
      const end = step.finished_at ? Date.parse(step.finished_at) : now;
      const time = step.dispatched_at ? `${Math.max(0, (end - Date.parse(step.dispatched_at)) / 1000).toFixed(1)} s` : '';
      const label = step.call_id.startsWith('verify-') ? 'Operator check' : step.tool;
      const state = stepState(step);
      return <li key={step.id} className={`step status-${state === 'Failed' ? 'failed' : step.status}`}>
        <span className="step-state">{state}</span>
        <span className="step-name">{label}</span><code>{target(step)}</code><span className="step-time">{time}</span></li>;
    })}</ol>}
  </div>;
}

// Measured values come from the provider or a clock; the preflight figure is a conservative estimate.
export function RunDetails({ row }: { row: HistoryRow }) {
  const [receipts, setReceipts] = useState<ToolReceipt[] | null>(null);
  const [error, setError] = useState('');
  async function loadReceipts() {
    if (receipts) return;
    try { setReceipts((await request<{ tool_receipts: ToolReceipt[] }>(`/runs/${row.run_id}`)).tool_receipts); setError(''); }
    catch (error) { setError(errorText(error)); }
  }
  const selection = row.run_selection;
  const usage = row.run_usage;
  if (!selection) return null;
  const seconds = usage.duration_ms == null ? null : (usage.duration_ms / 1000).toFixed(1);
  return <details className="run-details" onToggle={event => { if (event.currentTarget.open) void loadReceipts(); }}><summary>
    {selection.model} · {label(selection.difficulty)}{seconds && ` · ${seconds} s`}
    {selection.escalations.length > 0 && ' · escalated'}</summary>
    <dl>
      <dt>Why this model</dt><dd>{selection.reason}</dd>
      <dt>Difficulty signals</dt><dd>{selection.signals.join(', ') || 'none'}</dd>
      {selection.escalations.map(e => <div key={`${e.from}-${e.to}`}><dt>Escalation</dt>
        <dd>{e.from} → {e.to}: {e.cause}</dd></div>)}
      <dt>Model requests</dt><dd>{usage.unknown_usage > 0 ?
        `${usage.calls + usage.unknown_usage} attempted, ${usage.unknown_usage} with unknown usage` : usage.calls}</dd>
      <dt>Tokens (measured)</dt><dd>{count(usage.input_tokens)} in, {count(usage.output_tokens)} out</dd>
      <dt>Input estimate (preflight bound)</dt><dd>{count(usage.estimated_input_tokens)}</dd>
      <dt>Inference time (measured)</dt><dd>{seconds ? `${seconds} s` : 'not recorded'}</dd>
      {(usage.cost_usd !== 0 || usage.held_usd !== 0) && <><dt>Cloud spending</dt><dd>${usage.cost_usd} metered; ${usage.held_usd} held (may be billed)</dd></>}
    </dl>
    {receipts && receipts.length > 0 && <ul className="tool-receipts">{receipts.map(r => <li key={r.id}>
      <details><summary>{r.tool}: {r.status}</summary><p>Version {r.version ?? 'legacy'} · Effects: {r.effects}</p><pre>{r.arguments}</pre><pre>{r.resources}</pre><pre>{r.result}</pre></details>
    </li>)}</ul>}{error && <p role="alert">{error}</p>}
  </details>;
}

// One subscription model for one agent. Consent covers this exact configuration and model.
export function SubscriptionModel({ agent, id, catalog, spending, onSaved, onConnect, suggest = false }: {
  agent: Agent; id: SubscriptionId; catalog: ModelCatalog | null; spending: Spending | null;
  onSaved: () => Promise<unknown>; onConnect?: () => void; suggest?: boolean;
}) {
  const { name } = services[id];
  const preference = catalog?.preferences[agent.id];
  const active = preference?.provider === id ? preference.model ?? '' : !preference?.provider && agent.provider === id ? agent.model : '';
  const models = (catalog?.models ?? []).filter(m => m.provider === id && m.available);
  const [status, setStatus] = useState<SubscriptionStatus | null>(null);
  const [picked, setModel] = useState(active);
  const model = picked || (suggest ? models[0]?.model ?? '' : '');
  const [consent, setConsent] = useState<string | null>(null);
  const [state, setState] = useState<{ pending: boolean; error?: string }>({ pending: false });
  const digest = spending?.profiles[agent.id];
  const grant = spending?.authorizations[agent.id];
  const approved = Boolean(grant?.active && grant.provider === id && grant.model === model && grant.profile_digest === digest);
  const inUse = Boolean(model) && active === model && approved;
  useEffect(() => {
    if (inUse) return;  // The check starts the provider's program, so run it only while choosing.
    let current = true;
    request<SubscriptionStatus>(`/subscriptions/${id}`).then(value => { if (current) setStatus(value); })
      .catch(error => { if (current) setState({ pending: false, error: errorText(error) }); });
    return () => { current = false; };
  }, [id, catalog, inUse]);
  const scope = `${digest}/${model}`;
  async function use() {
    setState({ pending: true });
    try {
      const path = `/agents/${encodeURIComponent(agent.id)}`;
      if (!approved) await request(`${path}/subscription-authorization`, {
        provider: id, model, profile_digest: digest, approve: true, share_context: true });
      await request(`${path}/model`, { mode: 'model', provider: id, model });
      await onSaved(); setConsent(null); setState({ pending: false });
    } catch (error) { setState({ pending: false, error: errorText(error) }); }
  }
  if (!inUse && status && !status.account?.connected) return <p className="provider-notice">{name} is not connected.{' '}
    {onConnect && <button type="button" onClick={onConnect}>Open Providers</button>}</p>;
  return <div className="subscription-model">
    <label className="sr-only" htmlFor={`subscription-model-${agent.id}`}>{name} model for {agent.name}</label>
    <select id={`subscription-model-${agent.id}`} value={model} disabled={state.pending}
      onChange={event => { setModel(event.target.value); setConsent(null); }}>
      <option value="">Choose a {name} model</option>
      {models.map(m => <option key={m.model} value={m.model}>{m.model}</option>)}
    </select>
    {inUse ? <p className="provider-notice" role="status">{agent.name} uses {name} / {model}.</p> : model && digest && <>
      {active === model && <p className="provider-notice" role="alert">{grant ? `${agent.name} changed since you approved this. Approve again to keep using ${name}.` :
        `${agent.name} cannot reply until you approve this.`}</p>}
      {!approved && <label className="cloud-consent"><input type="checkbox" checked={consent === scope} onChange={event => setConsent(event.target.checked ? scope : null)} />
        Send {agent.name}’s conversation, instructions, skills and tool results to {name}, using my plan’s allowance.</label>}
      <button type="button" className="primary" disabled={state.pending || (!approved && consent !== scope)} onClick={() => { void use(); }}>
        {state.pending ? 'Saving…' : `Use ${model} for ${agent.name}`}</button></>}
    {state.error && <span className="inline-error" role="alert">{state.error}</span>}
  </div>;
}

export function ModelControl({ agent, catalog, spending, subscriptions, onSaved, onConnect, onSetup }: {
  agent: Agent; catalog: ModelCatalog | null; spending: Spending | null; subscriptions: string[];
  onSaved: () => Promise<unknown>; onConnect: () => void; onSetup: () => void;
}) {
  const current = catalog?.preferences[agent.id]?.provider ?? agent.provider;
  const saved = isSubscription(current) ? current : 'local';
  const [chosen, setChosen] = useState<SubscriptionId | 'local' | null>(null);
  const provider = chosen ?? saved;
  const offered = subscriptions.filter(isSubscription);
  if (isSubscription(current) && !offered.includes(current)) offered.push(current);
  return <>
    {offered.length > 0 && <><label className="sr-only" htmlFor={`provider-${agent.id}`}>Provider for {agent.name}</label>
      <select id={`provider-${agent.id}`} value={provider} disabled={!catalog}
        onChange={event => setChosen(event.target.value as SubscriptionId | 'local')}>
        <option value="local">Local</option>
        {offered.map(id => <option key={id} value={id}>{services[id].name} subscription</option>)}
      </select></>}
    {provider === 'local' ? <LocalModelControl agent={agent} catalog={catalog} spending={spending}
      onSaved={async () => { await onSaved(); setChosen(null); }} /> :
      <SubscriptionModel key={provider} agent={agent} id={provider} catalog={catalog} spending={spending}
        onSaved={async () => { await onSaved(); setChosen(null); }} onConnect={onConnect} />}
    <p className="provider-notice"><button type="button" onClick={onSetup}>Guided setup</button></p>
  </>;
}

function LocalModelControl({ agent, catalog, spending, onSaved }: {
  agent: Agent; catalog: ModelCatalog | null; spending: Spending | null; onSaved: () => Promise<unknown>;
}) {
  const [state, setState] = useState<{ pending: boolean; error?: string }>({ pending: false });
  const preference: ModelPreference = catalog?.preferences[agent.id] ?? { mode: 'profile', model: null };
  // This profile names no local model, so choosing one changes the profile itself.
  const elsewhere = agent.provider === 'none' || isOutside(agent.provider);
  const choices = elsewhere ? [] : (catalog?.models ?? []).filter(m => m.provider === agent.provider && m.available &&
    (!agent.allowed_models.length || agent.allowed_models.includes(m.model)));
  const grant = spending?.authorizations[agent.id];
  const localChoices = elsewhere ? (catalog?.models ?? []).filter(m => m.provider === 'ollama' && m.available) : [];
  const cloudChoices = (catalog?.models ?? []).filter(m => m.available && grant?.active &&
    grant.provider === m.provider && grant.model === m.model && grant.profile_digest === spending?.profiles[agent.id]);
  // While a subscription is still in use, nothing local is selected until the operator picks it.
  const leaving = isSubscription(preference.provider ?? agent.provider);
  const value = leaving ? '' : preference.mode === 'model' ? preference.provider ? `cloud:${preference.provider}/${preference.model}` : `model:${preference.model}` : preference.mode;
  async function save(choice: string) {
    const local = choice.startsWith('local:');
    const body = local ? { model: choice.slice(6) } : choice.startsWith('cloud:') ? { mode: 'model', provider: choice.slice(6).split('/')[0], model: choice.slice(choice.indexOf('/') + 1) } : choice.startsWith('model:') ? { mode: 'model', model: choice.slice(6) } : { mode: choice };
    setState({ pending: true });
    try {
      await request(`/agents/${encodeURIComponent(agent.id)}/${local ? 'local-model' : 'model'}`, body);
      await onSaved();
      setState({ pending: false });
    } catch (error) { setState({ pending: false, error: errorText(error) }); }
  }
  return <>
    <label className="sr-only" htmlFor={`model-${agent.id}`}>Model for {agent.name}</label>
    <select id={`model-${agent.id}`} value={value} disabled={state.pending || !catalog}
      onChange={event => { void save(event.target.value); }}>
      {leaving && <option value="" disabled>Choose a local model to switch</option>}
      {!isSubscription(agent.provider) && <option value="profile">{agent.provider === 'none' ? 'No model chosen' :
        isCloud(agent.provider) ? `${providerName(agent.provider)} / ${agent.model} (paid)` : `Profile model (${agent.model})`}</option>}
      {!elsewhere && <option value="auto">Automatic (local)</option>}
      {localChoices.map(m => <option key={m.model} value={`local:${m.model}`}>{m.model} (this computer)</option>)}
      {choices.map(m => <option key={m.model} value={`model:${m.model}`}>Always {m.model}</option>)}
      {cloudChoices.map(m => <option key={`${m.provider}/${m.model}`} value={`cloud:${m.provider}/${m.model}`}>{m.provider} / {m.model} (paid)</option>)}
      {preference.provider && !leaving && !cloudChoices.some(m => m.provider === preference.provider && m.model === preference.model) && <option value={value}>Selected cloud model (authorization unavailable)</option>}
    </select>
    {state.error && <span className="inline-error" role="alert">{state.error}</span>}
  </>;
}

export function LocalModels({ catalog }: { catalog: ModelCatalog | null }) {
  if (!catalog) return null;
  const local = catalog.models.filter(m => !['openai', 'anthropic', 'claude', 'codex'].includes(m.provider));
  return <details className="local-models"><summary>Local models ({local.filter(m => m.available).length} available)</summary>
    <ul>{local.map((m: LocalModel) => <li key={`${m.provider}/${m.model}`}>
      <strong>{m.model}</strong>{m.available ? <>
        <span>{[m.parameters, m.quantization, `${m.context_tokens.toLocaleString()} context`,
          m.tools && 'tools', m.thinking && 'reasoning'].filter(Boolean).join(' · ')}</span>
        <span>Tier {m.tier} ({m.tier_source}); memory about {gigabytes(m.memory_estimate_bytes)} (estimate)</span>
        {m.observed && <span>Observed: {m.observed.calls} requests
          {m.observed.output_tokens_per_second != null && `, ${m.observed.output_tokens_per_second} output tokens/s`}</span>}
      </> : <span>Unavailable: {m.unavailable_reason}</span>}
    </li>)}</ul>
    {catalog.memory_budget_bytes != null && <p>Memory limit {gigabytes(catalog.memory_budget_bytes)} ({catalog.memory_budget_source}).</p>}
  </details>;
}
