import type { Proposal } from './api';
import Robot from './Robot';

export default function ProposalCard({ proposal, pending, error, onDecide, onOpen }: {
  proposal: Proposal; pending: boolean; error?: string;
  onDecide: (proposal: Proposal, approve: boolean) => void; onOpen: (id: string) => void;
}) {
  const config = proposal.config;
  return <section className="proposal" aria-label={`Agent proposal: ${config.name}`}>
    <div className="proposal-identity"><Robot id={config.id} size={48} /><div>
      <span className="eyebrow">{proposal.status === 'pending' ? 'An agent for you' :
        proposal.status === 'approved' ? 'Added to your agents' : 'Proposal declined'}</span>
      <h3>{config.name}</h3>
    </div></div>
    <p className="proposal-purpose">{config.purpose}</p>
    <dl className="proposal-facts">
      <div><dt>Model</dt><dd>{config.model}</dd></div>
      <div><dt>Tools</dt><dd>{config.allowed_tools.length ? config.allowed_tools.map(name =>
        name === 'add' ? 'Add numbers' : name).join(', ') : 'None'}</dd></div>
      {config.skills.length > 0 && <div><dt>Skills</dt><dd>{config.skills.join(', ')}</dd></div>}
    </dl>
    <details className="configuration"><summary>Full configuration</summary>
      <p>Approval adds this exact configuration. It does not grant anything else.</p>
      <pre>{JSON.stringify(config, null, 2)}</pre>
    </details>
    {error && <p className="inline-error" role="alert">{error}</p>}
    <div className="proposal-actions">
      {proposal.status === 'pending' ? <>
        <button className="primary" disabled={pending} onClick={() => onDecide(proposal, true)}>
          {pending ? 'Saving…' : `Add ${config.name}`}</button>
        <button className="quiet" disabled={pending} onClick={() => onDecide(proposal, false)}>Decline</button>
      </> : proposal.status === 'approved' ?
        <button className="primary" onClick={() => onOpen(config.id)}>Open {config.name}</button> : null}
      <span className="spending">{config.limits.max_cost_usd === 0 ? 'No paid access' :
        `Spending limit: $${config.limits.max_cost_usd}`}</span>
    </div>
  </section>;
}
