// Presentation types mirror the verified Python API. Python alone validates and stores profiles.
export interface Agent {
  version: 1;
  id: string;
  name: string;
  purpose: string;
  personality: string;
  instructions: string;
  provider: string;
  model: string;
  allowed_tools: string[];
  tool_grants?: ToolGrant[];
  verification?: { workspace: string; command: string } | null;
  skills: string[];
  allowed_models: string[];
  min_difficulty: 'simple' | 'moderate' | 'complex';
  limits: {
    max_steps: number; max_tool_calls: number; max_total_tokens: number;
    max_output_tokens: number; max_context_bytes: number; max_tool_output_bytes: number;
    timeout_seconds: number; max_cost_usd: 0 | string;
  };
}
export interface ToolGrant { tool: string; digest: string; resources: Record<string, string>; justification: string }
export interface ToolResource { id: string; kind: string; digest: string; active: number; config: Record<string, unknown> }
export interface ToolDefinition {
  name: string; version: string; purpose: string; guidance: string; digest: string;
  capability: string; resource_kind: string; resource_id: string | null; effects: string; idempotent: boolean;
  input_schema: unknown; output_schema: unknown; timeout_seconds: number;
  cancellation: string; recovery: string; unavailable_reason: string | null; assignable: boolean;
}
export interface ToolCatalog { tools: ToolDefinition[]; resources: ToolResource[] }
export interface ToolProposal { id: string; agent_id: string; config: Agent; digest: string; status: Decision }
export interface ToolReceipt { id: number; call_id: string; tool: string; status: string; version: string | null; effects: string; arguments: string | null; resources: string | null; result: string | null; dispatched_at: string | null; finished_at: string | null }
export interface WorkspaceEntry { name: string; directory: boolean; size: number }
export interface WorkspaceFile { path: string; size: number; sha256: string; text: string | null }
export interface ExecutionRecord {
  run_id: string; call_id: string; status: string; workspace: string | null; kind: string | null; program: string | null;
  execution_id: string | null; outcome: string | null; return_code: number | null; output: string; changed_files: { path: string }[];
  dispatched_at: string | null; finished_at: string | null;
}
export interface HistoryRow {
  id: number; run_id: string; created_at: string;
  run_status: 'running' | 'succeeded' | 'failed' | 'cancelled';
  run_error_code: string | null; run_error_message: string | null; run_skills: string[];
  learned_agent?: string | null;  // Set on a lesson: the agent whose finished run it reads.
  lesson_status?: 'running' | 'succeeded' | null;  // The lesson already drawn from this run.
  handoff_id?: string | null;  // Set on a run that carries out a handoff from Arogo.
  reviewed_agent?: string | null;  // Set on Arogo's review of a returned handoff.
  left_out?: number;  // Earlier messages this reply did not send, to fit its context.
  run_selection: {
    mode: string; model: string; reason: string; difficulty: string; signals: string[];
    escalations: { from: string; to: string; cause: string }[];
  } | null;
  run_usage: {
    calls: number; input_tokens: number | null; output_tokens: number | null;
    estimated_input_tokens: number | null; duration_ms: number | null;
    cost_usd: 0 | string; held_usd: 0 | string;
    unknown_usage: number;  // Requests that were stopped or lost before their usage arrived.
  };
  payload: {
    role: 'user' | 'assistant' | 'tool'; content: string;
    tool_calls: { id: string; name: string; arguments: Record<string, unknown> }[];
  };
  run_evidence: RunEvidence;
}
// Derived by the backend from tool receipts only, never from the model's text.
// `passed` is only the command's own result. `verdict` is the backend's one answer to whether it verifies the work.
export type Verdict = 'passed' | 'failed' | 'outdated' | 'not_run' | 'unchecked' | 'outside' | 'altered';
export interface RunEvidence {
  changed_files: boolean;
  verification: { command: string | null; workspace: string | null; passed: boolean; return_code: number | null; output: string;
    verdict: Verdict; altered: string[]; unchecked: string[] } | null;
  files: { workspace: string | null; path: string }[]; omitted_files: number;
  changed_workspaces: string[]; outside: string[];
}
export interface Proposal {
  id: string; agent_id: string; created_by: string; config: Agent;
  status: 'pending' | 'approved' | 'rejected'; created_at: string; decided_at: string | null;
}
export interface Handoff {
  id: string; agent_id: string; name: string; goal: string; expected_result: string; workspace: string | null;
  provider: string; model: string; external: boolean; tools: string[]; timeout_seconds: number;
  workspaces: Record<string, { access: string[] }>;  // Everything the agent is authorized to use.
  verification: { workspace: string; command: string } | null | undefined;
  check_covers_task: boolean | null;
  source_run: string; status: 'pending' | 'approved' | 'declined'; digest: string;
  created_at: string; accepted_at: string | null;
  settled_at: string | null;  // Null while something can still happen or is waiting for the operator.
  settings_recorded: boolean;  // False on older declined tasks: the settings shown are the current ones.
  review_status: 'running' | 'replaced' | 'no_task' | 'declined' | null;  // What asking for changes led to.
  run: {
    run_id: string; status: HistoryRow['run_status']; error_code: string | null; error_message: string | null;
    evidence: RunEvidence; uncertain: boolean; reply: string; reply_cut: boolean; tokens: number; unknown_usage: number;
    check: Verdict | 'none';
  } | null;
}
export type Decision = 'pending' | 'approved' | 'rejected';
export interface SkillRevision {
  skill_id: string; revision: number; digest: string; created_by: string; status: Decision;
  created_at: string; decided_at: string | null;
  draft: { id: string; description: string; instructions: string; keywords: string[] };
  source?: { agent_id: string; run_id: string; request?: string; other_requests?: number; would_load?: number } | null;
  changes?: string | null;  // Against the newest approved revision, while this one is pending.
  results?: { loaded: number; checked: number; passed: number } | null;  // Among recent runs.
}
export interface SkillAssignment {
  id: string; agent_id: string; skill_id: string; revision: number; created_by: string;
  status: Decision; created_at: string; decided_at: string | null;
}
export interface SkillCatalog { revisions: SkillRevision[]; assignments: SkillAssignment[] }
export type SubscriptionId = 'claude' | 'codex';
export type CloudId = 'openai' | 'anthropic';
export type ProviderId = CloudId | SubscriptionId;
// Where a key is, never any part of it: set up outside Arogo, saved in Arogo, or absent.
export interface CloudKeys { storage: boolean; providers: Record<CloudId, 'host' | 'saved' | null> }
export interface LocalSetup {
  running: boolean; models: { model: string; size_bytes: number }[]; memory_bytes: number | null;
  recommended: { model: string; size_bytes: number; installed: boolean };
  download: { state: 'downloading' | 'done' | 'failed'; completed: number; error: string | null } | null;
}
export interface SubscriptionStatus {
  installed: boolean; safety_check: 'passed' | 'failed' | null;
  account: { connected: boolean; method: string; plan: string | null } | null;
  signin: { state: 'waiting' | 'connected' | 'failed'; url: string | null } | null;
  limit: { used_percent: number | null; resets_at: string | null; blocked: 'limit' | 'paid_usage' | null } | null;
  error: { code: string; message: string } | null;
}
export interface ModelPreference { mode: 'profile' | 'auto' | 'model'; model: string | null; provider?: ProviderId | null }
export interface Spending {
  limit_usd: 0 | string; spent_usd: 0 | string; held_usd: 0 | string; available_usd: 0 | string;
  revision: number; suspended: boolean; profiles: Record<string, string>;
  configuration_error: { code: string; message: string } | null;
  subscriptions?: Partial<Record<SubscriptionId, { requests: number; unknown_usage: number; input_tokens: number; output_tokens: number }>>;
  authorizations: Record<string, { provider: ProviderId; model: string; active: number; profile_digest: string; price_revision: string }>;
  models: { provider: 'openai' | 'anthropic'; model: string; digest: string; current: boolean;
    price_revision: string; valid_until: string; input_bound: number; max_output_tokens: number;
    rates_usd_per_million: Record<string, 0 | string> }[];
}
export interface LocalModel {
  provider: string; model: string; available: boolean; unavailable_reason: string | null;
  context_tokens: number; tools: boolean; thinking: boolean; parameters: string | null;
  quantization: string | null; tier: string; tier_source: string; memory_estimate_bytes: number | null;
  observed: { calls: number; output_tokens_per_second: number | null; mean_duration_ms: number } | null;
}
export interface ModelCatalog {
  models: LocalModel[]; memory_budget_bytes: number | null; memory_budget_source: string | null;
  preferences: Record<string, ModelPreference>;
}
export interface Health {
  providers: string[];
  live_inference: boolean;
  provider_error: { code: string; message: string } | null;
}
export interface VoicePreference { voice_uri: string | null; auto_read: boolean }
export interface SpeechSettings {
  transcription: { available: boolean; reason: string | null; max_seconds: number };
  preferences: Record<string, VoicePreference>;
}
export class ApiError extends Error {
  constructor(public code: string, message: string) { super(message); }
}
let csrf: string | null = null;
export function setCsrf(value: string | null) { csrf = value; }
export function authHeaders(): Record<string, string> { return csrf ? { 'X-Arogo-CSRF': csrf } : {}; }
export async function request<T>(path: string, body?: unknown, method?: 'DELETE'): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, method ? { method, headers: authHeaders() } : body === undefined ? { cache: 'no-store' } : {
      method: 'POST', headers: { 'Content-Type': 'application/json', ...authHeaders() }, body: JSON.stringify(body),
    });
  } catch {
    throw new ApiError('network', 'Arogo is unreachable. Refresh the conversation before sending again.');
  }
  const value = await response.json().catch(() => null);
  if (!response.ok) {
    if (response.status === 401 && path !== '/session') window.dispatchEvent(new Event('arogo-locked'));
    throw new ApiError(value?.error?.code ?? 'request_failed', value?.error?.message ??
      'The request could not be completed. Please try again.');
  }
  return value as T;
}
// Backend messages carry UTC times; show them in the reader's own time zone.
export const localTimes = (text: string) =>
  text.replace(/\d{4}-\d\d-\d\dT[\d:.]+\+00:00/g, time => new Date(time).toLocaleString());
