import { useRef, useState } from 'react';
import { errorText, request } from './api';
import Folder from './Folder';
import type { Agent, ToolCatalog, ToolDefinition, ToolGrant, ToolProposal } from './api';

type Level = 'read' | 'write' | 'execute';
const LEVELS: { level: Level; label: string; detail: string }[] = [
  { level: 'read', label: 'Read', detail: 'list, search and read files' },
  { level: 'write', label: 'Write', detail: 'create and edit files' },
  { level: 'execute', label: 'Execute', detail: 'run programs in verified offline isolation and inspect those runs' },
];

// Grouping is presentation only: each level is the exact per-tool grants it lists.
function levelOf(tool: ToolDefinition): Level | null {
  if (tool.resource_kind === 'workspace') return tool.effects === 'none' ? 'read' : tool.effects === 'local_write' ? 'write' : tool.effects === 'execute' ? 'execute' : null;
  return tool.capability === 'execution:inspect' ? 'execute' : null;
}

function workspaceAccess(grants: ToolGrant[] | undefined, catalog: ToolCatalog | null) {
  const tools = catalog?.tools ?? [];
  const scoped = (grants ?? []).filter(g => tools.find(t => t.name === g.tool)?.resource_kind === 'workspace');
  return [...new Set(scoped.flatMap(g => Object.keys(g.resources)))].sort().map(id => ({ id, levels: LEVELS.map(({ level, label }) => {
    const needed = tools.filter(t => t.resource_kind === 'workspace' && levelOf(t) === level).map(t => t.name);
    const held = needed.filter(name => scoped.some(g => g.tool === name && id in g.resources));
    return { level, label, text: !held.length ? 'Not allowed' : held.length === needed.length ? 'Allowed' : `Partly: ${held.join(', ')}` };
  }) }));
}

function AccessSummary({ grants, catalog, label }: { grants: ToolGrant[] | undefined; catalog: ToolCatalog | null; label: string }) {
  const rows = workspaceAccess(grants, catalog);
  if (!rows.length) return null;
  return <table className="workspace-access" aria-label={label}>
    <thead><tr><th scope="col">Workspace</th>{LEVELS.map(l => <th key={l.level} scope="col">{l.label}</th>)}</tr></thead>
    <tbody>{rows.map(row => <tr key={row.id}><th scope="row">{row.id}</th>
      {row.levels.map(l => <td key={l.level} data-level={l.level}>{l.text}</td>)}</tr>)}</tbody>
  </table>;
}

