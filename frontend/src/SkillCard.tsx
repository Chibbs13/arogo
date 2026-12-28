import { useState } from 'react';
import type { Agent, HistoryRow, SkillAssignment, SkillRevision } from './api';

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

// Learning starts only here: one finished reply that currently passes an operator's check it left alone.
export function LearnControl({ row, agentName, sendsTo, busy, onLearn }: {
  row: HistoryRow; agentName: string; sendsTo: { id: string; name: string } | null; busy: boolean;
  onLearn: (shareWith: string | null) => void;
}) {
  const [confirming, setConfirming] = useState(false);
  const check = row.run_evidence?.verification;
  if (!check?.passed || !check.current || check.altered.length) return null;
  if (row.lesson_status) return <span className="skill-note">{row.lesson_status === 'running' ?
    'Arogo is looking for a lesson in this reply.' : 'Arogo has looked for a lesson in this reply.'}</span>;
  if (confirming && sendsTo) return <div className="learn-confirm" role="group" aria-label={`Confirm sending to ${sendsTo.name}`}>
    <p>Arogo uses {sendsTo.name}. Learning sends it {agentName}’s request, steps, errors, check output and edit excerpts from
      this reply, plus its own approved skills that apply. It counts against your {sendsTo.name} usage.</p>
    <button className="primary" disabled={busy} onClick={() => onLearn(sendsTo.id)}>Send to {sendsTo.name} and learn</button>
    <button className="quiet" onClick={() => setConfirming(false)}>Cancel</button>
  </div>;
  return <button className="read-reply" disabled={busy} title={busy ? 'Arogo is busy' : 'Ask Arogo to propose a skill from this reply'}
    onClick={() => { if (sendsTo) setConfirming(true); else onLearn(null); }}>Learn from this</button>;
}

export function skillResults(revision: SkillRevision | undefined) {
  const results = revision?.results;
  if (!results) return 'Not used yet';
  return `Loaded in ${results.loaded} recent ${results.loaded === 1 ? 'reply' : 'replies'}` +
    (results.checked ? `; ${results.passed} of ${results.checked} checks passed` : '; none checked');
}

export function SkillRevisionCard({ revision, sourceName, pending, error, onDecide }: {
  revision: SkillRevision; sourceName?: string; pending: boolean; error?: string; onDecide: Decide;
}) {
  const { draft, source, changes } = revision;
  return <section className="proposal" aria-label={`Skill proposal: ${label(draft.id, revision.revision)}`}>
    <span className="eyebrow">{revision.status === 'pending' ? 'A skill to review' :
      revision.status === 'approved' ? 'Skill approved' : 'Skill declined'}</span>
    <h3>{label(draft.id, revision.revision)}</h3>
    <p className="proposal-purpose">{draft.description}</p>
    <dl className="proposal-facts">
      <div><dt>Loads when a message has</dt><dd>{[`#${draft.id}`, ...draft.keywords].join(', ')}</dd></div>
      <div><dt>Tools</dt><dd>None. Skills cannot grant tools.</dd></div>
      {source && <div><dt>Learned from</dt><dd>{sourceName ?? source.agent_id}’s verified reply{source.request && <>: “{source.request}”</>}</dd></div>}
      {source?.other_requests !== undefined && <div><dt>Reach</dt><dd>Would have loaded on {source.would_load} of {source.other_requests} other
        recent requests to {sourceName ?? source.agent_id}</dd></div>}
    </dl>
    {changes && <details className="configuration" open><summary>Changes</summary><pre>{changes}</pre></details>}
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

// The operator assigns an approved revision directly; it replaces any other revision of that skill.
export function SkillPicker({ agent, revisions, state, onAdd }: {
  agent: Agent; revisions: SkillRevision[]; state?: { pending: boolean; error?: string };
  onAdd: (skill: string, revision: number) => void;
}) {
  const [choice, setChoice] = useState('');
  const available = revisions.filter(r => r.status === 'approved' && !agent.skills.includes(`${r.skill_id}@${r.revision}`));
  if (!available.length) return null;
  const selected = available.find(r => `${r.skill_id}@${r.revision}` === choice);
  return <div className="skill-picker">
    <select aria-label={`Approved skill for ${agent.name}`} value={choice} onChange={event => setChoice(event.target.value)}>
      <option value="">Add an approved skill</option>
      {available.map(r => <option key={`${r.skill_id}@${r.revision}`} value={`${r.skill_id}@${r.revision}`}>
        {label(r.skill_id, r.revision)}: {r.draft.description}</option>)}
    </select>
    <button className="quiet" disabled={!selected || state?.pending}
      onClick={() => { if (selected) onAdd(selected.skill_id, selected.revision); }}>{state?.pending ? 'Adding…' : 'Add skill'}</button>
    {state?.error && <span className="inline-error" role="alert">{state.error}</span>}
  </div>;
}
