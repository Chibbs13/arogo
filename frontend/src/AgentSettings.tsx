import { useRef, useState } from 'react';
import { errorText, request } from './api';
import type { Agent } from './api';

type Limits = Omit<Agent['limits'], 'max_cost_usd'>;

// Bounds mirror the Python Limits schema, which alone validates and stores them.
const fields: { key: keyof Limits; label: string; min: number; max: number }[] = [
  { key: 'max_steps', label: 'Model steps per reply', min: 1, max: 100 },
  { key: 'max_tool_calls', label: 'Tool calls per reply', min: 0, max: 100 },
  { key: 'timeout_seconds', label: 'Time limit per reply (seconds)', min: 1, max: 3600 },
  { key: 'max_output_tokens', label: 'Output tokens per model call', min: 1, max: 32768 },
  { key: 'max_total_tokens', label: 'Total tokens per reply', min: 1, max: 1000000 },
  { key: 'max_context_bytes', label: 'Context size (bytes)', min: 1, max: 1000000 },
  { key: 'max_tool_output_bytes', label: 'Tool result size (bytes)', min: 1, max: 65536 },
];

export default function AgentSettings({ agent, onSaved }: { agent: Agent; onSaved: () => Promise<unknown> }) {
  const initial = () => ({
    purpose: agent.purpose, personality: agent.personality, instructions: agent.instructions,
    limits: Object.fromEntries(fields.map(f => [f.key, String(agent.limits[f.key])])) as Record<keyof Limits, string>,
  });
  const [draft, setDraft] = useState(initial);
  const [state, setState] = useState<{ pending: boolean; error?: string; notice?: string }>({ pending: false });
  const lock = useRef(false);
  const text = (key: 'purpose' | 'personality' | 'instructions', label: string) =>
    <label>{label}<textarea value={draft[key]} maxLength={16384}
      onChange={event => setDraft(old => ({ ...old, [key]: event.target.value }))} /></label>;
  async function save() {
    if (lock.current) return;
    lock.current = true; setState({ pending: true });
    try {
      const limits = Object.fromEntries(fields.map(f => [f.key, Number(draft.limits[f.key])]));
      await request(`/agents/${encodeURIComponent(agent.id)}/profile`, {
        purpose: draft.purpose, personality: draft.personality, instructions: draft.instructions, limits });
      await onSaved();
      setState({ pending: false, notice: 'Settings saved. They apply from the next reply.' });
    } catch (error) { setState({ pending: false, error: errorText(error) }); }
    finally { lock.current = false; }
  }
  return <details className="agent-settings"><summary>Instructions and limits</summary>
    {text('purpose', 'Purpose')}{text('personality', 'Personality')}{text('instructions', 'Instructions')}
    {fields.map(f => <label key={f.key}>{f.label}<input type="number" min={f.min} max={f.max} step={1}
      value={draft.limits[f.key]} onChange={event => setDraft(old => ({ ...old, limits: { ...old.limits, [f.key]: event.target.value } }))} /></label>)}
    <p>Spending stays at ${String(agent.limits.max_cost_usd)} per reply; paid models need separate cloud authorization.</p>
    <button className="primary" disabled={state.pending} onClick={() => { void save(); }}>
      {state.pending ? 'Saving…' : 'Save settings'}</button>
    <button className="quiet" disabled={state.pending} onClick={() => { setDraft(initial()); setState({ pending: false }); }}>Reset</button>
    {state.error && <p className="inline-error" role="alert">{state.error}</p>}
    {state.notice && <p role="status">{state.notice}</p>}
  </details>;
}