function WorkspaceAccessForm({ agent, catalog, pending, act }: { agent: Agent; catalog: ToolCatalog | null; pending: boolean; act: (action: () => Promise<unknown>, success: string) => void }) {
  const [workspace, setWorkspace] = useState('');
  const [levels, setLevels] = useState<Level[]>([]);
  const [reason, setReason] = useState('');
  const [error, setError] = useState('');
  const active = catalog?.resources.filter(r => r.active) ?? [];
  const resource = active.find(r => r.kind === 'workspace' && r.id === workspace);
  const toolsFor = (level: Level) => catalog?.tools.filter(t => levelOf(t) === level) ?? [];
  function blocked(level: Level) {
    if (!resource) return 'Choose a workspace first.';
    if (level !== 'read' && resource.config.read_only !== false) return 'This workspace is approved for reads only.';
    const unavailable = toolsFor(level).find(t => !t.assignable);
    return unavailable ? unavailable.unavailable_reason ?? `${unavailable.name} cannot be assigned.` : null;
  }
  function propose() {
    if (!resource) return;
    setError('');
    const tools = levels.flatMap(level => toolsFor(level)).map(tool => {
      const existing = agent.tool_grants?.find(g => g.tool === tool.name && g.digest === tool.digest);
      // A proposal replaces a tool's grant, so keep its other still-current workspaces.
      const kept = Object.entries(existing?.resources ?? {}).filter(([id, digest]) => active.some(r => r.id === id && r.digest === digest));
      const resources = tool.resource_kind === 'workspace' ? Object.fromEntries([...kept, [resource.id, resource.digest]]) : {};
      const unchanged = existing && JSON.stringify(Object.entries(existing.resources).sort()) === JSON.stringify(Object.entries(resources).sort());
      return unchanged ? null : { tool: tool.name, digest: tool.digest, resources, justification: reason.trim() };
    }).filter(Boolean);
    if (!tools.length) { setError('This agent already has that access.'); return; }
    act(() => request('/tool-proposals', { agent_id: agent.id, tools }), 'Workspace access proposal ready for review in the conversation.');
  }
  const workspaces = active.filter(r => r.kind === 'workspace');
  return <details><summary>Grant workspace access</summary>
    <p>One proposal for one workspace. Each level stays a separate, exact grant you approve.</p>
    {!workspaces.length && <p>Approve a workspace resource first.</p>}
    <label>Workspace<select aria-label="Access workspace" value={workspace} onChange={event => { setWorkspace(event.target.value); setLevels([]); }}>
      <option value="">Choose a workspace</option>{workspaces.map(r => <option key={r.id} value={r.id}>{r.id}{r.config.read_only !== false ? ' (read only)' : ''}</option>)}
    </select></label>
    <fieldset className="access-levels"><legend>Access</legend>{LEVELS.map(({ level, label, detail }) => {
      const reasonText = blocked(level);
      return <label key={level}><input type="checkbox" disabled={Boolean(reasonText)} checked={levels.includes(level)}
        onChange={event => setLevels(old => event.target.checked ? [...old, level] : old.filter(l => l !== level))} />
        <span><strong>{label}</strong>: {detail}. Tools: {toolsFor(level).map(t => t.name).join(', ')}.{reasonText && resource ? <em> {reasonText}</em> : null}</span></label>;
    })}</fieldset>
    <label>Responsibilities and justification<textarea aria-label="Workspace access justification" value={reason} maxLength={500} onChange={event => setReason(event.target.value)} /></label>
    {error && <p className="inline-error" role="alert">{error}</p>}
    <button disabled={pending || !resource || !levels.length || !reason.trim()} onClick={propose}>Review workspace access</button>
  </details>;
}

export function ToolApproval({ proposal, catalog, onSaved }: { proposal: ToolProposal; catalog: ToolCatalog | null; onSaved: () => Promise<unknown> }) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const lock = useRef(false);
  async function decide(approve: boolean) {
    if (lock.current) return;
    lock.current = true; setPending(true); setError('');
    try { await request(`/tool-proposals/${proposal.id}/decision`, { approve, digest: proposal.digest }); await onSaved(); }
    catch (error) { setError(errorText(error)); }
    finally { lock.current = false; setPending(false); }
  }
  return <section className="proposal" aria-label={`Capability proposal: ${proposal.config.name}`}>
    <h3>Capabilities for {proposal.config.name}</h3><p>{proposal.config.purpose}</p>
    <AccessSummary grants={proposal.config.tool_grants} catalog={catalog} label="Workspace access after approval" />
    <ul className="capability-list">{proposal.config.tool_grants?.map(grant => <li key={grant.tool}>
      <strong>{grant.tool}</strong><p>{grant.justification}</p>
      <span>Scopes: {Object.keys(grant.resources).join(', ') || 'Own agent only'}</span>
      {Object.entries(grant.resources).map(([id, digest]) => <details key={id}><summary>Scope {id}</summary>
        <pre>{JSON.stringify(catalog?.resources.find(r => r.id === id && r.digest === digest) ?? { id, digest, unavailable: 'Scope changed or was revoked. Request a fresh proposal.' }, null, 2)}</pre>
      </details>)}
    </li>)}</ul>
    <details className="configuration"><summary>Exact configuration and limits</summary><pre>{JSON.stringify(proposal.config, null, 2)}</pre></details>
    {error && <p role="alert">{error}</p>}
    {proposal.status === 'pending' ? <div className="proposal-actions">
      <button className="primary" disabled={pending} onClick={() => { void decide(true); }}>Approve capabilities</button>
      <button className="quiet" disabled={pending} onClick={() => { void decide(false); }}>Decline capabilities</button>
    </div> : <p>{proposal.status === 'approved' ? 'Capabilities approved' : 'Capabilities declined'}</p>}
  </section>;
}

