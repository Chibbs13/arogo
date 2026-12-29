import { Fragment, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import Markdown from 'react-markdown';
import { agentPath, ApiError, errorText, request } from './api';
import type { Agent, Handoff, Health, HistoryRow, ModelCatalog, Proposal, SkillAssignment, SkillCatalog, SkillRevision, Spending, ToolCatalog, ToolProposal } from './api';
import AgentSettings from './AgentSettings';
import Capabilities, { ToolApproval } from './Capabilities';
import CloudControls from './CloudControls';
import HandoffCard, { PastTasks } from './HandoffCard';
import Folder from './Folder';
import ProposalCard from './ProposalCard';
import type { Consent } from './ProposalCard';
import Providers, { isCloud, isOutside, providerName } from './Providers';
import Setup from './Setup';
import { LearnControl, SkillAssignmentCard, skillResults, SkillPicker, SkillRevisionCard } from './SkillCard';
import { EvidenceNote, LocalModels, ModelControl, RunDetails, RunProgress } from './ModelDetails';
import WorkspacePanel from './WorkspacePanel';
import type { Focus } from './WorkspacePanel';
import Robot from './Robot';
import type { RobotState } from './Robot';
import Dictation from './Dictation';
import usePolling from './usePolling';
import useVoice from './useVoice';
import VoiceSettings from './VoiceSettings';

type Thread = { rows: HistoryRow[]; loading: boolean; olderLoading: boolean; hasOlder: boolean; reachable: boolean; error?: string };
type Pending = { content: string; after: number };
const PAGE = 100;
const TASK_PAGE = 50;  // Settled handoffs the backend returns at a time.
const emptyThread: Thread = { rows: [], loading: false, olderLoading: false, hasOlder: false, reachable: false };

function initialTheme(): 'light' | 'dark' {
  try { const value = localStorage.getItem('arogo-theme'); if (value === 'light' || value === 'dark') return value; } catch { /* storage is optional */ }
  return matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}
function proposalAgent(call: HistoryRow['payload']['tool_calls'][number]): string | undefined {
  if (call.name !== 'create_agent') return;
  const config = call.arguments.config;
  return config && typeof config === 'object' && 'id' in config && typeof config.id === 'string' ? config.id : undefined;
}
function ContextBoundary({ name }: { name: string }) {
  return <div className="context-boundary" role="separator" aria-label={`Earlier messages are not sent to ${name}`}>
    <span>Earlier messages are not sent to {name}.</span></div>;
}
function MessageText({ content }: { content: string }) {
  return <Markdown components={{ img: ({ alt }) => <span>{alt ? `[Image: ${alt}]` : '[Image]'}</span>,
    a: ({ children, ...props }) => <a {...props} target="_blank" rel="noreferrer">{children}</a> }}>{content}</Markdown>;
}

export default function App() {
  const [agents, setAgents] = useState<Agent[]>([]);
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [skills, setSkills] = useState<SkillCatalog>({ revisions: [], assignments: [] });
  const [modelCatalog, setModelCatalog] = useState<ModelCatalog | null>(null);
  const [spending, setSpending] = useState<Spending | null>(null);
  const [toolCatalog, setToolCatalog] = useState<ToolCatalog | null>(null);
  const [toolProposals, setToolProposals] = useState<ToolProposal[]>([]);
  const [handoffs, setHandoffs] = useState<Handoff[]>([]);
  // Settled tasks before the newest page: where the next page starts, once one was asked for.
  const [past, setPast] = useState<{ cursor?: string; paged: boolean; loading: boolean; error?: string }>({ paged: false, loading: false });
  const [starts, setStarts] = useState<Record<string, number>>({});
  const [resetting, setResetting] = useState<{ agent: string; pending: boolean; error?: string } | null>(null);
  const [activeId, setActiveId] = useState(() => new URLSearchParams(location.search).get('agent') ?? 'arogo');
  const [threads, setThreads] = useState<Record<string, Thread>>({});
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [pending, setPending] = useState<Record<string, Pending | undefined>>({});
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const [stopping, setStopping] = useState<Record<string, boolean>>({});
  const [sendErrors, setSendErrors] = useState<Record<string, string | undefined>>({});
  const [decisions, setDecisions] = useState<Record<string, { pending: boolean; error?: string }>>({});
  const [health, setHealth] = useState<Health | null>(null);
  const [boot, setBoot] = useState<{ loading: boolean; error?: string }>({ loading: true });
  const [theme, setTheme] = useState(initialTheme);
  const [dictating, setDictating] = useState(false);
  const [panelHidden, setPanelHidden] = useState<Record<string, boolean>>({});
  const [focus, setFocus] = useState<Focus | null>(null);
  const [showProviders, setShowProviders] = useState(false);
  const [settingUp, setSettingUp] = useState<{ agent: string; used?: string } | null>(null);
  const voice = useVoice(activeId);
  const locks = useRef(new Set<string>());
  const decisionLocks = useRef(new Set<string>());
  const versions = useRef<Record<string, number>>({});
  const registryVersion = useRef(0);
  const composer = useRef<HTMLTextAreaElement>(null);
  const scroll = useRef<HTMLDivElement>(null);
  const nearBottom = useRef(true);
  const priorAgent = useRef(activeId);
  const anchor = useRef<{ id: string; height: number; top: number } | null>(null);
  const activeExists = agents.some(person => person.id === activeId);

  // Open tasks always come complete; keep settled ones that newer ones have pushed off the first page.
  const receiveHandoffs = useCallback((rows: Handoff[]) => {
    const settled = rows.filter(h => h.settled_at);
    setHandoffs(old => [...rows, ...old.filter(h => h.settled_at && !rows.some(row => row.id === h.id))]);
    setPast(old => old.paged ? old : { ...old, cursor: settled.length < TASK_PAGE ? undefined : settled.at(-1)?.id });
  }, []);
  async function olderHandoffs() {
    setPast(old => ({ ...old, loading: true, error: undefined }));
    try {
      const rows = await request<Handoff[]>(`/handoffs?before=${encodeURIComponent(past.cursor ?? '')}`);
      setHandoffs(old => [...old, ...rows.filter(row => !old.some(h => h.id === row.id))]);
      setPast({ paged: true, loading: false, cursor: rows.length < TASK_PAGE ? undefined : rows.at(-1)?.id });
    } catch (error) { setPast(old => ({ ...old, loading: false, error: errorText(error) })); }
  }

  const loadRegistry = useCallback(async () => {
    const version = ++registryVersion.current;
    const [people, drafts, status, catalog, localModels, boundaries, money, tools, grants, tasks] = await Promise.all([
      request<Agent[]>('/agents'), request<Proposal[]>('/agent-proposals'), request<Health>('/health'),
      request<SkillCatalog>('/skills'), request<ModelCatalog>('/models'),
      request<Record<string, number>>('/conversation-starts'),
      request<Spending>('/spending'),
      request<ToolCatalog>('/tools'), request<ToolProposal[]>('/tool-proposals'),
      request<Handoff[]>('/handoffs'),
    ]);
    if (registryVersion.current !== version) return;
    setAgents(people); setProposals(drafts); setHealth(status); setSkills(catalog); setModelCatalog(localModels);
    setStarts(boundaries);
    setSpending(money);
    setToolCatalog(tools); setToolProposals(grants); receiveHandoffs(tasks);
    return people;
  }, [receiveHandoffs]);

  const loadThread = useCallback(async (id: string, before?: number) => {
    const key = `${id}:${before ?? 'latest'}`;
    const version = (versions.current[key] ?? 0) + 1;
    versions.current[key] = version;
    setThreads(old => ({ ...old, [id]: { ...(old[id] ?? emptyThread),
      loading: before === undefined && (!old[id] || old[id].loading), olderLoading: before !== undefined, error: undefined } }));
    try {
      const rows = await request<HistoryRow[]>(`${agentPath(id)}?limit=${PAGE}&${before === undefined ? 'latest=true' : `before_id=${before}`}`);
      if (versions.current[key] !== version) return;
      setThreads(old => {
        const prior = old[id] ?? emptyThread;
        const merged = new Map(prior.rows.map(row => [row.id, row]));
        rows.forEach(row => merged.set(row.id, row));
        return { ...old, [id]: { rows: [...merged.values()].sort((a, b) => a.id - b.id),
          loading: false, olderLoading: false, reachable: true, hasOlder: before === undefined && prior.rows.length ?
            prior.hasOlder : rows.length === PAGE } };
      });
      return rows;
    } catch (error) {
      if (versions.current[key] !== version) return;
      setThreads(old => ({ ...old, [id]: { ...(old[id] ?? emptyThread), loading: false,
        olderLoading: false, reachable: false, error: errorText(error) } }));
    }
  }, []);

  const bootstrap = useCallback(async () => {
    setBoot({ loading: true });
    try {
      const people = await loadRegistry();
      if (!people) return;
      setActiveId(id => people.some(a => a.id === id) ? id :
        people.find(a => a.id === 'arogo')?.id ?? people[0]?.id ?? 'arogo');
      setBoot({ loading: false });
    } catch (error) { setBoot({ loading: false, error: errorText(error) }); }
  }, [loadRegistry]);

  const refreshRegistry = useCallback(() => {
    void loadRegistry().then(() => setBoot({ loading: false }))
      .catch(error => setBoot({ loading: false, error: errorText(error) }));
  }, [loadRegistry]);

  useEffect(() => { void bootstrap(); }, [bootstrap]);
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem('arogo-theme', theme); } catch { /* the theme still works */ }
  }, [theme]);
  useEffect(() => {
    if (!activeExists) return;
    void loadThread(activeId);
    const url = new URL(location.href); url.searchParams.set('agent', activeId);
    history.replaceState(null, '', url);
    composer.current?.focus({ preventScroll: true });
  }, [activeId, activeExists, loadThread]);
  useEffect(() => {
    window.addEventListener('focus', refreshRegistry);
    return () => window.removeEventListener('focus', refreshRegistry);
  }, [refreshRegistry]);

  const agent = agents.find(a => a.id === activeId);
  const thread = threads[activeId] ?? { ...emptyThread, loading: activeExists };
  const last = thread.rows.at(-1);
  const running = thread.reachable && last?.run_status === 'running';
  // Handoffs run on agents whose conversation may never have been opened here.
  const handed = new Set(handoffs.filter(h => h.run?.status === 'running').map(h => h.agent_id));
  const working = Boolean(busy[activeId] || running || handed.has(activeId));
  // The workspace panel is relevant only for an agent granted an approved workspace.
  const workspaces = [...new Set((agent?.tool_grants ?? [])
    .filter(g => toolCatalog?.tools.find(t => t.name === g.tool)?.resource_kind === 'workspace')
    .flatMap(g => Object.keys(g.resources))
    .filter(id => toolCatalog?.resources.some(r => r.id === id && r.active)))].sort();
  const panelShown = Boolean(agent && workspaces.length && !panelHidden[activeId]);
  const activeModel = agent ? (modelCatalog?.preferences[agent.id]?.mode === 'auto' ? 'Automatic model' :
    modelCatalog?.preferences[agent.id]?.model ?? (agent.provider === 'none' ? 'No model chosen' : agent.model)) : '';
  const usedProvider = agent ? modelCatalog?.preferences[agent.id]?.provider ?? agent.provider : undefined;
  const activeProvider = isOutside(usedProvider) ? usedProvider : undefined;
  // Arogo cannot reply before its first model is chosen, so the choice takes the conversation's place.
  const unset = activeId === 'arogo' && health?.provider_error?.code === 'provider_not_chosen';
  const settingUpNow = Boolean(agent && (unset || settingUp?.agent === activeId));
  const grant = spending?.authorizations[activeId];
  const needsApproval = Boolean(activeProvider && spending && !(grant?.active && grant.provider === activeProvider &&
    grant.model === activeModel && grant.profile_digest === spending.profiles[activeId]));
  const sending = Boolean(busy[activeId] || handed.has(activeId));
  const following = handed.size > 0 || handoffs.some(h => h.review_status === 'running') || handoffs.some(h => decisions[`handoff:${h.id}`]?.pending);
  // Where Arogo's own requests go; a lesson needs confirmation when that is not this computer.
  const arogoProvider = modelCatalog?.preferences.arogo?.provider;
  const sendsTo = arogoProvider ? { id: arogoProvider, name: providerName(arogoProvider) } : null;
  const nameOf = (id: string) => agents.find(person => person.id === id)?.name ?? id;
  // The send request returns when the reply ends; poll meanwhile to show real progress.
  usePolling(running || sending, () => loadThread(activeId));
  usePolling(following, () => request<Handoff[]>('/handoffs').then(receiveHandoffs));
  useLayoutEffect(() => {
    const element = scroll.current;
    if (!element) return;
    if (anchor.current?.id === activeId) {
      element.scrollTop = anchor.current.top + element.scrollHeight - anchor.current.height;
      anchor.current = null;
    } else if (priorAgent.current !== activeId || nearBottom.current) {
      element.scrollTop = element.scrollHeight;
    }
    priorAgent.current = activeId;
  }, [activeId, thread.rows, pending, working]);

  function select(id: string) { setActiveId(id); nearBottom.current = true; }
  async function send() {
    const content = (drafts[activeId] ?? '').trim();
    if (!content || !agent || working || dictating || locks.current.has(activeId)) return;
    const id = activeId;
    locks.current.add(id);
    setBusy(old => ({ ...old, [id]: true }));
    setSendErrors(old => ({ ...old, [id]: undefined }));
    setPending(old => ({ ...old, [id]: { content, after: thread.rows.at(-1)?.id ?? 0 } }));
    setDrafts(old => ({ ...old, [id]: '' }));
    nearBottom.current = true;
    let failed = false;
    try {
      const result = await request<{ response: string }>(agentPath(id), { content });
      voice.readNew(id, result.response);
    } catch (error) {
      failed = true;
      setSendErrors(old => ({ ...old, [id]: errorText(error) }));
    } finally {
      const [rows] = await Promise.all([loadThread(id), loadRegistry().catch(error => {
        setSendErrors(old => ({ ...old, [id]: errorText(error) }));
      })]);
      if (failed && (!rows || !rows.some(row => row.payload.role === 'user' &&
        row.id > (thread.rows.at(-1)?.id ?? 0) && row.payload.content === content))) {
        setDrafts(old => old[id]?.trim() ? old : { ...old, [id]: content });
      }
      setPending(old => ({ ...old, [id]: undefined }));
      setBusy(old => ({ ...old, [id]: false }));
      locks.current.delete(id);
    }
  }

  // Ask Arogo for a lesson from one verified reply, and show its work in Arogo's conversation.
  async function learn(row: HistoryRow, source: string, shareWith: string | null) {
    if (locks.current.has('arogo')) return;
    locks.current.add('arogo');
    setBusy(old => ({ ...old, arogo: true }));
    setSendErrors(old => ({ ...old, arogo: undefined }));
    select('arogo');
    try {
      await request(`/runs/${encodeURIComponent(row.run_id)}/learn`, { share_with: shareWith });
    } catch (error) {
      setSendErrors(old => ({ ...old, arogo: errorText(error) }));
    } finally {
      await Promise.all([loadThread('arogo'), loadThread(source), loadRegistry().catch(() => undefined)]);
      setBusy(old => ({ ...old, arogo: false }));
      locks.current.delete('arogo');
    }
  }

  async function stopRun(id: string) {
    setStopping(old => ({ ...old, [id]: true }));
    try {
      await request(`/agents/${encodeURIComponent(id)}/stop`, {});
    } catch (error) {
      setSendErrors(old => ({ ...old, [id]: errorText(error) }));
    } finally {
      setStopping(old => ({ ...old, [id]: false }));
      void loadThread(id);
    }
  }

  async function decide(proposal: Proposal, approve: boolean, consent?: Consent) {
    if (decisionLocks.current.has(proposal.id)) return;
    decisionLocks.current.add(proposal.id);
    setDecisions(old => ({ ...old, [proposal.id]: { pending: true } }));
    try {
      const fresh = await request<Proposal>(`/agent-proposals/${proposal.id}`);
      if (JSON.stringify(fresh.config) !== JSON.stringify(proposal.config)) {
        await loadRegistry();
        throw new Error('This proposal changed. Review its configuration again before deciding.');
      }
      await request(`/agent-proposals/${proposal.id}/decision`, { approve });
      if (approve && consent) {
        // A separate, recorded approval for exactly the profile that was just added.
        const { provider, model } = proposal.config;
        const money = await request<Spending>('/spending');
        const offer = money.models.find(m => m.provider === provider && m.model === model);
        await request(`/agents/${encodeURIComponent(proposal.agent_id)}/${isCloud(provider) ? 'cloud' : 'subscription'}-authorization`, {
          provider, model, profile_digest: money.profiles[proposal.agent_id], approve: true, share_context: true,
          ...(isCloud(provider) ? { run_limit_usd: consent.run_limit_usd, offer_digest: offer?.digest } : {}) });
      }
      await loadRegistry();
      setDecisions(old => ({ ...old, [proposal.id]: { pending: false } }));
    } catch (error) {
      await loadRegistry().catch(() => undefined);
      setDecisions(old => ({ ...old, [proposal.id]: { pending: false, error: errorText(error) } }));
    } finally { decisionLocks.current.delete(proposal.id); }
  }

  // Decide, accept or return a handoff; the returned promise says whether it was carried out.
  async function handoffAction(handoff: Handoff, action: 'decision' | 'accept' | 'changes', body: object) {
    const key = `handoff:${handoff.id}`;
    if (decisionLocks.current.has(key)) return false;
    decisionLocks.current.add(key);
    setDecisions(old => ({ ...old, [key]: { pending: true } }));
    const asksArogo = action === 'changes';
    if (asksArogo) setBusy(old => ({ ...old, arogo: true }));
    let error: string | undefined;
    try { await request(`/handoffs/${handoff.id}/${action}`, body); }
    catch (cause) { error = errorText(cause); }
    await Promise.all([loadRegistry().catch(() => undefined), loadThread(asksArogo ? 'arogo' : handoff.agent_id)]);
    if (asksArogo) setBusy(old => ({ ...old, arogo: false }));
    setDecisions(old => ({ ...old, [key]: { pending: false, error } }));
    decisionLocks.current.delete(key);
    return !error;
  }

  // Skill decisions share the agent-proposal lock/error map, keyed by kind.
  async function decideSkill(key: string, path: string, body?: object) {
    if (decisionLocks.current.has(key)) return;
    decisionLocks.current.add(key);
    setDecisions(old => ({ ...old, [key]: { pending: true } }));
    try {
      await request(path, body, body === undefined ? 'DELETE' : undefined);
      await loadRegistry();
      setDecisions(old => ({ ...old, [key]: { pending: false } }));
    } catch (error) {
      setDecisions(old => ({ ...old, [key]: { pending: false, error: errorText(error) } }));
    } finally { decisionLocks.current.delete(key); }
  }
  const revisionKey = (r: SkillRevision) => `skill:${r.skill_id}@${r.revision}`;
  const assignmentKey = (a: SkillAssignment) => `assignment:${a.id}`;
  // Pending items stay visible; decisions made in this session remain visible until reload.
  const shownRevisions = activeId === 'arogo' ? skills.revisions.filter(r => r.status === 'pending' || decisions[revisionKey(r)]) : [];
  const shownAssignments = activeId === 'arogo' ? skills.assignments.filter(a => a.status === 'pending' || decisions[assignmentKey(a)]) : [];

  const related = proposals.filter(p => p.created_by === activeId);
  const attachments = new Map<string, number>();
  const proposalRuns = new Set<string>();
  for (const row of thread.rows) for (const call of row.payload.tool_calls) {
    if (call.name === 'propose_tools') proposalRuns.add(row.run_id);
    const id = proposalAgent(call);
    const proposal = related.find(p => p.agent_id === id);
    if (proposal) { attachments.set(proposal.id, row.id); proposalRuns.add(row.run_id); }
  }
  const tasks = activeId === 'arogo' ? handoffs : [];
  const pastTasks = tasks.filter(t => t.settled_at).sort((a, b) => b.settled_at!.localeCompare(a.settled_at!));
  const shownRuns = new Set(thread.rows.map(row => row.run_id));
  for (const task of tasks) proposalRuns.add(task.source_run);
  const transient = sendErrors[activeId] ?? thread.error;
  const boundary = starts[activeId] ?? 0;
  const boundaryIndex = boundary ? thread.rows.findIndex(row => row.id > boundary) : -1;
  const showBoundary = boundary > 0 && (boundaryIndex > 0 ||
    (boundaryIndex === -1 && (thread.rows.at(-1)?.id ?? Infinity) <= boundary));
  async function newConversation(id: string) {
    setResetting({ agent: id, pending: true });
    try {
      await request(`/agents/${encodeURIComponent(id)}/conversation/new`, {});
      setSendErrors(old => ({ ...old, [id]: undefined }));
      await loadRegistry();
      setResetting(null);
    } catch (error) { setResetting({ agent: id, pending: false, error: errorText(error) }); }
  }
  const durableError = last && last.id > boundary && (last.run_status === 'failed' || last.run_status === 'cancelled') ?
    errorText(new ApiError(last.run_error_code ?? 'request_failed', last.run_error_message ?? 'The reply did not finish.')) : undefined;
  const outage = activeId === 'arogo' && health?.provider_error && !unset ?
    errorText(new ApiError(health.provider_error.code, health.provider_error.message)) : undefined;
  const problem = !working ? transient ?? durableError ?? outage ?? boot.error : undefined;
  const state: RobotState = working ? 'working' : problem ? 'error' : 'idle';
  const pendingMessage = pending[activeId];
  const showPending = pendingMessage && !thread.rows.some(row => row.id > pendingMessage.after &&
    row.payload.role === 'user' && row.payload.content === pendingMessage.content);
  const visibleCount = thread.rows.filter(row => row.payload.role === 'user' ||
    (row.payload.role === 'assistant' && row.run_status === 'succeeded' && !row.payload.tool_calls.length && row.payload.content)).length;

  function card(proposal: Proposal) {
    return <ProposalCard key={proposal.id} proposal={proposal} spending={spending}
      pending={decisions[proposal.id]?.pending ?? false} error={decisions[proposal.id]?.error}
      onDecide={(p, approve, consent) => { void decide(p, approve, consent); }} onOpen={select} />;
  }

  function taskCard(task: Handoff) {
    return <HandoffCard key={task.id} handoff={task} sendsTo={sendsTo} arogoBusy={Boolean(busy.arogo || (activeId === 'arogo' && working))}
      pending={decisions[`handoff:${task.id}`]?.pending ?? false} error={decisions[`handoff:${task.id}`]?.error}
      stopping={stopping[task.agent_id] ?? false} onStop={() => { void stopRun(task.agent_id); }}
      onAction={(action, body) => handoffAction(task, action, body)} onOpen={select} />;
  }

  if (boot.loading && !agents.length) return <main className="boot"><Robot id="arogo" size={72} /><p role="status">Opening your space…</p></main>;
  if (boot.error && !agents.length) return <main className="boot"><Robot id="arogo" state="error" size={72} />
    <h1>Let’s reconnect.</h1><p role="alert">{boot.error}</p><button className="primary" onClick={() => { void bootstrap(); }}>Reconnect</button></main>;

  return <div className={`app-shell${panelShown ? ' with-panel' : ''}`}>
    {showProviders && <Providers enabled={health?.providers ?? []} agents={agents} catalog={modelCatalog} spending={spending}
      onChanged={loadRegistry} onSetup={() => { setShowProviders(false); select('arogo'); setSettingUp({ agent: 'arogo' }); }}
      onClose={() => { setShowProviders(false); refreshRegistry(); }} />}
    <aside className="sidebar" aria-label="Your agents">
      <div className="wordmark">arogo</div>
      <nav aria-label="Agent conversations">
        {[...agents].sort((a, b) => a.id === 'arogo' ? -1 : b.id === 'arogo' ? 1 : 0).map(person => {
          const personLast = threads[person.id]?.rows.at(-1);
          const personState: RobotState = busy[person.id] || handed.has(person.id) || (threads[person.id]?.reachable && personLast?.run_status === 'running') ? 'working' :
            personLast?.run_status === 'failed' || sendErrors[person.id] ? 'error' : 'idle';
          return <button className={`agent-item ${person.id === activeId ? 'selected' : ''}`} key={person.id}
            aria-label={`Chat with ${person.name}`} aria-current={person.id === activeId ? 'page' : undefined}
            onClick={() => select(person.id)}>
            <Robot id={person.id} state={person.id === activeId ? state : personState} />
            <span className="agent-label"><strong>{person.name}</strong><span>{person.id === 'arogo' ? 'Make an agent' :
              person.id === 'pip' && person.provider === 'deterministic' ? 'Offline demo' : person.purpose}</span></span>
          </button>;
        })}
      </nav>
      <div className="sidebar-footer">
        <button className="new-agent" aria-label="New agent" disabled={!agents.some(a => a.id === 'arogo')} onClick={() => {
          select('arogo'); composer.current?.focus();
        }}><span aria-hidden="true">＋</span><span className="footer-label">New agent</span></button>
        <button className="theme-button" aria-label="Providers" title="Providers" onClick={() => setShowProviders(true)}>
          <span aria-hidden="true">⇄</span><span className="footer-label">Providers</span></button>
        <button className="theme-button" aria-label={`Switch to ${theme === 'light' ? 'dark' : 'light'} theme`}
          title={`Switch to ${theme === 'light' ? 'dark' : 'light'} theme`} onClick={() => setTheme(theme === 'light' ? 'dark' : 'light')}>
          <span aria-hidden="true">{theme === 'light' ? '◐' : '◑'}</span><span className="footer-label">{theme === 'light' ? 'Dark' : 'Light'}</span>
        </button>
      </div>
    </aside>
    <main className="conversation" aria-label={agent ? `Conversation with ${agent.name}` : 'Conversation'}>
      <header className="conversation-header"><div className="header-identity"><Robot id={activeId} state={state} size={44} />
        <div><h1>{agent?.name ?? 'Arogo'}</h1><p>{agent?.id === 'arogo' ? 'A little help, shaped around you.' : agent?.purpose}</p></div></div>
        <div className="header-actions">{agent && (agent.id !== 'arogo' || activeProvider) && <span className="model-chip" title="Active model">
          {activeProvider && `${providerName(activeProvider)} / `}{activeModel}</span>}
        {agent && workspaces.length > 0 && <button className="quiet header-button" aria-pressed={panelShown}
          onClick={() => setPanelHidden(old => ({ ...old, [activeId]: panelShown }))}>{panelShown ? 'Hide workspace' : 'Workspace'}</button>}
        {voice.speaking && <button className="quiet" onClick={voice.stop}>Stop speech</button>}
        {agent && (resetting?.agent === agent.id ? <div className="reset-confirm" role="group" aria-label="Confirm new conversation">
          <span>Start fresh? Earlier messages stay here but are not sent to {agent.name}.</span>
          <button className="primary" disabled={resetting.pending || working} onClick={() => { void newConversation(agent.id); }}>
            {resetting.pending ? 'Starting…' : 'Start new conversation'}</button>
          <button className="quiet" disabled={resetting.pending} onClick={() => setResetting(null)}>Cancel</button>
          {resetting.error && <span className="inline-error" role="alert">{resetting.error}</span>}
        </div> : <button className="quiet header-button" disabled={working} onClick={() => setResetting({ agent: agent.id, pending: false })}>
          New conversation</button>)}
        {pastTasks.length > 0 && <PastTasks tasks={pastTasks} hasOlder={Boolean(past.cursor)} loading={past.loading} error={past.error}
          onOlder={() => { void olderHandoffs(); }} card={taskCard} />}
        {agent && <details className="profile" name="header-panel" key={agent.id}><summary aria-label={`About ${agent.name}`}>About</summary>
          <div className="profile-panel"><Robot id={agent.id} size={56} /><h2>{agent.name}</h2>
            <p>{agent.purpose}</p><p>{agent.personality}</p><dl><dt>Model</dt><dd><ModelControl agent={agent} catalog={modelCatalog} spending={spending}
              subscriptions={health?.providers ?? []} onSaved={loadRegistry} onConnect={() => setShowProviders(true)} onSetup={() => setSettingUp({ agent: agent.id })} /></dd>
              <dt>Tools</dt><dd>{agent.allowed_tools.join(', ') || 'None'}</dd>
              <dt>Skills</dt><dd>{agent.skills.length ? <ul className="skill-list">{agent.skills.map(ref => {
                const [skillId, revision] = ref.split('@');
                const key = `remove:${agent.id}:${skillId}`;
                return <li key={ref}><span>{revision ? `${skillId} (revision ${revision})` : skillId}</span>
                  {revision && <small>{skillResults(skills.revisions.find(r => `${r.skill_id}@${r.revision}` === ref))}</small>}
                  <button className="quiet" disabled={decisions[key]?.pending} aria-label={`Remove skill ${skillId}`}
                    onClick={() => { void decideSkill(key, `/agents/${encodeURIComponent(agent.id)}/skills/${encodeURIComponent(skillId)}`); }}>Remove</button>
                  {decisions[key]?.error && <span className="inline-error" role="alert">{decisions[key]?.error}</span>}</li>;
              })}</ul> : 'None'}
              <SkillPicker agent={agent} revisions={skills.revisions} state={decisions[`add:${agent.id}`]}
                onAdd={(skill_id, revision) => { void decideSkill(`add:${agent.id}`, `/agents/${encodeURIComponent(agent.id)}/skills`, { skill_id, revision }); }} /></dd></dl>
            <LocalModels catalog={modelCatalog} />
            <AgentSettings key={agent.id} agent={agent} onSaved={loadRegistry} />
            <Capabilities key={agent.id} agent={agent} catalog={toolCatalog} onSaved={loadRegistry} />
            <CloudControls key={agent.id} agent={agent} spending={spending} onSaved={loadRegistry} />
            <VoiceSettings voice={voice} name={agent.name} /></div>
        </details>}</div>
      </header>
      {settingUpNow && agent && <div className="messages"><Setup key={`${agent.id}/${settingUp?.used}`} agent={agent} used={settingUp?.used} enabled={health?.providers ?? []}
        catalog={modelCatalog} spending={spending} onChanged={loadRegistry}
        onDone={async () => { await loadRegistry(); setSettingUp(null); }} onCancel={unset ? undefined : () => setSettingUp(null)} /></div>}
      <div className="messages" hidden={settingUpNow} ref={scroll} onScroll={() => {
        const element = scroll.current;
        if (element) nearBottom.current = element.scrollHeight - element.scrollTop - element.clientHeight < 140;
      }}>
        <div className="thread">
          {thread.hasOlder && <button className="older" disabled={thread.olderLoading} onClick={() => {
            const element = scroll.current;
            if (element) anchor.current = { id: activeId, height: element.scrollHeight, top: element.scrollTop };
            void loadThread(activeId, thread.rows[0].id);
          }}>{thread.olderLoading ? 'Loading…' : 'Earlier messages'}</button>}
          {thread.loading && <p className="loading-history" role="status">Loading conversation…</p>}
          {!thread.loading && !visibleCount && !pendingMessage && <div className="welcome">
            <Robot id={activeId} state={state} size={108} />
            <h2>{activeId === 'arogo' ? 'What shall we make?' : `Meet ${agent?.name ?? 'your agent'}.`}</h2>
            <p>{activeId === 'arogo' ? 'Tell Arogo what you need. Make an agent that’s yours.' : agent?.purpose}</p>
            {activeId === 'arogo' && agent && <button className="starter" onClick={() => {
              setDrafts(old => ({ ...old, [activeId]: 'Create a mathematics tutor named Euclid.' })); composer.current?.focus();
            }}>Create a mathematics tutor <span aria-hidden="true">↗</span></button>}
            {agent && activeId !== 'arogo' && !workspaces.length && <details className="share-folder"><summary>Share a folder with {agent.name}</summary>
              <Folder agent={agent} onSaved={loadRegistry} /></details>}
          </div>}
          {thread.rows.map((row, index) => <Fragment key={row.id}>
            {showBoundary && index === boundaryIndex && <ContextBoundary name={agent?.name ?? 'this agent'} />}
            {row.payload.role === 'user' ? <div className="message message-user" data-message-id={row.id}>
              <span className="sr-only">You: </span>{row.handoff_id && <strong className="handed-label">Handed off by Arogo, approved by you</strong>}
              <p>{row.learned_agent ? `Learn from ${nameOf(row.learned_agent)}’s verified reply.` :
                row.reviewed_agent ? `Ask for changes to ${nameOf(row.reviewed_agent)}’s work.` : row.payload.content}</p>
              {row.handoff_id && <small>Kept in this history, but not sent with later messages to {agent?.name}.</small>}</div> :
              row.payload.role === 'assistant' && row.run_status === 'succeeded' && row.payload.content &&
              (!row.payload.tool_calls.length || (row.payload.tool_calls.every(c => c.id.startsWith('verify-')) &&
                thread.rows.slice(index + 1).every(r => r.run_id !== row.run_id || r.payload.role === 'tool'))) ?
                <article className="message message-agent" data-message-id={row.id}>
                  <Robot id={activeId} size={36} /><div className="agent-prose"><span className="message-author">{agent?.name}</span>
                    {proposalRuns.has(row.run_id) ? <details className="model-note">
                      <summary>Arogo’s original note</summary><MessageText content={row.payload.content} />
                    </details> : <MessageText content={row.payload.content} />}
                    {row.run_evidence && <EvidenceNote evidence={row.run_evidence} />}
                    {(row.left_out ?? 0) > 0 && <p className="context-note">Sent without the {row.left_out} oldest earlier
                      message{row.left_out === 1 ? '' : 's'} to fit its context; they stay here.</p>}
                    {(row.run_evidence?.files.length ?? 0) > 0 && <div className="changed-files" aria-label="Files changed in this reply">
                      <span>Files changed:</span>{row.run_evidence.files.map(f => <button key={`${f.workspace}:${f.path}`} className="file-chip"
                        disabled={!f.workspace || !workspaces.includes(f.workspace)}
                        onClick={() => { setPanelHidden(old => ({ ...old, [activeId]: false })); setFocus({ workspace: f.workspace!, path: f.path, tab: 'files', nonce: Date.now() }); }}>{f.path}</button>)}
                      {row.run_evidence.omitted_files > 0 && <span>and {row.run_evidence.omitted_files} more</span>}</div>}
                    <RunDetails row={row} />
                    {row.run_skills.length > 0 && <span className="skill-note">Used skill: {row.run_skills.map(ref =>
                      ref.replace(/@(\d+)$/, ' (revision $1)')).join(', ')}</span>}
                    {activeId !== 'arogo' && modelCatalog && <LearnControl row={row} agentName={agent?.name ?? activeId} sendsTo={sendsTo}
                      busy={Boolean(busy.arogo)} onLearn={shareWith => { void learn(row, activeId, shareWith); }} />}
                    <button className="read-reply" aria-label={voice.speaking === String(row.id) ? 'Stop reading reply' : 'Read reply aloud'}
                      onClick={() => voice.speaking === String(row.id) ? voice.stop() : voice.speak(row.payload.content, String(row.id))}>
                      {voice.speaking === String(row.id) ? 'Stop' : 'Read aloud'}</button>
                  </div></article> : null}
            {related.filter(p => attachments.get(p.id) === row.id).map(card)}
            {thread.rows[index + 1]?.run_id !== row.run_id && tasks.filter(t => t.source_run === row.run_id).map(taskCard)}
            {['failed', 'cancelled'].includes(row.run_status) && thread.rows[index + 1]?.run_id !== row.run_id && <RunDetails row={row} />}
          </Fragment>)}
          {showBoundary && boundaryIndex === -1 && <ContextBoundary name={agent?.name ?? 'this agent'} />}
          {showPending && <div className="message message-user pending-message"><p>{pendingMessage.content}</p><span className="sr-only">Sending</span></div>}
          {related.filter(p => p.status === 'pending' && !attachments.has(p.id)).map(card)}
          {!thread.loading && tasks.filter(t => !shownRuns.has(t.source_run) && !t.settled_at).map(taskCard)}
          {shownRevisions.map(r => <SkillRevisionCard key={revisionKey(r)} revision={r} sourceName={r.source ? nameOf(r.source.agent_id) : undefined}
            pending={decisions[revisionKey(r)]?.pending ?? false} error={decisions[revisionKey(r)]?.error}
            onDecide={approve => { void decideSkill(revisionKey(r),
              `/skills/${encodeURIComponent(r.skill_id)}/revisions/${r.revision}/decision`, { approve, digest: r.digest }); }} />)}
          {shownAssignments.map(a => <SkillAssignmentCard key={a.id} assignment={a}
            agentName={nameOf(a.agent_id)}
            skillApproved={skills.revisions.some(r => r.skill_id === a.skill_id && r.revision === a.revision && r.status === 'approved')}
            pending={decisions[assignmentKey(a)]?.pending ?? false} error={decisions[assignmentKey(a)]?.error}
            onDecide={approve => { void decideSkill(assignmentKey(a), `/skill-assignments/${a.id}/decision`, { approve }); }} />)}
          {toolProposals.filter(p => p.agent_id === activeId || activeId === 'arogo').filter(p => p.status === 'pending' || decisions[`tool:${p.id}`]).map(p =>
            <ToolApproval key={p.id} proposal={p} catalog={toolCatalog} onSaved={async () => {
              setDecisions(old => ({ ...old, [`tool:${p.id}`]: { pending: false } })); await loadRegistry();
            }} />)}
          {working && <div className="working"><Robot id={activeId} state="working" size={30} />
            {running && last ? <RunProgress runId={last.run_id} name={agent?.name ?? 'Agent'} /> :
              <span role="status">{agent?.name} is working<span className="working-dots" aria-hidden="true">…</span></span>}</div>}
          {needsApproval && activeProvider && agent && !working && <div className="provider-card" role="group" aria-label="Approval needed">
            <p>{agent.name} needs your approval to use {providerName(activeProvider)}. It is asked again whenever {agent.name}’s settings or access change.</p>
            <button className="primary" onClick={() => setSettingUp({ agent: agent.id, used: activeProvider })}>Review and approve</button></div>}
          {problem && <div className="error-notice" role="alert"><p>{problem}</p>
            <button className="quiet" onClick={() => {
              setSendErrors(old => ({ ...old, [activeId]: undefined }));
              void loadThread(activeId); refreshRegistry();
            }}>Refresh conversation</button></div>}
          {!agent && <p className="error-notice" role="alert">Arogo is not set up. Start the application with an installed local model.</p>}
        </div>
      </div>
      <div className="composer-area">
      {voice.error && <div className="voice-error" role="alert">{voice.error}</div>}
      <form className="composer" onSubmit={event => { event.preventDefault(); void send(); }}>
        <label className="sr-only" htmlFor="message">Message {agent?.name ?? 'Arogo'}</label>
        <textarea id="message" ref={composer} rows={1} maxLength={16384} value={drafts[activeId] ?? ''}
          disabled={!agent || unset} placeholder={unset ? 'Choose how Arogo thinks first' : `Message ${agent?.name ?? 'Arogo'}…`}
          onChange={event => setDrafts(old => ({ ...old, [activeId]: event.target.value }))}
          onInput={event => { event.currentTarget.style.height = 'auto'; event.currentTarget.style.height = `${Math.min(event.currentTarget.scrollHeight, 160)}px`; }}
          onKeyDown={event => { if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
            event.preventDefault(); event.currentTarget.form?.requestSubmit();
          } }} />
        <Dictation key={activeId} available={voice.settings?.transcription.available ?? false}
          reason={voice.settings?.transcription.reason} disabled={!agent || working}
          onBusy={setDictating} onBegin={voice.stop} onTranscript={text => {
            const draft = [drafts[activeId]?.trim(), text].filter(Boolean).join(' ');
            if (draft.length > 16384) throw new Error('Your message is too long. Shorten it before adding a recording.');
            setDrafts(old => ({ ...old, [activeId]: draft })); composer.current?.focus();
          }} />
        {working ? <button className="send stop" type="button" aria-label="Stop reply" disabled={stopping[activeId]}
          onClick={() => { void stopRun(activeId); }}>
          <svg aria-hidden="true" width="14" height="14" viewBox="0 0 14 14"><rect x="2" y="2" width="10" height="10" rx="2" fill="currentColor" /></svg>
        </button> :
        <button className="send" type="submit" aria-label="Send message" disabled={!agent || working || dictating || !(drafts[activeId] ?? '').trim()}>
          <svg aria-hidden="true" width="20" height="20" viewBox="0 0 20 20" fill="none"><path d="M10 15V5m-4 4 4-4 4 4" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" /></svg>
        </button>}
      </form></div>
    </main>
    {panelShown && agent && <WorkspacePanel key={agent.id} agentId={agent.id} workspaces={workspaces}
      version={thread.rows.length + (running ? 0 : 1)} focus={focus} onClose={() => setPanelHidden(old => ({ ...old, [activeId]: true }))} />}
  </div>;
}
