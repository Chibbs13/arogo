import { useId, useState } from 'react';
import type { ReactNode } from 'react';
import { ApiError, errorText } from './api';
import type { Handoff } from './api';
import { RunProgress } from './ModelDetails';
import { isSubscription, services } from './Providers';

const providerName = (id: string) => isSubscription(id) ? services[id].name : id;

// Being reviewed, or replaced by a revised task: neither can be accepted or returned again.
const isReturned = (handoff: Handoff) => handoff.review_status === 'running' || handoff.review_status === 'replaced';

function status(handoff: Handoff) {
  const run = handoff.run;
  if (handoff.status === 'pending') return 'A task to approve';
  if (handoff.status === 'declined') return 'Task declined';
  if (handoff.accepted_at) return 'Result accepted';
  if (!run || run.status === 'running') return 'Working';
  if (isReturned(handoff)) return 'Changes requested';
  if (run.status === 'succeeded') return 'Finished, waiting for you';
  return run.status === 'cancelled' ? 'Stopped' : run.error_code === 'interrupted' ? 'Interrupted' : 'Failed';
}

function checkText(handoff: Handoff) {
  const check = handoff.verification;
  const evidence = handoff.run?.evidence;
  const result = evidence?.verification;
  switch (handoff.run?.check) {
    case 'passed': return `Your check passed: ${check?.command}`;
    case 'failed': return `Your check failed: ${check?.command}. The claims below are not verified.`;
    case 'outdated': return 'Files changed after your check last ran. Not verified.';
    case 'not_run': return 'Your check did not run. Not verified.';
    case 'altered': return `Your check passed, but files that decide its result changed during this task or an attempt it revises: ${
      result?.altered.join(', ')}. Review those changes before relying on it. Not independently verified.`;
    case 'unchecked': return `Your check passed in ${result?.workspace}, but it did not look at the changes in ${result?.unchecked.join(', ')}. Not verified.`;
    case 'outside': return `Your check passed in ${result?.workspace}, but the task named ${handoff.workspace}. Not verified for this task.`;
    default: return `No check is set for ${handoff.name}. Not verified.`;
  }
}

