import { useEffect, useState } from 'react';
import { errorText, request } from './api';
import type { ExecutionRecord, WorkspaceEntry, WorkspaceFile } from './api';

export type Tab = 'preview' | 'files' | 'terminal';
export type Focus = { workspace: string; path?: string; tab: Tab; nonce: number };

const seconds = (start: string | null, end: string | null) =>
  start && end ? `${((Date.parse(end) - Date.parse(start)) / 1000).toFixed(1)} s` : '';

function Folder({ workspace, path, depth, version, selected, onSelect }: {
  workspace: string; path: string; depth: number; version: number; selected?: string; onSelect: (path: string) => void;
}) {
  const [entries, setEntries] = useState<WorkspaceEntry[] | null>(null);
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [error, setError] = useState('');
  useEffect(() => {
    let current = true;
    request<{ entries: WorkspaceEntry[] }>(`/workspaces/${encodeURIComponent(workspace)}/entries?path=${encodeURIComponent(path)}`)
      .then(result => { if (current) { setEntries(result.entries); setError(''); } })
      .catch((reason: unknown) => { if (current) setError(errorText(reason)); });
    return () => { current = false; };
  }, [workspace, path, version]);
  if (error) return <p className="inline-error" role="alert">{error}</p>;
  if (!entries) return null;
  if (!entries.length && depth === 0) return <p className="panel-empty">This workspace is empty.</p>;
  return <ul className="file-tree" role={depth === 0 ? 'tree' : 'group'} aria-label={depth === 0 ? 'Workspace files' : undefined}>
    {entries.map(entry => {
      const child = path === '.' ? entry.name : `${path}/${entry.name}`;
      return <li key={entry.name} role="treeitem" aria-expanded={entry.directory ? Boolean(open[entry.name]) : undefined} aria-selected={selected === child}>
        <button className={`file-entry${selected === child ? ' selected' : ''}`} style={{ paddingLeft: 8 + depth * 14 }}
          onClick={() => entry.directory ? setOpen(old => ({ ...old, [entry.name]: !old[entry.name] })) : onSelect(child)}>
          <span aria-hidden="true">{entry.directory ? (open[entry.name] ? '▾' : '▸') : '·'}</span> {entry.name}</button>
        {entry.directory && open[entry.name] && <Folder workspace={workspace} path={child} depth={depth + 1} version={version} selected={selected} onSelect={onSelect} />}
      </li>;
    })}
  </ul>;
}

function FileView({ workspace, path, version, onPreview }: { workspace: string; path: string; version: number; onPreview: (path: string) => void }) {
  const [file, setFile] = useState<WorkspaceFile | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let current = true;
    request<WorkspaceFile>(`/workspaces/${encodeURIComponent(workspace)}/content?path=${encodeURIComponent(path)}`)
      .then(result => { if (current) { setFile(result); setError(''); } })
      .catch((reason: unknown) => { if (current) { setFile(null); setError(errorText(reason)); } });
    return () => { current = false; };
  }, [workspace, path, version]);
  return <section className="file-view" aria-label={`File ${path}`}>
    <header><strong>{path}</strong>{file && <span>{file.size.toLocaleString()} bytes</span>}
      {/\.html?$/i.test(path) && <button className="quiet" onClick={() => onPreview(path)}>Preview</button>}</header>
    {error ? <p className="inline-error" role="alert">{error}</p> : file && (file.text === null ? <p className="panel-empty">Binary file; not shown.</p> : <pre>{file.text}</pre>)}
  </section>;
}

function Terminal({ agentId, version }: { agentId: string; version: number }) {
  const [rows, setRows] = useState<ExecutionRecord[] | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let current = true;
    request<ExecutionRecord[]>(`/agents/${encodeURIComponent(agentId)}/executions`)
      .then(result => { if (current) { setRows(result); setError(''); } })
      .catch((reason: unknown) => { if (current) setError(errorText(reason)); });
    return () => { current = false; };
  }, [agentId, version]);
  if (error) return <p className="inline-error" role="alert">{error}</p>;
  if (!rows) return null;
  if (!rows.length) return <p className="panel-empty">No programs have run in isolation yet.</p>;
  return <ol className="terminal" aria-label="Isolated executions">{[...rows].reverse().map(row => <li key={`${row.run_id}:${row.call_id}`}>
    <div className="command"><span aria-hidden="true">$</span> <code>{row.program}</code></div>
    {/* The receipt says the call completed; the execution's own outcome says whether the program did. */}
    <div className={`exit status-${row.status === 'succeeded' && row.outcome !== 'succeeded' ? 'failed' : row.status}`}>{row.status === 'running' ? 'Running…' :
      `${row.status === 'succeeded' ? (row.outcome === 'succeeded' ? 'Passed' : 'Failed') : row.status}${row.return_code == null ? '' : ` · exit ${row.return_code}`}${seconds(row.dispatched_at, row.finished_at) && ` · ${seconds(row.dispatched_at, row.finished_at)}`}`}</div>
    {row.output && <pre>{row.output}</pre>}
    {row.changed_files.length > 0 && <p className="saved">Saved: {row.changed_files.map(f => f.path).join(', ')}</p>}
  </li>)}</ol>;
}