export default function Capabilities({ agent, catalog, onSaved }: { agent: Agent; catalog: ToolCatalog | null; onSaved: () => Promise<unknown> }) {
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [pending, setPending] = useState(false);
  const [toolId, setToolId] = useState('');
  const [scope, setScope] = useState<string[]>([]);
  const [reason, setReason] = useState('');
  const [kind, setKind] = useState('workspace');
  const [resourceId, setResourceId] = useState('');
  const [target, setTarget] = useState('');
  const [readOnly, setReadOnly] = useState(true);
  const [approved, setApproved] = useState(false);
  const [mcp, setMcp] = useState('');
  const [sharing, setSharing] = useState(false);
  const lock = useRef(false);
  const tool = catalog?.tools.find(t => t.name === toolId);
  const scopes = catalog?.resources.filter(r => r.active && r.kind === tool?.resource_kind && (!tool.resource_id || r.id === tool.resource_id)) ?? [];
  async function act(action: () => Promise<unknown>, success: string) {
    if (lock.current) return;
    lock.current = true; setPending(true); setError(''); setNotice('');
    try { await action(); await onSaved(); setNotice(success); }
    catch (error) { setError(errorText(error)); }
    finally { lock.current = false; setPending(false); }
  }
  function propose() {
    if (!tool) return;
    void act(() => request('/tool-proposals', { agent_id: agent.id, tools: [{ tool: tool.name, digest: tool.digest,
      resources: Object.fromEntries(scopes.filter(r => scope.includes(r.id)).map(r => [r.id, r.digest])), justification: reason }] }), 'Proposal ready for review in the conversation.');
  }
  function register() {
    void act(() => request(`/tool-resources/${kind}`, kind === 'mcp' ? { ...JSON.parse(mcp), approve: true, trust_host_process: true, share_data: true } : kind === 'workspace' ?
      { id: resourceId, path: target, read_only: readOnly, approve: true } :
      { id: resourceId, origin: target, methods: ['GET'], path_prefix: '/', approve: true, share_data: true }), 'Resource approved. Assign it to an agent through a separate capability proposal.');
  }
  return <details className="capabilities"><summary>Capabilities and integrations</summary>
    <AccessSummary grants={agent.tool_grants} catalog={catalog} label="Workspace access" />
    <ul className="capability-list">{agent.allowed_tools.map(name => {
      const definition = catalog?.tools.find(t => t.name === name);
      const grant = agent.tool_grants?.find(g => g.tool === name);
      const stale = grant && (grant.digest !== definition?.digest || Object.entries(grant.resources).some(([id, digest]) => !catalog?.resources.some(r => r.id === id && r.digest === digest && r.active)));
      return <li key={name}><strong>{name}</strong><p>{definition?.purpose ?? 'Definition unavailable'}</p>
        {definition?.unavailable_reason && <p>{definition.unavailable_reason}</p>}
        {stale && <p>Definition or scope changed. Review a fresh proposal before use.</p>}
        <span>Scopes: {grant ? Object.keys(grant.resources).join(', ') || 'Own agent only' : 'Existing limited capability'}</span>
        {grant && <details><summary>Approved grant</summary><pre>{JSON.stringify(grant, null, 2)}</pre></details>}
        {(grant || definition?.assignable) && <button className="quiet" disabled={pending} onClick={() => { void act(() => request(`/agents/${encodeURIComponent(agent.id)}/tools/${encodeURIComponent(name)}`, undefined, 'DELETE'), 'Permission revoked.'); }}>Revoke {name}</button>}
      </li>;
    })}</ul>
    {agent.id !== 'arogo' && <details onToggle={event => setSharing(event.currentTarget.open)}><summary>Share a folder</summary>
      {sharing && <Folder agent={agent} onSaved={onSaved} />}</details>}
    <WorkspaceAccessForm agent={agent} catalog={catalog} pending={pending} act={(action, success) => { void act(action, success); }} />
    <details><summary>Propose an additional capability</summary>
      <label>Tool<select aria-label="Capability tool" value={toolId} onChange={event => { setToolId(event.target.value); setScope([]); }}>
        <option value="">Choose a tool</option>{catalog?.tools.filter(t => t.assignable).map(t => <option key={t.name} value={t.name}>{t.name}</option>)}
      </select></label>
      {tool && <><p>{tool.purpose}</p><p>Effects: {tool.effects}. Timeout: {tool.timeout_seconds} s.</p>
        {scopes.map(r => <label key={r.id}><input type="checkbox" checked={scope.includes(r.id)} onChange={event => setScope(old => event.target.checked ? [...old, r.id] : old.filter(id => id !== r.id))} /> {r.id}<pre>{JSON.stringify(r.config, null, 2)}</pre></label>)}
        {['workspace', 'http', 'mcp'].includes(tool.resource_kind) && !scopes.length && <p>Approve a matching resource first.</p>}
        <label>Responsibilities and justification<textarea value={reason} maxLength={500} onChange={event => setReason(event.target.value)} /></label>
        <button disabled={pending || !reason.trim() || (['workspace', 'http', 'mcp'].includes(tool.resource_kind) && !scope.length)} onClick={propose}>Review capability proposal</button></>}
    </details>
    <details><summary>Tool catalog and resource scopes</summary>
      {catalog?.tools.map(t => <details key={t.name}><summary>{t.name} · {t.version}</summary><p>{t.purpose}</p><p>{t.unavailable_reason}</p><pre>{JSON.stringify(t, null, 2)}</pre></details>)}
      {catalog?.resources.map(r => <details key={r.id}><summary>{r.id} ({r.kind}, {r.active ? 'approved' : 'revoked'})</summary><pre>{JSON.stringify(r, null, 2)}</pre>
        {Boolean(r.active) && <button disabled={pending} onClick={() => { void act(() => request(`/tool-resources/${encodeURIComponent(r.id)}`, undefined, 'DELETE'), 'Resource revoked for all agents.'); }}>Revoke resource {r.id}</button>}</details>)}
    </details>
    <details><summary>Approve a resource</summary>
      <p>Resources define host authority. Agent assignments require a separate exact approval.</p>
      <label>Resource type<select value={kind} onChange={event => { setKind(event.target.value); setApproved(false); }}><option value="workspace">Local workspace</option><option value="http">HTTPS retrieval (GET)</option><option value="mcp">Installed MCP server</option></select></label>
      {kind === 'mcp' ? <><p>MCP servers are trusted host programs with host access, outside code isolation. Install and review a pinned server yourself. Credentials are never forwarded.</p>
        <label>Exact server configuration (command, args, id, tools)<textarea aria-label="MCP configuration" value={mcp} maxLength={16384} placeholder={'{"id":"time","command":"/absolute/python","args":["-m","mcp_server_time"],"tools":[{"name":"get_current_time","effects":"read","idempotent":true,"arguments":{"/timezone":["UTC"]}}]}'} onChange={event => { setMcp(event.target.value); setApproved(false); }} /></label></> : <>
        <label>Resource identifier<input value={resourceId} maxLength={64} onChange={event => { setResourceId(event.target.value); setApproved(false); }} /></label>
        <label>{kind === 'workspace' ? 'Absolute directory' : 'HTTPS origin'}<input value={target} onChange={event => { setTarget(event.target.value); setApproved(false); }} /></label>
        {kind === 'workspace' && <label><input type="checkbox" checked={readOnly} onChange={event => { setReadOnly(event.target.checked); setApproved(false); }} /> Read only</label>}
      </>}
      <label><input type="checkbox" checked={approved} onChange={event => setApproved(event.target.checked)} />{kind === 'workspace' ? 'I approve access to this exact directory and mode.' : kind === 'http' ? 'I authorize transmitting requests to this origin.' : 'I trust this exact host process and authorize sending tool arguments to it.'}</label>
      <button disabled={pending || !approved} onClick={register}>Approve resource</button>
    </details>
    <button className="quiet" disabled={pending} onClick={() => { void act(async () => {
      const result = await request<{ available: boolean; reason?: string }>('/execution/verify', {});
      if (!result.available) throw new Error(result.reason ?? 'Secure execution is unavailable.');
    }, 'OS isolation verified for this application session.'); }}>Recheck secure execution</button>
    {error && <p className="inline-error" role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
  </details>;
}