export default function HandoffCard({ handoff, sendsTo, arogoBusy, pending, error, stopping, onStop, onAction, onOpen }: {
  handoff: Handoff; sendsTo: { id: string; name: string } | null; arogoBusy: boolean;
  pending: boolean; error?: string; stopping: boolean; onStop: () => void; onOpen: (id: string) => void;
  onAction: (action: 'decision' | 'accept' | 'changes', body: object) => Promise<boolean>;
}) {
  const [changing, setChanging] = useState(false);
  const [note, setNote] = useState('');
  const noteId = useId();  // The same task can be open here and in Past tasks.
  const { run, workspaces, name } = handoff;
  const waiting = handoff.status === 'pending';
  const running = run?.status === 'running';
  const ended = run && !running;
  const open = ended && !handoff.accepted_at && !isReturned(handoff);
  const target = providerName(handoff.provider);
  const check = handoff.verification;
  const names = Object.keys(workspaces);
  const others = names.filter(item => item !== handoff.workspace);
  const files = run?.evidence.files ?? [];
  const omitted = run?.evidence.omitted_files ?? 0;
  const outside = run?.evidence.outside ?? [];
  const place = (file: { workspace: string | null; path: string }) => `${file.workspace ?? 'unknown'}/${file.path}`;
  const access = <div className="handoff-scope">
    <h4>Workspace for this task</h4>
    <p>{handoff.workspace ?? 'None named'}</p>
    <h4>Everything {name} is authorized to use</h4>
    {names.length ? <ul aria-label={`Workspaces ${name} is authorized to use`}>{names.map(item => <li key={item}>
      {item}: {workspaces[item].access.join(', ')}{item === handoff.workspace && ' (this task)'}</li>)}</ul> : <p>No workspaces.</p>}
    {others.length > 0 && <small>The task asks {name} to work only in {handoff.workspace ?? 'the workspace it needs'}, but that is an
      instruction, not a limit. {name} can still use everything listed here.</small>}
    <small>Tools: {handoff.tools.join(', ') || 'none'}. Approving adds no access.</small>
  </div>;
  return <section className="proposal handoff" aria-label={`Task for ${name}`}>
    <span className="eyebrow" role="status">{status(handoff)}</span>
    <h3 className="handoff-title">Task for {name}</h3>
    <h4>Goal</h4><p className="handoff-text">{handoff.goal}</p>
    <h4>Expected result</h4><p className="handoff-text">{handoff.expected_result}</p>
    {waiting && access}
    {waiting && <dl className="proposal-facts">
      <div><dt>Provider and model</dt><dd>{target} / {handoff.model}</dd></div>
      <div><dt>Time limit</dt><dd>{handoff.timeout_seconds} seconds</dd></div>
      <div><dt>Your check</dt><dd>{check ? `${check.command} in ${check.workspace}` : 'No check set'}
        {handoff.check_covers_task === false && '. It does not cover this task’s workspace.'}</dd></div>
      <div><dt>Runs</dt><dd>Once. It is never retried on its own.</dd></div>
    </dl>}
    {!waiting && <details className="configuration"><summary>What you {handoff.status === 'declined' ? 'declined' : 'approved'}</summary>
      {access}<p>{target} / {handoff.model}, {handoff.timeout_seconds} second limit.</p>
      {!handoff.settings_recorded && <p>These are {name}’s current settings. The ones at the time you declined were not recorded.</p>}</details>}
    {running && run && <RunProgress runId={run.run_id} name={name} />}
    {ended && <div className="handoff-result">
      {run.status !== 'succeeded' && <p className="inline-error">{errorText(new ApiError(run.error_code ?? 'request_failed',
        run.error_message ?? 'The task did not finish.'))}</p>}
      {run.uncertain && <p className="inline-error">One step’s outcome is unknown. Inspect the workspace before trying again.</p>}
      <p className={`evidence-note${run.check === 'passed' ? ' passed' : ''}`}>{checkText(handoff)}</p>
      <h4>Files changed</h4>
      <p className="handoff-text">{files.map(place).join('\n') || (run.evidence.changed_files ? 'Changes were recorded without file names.' : 'None')}</p>
      {omitted > 0 && <p>Showing {files.length} of {files.length + omitted} files. Open {name} and the details under its reply for every step.</p>}
      {outside.length > 0 && <p className="inline-error" role="alert">Changed outside this task’s workspace, in this attempt or an earlier one: {outside.join(', ')}</p>}
      {run.reply && <><h4>{name}’s own words</h4><p className="handoff-text">{run.reply}{run.reply_cut && '… (shortened)'}</p></>}
    </div>}
    {open && (handoff.review_status === 'no_task' || handoff.review_status === 'declined') && <p className="handoff-text">{handoff.review_status === 'declined' ?
      'You declined the revised task.' : 'Arogo looked at your request and proposed no revised task. Its reply says why.'} You can {
      run.status === 'succeeded' ? 'accept this result or ask again' : 'ask again'}.</p>}
    {error && <p className="inline-error" role="alert">{error}</p>}
    {open && changing && <form className="handoff-changes" onSubmit={event => {
      event.preventDefault();
      void onAction('changes', { note: note.trim(), share_with: sendsTo?.id ?? null }).then(done => { if (done) setChanging(false); });
    }}>
      <label htmlFor={noteId}>What should change?</label>
      <textarea id={noteId} autoFocus rows={3} maxLength={2000} value={note} onChange={event => setNote(event.target.value)} />
      <p>{sendsTo ? `Arogo uses ${sendsTo.name}. This sends it ${name}’s task, reply, steps, errors and edit excerpts, and counts against your ${sendsTo.name} usage. ` : ''}
        Arogo may propose one revised task, which needs your approval.</p>
      <div className="proposal-actions">
        <button className="primary" type="submit" disabled={pending || arogoBusy || !note.trim()}>
          {sendsTo ? `Send to ${sendsTo.name} and ask Arogo` : 'Ask Arogo'}</button>
        <button className="quiet" type="button" onClick={() => setChanging(false)}>Cancel</button></div>
    </form>}
    <div className="proposal-actions">
      {waiting && <>
        <button className="primary" disabled={pending} onClick={() => { void onAction('decision',
          { approve: true, digest: handoff.digest, share_with: handoff.external ? handoff.provider : null }); }}>
          {pending ? 'Starting…' : handoff.external ? `Approve and send to ${target}` : 'Approve'}</button>
        <button className="quiet" disabled={pending} onClick={() => { void onAction('decision', { approve: false, digest: handoff.digest }); }}>Decline</button>
      </>}
      {running && <button className="primary" disabled={stopping} onClick={onStop}>Stop {name}</button>}
      {open && !changing && <>
        {run.status === 'succeeded' && <button className="primary" disabled={pending} onClick={() => { void onAction('accept', {}); }}>
          {run.check === 'passed' ? 'Accept' : 'Accept anyway'}</button>}
        <button className="quiet" disabled={pending} onClick={() => setChanging(true)}>Ask for changes</button>
      </>}
      {run && <button className="quiet" onClick={() => onOpen(handoff.agent_id)}>Open {name}</button>}
      {ended && <span className="spending">{run.unknown_usage > 0 ?
        `${run.tokens ? `${run.tokens.toLocaleString()} tokens reported, ` : ''}${run.unknown_usage} request${run.unknown_usage === 1 ? '' : 's'} with unknown usage` :
        `${run.tokens.toLocaleString()} tokens`}</span>}
    </div>
  </section>;
}

// Settled tasks, newest first. Each opens to its full card, where a failed one can still be returned.
export function PastTasks({ tasks, hasOlder, loading, error, onOlder, card }: {
  tasks: Handoff[]; hasOlder: boolean; loading: boolean; error?: string; onOlder: () => void; card: (task: Handoff) => ReactNode;
}) {
  return <details className="profile" name="header-panel"><summary>Past tasks</summary><div className="profile-panel past-tasks">
    {tasks.map(task => <PastTask key={task.id} task={task} card={card} />)}
    {hasOlder && <button className="quiet" disabled={loading} onClick={onOlder}>{loading ? 'Loading…' : 'Older tasks'}</button>}
    {error && <p className="inline-error" role="alert">{error}</p>}
  </div></details>;
}

function PastTask({ task, card }: { task: Handoff; card: (task: Handoff) => ReactNode }) {
  const [open, setOpen] = useState(false);
  return <details onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>{task.name}: {status(task)}<span>{task.goal}</span></summary>{open && card(task)}</details>;
}