function Preview({ workspace, path, version }: { workspace: string; path: string; version: number }) {
  const [url, setUrl] = useState('');
  const [error, setError] = useState('');
  const [reload, setReload] = useState(0);
  useEffect(() => {
    let current = true;
    request<{ url: string }>(`/workspaces/${encodeURIComponent(workspace)}/preview`)
      .then(result => { if (current) { setUrl(result.url); setError(''); } })
      .catch((reason: unknown) => { if (current) setError(errorText(reason)); });
    return () => { current = false; };
  }, [workspace, version]);
  if (error) return <p className="inline-error" role="alert">{error}</p>;
  if (!url) return null;
  return <section className="preview" aria-label="Preview">
    <header><span>{path}</span><button className="quiet" onClick={() => setReload(n => n + 1)}>Reload</button></header>
    <p className="panel-note">Runs the workspace's files in an isolated frame: no network, storage or Arogo access.</p>
    {/* Opaque origin: never add allow-same-origin. The server's CSP enforces the same. */}
    <iframe key={`${url}${path}${reload}`} title={`Preview of ${path}`} src={url + path.split('/').map(encodeURIComponent).join('/')}
      sandbox="allow-scripts allow-forms allow-modals" referrerPolicy="no-referrer" />
  </section>;
}

export default function WorkspacePanel({ agentId, workspaces, version, focus, onClose }: {
  agentId: string; workspaces: string[]; version: number; focus: Focus | null; onClose: () => void;
}) {
  const [tab, setTab] = useState<Tab>('files');
  const [workspace, setWorkspace] = useState(workspaces[0]);
  const [selected, setSelected] = useState<string>();
  const [previewPath, setPreviewPath] = useState('index.html');
  const [hasIndex, setHasIndex] = useState(false);
  const [seen, setSeen] = useState(focus?.nonce);
  if (focus && focus.nonce !== seen) {  // A changed-file link was opened from the conversation.
    setSeen(focus.nonce);
    if (workspaces.includes(focus.workspace)) setWorkspace(focus.workspace);
    setTab(focus.tab);
    if (focus.path) setSelected(focus.path);
  }
  const active = workspaces.includes(workspace) ? workspace : workspaces[0];
  useEffect(() => {
    let current = true;
    request<{ entries: WorkspaceEntry[] }>(`/workspaces/${encodeURIComponent(active)}/entries?path=.`)
      .then(listing => { if (current) setHasIndex(listing.entries.some(e => !e.directory && e.name === 'index.html')); })
      .catch(() => { if (current) setHasIndex(false); });
    return () => { current = false; };
  }, [active, version]);
  const tabs: [Tab, string][] = [['preview', 'Preview'], ['files', 'Files'], ['terminal', 'Terminal']];
  return <aside className="workspace-panel" aria-label="Workspace">
    <div className="panel-top">
      <div className="panel-tabs" role="tablist">{tabs.map(([id, label]) => <button key={id} role="tab" aria-selected={tab === id}
        className={tab === id ? 'selected' : ''} onClick={() => setTab(id)}>{label}</button>)}</div>
      <button className="quiet panel-close" aria-label="Close workspace panel" onClick={onClose}>×</button>
    </div>
    {workspaces.length > 1 && <label className="panel-workspace">Workspace<select value={active} onChange={event => { setWorkspace(event.target.value); setSelected(undefined); }}>
      {workspaces.map(id => <option key={id} value={id}>{id}</option>)}</select></label>}
    <div className="panel-body" role="tabpanel" aria-label={tabs.find(t => t[0] === tab)?.[1]}>
      {tab === 'files' && <div className="files-view">
        <Folder workspace={active} path="." depth={0} version={version} selected={selected} onSelect={setSelected} />
        {selected && <FileView workspace={active} path={selected} version={version} onPreview={path => { setPreviewPath(path); setTab('preview'); }} />}
      </div>}
      {tab === 'terminal' && <Terminal agentId={agentId} version={version} />}
      {tab === 'preview' && (hasIndex || previewPath !== 'index.html' ? <Preview workspace={active} path={previewPath} version={version} /> :
        <p className="panel-empty">No index.html in {active} yet. Open an HTML file from Files to preview it.</p>)}
    </div>
  </aside>;
}
