import { useState } from 'react';
import type { Proposal, Spending } from './api';
import { isCloud, isOutside, isSubscription, providerName } from './Providers';
import Robot from './Robot';

export interface Consent { run_limit_usd?: string }

export default function ProposalCard({ proposal, spending, pending, error, onDecide, onOpen }: {
  proposal: Proposal; spending: Spending | null; pending: boolean; error?: string;
  onDecide: (proposal: Proposal, approve: boolean, consent?: Consent) => void; onOpen: (id: string) => void;
}) {
  const config = proposal.config;
  const [agreed, setAgreed] = useState(false);
  const [limit, setLimit] = useState('');
  const outside = isOutside(config.provider);
  const paid = isCloud(config.provider);
  const name = providerName(config.provider);
  return <section className="proposal" aria-label={`Agent proposal: ${config.name}`}>
    <div className="proposal-identity"><Robot id={config.id} size={48} /><div>
      <span className="eyebrow">{proposal.status === 'pending' ? 'An agent for you' :
        proposal.status === 'approved' ? 'Added to your agents' : 'Proposal declined'}</span>
      <h3>{config.name}</h3>
    </div></div>
    <p className="proposal-purpose">{config.purpose}</p>
    <dl className="proposal-facts">
      <div><dt>Model</dt><dd>{config.model}</dd></div>
      <div><dt>Runs on</dt><dd>{isSubscription(config.provider) ? `Your ${name} plan` : paid ? `${name}, paid by you` : 'This computer'}</dd></div>
      <div><dt>Tools</dt><dd>{config.allowed_tools.length ? config.allowed_tools.map(name =>
        name === 'add' ? 'Add numbers' : name).join(', ') : 'None'}</dd></div>
      {config.skills.length > 0 && <div><dt>Skills</dt><dd>{config.skills.join(', ')}</dd></div>}
    </dl>
    <details className="configuration"><summary>Full configuration</summary>
      <p>Approval adds this exact configuration. It does not grant anything else.</p>
      <pre>{JSON.stringify(config, null, 2)}</pre>
    </details>
    {outside && proposal.status === 'pending' && <div className="proposal-consent">
      {paid && <label>Most for one reply (USD)<input inputMode="decimal" value={limit} placeholder="0.00" onChange={event => { setLimit(event.target.value); setAgreed(false); }} />
        <small>Within your total limit of ${spending?.limit_usd ?? 0}.</small></label>}
      <label className="consent"><input type="checkbox" checked={agreed} disabled={paid && !(Number(limit) > 0)} onChange={event => setAgreed(event.target.checked)} />
        Send {config.name}’s conversation, instructions, skills and tool results to {name}{paid ? ', and spend up to this limit' : ', using my plan’s allowance'}.</label>
      {!agreed && <p className="provider-note">Without this, {config.name} is added but cannot reply until you allow it.</p>}
    </div>}
    {error && <p className="inline-error" role="alert">{error}</p>}
    <div className="proposal-actions">
      {proposal.status === 'pending' ? <>
        <button className="primary" disabled={pending} onClick={() => onDecide(proposal, true, outside && agreed ? paid ? { run_limit_usd: limit } : {} : undefined)}>
          {pending ? 'Saving…' : `Add ${config.name}`}</button>
        <button className="quiet" disabled={pending} onClick={() => onDecide(proposal, false)}>Decline</button>
      </> : proposal.status === 'approved' ?
        <button className="primary" onClick={() => onOpen(config.id)}>Open {config.name}</button> : null}
      {!paid && <span className="spending">{config.limits.max_cost_usd === 0 ? 'No paid access' :
        `Spending limit: $${config.limits.max_cost_usd}`}</span>}
    </div>
  </section>;
}
