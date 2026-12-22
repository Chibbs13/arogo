import { useEffect, useState } from 'react';
import { errorText, request } from './api';
import type { Agent, HistoryRow, LocalModel, ModelCatalog, ModelPreference, Spending, ToolReceipt } from './api';

const label = (value: string) => value.charAt(0).toUpperCase() + value.slice(1);
const count = (value: number | null | undefined) => value == null ? 'not reported' : value.toLocaleString();
const gigabytes = (bytes: number | null) => bytes == null ? 'unknown' : `${(bytes / 1024 ** 3).toFixed(1)} GB`;

// What the run actually did, from receipts; shown beside the answer so claims can be checked.
export function EvidenceNote({ evidence }: { evidence: HistoryRow['run_evidence'] }) {
  const check = evidence.verification;
  if (check) {
    const exit = check.return_code == null ? 'could not run' : `exit ${check.return_code}`;
    const text = !check.current ? `Files changed after the last check (${check.command}, ${exit}); not verified.` :
      check.passed ? `Checked with ${check.command}: passed.` : `Check ${check.command} failed (${exit}). Claims in this reply are not verified.`;
    return <details className={`evidence-note${check.passed && check.current ? ' passed' : ''}`}><summary>{text}</summary>
      <pre>{check.output}</pre></details>;
  }
  if (evidence.changed_files && !evidence.executed_after_change)
    return <p className="evidence-note">Changed files were not run or tested in this reply.</p>;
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
  useEffect(() => {
    let current = true;
    const load = () => request<{ selection: HistoryRow['run_selection']; tool_receipts: ToolReceipt[] }>(`/runs/${runId}`)
      .then(result => { if (current) setRun(result); }).catch(() => undefined);
    void load();
    const timer = window.setInterval(() => { void load(); setNow(Date.now()); }, 1000);
    return () => { current = false; window.clearInterval(timer); };
  }, [runId]);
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
      <dt>Model requests</dt><dd>{usage.calls}</dd>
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

export function ModelControl({ agent, catalog, spending, onSaved }: {
  agent: Agent; catalog: ModelCatalog | null; spending: Spending | null; onSaved: () => Promise<unknown>;
}) {
  const [state, setState] = useState<{ pending: boolean; error?: string }>({ pending: false });
  const preference: ModelPreference = catalog?.preferences[agent.id] ?? { mode: 'profile', model: null };
  const choices = (catalog?.models ?? []).filter(m => m.provider === agent.provider && m.available &&
    (!agent.allowed_models.length || agent.allowed_models.includes(m.model)));
  const grant = spending?.authorizations[agent.id];
  const cloudChoices = (catalog?.models ?? []).filter(m => m.available && grant?.active &&
    grant.provider === m.provider && grant.model === m.model && grant.profile_digest === spending?.profiles[agent.id]);
  const value = preference.mode === 'model' ? preference.provider ? `cloud:${preference.provider}/${preference.model}` : `model:${preference.model}` : preference.mode;
  async function save(choice: string) {
    const body = choice.startsWith('cloud:') ? { mode: 'model', provider: choice.slice(6).split('/')[0], model: choice.slice(choice.indexOf('/') + 1) } : choice.startsWith('model:') ? { mode: 'model', model: choice.slice(6) } : { mode: choice };
    setState({ pending: true });
    try {
      await request(`/agents/${encodeURIComponent(agent.id)}/model`, body);
      await onSaved();
      setState({ pending: false });
    } catch (error) { setState({ pending: false, error: errorText(error) }); }
  }
  return <>
    <label className="sr-only" htmlFor={`model-${agent.id}`}>Model for {agent.name}</label>
    <select id={`model-${agent.id}`} value={value} disabled={state.pending || !catalog}
      onChange={event => { void save(event.target.value); }}>
      <option value="profile">Profile model ({agent.model})</option>
      <option value="auto">Automatic (local)</option>
      {choices.map(m => <option key={m.model} value={`model:${m.model}`}>Always {m.model}</option>)}
      {cloudChoices.map(m => <option key={`${m.provider}/${m.model}`} value={`cloud:${m.provider}/${m.model}`}>{m.provider} / {m.model} (paid)</option>)}
      {preference.provider && !cloudChoices.some(m => m.provider === preference.provider && m.model === preference.model) && <option value={value}>Selected cloud model (authorization unavailable)</option>}
    </select>
    {state.error && <span className="inline-error" role="alert">{state.error}</span>}
  </>;
}

export function LocalModels({ catalog }: { catalog: ModelCatalog | null }) {
  if (!catalog) return null;
  const local = catalog.models.filter(m => !['openai', 'anthropic'].includes(m.provider));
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
