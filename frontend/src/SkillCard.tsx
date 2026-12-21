import type { SkillAssignment, SkillRevision } from './api';

type Decide = (approve: boolean) => void;
const label = (skill: string, revision: number) => `${skill} (revision ${revision})`;

function Actions({ status, pending, blocked, approveText, onDecide }: {
  status: SkillRevision['status']; pending: boolean; blocked?: boolean; approveText: string; onDecide: Decide;
}) {
  if (status !== 'pending') return null;
  return <div className="proposal-actions">
    <button className="primary" disabled={pending || blocked} onClick={() => onDecide(true)}>
      {pending ? 'Saving…' : approveText}</button>
    <button className="quiet" disabled={pending} onClick={() => onDecide(false)}>Decline</button>
  </div>;
}

export function SkillRevisionCard({ revision, pending, error, onDecide }: {
  revision: SkillRevision; pending: boolean; error?: string; onDecide: Decide;
}) {
  const draft = revision.draft;
  return <section className="proposal" aria-label={`Skill proposal: ${label(draft.id, revision.revision)}`}>
    <span className="eyebrow">{revision.status === 'pending' ? 'A skill to review' :
      revision.status === 'approved' ? 'Skill approved' : 'Skill declined'}</span>
    <h3>{label(draft.id, revision.revision)}</h3>
    <p className="proposal-purpose">{draft.description}</p>
    <dl className="proposal-facts">
      <div><dt>Loads when a message has</dt><dd>{[`#${draft.id}`, ...draft.keywords].join(', ')}</dd></div>
      <div><dt>Tools</dt><dd>None. Skills cannot grant tools.</dd></div>
    </dl>
    <details className="configuration"><summary>Instructions</summary>
      <p>Approval keeps this exact text. Any change becomes a new revision to review.</p>
      <pre>{draft.instructions}</pre>
    </details>
    {error && <p className="inline-error" role="alert">{error}</p>}
    <Actions status={revision.status} pending={pending} approveText="Approve skill" onDecide={onDecide} />
  </section>;
}

export function SkillAssignmentCard({ assignment, agentName, skillApproved, pending, error, onDecide }: {
  assignment: SkillAssignment; agentName: string; skillApproved: boolean; pending: boolean;
  error?: string; onDecide: Decide;
}) {
  const skill = label(assignment.skill_id, assignment.revision);
  return <section className="proposal" aria-label={`Skill assignment: ${skill} for ${agentName}`}>
    <span className="eyebrow">{assignment.status === 'pending' ? `A skill for ${agentName}` :
      assignment.status === 'approved' ? `${agentName} has this skill` : 'Assignment declined'}</span>
    <h3>Give {agentName} {skill}</h3>
    <p className="proposal-purpose">{agentName} keeps its current tools and limits.
      {assignment.status === 'pending' && !skillApproved && ' Approve the skill above first.'}</p>
    {error && <p className="inline-error" role="alert">{error}</p>}
    <Actions status={assignment.status} pending={pending} blocked={!skillApproved}
      approveText="Approve assignment" onDecide={onDecide} />
  </section>;
}