export function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    if (['provider_unavailable', 'provider_timeout'].includes(error.code))
      return 'Your local model is unavailable. Make sure Ollama is running, then try again.';
    if (error.code === 'model_not_installed')
      return 'This local model is not installed. Start Arogo with an installed model.';
    // Older history is left out automatically; only one oversized reply reaches this.
    if (error.code === 'context_limit')
      return 'This reply grew larger than what this agent can read at once. ' +
        'Ask for a smaller step, or start a new conversation from the header.';
    // output_limit and token_limit messages say what was reached and which setting to raise.
    if (['step_limit', 'execution_timeout'].includes(error.code))
      return 'The reply reached its execution limit. Try a shorter or simpler request.';
    if (error.code === 'agent_busy') return 'This agent is still working. Please wait for its reply.';
    if (error.code === 'tool_arguments') return 'That request could not be completed. Try rephrasing it.';
    if (error.code === 'interrupted') return 'The app restarted before this reply finished. You can send a new message.';
    if (error.code === 'cancelled') return 'This reply was stopped. Nothing was retried.';
    if (error.code === 'no_active_run') return 'There is no reply in progress to stop.';
    if (error.code === 'skill_unapproved') return 'Approve the skill first, then its assignment.';
    if (['model_unavailable', 'no_compatible_model'].includes(error.code)) return error.message;
  }
  return error instanceof Error ? localTimes(error.message) : 'Something went wrong. Please try again.';
}
export const agentPath = (id: string) => `/agents/${encodeURIComponent(id)}/messages`;
