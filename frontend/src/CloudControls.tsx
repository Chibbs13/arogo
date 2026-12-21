import { useRef, useState } from 'react';
import { errorText, request } from './api';
import type { Agent, Spending } from './api';

export default function CloudControls({ agent, spending, onSaved }: {
  agent: Agent; spending: Spending | null; onSaved: () => Promise<unknown>;
}) {
  const [budget, setBudget] = useState('0');
  const [runLimit, setRunLimit] = useState('0');
  const [choice, setChoice] = useState('');
  const [consent, setConsent] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const locked = useRef(false);
  const offer = spending?.models.find(m => `${m.provider}/${m.model}` === choice);
  const scope = JSON.stringify([spending?.profiles[agent.id], offer?.digest, runLimit]);
  const grant = spending?.authorizations[agent.id];
  async function act(path: string, body?: unknown, method?: 'DELETE') {
    if (locked.current) return;
    locked.current = true; setPending(true); setError('');
    try { await request(path, body, method); await onSaved(); setConsent(null); }
    catch (error) { setError(errorText(error)); }
    finally { locked.current = false; setPending(false); }
  }
  return <details className="cloud-controls"><summary>Cloud inference (optional)</summary>
    {!spending ? <p>Spending policy is unavailable. Cloud inference stays disabled.</p> : <>
      <p>Local inference is the default. Cloud use sends this agent’s conversation context, instructions,
        assigned skills and tool results to the selected provider, including future messages until revoked.</p>
      <p>Cumulative budget ${spending.limit_usd} · spent ${spending.spent_usd} · held ${spending.held_usd} · available ${spending.available_usd}.</p>
      {spending.suspended && <p role="alert">Cloud spending is suspended after a provider exceeded approved bounds. Inspect the ledger.</p>}
      {spending.configuration_error && <p role="alert">{spending.configuration_error.message}</p>}
      <fieldset disabled={pending}><legend>Application budget</legend>
        <label>Cumulative budget (USD)<input inputMode="decimal" value={budget} onChange={e => setBudget(e.target.value)} /></label>
        <button type="button" onClick={() => { void act('/spending/budget', { limit_usd: budget, expected_revision: spending.revision, approve: true }); }}>Approve cumulative budget</button>
      </fieldset>
      <p>Held amounts may have been billed. Cancellation, failures and restarts do not release uncertain spending.</p>
      {grant?.active ? <p>Authorized: {grant.provider} / {grant.model}, up to ${agent.limits.max_cost_usd} per run.
        {grant.profile_digest !== spending.profiles[agent.id] && ' Configuration changed; renewed approval is required.'}
        <button type="button" disabled={pending} onClick={() => { void act(`/agents/${encodeURIComponent(agent.id)}/cloud-authorization`, undefined, 'DELETE'); }}>Revoke cloud authorization</button></p> : <p>No cloud authorization for {agent.name}.</p>}
      {!spending.models.length ? <p>No cloud adapters are configured. API keys alone cannot enable spending.</p> : <fieldset disabled={pending}>
        <legend>Authorize {agent.name}</legend>
        <label htmlFor={`cloud-model-${agent.id}`}>Cloud model</label><select id={`cloud-model-${agent.id}`} value={choice} onChange={e => { setChoice(e.target.value); setConsent(null); }}>
          <option value="">Choose a provider and model</option>
          {spending.models.map(m => <option key={`${m.provider}/${m.model}`} value={`${m.provider}/${m.model}`} disabled={!m.current}>{m.provider} / {m.model}{!m.current && ' (prices expired)'}</option>)}
        </select>
        {offer && <>
          <p>Price ceilings in USD per million tokens: {Object.entries(offer.rates_usd_per_million).map(([key, value]) => `${key.replaceAll('_', ' ')} $${value}`).join('; ')}.
            {' '}Revision {offer.price_revision}; expires {offer.valid_until}.</p>
          <p>Each request reserves the full {offer.input_bound.toLocaleString()} token context at the highest input rate plus its output cap. Actual usage is settled afterward.</p>
          <details><summary>Review exact agent configuration</summary><pre>{JSON.stringify(agent, null, 2)}</pre></details>
        </>}
        <label>Run limit (USD)<input inputMode="decimal" value={runLimit} onChange={e => { setRunLimit(e.target.value); setConsent(null); }} /></label>
        <label className="cloud-consent"><input type="checkbox" checked={consent === scope} onChange={e => setConsent(e.target.checked ? scope : null)} />I authorize sharing this agent’s context, skills and tool results with this provider, and spending up to this run limit within the cumulative budget.</label>
        <button type="button" disabled={!offer || !spending.profiles[agent.id] || consent !== scope} onClick={() => {
          if (!offer) return;
          void act(`/agents/${encodeURIComponent(agent.id)}/cloud-authorization`, {
            provider: offer.provider, model: offer.model, run_limit_usd: runLimit,
            profile_digest: spending.profiles[agent.id], offer_digest: offer.digest, approve: true, share_context: true,
          });
        }}>Authorize cloud use</button>
      </fieldset>}
      <p>Authorization does not change the selected model. Choose an authorized model under Model to use it. Automatic selection stays local.</p>
    </>}
    {error && <p className="inline-error" role="alert">{error}</p>}
  </details>;
}
