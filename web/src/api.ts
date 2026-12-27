import type { WizardCatalog } from "./panel/types";
import type { Capabilities as PanelCapabilities, PanelTranscript, Setup as PanelSetup, NativeTimeline, SegmentChange, LayerChange, ResourceChange, CaptionFont, PanelPreferences } from "./panel/types";
import { getToken, ensureFreshToken, handleUnauthorized, setToken } from "./auth";

export const BASE = "/api";
const RESUMABLE_FROM = 100 * 1024 ** 2;   // nginx accepts at most 500 MB in one request; pieces are 8 MB

type JobCacheListener = () => void;
const jobCacheListeners = new Set<JobCacheListener>();

export function subscribeJobCacheInvalidation(listener: JobCacheListener): () => void {
  jobCacheListeners.add(listener);
  return () => jobCacheListeners.delete(listener);
}

export function invalidateJobCache(): void {
  jobCacheListeners.forEach(listener => listener());
}

function isJobMutation(url: string, init?: RequestInit): boolean {
  const method = (init?.method || "GET").toUpperCase();
  if (["GET", "HEAD", "OPTIONS"].includes(method)) return false;
  const pathname = new URL(url, window.location.origin).pathname;
  if (!pathname.startsWith(`${BASE}/jobs`)) return false;
  // Validation is read-only despite using POST, so it must not churn the list cache.
  return !pathname.endsWith("/validate");
}

export interface Job {
  id: string;
  dir: string;
  raw_name?: string;
  plan_name: string;
  render: {
    status: string; progress: number; message: string;
    output?: string; preview: boolean;
  };
  generate: {
    status: string; stage: string; message: string;
    cost_usd: number; input_tokens: number; output_tokens: number; model: string;
  };
  versions: string[];
  plan?: any;
  has_transcript?: boolean;
}

export type PremiereMode = "editable_plan" | "rendered_video" | "plan_and_render" | "saved_project" | "reveal";
export interface PremiereStatus {
  available?: boolean;
  message?: string | null;
  capability: { available: boolean; local_launch_supported: boolean; version: string | null; bundle_id: string | null; app_path: string | null };
  editable_plan: "ready" | "stale" | "missing";
  final_render: "final" | "preview_only" | "missing" | "outdated";
  saved_project: "linked" | "outdated" | "not_linked";
  project_state: "not_linked" | "linked_current" | "linked_outdated" | "missing";
  render_name: string | null;
  xml_name: string;
  srt_name: string;
  project_name?: string;
  artifact_hashes?: { plan?: string; xml?: string; srt?: string; render?: string | null };
  changed_hashes?: Record<string, { linked: string | null; current: string | null }>;
  warnings: string[];
  bridge?: {
    available: boolean; protocol_version: number;
    state: "not_connected" | "waiting_for_premiere" | "paired" | "completed" | "partial" | "failed" | "stale";
    operation_id?: string; expires_at_unix?: number;
    bridge?: { kind?: string; version?: string; premiere_version?: string | null };
    receipt?: any;
  };
}

export interface Transcript {
  file_hash: string;
  cache_key?: string;
  model_size?: string;
  requested_language?: string;
  correction_count?: number;
  language: string;
  duration: number;
  words: { w: string; start: number; end: number; prob: number; reviewed?: boolean; original_w?: string }[];
  sentences: { text: string; start: number; end: number }[];
}

export interface EffectPreset {
  id: string; motion: string; light: string; label: string;
  description: string; needs_framing_review: boolean; strong_accent: boolean;
  energy?: number; mood?: string; best_roles?: string[]; category?: string; hint_color?: string;
}

export interface CreativeResource {
  id: string; name: string; description: string; type: string; category: string;
  provider: string; engine: string; source_version: string | null;
  availability: "catalog-only" | "existing-pipeline" | "unsupported";
  integration_status: string; contexts: string[];
  license: { verified: boolean; commercial_use_approved: boolean; type: string | null };
  capabilities: Record<string, boolean | null>;
  parameters: { name: string; value_type: string; default: unknown; editable: boolean }[];
  preview_video: string | null; preview_poster: string | null;
  recommended_for: string[]; avoid_when: string[]; limitations: string[];
}

export interface CreativeResourcePage {
  schema_version: number; total: number; offset: number; limit: number; items: CreativeResource[];
}

export interface RafieiStyle {
  preferred_effects: string[]; avoid_effects: string[];
  caption_emphasis_color: string; caption_emphasis_alt_color: string;
  opening_title: boolean;
  watermark: { text: string; font: string; position: string; opacity: number; size: number };
  credit_lower_third: { text: string; font: string; show_on_intro: boolean };
}

export interface Correction {
  index: number;
  old: string;
  new: string;
  confidence: number;
  reason: string;
  type?: string;
}

export interface Corrections {
  auto_applied: Correction[];
  suggestions: Correction[];
}

export interface GenerateStatus {
  status: string; stage: string; message: string;
  cost_usd: number; input_tokens: number; output_tokens: number; model: string;
  asr_engine: string; asr_fallback_reason: string; asr_audio_seconds: number; asr_cost_usd: number;
  correction_model: string;
}

export interface FontEntry {
  id: string; kind: string; name?: string; family?: string; style?: string;
  filename?: string; sha256?: string; review_state: string;
  metadata?: { family: string; style: string; weight: number; license?: string;
    license_url?: string; glyph_count: number;
    persian_coverage: { supported: boolean; missing: string[] };
    latin_coverage: { supported: boolean; missing: string[] } };
  extracted_text?: string; ocr_note?: string;
  font_candidates?: { family: string; confidence: string; basis: string }[];
  copied_text?: string; font_name?: string; source?: any;
}
export interface FontLibrary { version: number; candidates: FontEntry[]; approved: FontEntry[] }
export interface StyleDraft { id: string; name: string; state: string; source: any; evidence: any[]; profile: any }
export interface StyleProfile { style_id: string; version: number; name: string; state: string; source: any; profile: any; evidence: any[] }
export interface StyleLibraryData { drafts: StyleDraft[]; profiles: StyleProfile[] }
export interface PlanStyleSelection { style_id: string | null; version: number | null; name: string | null; selected: boolean; default_hidden: boolean }
export interface LearnedStyleProfile {
  exists: boolean; active: boolean; enabled: boolean; sample_count: number;
  metrics: Record<string, unknown>; confidence: Record<string, unknown>;
  preset_overrides: Record<string, unknown>;
}

export interface LibraryAsset {
  filename: string; category: "broll" | "music" | "sfx"; path: string;
  tags: string[]; mood?: string; energy?: number;
  duration_sec?: number; description?: string;
}
export interface LibraryData {
  counts: { broll: number; music: number; sfx: number };
  assets: LibraryAsset[];
}

export interface MusicStatus {
  attached: boolean;
  file: string | null;
  name: string | null;
  duration_s: number;
  volume_level: number;
  fade_in_seconds: number;
  fade_out_seconds: number;
  status: "idle" | "queued" | "running" | "done" | "error";
  progress: number;
  message: string;
  output: string | null;
  mixed_from: string | null;
  technical_qc?: { loudness_lufs: number | null; true_peak_dbfs: number | null; warnings: string[] } | null;
}

export interface CloudProvider { id: string; name: string; enabled: boolean; connected: boolean; status: string; capabilities: Record<string, boolean> }
export interface CloudFile { id: string; name: string; mime_type: string; size: number | null; is_folder: boolean; native: boolean; kind: "video" | "image" | "audio" | null; modified: string | null; thumbnail: string | null; duration: number | null; width: number | null; height: number | null }
export interface CloudTransfer { id: string; state: "queued" | "connecting" | "fetching_metadata" | "downloading" | "validating" | "completed" | "failed" | "cancelled"; provider: string; file_id: string; filename: string; kind: string; size: number | null; bytes: number | null; error: string | null; error_code: string | null; attachment_id: string | null; reused: boolean | null; retryable: boolean | null; speed: number | null }
export interface TranscriptionPrefs { engine: "auto" | "elevenlabs" | "whisper"; whisper_model: string; elevenlabs_usd_per_hour: number; long_video_minutes: number; models: string[] }
export interface StudioFile { id: string; name: string; kind: "video" | "audio" | "image"; size: number; created_at: string; source: "upload" | "cloud" | "output" | "discovery"; folder?: "discovery"; conversation_id: string; conversation_title: string }
export interface StudioFiles { files: StudioFile[]; usage: number; quota: number | null }
export interface StudioAttachment { id: string; kind: "video" | "image" | "audio"; filename: string; mime_type: string; size_bytes: number }
export type DirectSource = { project_id?: string; motion_id?: string; version?: number; conversation_id?: string; attachment_id?: string };
export type DirectPage = { id: string; name: string; username: string; avatar?: string };
export type DirectStatus = { configured: boolean; connected: boolean; revoked?: boolean; warning?: string | null; workspace?: { id: string; name: string };
  user?: { name: string }; pages?: DirectPage[]; flows?: { id: string; name: string }[] };
export type DirectSuggestion = { suggestion_id?: string; title: string; caption: string; smart?: boolean; keyword: string; promise: string; message: string; message2?: string;
  button?: { type: "link"; label: string; url: string } | null; public_replies: string[]; follow_gate?: boolean };
export type DirectJob = { id: string; kind: "handoff" | "publish"; status: "queued" | "processing" | "ready" | "publishing" | "scheduled" | "published" | "failed";
  progress?: number; note?: string; error?: string | null; post_id?: string | null; permalink?: string | null; direct_url?: string | null; open_url?: string | null;
  smart_dm?: { active: boolean; keyword: string } | null };
export type AgentMode = "lite" | "medium" | "pro" | "claude";
export interface StudioAgentRun { id: string; message_id: string; agent_mode: AgentMode; status: string; plan?: {summary: string; steps: {tool: string; label: string}[]}; error?: string;
  pro?: { spent_credits?: number; budget_credits?: number; turns?: number; calls?: number; elevenlabs_credits?: number } }
export interface StudioMessage { id: number; role: "user" | "assistant"; content: string; attachments: string[]; created_at: string; agent_mode?: AgentMode; agent_run_id?: string }
export interface StudioProject {
  id: string; conversation_id: string; engine: "localize" | "talking" | "motion";
  title: string; status: string; external_ref?: string; current_version: number;
  state: Record<string, any>; created_at: string; updated_at: string;
}
export interface StudioAction { id: string; project_id?: string; kind: string; status: string; payload: any; estimated_cost_usd?: number | null }
export interface StudioConversation {
  id: string; title: string; language: string; status_voice_enabled: boolean; state: Record<string, any>;
  created_at: string; updated_at: string; messages?: StudioMessage[]; projects?: StudioProject[]; actions?: StudioAction[];
  /** The server's own answer to "is anything working for this chat" (any process: the API, the worker, a narration, a motion graphic). */
  busy?: boolean;
  agent_runs?: StudioAgentRun[];
  /** Credits the whole chat used (the agent, Lite / Medium and every engine it started), from the credit ledger. */
  credits_used?: number;
  /** The work stopped because the credit ran out; it continues after a top-up. */
  credit_stop?: boolean;
  /** Present when only the newest messages were asked for: whether older ones exist and the event sequence their history starts after. */
  messages_has_more?: boolean; events_from?: number;
}
/** What a motion graphic lets the person change, as the server reads it from the project: every field, its current value and the options it accepts. */
export interface MotionField {
  key: string; group: string; label: string; type: "text" | "textarea" | "select" | "color" | "number" | "font"; value: string | number; impact: string;
  maxlength?: number; min?: number; max?: number; step?: number; help?: string; disabled?: boolean; scene?: number; options?: { value: string; label: string; latin?: boolean }[];
}
export interface ProFont {
  id: string; label: string; family: string; css_families: string[]; vendor: string; designer: string; category: string; mood: string[]; best_for: string[]; avoid_for: string[];
  pairs_with: string[]; note: string; weights: number[]; axes: Record<string, [number, number]>; latin: boolean; persian_digits: boolean; builtin: boolean; license: string;
  faces: { css_family: string; weight: string; variable: boolean; axes: Record<string, [number, number]>; url: string }[]; specimen_url: string;
}
export interface MotionEditable { groups: { id: string; title: string; fields: MotionField[] }[]; busy: boolean; version: number | null; reason?: string }
export type HomeStatus = "running" | "needs_input" | "failed" | "ready" | "draft";
export interface HomeRecent { id: string; title: string; updated_at: string; kind: string; kind_label: string; status: HomeStatus; status_label: string; thumb: string | null }
export type HomeSuggestion = { kind: "prompt"; label: string; prompt: string; reason?: string } | { kind: "open"; label: string; conversation_id: string; reason?: string };
/** The InstaGPT page as the header button shows it; `connected` is null while the server could not tell yet (never read as "not connected"). */
export interface InstagramSummary { connected: boolean | null; username: string | null; followers: number | null; follows: number | null; media_count: number | null; picture: string | null }
export interface StudioHome { recent: HomeRecent[]; suggestions: HomeSuggestion[]; suggestions_ready?: boolean; instagpt: InstagramSummary & { chats: string[] } }
export interface StudioEvent { id: number; seq: number; type: string; data: Record<string, any>; created_at: string }

/** Motion graphics made in chat (app/motion_graphic.py). */
export interface MotionVersion { n: number; created_at: number; change: string; notes: string[]; title: string; summary: string; format: "vertical" | "horizontal" | "square"; duration: number; width: number; height: number; }
export interface MotionGraphic {
  id: string; conversation_id: string; status: "queued" | "writing" | "checking" | "rendering" | "needs_input" | "completed" | "failed"; stage: string;
  progress: number; message: string; questions: string[]; error: string | null; request: string; versions: MotionVersion[]; current: number; active: boolean; updated_at: number; snapshots?: { n: number; headline: string; t: number; v?: number }[]; log: { key: string; text: string; state: "active" | "done" | "note"; at: number; done_at?: number; detail?: string; request?: string; media?: string[] }[]; eta_s: number | null; eta_at: number | null;
}

/** Long-video content discovery (app/long_video.py). */
export type CandidateStatus = "discovered" | "selected" | "editing" | "rendering" | "completed" | "failed";
export interface DiscoveryCandidate {
  preview_ready?: boolean;
  id: string; title: string; summary: string; hook: string; hook_source: string; category: string; rationale: string; score: number;
  ranges: [number, number][]; estimated_duration: number; status: CandidateStatus; hidden: boolean;
  child_conversation_id: string | null; child_project_id: string | null; child_stale?: boolean; revisions: { revision: number }[]; problems?: string[];
}
export interface DiscoveryAnalysis {
  id: string; conversation_id: string; filename: string; duration: number; language: string | null; stage: string; message: string; error: string | null;
  transcription_status: string; discovery_status: string; transcript_version: string | null; analysis_version: number;
  progress: { processed_s: number; duration_s: number; percent: number; eta_s: number | null };
  estimate: { model: string; transcription_s: number; total_s: number } | null; media: { width?: number; height?: number; has_audio: boolean };
  running: boolean; interrupted: boolean; transcript_tail: { id: string; start: number; end: number; text: string }[]; chunks: number; enhanced_chunks: number;
  candidates: DiscoveryCandidate[];
  /** The steps of the work (server-stored, so a refreshed page shows exactly what was seen). */
  steps?: DiscoveryStepRecord[];
}
export interface DiscoveryStepRecord {
  key: string; label: string; state: "active" | "done" | "failed" | "stopped"; at: number; done_at?: number; narration?: string; note?: string; progress?: number;
  log: { at: number; text: string }[];
}

/** Plain-language Creative Plan built by the backend from the real analysis (app/creative_plan.py). */
export interface PlanConcept { id: string; name: string; angle: string; hook: string; style: string; selected: boolean; why: string }
export interface PlanContent {
  kind: "talking"; captions_only?: boolean; goal: string; audience: string; message: string; tone: string;
  concept: { name: string; angle: string };
  hook: { text: string; highlight: string[] };
  structure: { role: string; intent: string; visual: string; sentence: number | null; at: string; text: string }[];
  duration_s: number;
  style: { id: string; label: string; summary: string; complexity: string };
  look: { preset: string; grade: Record<string, number>; accent_color: string; accent_name?: string; accent_auto?: boolean; accent_user?: boolean; accent_known?: boolean; caption_font: string; film_font?: string; film_font_label?: string; film_font_supported?: boolean; zoom: number; key_moments: boolean;
  key_moment_effect: string; cold_open: boolean; cold_open_sentence: number | null; zoom_enabled: boolean; zoom_base: number; zoom_close: number; bottom_shade?: number;
  grade_auto?: boolean; framing?: { auto: boolean; shift_x: number; shift_y: number };
  moments: { sentence: number; title: string }[] };
  captions: string; motion: string; broll: string; pictures: { sentence: number; title: string; source: string; new: boolean }[];
  audio: { music: string; music_path?: string; mix?: MusicMix; voice: string; sfx: string };
  brand: { name: string; tagline: string; cta: string; logo: { enabled: boolean; motion: string; has_logo: boolean } };
  format: { aspect: string; resolution: string; fps: number };
  engines: string[];
  estimate: { render: { low_s: number; high_s: number; samples: number } | null; paid_media: boolean; new_images?: number; note: string };
  concepts: PlanConcept[];
  timeline_edits: Record<string, { text?: string; start?: number; end?: number; deleted?: boolean; x?: number; y?: number; scale?: number; color?: string }>;
  broll_edits: Record<string, { source: PictureSource; media?: string; library?: string; visual?: string; label?: string }>;
  style_options: { id: string; label: string; summary: string; complexity: string }[];
  frames?: Record<string, string>;
}
export interface PlanVersion { id: string; n: number; source: string; note: string; created_at: number; fingerprint: string; content: PlanContent }
export interface PlanState { versions: PlanVersion[]; approved_id: string | null }
export type PlanEdits = Partial<{
  hook: string; hook_highlight: string[]; look: string; accent_color: string; accent_auto: boolean; caption_font: string; film_font?: string; zoom: number; bottom_shade: number;
  key_moments: boolean; logo_enabled: boolean; logo_motion: string; name: string; tagline: string; cta: string;
  concept_id: string; style: string; timeline_edits: PlanContent["timeline_edits"]; broll_edits: PlanContent["broll_edits"];
  music: string; music_mix: Partial<MusicMix>;
  cold_open: boolean; cold_open_sentence: number | null; key_moment_effect: string; zoom_enabled: boolean; zoom_base: number; zoom_close: number;
  grade_auto: boolean; brightness: number; contrast: number; saturation: number; temperature: number; framing_auto: boolean; shift_x: number; shift_y: number;
}>;
/** The music bed's mix: level under the voice (dB), fades (seconds) and automatic lowering while someone speaks. */
export interface MusicMix { volume_db: number; fade_in: number; fade_out: number; duck: boolean }
/** Engine-neutral project timeline (app/project_document.py). Read-only in this phase. */
export interface DocElement {
  id: string; type: string; start: number; end: number; label: string; text: string;
  source: { kind?: string; label?: string; file?: string | null; in?: number; out?: number };
  props: Record<string, any>; edit: { via: ("plan" | "chat" | "timeline" | "advanced")[]; note: string };
}
export interface DocTrack { id: string; kind: string; label: string; elements: DocElement[] }
/** The plan rendered without captions: what the timeline edits captions on (see app/clean_base.py). */
export interface CleanBase { state: "ready" | "building" | "missing" | "failed" | "unsupported"; key?: string; reason?: string }

export interface ProjectDocument {
  schema: number; engine: string; style: string; canvas: { width: number; height: number; fps: number };
  duration: number; content_duration: number; tracks: DocTrack[];
  /** synced: true = the video was rendered from exactly this timeline; false = it was not; null = unknown. */
  basis: { plan_version: number | null; rendered_version: number | null; workflow: string | null; synced: boolean | null };
  stale_edits: string[]; edit_count: number; notes: string[];
}
export type PictureSource = "upload" | "library" | "ai" | "hidden";
export interface PictureOp { slot: number; source?: PictureSource; media?: string; library?: string; visual?: string; label?: string; reset?: boolean }
export interface LibraryPicture { path: string; name: string; tags: string[] }
export interface TimelineOp { id: string; text?: string; start?: number; end?: number; deleted?: boolean; reset?: boolean; x?: number; y?: number; scale?: number; color?: string }
export interface BrandProfile {
  name: string; tagline: string; cta: string; accent_color: string; caption_font: string; logo_motion: string;
  answered: string[]; has_logo: boolean; updated_at: number | null;
}

const ADMIN_VIEW_KEY = "admin_view_as";
/** The person whose chat an administrator opened (admin lists -> a chat link): the administrator acts as that person there (view, download, send, edit, approve); the server ignores it for non-administrators. */
export function getAdminViewAs(): string { try { return sessionStorage.getItem(ADMIN_VIEW_KEY) || ""; } catch { return ""; } }
export function setAdminViewAs(id: string | null): void {
  try { if (id) sessionStorage.setItem(ADMIN_VIEW_KEY, id); else sessionStorage.removeItem(ADMIN_VIEW_KEY); } catch { /* private mode */ }
  // media and download links cannot carry the header: the same id rides in a session cookie the server honours only for administrators
  if (typeof document !== "undefined") document.cookie = id ? `admin_view_as=${encodeURIComponent(id)}; path=/; samesite=lax${location.protocol === "https:" ? "; secure" : ""}` : "admin_view_as=; path=/; max-age=0";
  if (typeof document !== "undefined") document.documentElement.toggleAttribute("data-admin-view", Boolean(id));
}
// a tab without an admin view clears a cookie left from another tab's view, so the administrator's own pages never run as someone else
if (typeof document !== "undefined") { if (getAdminViewAs()) { document.documentElement.setAttribute("data-admin-view", ""); setAdminViewAs(getAdminViewAs()); } else document.cookie = "admin_view_as=; path=/; max-age=0"; }

export async function authFetch(url: string, init?: RequestInit): Promise<Response> {
  await ensureFreshToken();
  const token = getToken();
  const headers = new Headers(init?.headers);
  const viewing = getAdminViewAs();
  if (viewing && !headers.has("X-Admin-View-As") && !url.includes("/admin/")) headers.set("X-Admin-View-As", viewing);
  if (token && !headers.has("Authorization")) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  const r = await fetch(url, { ...init, headers });
  if (r.status === 401) handleUnauthorized();
  if (r.ok && isJobMutation(url, init)) invalidateJobCache();
  return r;
}

export async function aiAdminRequest<T>(path: string, init?: RequestInit): Promise<T> {
  return j<T>(await authFetch(`${BASE}/admin/ai${path}`, init));
}

/** The owner (user id) of a chat, for an administrator; null for everyone else or when the chat does not exist. */
export async function adminChatOwner(conversationId: string): Promise<string | null> {
  try { const r = await authFetch(`${BASE}/admin/manage/conversations/${encodeURIComponent(conversationId)}?messages=1`); if (!r.ok) return null; const d = await r.json(); return d?.conversation?.user ? String(d.conversation.user) : null; }
  catch { return null; }
}

export async function adminManageRequest<T>(path: string, init?: RequestInit): Promise<T> {
  return j<T>(await authFetch(`${BASE}/admin/manage${path}`, init));
}

export async function renderCloudAdminRequest<T>(path: string, init?: RequestInit): Promise<T> {
  return j<T>(await authFetch(`${BASE}/admin/render-cloud${path}`, init));
}

export async function aiAdminCsv(query: string): Promise<void> {
  const response = await authFetch(`${BASE}/admin/ai/logs.csv?${query}`);
  if (!response.ok) { await j(response); return; }
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a"); link.href = url; link.download = "ai-requests.csv"; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function authenticatedObjectUrl(url: string): Promise<string> {
  const response = await authFetch(url);
  if (!response.ok) {
    const message = await response.text().catch(() => "");
    throw new Error(`${response.status} ${message || response.statusText}`);
  }
  return URL.createObjectURL(await response.blob());
}

async function j<T>(r: Response): Promise<T> {
  if (!r.ok) {
    const t = await r.text().catch(() => "");
    let msg = t;
    try { const d = JSON.parse(t).detail; msg = typeof d === "string" ? d : (d && typeof d.message === "string" ? d.message : JSON.stringify(d)); } catch { /* raw text */ }
    throw new Error(`${r.status}${msg ? ` ${msg}` : ` ${r.statusText || "Request failed"}`}`);
  }
  if (r.status === 204) return undefined as T;
  try {
    return await r.json() as T;
  } catch {
    throw new Error(`Server returned an invalid JSON response (${r.status} ${r.statusText})`);
  }
}

/** One piece of a resumable upload with the bytes that left the device reported as they go (a fetch only says "done"): the bar moves smoothly on a slow link. */
async function putChunk(url: string, body: Blob, onBytes: (sent: number) => void, signal?: AbortSignal): Promise<Response> {
  await ensureFreshToken();
  return new Promise<Response>((resolve, reject) => {
    if (signal?.aborted) { reject(new Error("Upload was cancelled")); return; }
    const xhr = new XMLHttpRequest();
    const abort = () => xhr.abort();
    signal?.addEventListener("abort", abort, { once: true });
    const done = () => signal?.removeEventListener("abort", abort);
    xhr.open("PUT", url);
    xhr.setRequestHeader("content-type", "application/octet-stream");
    const token = getToken();
    if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);
    xhr.upload.onprogress = event => { if (event.lengthComputable) onBytes(event.loaded); };
    xhr.onload = () => { done(); resolve(new Response(xhr.responseText, { status: xhr.status, statusText: xhr.statusText })); };
    xhr.onerror = () => { done(); reject(new Error("Upload failed: network error")); };
    xhr.onabort = () => { done(); reject(new Error(signal?.aborted ? "Upload was cancelled" : "Upload failed: network error")); };
    xhr.send(body);
  });
}

async function uploadWithProgress<T>(url: string, body: FormData,
  onProgress?: (percent: number) => void, signal?: AbortSignal): Promise<T> {
  await ensureFreshToken();
  return new Promise<T>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    if (signal?.aborted) {
      reject(new Error("Upload was cancelled"));
      return;
    }
    const abort = () => xhr.abort();
    const cleanup = () => signal?.removeEventListener("abort", abort);
    xhr.open("POST", url);
    signal?.addEventListener("abort", abort, { once: true });
    const token = getToken();
    if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);
    xhr.upload.onprogress = event => {
      if (event.lengthComputable && onProgress) {
        onProgress(Math.min(100, Math.round(event.loaded / event.total * 100)));
      }
    };
    xhr.onerror = () => { cleanup(); reject(new Error("Upload failed: network error")); };
    xhr.onabort = () => { cleanup(); reject(new Error("Upload was cancelled")); };
    xhr.onload = () => {
      cleanup();
      if (xhr.status === 401) {
        try { handleUnauthorized(); } catch (error) { reject(error); }
        return;
      }
      let data: any;
      try { data = JSON.parse(xhr.responseText); }
      catch {
        reject(new Error(`Server returned an invalid JSON response (${xhr.status} ${xhr.statusText})`));
        return;
      }
      if (xhr.status < 200 || xhr.status >= 300) {
        const detail = data?.detail;
        reject(new Error(`${xhr.status} ${typeof detail === "string" ? detail : JSON.stringify(detail ?? xhr.statusText)}`));
        return;
      }
      resolve(data as T);
    };
    xhr.send(body);
  });
}

export interface LocalizeLine {
  i: number;
  start: number;
  end: number;
  en: string;
  fa: string;
  kind: "speech" | "lyrics" | "cta";
}

export interface TalkingReelState {
  status: "idle" | "running" | "paused" | "canceled" | "ready" | "done" | "error";
  stage: string;
  message: string;
  progress: number;
  hook: string;
  hook_highlight: string[];
  name: string;
  title: string;
  music: string | null;
  cta: string;
  style: string;
  suggested_style?: string | null;
  suggested_style_reason?: string;
  analysis_ready?: boolean;
  hook2?: string;
  captions?: { i: number; text: string }[];
  storyboard?: { i: number; title: string; visual_type: string; narrative_role?: string; motion_style?: string; why?: string }[];
  timeline?: { id: string; sentence: number; title: string; kind: "key_moment"; order: number }[];
  key_moments?: { i: number; text: string }[];
  render_settings?: TalkingRenderSettings;
  visual_beats?: { title: string; visual_type: string; start: number; end: number; registry_refs?: string[] }[];
  catalog_reviewed?: number;
  visual_qc?: { passed: boolean; problems: string[]; samples: number; mean_scene_change: number };
  slots?: { i: number; label: string; source: "upload" | "library" | "ai" | "card"; file: string | null }[];
  output: string | null;
  logo_uploaded?: boolean;
  duration?: number;
  shots?: number;
}

export interface TalkingEffect { fx: string; start: number; end: number; text?: string; [option: string]: string | number | undefined }
export interface EffectOption { key: string; label: string; type: "number" | "choice" | "color"; default?: number | string; min?: number; max?: number; step?: number; choices?: string[] }
export interface EffectSpec { id: string; title: string; description: string; text?: { label: string; default: string }; options: EffectOption[] }
export interface TalkingEffects { catalog: EffectSpec[]; available: boolean; plan: TalkingEffect[]; error: string }

export interface TalkingRenderSettings {
  bottom_shade?: number;
  effects?: TalkingEffect[];
  grade: { brightness: number; contrast: number; saturation: number; temperature: number; vignette: number; auto?: boolean };
  framing?: { auto: boolean; shift_x: number; shift_y: number };
  zoom: { enabled: boolean; amount: number; base_scale: number; close_scale: number };
  key_moments_enabled: boolean;
  first_key_moment_enabled: boolean;
  first_key_moment_sentence: number | null;
  key_moment_effect: "grayscale_title" | "title_only" | "grayscale" | "none";
  title_color: string;
  outro_logo: { enabled: boolean; motion: "pop" | "fade" | "slide" | "none" };
  disabled_moments: string[];
}

export interface TalkingReelSummary {
  job_id: string;
  name: string | null;
  status: TalkingReelState["status"];
  stage: string;
  hook: string;
  output: string | null;
  updated_at: number;
}

export type LocalizeBoxColour = "black" | "white" | "red" | "blue" | "green";

export interface LocalizeProject {
  id: string;
  name: string;
  status: "queued" | "analyzing" | "ready" | "rendering" | "paused" | "canceled" | "done" | "error";
  stage: string;
  message: string;
  progress: number;
  cta_number: string;
  music: string | null;
  voice_provider: "elevenlabs";
  voice_id?: string;
  voice_style?: string;
  caption_box?: LocalizeBoxColour | null;
  title_box?: LocalizeBoxColour | null;
  end_card?: boolean;
  end_card_seconds?: number;
  title: string;
  title_emojis: string;
  lines: LocalizeLine[];
  output: string | null;
  cost_usd: number;
  created_at: number;
}

export type LocalizeSummary = Pick<LocalizeProject, "id" | "name" | "status" | "stage" | "message" | "title" | "output" | "progress" | "created_at"> & {
  updated_at?: number;
};

export const api = {
  async panelCapabilities(): Promise<PanelCapabilities> {
    return j(await authFetch(`${BASE}/panel/capabilities`));
  },
  async panelWizardCatalog(): Promise<WizardCatalog> {
    return j(await authFetch(`${BASE}/panel/wizard/catalog`));
  },
  async panelTitleIdea(text: string): Promise<{ title: string }> {
    return j(await authFetch(`${BASE}/panel/wizard/title`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ text }) }));
  },
  wizardSampleUrl(file: string): string { return `${BASE}/panel/wizard/sample/${encodeURIComponent(file)}`; },
  async panelTalkingStills(id: string, attachmentId: string, title: string): Promise<Record<string, string>> {
    const out: { stills: Record<string, string> } = await j(await authFetch(`${BASE}/panel/${id}/wizard/talking-stills`, { method: "POST",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ attachment_id: attachmentId, title }) }));
    return Object.fromEntries(Object.entries(out.stills).map(([k, v]) => [k, `${BASE}${v}`]));
  },
  async panelWizardAutofill(id: string, text: string, library: string[]): Promise<Record<string, unknown> & { why?: string }> {
    return j(await authFetch(`${BASE}/panel/${id}/wizard/autofill`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text, library: library.slice(0, 120) }) }));
  },
  libraryMusicUrl(file: string): string { return `${BASE}/panel/wizard/music/${encodeURIComponent(file)}`; },
  async createPanelDraft(): Promise<StudioConversation> {
    return j(await authFetch(`${BASE}/panel/draft`, { method: "POST" }));
  },
  async savePanelSetup(id: string, setup: PanelSetup): Promise<StudioConversation> {
    return j(await authFetch(`${BASE}/panel/${id}/setup`, { method: "PUT",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(setup) }));
  },
  async startPanelWork(id: string): Promise<{id: string; started: boolean}> {
    return j(await authFetch(`${BASE}/panel/${id}/start`, { method: "POST" }));
  },
  async panelPreferences(id: string): Promise<PanelPreferences> {
    return j(await authFetch(`${BASE}/panel/${id}/preferences`));
  },
  async savePanelPreferences(id: string, values: PanelPreferences): Promise<PanelPreferences> {
    return j(await authFetch(`${BASE}/panel/${id}/preferences`, {method: "PATCH",
      headers: {"Content-Type": "application/json"}, body: JSON.stringify(values)}));
  },
  async panelDraftMedia(id: string): Promise<StudioAttachment[]> {
    return j(await authFetch(`${BASE}/panel/${id}/media`));
  },
  async answerPanelMotion(id: string, answer: string): Promise<{ok: boolean}> {
    return j(await authFetch(`${BASE}/panel/${id}/motion/answer`, { method: "POST",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({answer}) }));
  },
  async panelSegments(id: string): Promise<NativeTimeline> {
    return j(await authFetch(`${BASE}/panel/projects/${id}/segments`));
  },
  async renderPanelSegments(id: string, version: number | null, preview: boolean): Promise<{status: string}> {
    return j(await authFetch(`${BASE}/panel/projects/${id}/segments/render`, { method: "POST",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ version, preview }) }));
  },
  async setPanelExport(id: string, change: {version: number | null; width: number; height: number; crf: number}): Promise<NativeTimeline> {
    return j(await authFetch(`${BASE}/panel/projects/${id}/export`, {method: "PATCH",
      headers: {"Content-Type": "application/json"}, body: JSON.stringify(change)}));
  },
  async panelCaptionFonts(persian: boolean, signal?: AbortSignal): Promise<CaptionFont[]> {
    return j(await authFetch(`${BASE}/panel/caption-fonts?persian=${persian}`, {signal}));
  },
  panelCaptionFontFile(family: string): string {
    return `${BASE}/panel/caption-fonts/file?${new URLSearchParams({family})}`;
  },
  async setPanelCaptionFont(id: string, version: number | null, font: CaptionFont | null): Promise<NativeTimeline> {
    return j(await authFetch(`${BASE}/panel/projects/${id}/caption-font`, {method: "PATCH",
      headers: {"Content-Type": "application/json"}, body: JSON.stringify({version, family: font?.family ?? null,
        font_id: font?.caption_font_id ?? null})}));
  },
  async applyPanelResource(id: string, change: ResourceChange): Promise<NativeTimeline> {
    return j(await authFetch(`${BASE}/panel/projects/${id}/resource`, { method: "PATCH",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(change) }));
  },
  async editPanelLayer(id: string, change: LayerChange): Promise<NativeTimeline> {
    return j(await authFetch(`${BASE}/panel/projects/${id}/layers`, { method: "PATCH",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(change) }));
  },
  async editPanelSegments(id: string, change: SegmentChange): Promise<NativeTimeline> {
    return j(await authFetch(`${BASE}/panel/projects/${id}/segments`, { method: "PATCH",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(change) }));
  },
  async panelTranscript(id: string): Promise<PanelTranscript> {
    return j(await authFetch(`${BASE}/panel/projects/${id}/transcript`));
  },
  async editPanelSentence(id: string, version_id: string, sentence: number, remove: boolean): Promise<{ok: boolean}> {
    return j(await authFetch(`${BASE}/panel/projects/${id}/transcript`, { method: "PATCH",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ version_id, sentence, remove }) }));
  },
  authenticatedObjectUrl,
  async downloadAuthenticated(url: string, filename: string, openInNewTab = false,
    onProgress?: (percent: number | null) => void): Promise<void> {
    // A download starts the moment it is clicked: the browser fetches the file itself (its own download bar, any size, no waiting for the whole
    // file to arrive in memory first). The read-only media cookie authenticates that request; only if it cannot be set does the old path run.
    if (!openInNewTab && !onProgress && url.startsWith(BASE + "/")) {
      try {
        await api.prepareMediaPlayback();
        const direct = document.createElement("a");
        direct.href = api.downloadUrl(url, filename);
        direct.download = filename;
        document.body.appendChild(direct);
        direct.click();
        direct.remove();
        return;
      } catch { /* fall through to the authenticated fetch below */ }
    }
    let objectUrl: string;
    if (onProgress) {
      const response = await authFetch(url);
      if (!response.ok) {
        const message = await response.text().catch(() => "");
        throw new Error(`${response.status} ${message || response.statusText}`);
      }
      const total = Number(response.headers.get("content-length")) || 0;
      const reader = response.body?.getReader();
      if (!reader) {
        onProgress(null);
        objectUrl = URL.createObjectURL(await response.blob());
      } else {
        const chunks: Uint8Array[] = [];
        let received = 0;
        onProgress(total ? 0 : null);
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          chunks.push(value);
          received += value.byteLength;
          onProgress(total ? Math.min(100, Math.round(received / total * 100)) : null);
        }
        objectUrl = URL.createObjectURL(new Blob(chunks as BlobPart[], { type: response.headers.get("content-type") || "application/octet-stream" }));
      }
    } else {
      objectUrl = await authenticatedObjectUrl(url);
    }
    if (openInNewTab) {
      const opened = window.open(objectUrl, "_blank", "noopener");
      if (!opened) URL.revokeObjectURL(objectUrl);
      else window.setTimeout(() => URL.revokeObjectURL(objectUrl), 60_000);
      return;
    }
    const link = document.createElement("a");
    link.href = objectUrl;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(objectUrl), 60_000);
  },
  async signup(email: string, name: string, password: string): Promise<{ access_token: string; refresh_token: string; user: { id: string; email: string; name: string } }> {
    const r = await fetch(`${BASE}/auth/signup`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ email, name, password }),
    });
    if (!r.ok) {
      const t = await r.text();
      let msg = t;
      try { msg = JSON.parse(t).detail; } catch {}
      throw new Error(msg);
    }
    const data = await r.json();
    setToken(data.access_token);
    return data;
  },
  async login(email: string, password: string): Promise<{ access_token: string; refresh_token: string; user: { id: string; email: string; name: string } }> {
    const r = await fetch(`${BASE}/auth/login`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ email, password }),
    });
    if (!r.ok) {
      const t = await r.text();
      let msg = t;
      try { msg = JSON.parse(t).detail; } catch {}
      throw new Error(msg);
    }
    const data = await r.json();
    setToken(data.access_token);
    return data;
  },
  async forgotPassword(email: string): Promise<{ ok: boolean; message: string; _dev_token?: string }> {
    const r = await fetch(`${BASE}/auth/forgot-password`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ email }),
    });
    const data = await r.json();
    if (!r.ok) throw new Error(data.detail || "Could not send the password reset email");
    return data;
  },
  async resetPassword(token: string, new_password: string): Promise<{ ok: boolean }> {
    const r = await fetch(`${BASE}/auth/reset-password`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ token, new_password }),
    });
    if (!r.ok) {
      const t = await r.text();
      let msg = t;
      try { msg = JSON.parse(t).detail; } catch {}
      throw new Error(msg);
    }
    return r.json();
  },
  async getMe(): Promise<{ id: string; email: string; name: string }> {
    return j(await authFetch(`${BASE}/auth/me`));
  },

  async createJob(video: File, plan?: File | string,
    onProgress?: (percent: number) => void, signal?: AbortSignal): Promise<{ job: Job; errors: string[] }> {
    const fd = new FormData();
    fd.append("video", video);
    if (plan instanceof File) fd.append("plan", plan);
    else if (typeof plan === "string") fd.append("plan_text", plan);
    return uploadWithProgress(`${BASE}/jobs`, fd, onProgress, signal);
  },
  async getJob(id: string, signal?: AbortSignal): Promise<Job> {
    return j(await authFetch(`${BASE}/jobs/${id}`, { signal }));
  },
  async listJobs(): Promise<Job[]> {
    return j(await authFetch(`${BASE}/jobs`));
  },
  async putPlan(id: string, plan: any): Promise<{ ok: boolean; errors?: string[] }> {
    const r = await authFetch(`${BASE}/jobs/${id}/plan`, {
      method: "PUT", headers: { "content-type": "application/json" },
      body: JSON.stringify({ plan }),
    });
    if (r.status === 422) return r.json();
    return j(r);
  },
  async validate(id: string, plan: any, signal?: AbortSignal): Promise<{ ok: boolean; errors: string[] }> {
    return j(await authFetch(`${BASE}/jobs/${id}/validate`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ plan }),
      signal,
    }));
  },
  async generatePlan(id: string, opts?: {
    style?: string; instruction?: string;
    whisper_model?: string; language?: string | null; use_saved_transcript?: boolean;
    transcribe_only?: boolean;
    transcription_hint?: string;
    asr_engine?: string;
    caption_font?: string;
    caption_font_id?: string;
    style_id?: string; style_version?: number;
    output_kind?: "reel" | "story" | "post";
    transition_style?: "auto" | "none" | "crossfade" | "directional" | "zoom";
    transition_request?: string;
  }): Promise<{ status: string; stage: string }> {
    return j(await authFetch(`${BASE}/jobs/${id}/generate-plan`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify(opts || {}),
    }));
  },
  async getStyleLibrary(): Promise<StyleLibraryData> { return j(await authFetch(`${BASE}/style-library`)); },
  async addStyleSnapshots(files: File[], name: string): Promise<StyleDraft> {
    const fd = new FormData(); files.forEach(file => fd.append("files", file)); fd.append("name", name);
    return j(await authFetch(`${BASE}/style-library/snapshots`, { method: "POST", body: fd }));
  },
  async addStyleVideo(file: File, name: string): Promise<StyleDraft> {
    const fd = new FormData(); fd.append("file", file); fd.append("name", name);
    return j(await authFetch(`${BASE}/style-library/video`, { method: "POST", body: fd }));
  },
  async addStyleFile(file: File, name: string): Promise<StyleDraft> {
    const fd = new FormData(); fd.append("file", file); fd.append("name", name);
    return j(await authFetch(`${BASE}/style-library/file`, { method: "POST", body: fd }));
  },
  async updateStyleDraft(id: string, draft: { name: string; profile: any }): Promise<StyleDraft> {
    return j(await authFetch(`${BASE}/style-library/drafts/${id}`, { method: "PUT",
      headers: { "content-type": "application/json" }, body: JSON.stringify(draft) }));
  },
  async approveStyleDraft(id: string): Promise<StyleProfile> {
    return j(await authFetch(`${BASE}/style-library/drafts/${id}/approve`, { method: "POST" }));
  },
  async forkStyleProfile(styleId: string, version: number): Promise<StyleDraft> {
    return j(await authFetch(`${BASE}/style-library/profiles/${styleId}/versions/${version}/draft`, { method: "POST" }));
  },
  async deleteStyleDraft(id: string): Promise<{ ok: boolean; id: string; state: string }> {
    return j(await authFetch(`${BASE}/style-library/drafts/${id}`, { method: "DELETE" }));
  },
  async deleteStyleProfile(styleId: string, version: number): Promise<{ ok: boolean; style_id: string; version: number; state: string }> {
    return j(await authFetch(`${BASE}/style-library/profiles/${styleId}/versions/${version}`, { method: "DELETE" }));
  },
  async getPlanStyleSelection(): Promise<PlanStyleSelection> {
    return j(await authFetch(`${BASE}/style/plan-selection`));
  },
  async setPlanStyleSelection(styleId: string | null, version: number | null): Promise<PlanStyleSelection & { ok: boolean }> {
    return j(await authFetch(`${BASE}/style/plan-selection`, {
      method: "PUT", headers: { "content-type": "application/json" },
      body: JSON.stringify({ style_id: styleId, version }),
    }));
  },
  async clearPlanStyleSelection(): Promise<PlanStyleSelection & { ok: boolean }> {
    return j(await authFetch(`${BASE}/style/plan-selection`, {
      method: "PUT", headers: { "content-type": "application/json" },
      body: JSON.stringify({ style_id: null, version: null, selected: false }),
    }));
  },
  async setPlanDefaultVisibility(hidden: boolean): Promise<{ ok: boolean; default_hidden: boolean }> {
    return j(await authFetch(`${BASE}/style/plan-default-visibility`, {
      method: "PUT", headers: { "content-type": "application/json" },
      body: JSON.stringify({ hidden }),
    }));
  },
  styleEvidenceUrl(asset: string): string { return `${BASE}/style-library/evidence/${encodeURIComponent(asset)}`; },
  async generateStatus(id: string, signal?: AbortSignal): Promise<GenerateStatus> {
    return j(await authFetch(`${BASE}/jobs/${id}/generate-plan/status`, { signal }));
  },
  async getTranscript(id: string, signal?: AbortSignal): Promise<Transcript> {
    return j(await authFetch(`${BASE}/jobs/${id}/transcript`, { signal }));
  },
  async putTranscriptCorrections(id: string, base_key: string,
    words: { index: number; text: string; start?: number; end?: number }[]): Promise<Transcript> {
    return j(await authFetch(`${BASE}/jobs/${id}/transcript/corrections`, {
      method: "PUT", headers: { "content-type": "application/json" },
      body: JSON.stringify({ base_key, words }),
    }));
  },
  async listEffects(signal?: AbortSignal): Promise<EffectPreset[]> {
    return j(await authFetch(`${BASE}/effects`, { signal }));
  },
  async planCreativeResources(id: string, signal?: AbortSignal): Promise<{ version: number | null; plan: any; effects: { id: string; name: string }[]; transitions?: { id: string; name: string }[] }> {
    return j(await authFetch(`${BASE}/jobs/${encodeURIComponent(id)}/creative-resources`, { signal }));
  },
  async previewCreativeResources(id: string, plan: any): Promise<{ status: string }> {
    return j(await authFetch(`${BASE}/jobs/${encodeURIComponent(id)}/creative-resources/preview`, {
      method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ plan }),
    }));
  },
  async applyResourceOperations(id: string, operations: Record<string, unknown>[], baseVersion: number | null, basePlan: any): Promise<{ ok: boolean; plan: any; version: number }> {
    return j(await authFetch(`${BASE}/jobs/${encodeURIComponent(id)}/operations`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ operations, base_version: baseVersion, base_plan: basePlan, source: "user_ui" }),
    }));
  },
  async searchCreativeResources(query: string, availability: string, offset = 0, signal?: AbortSignal): Promise<CreativeResourcePage> {
    const params = new URLSearchParams({ q: query, offset: String(offset), limit: "12" });
    if (availability) params.set("availability", availability);
    return j(await authFetch(`${BASE}/creative-resources?${params}`, { signal }));
  },
  async listFonts(signal?: AbortSignal): Promise<string[]> {
    const data = await j<{ fonts: string[] }>(await authFetch(`${BASE}/fonts`, { signal }));
    return data.fonts;
  },
  async getFontLibrary(): Promise<FontLibrary> {
    return j(await authFetch(`${BASE}/font-library`));
  },
  async addFontTextReference(body: { name: string; copied_text: string; font_name?: string; visual_reference?: string }): Promise<FontEntry> {
    return j(await authFetch(`${BASE}/font-library/text`, { method: "POST",
      headers: { "content-type": "application/json" }, body: JSON.stringify(body) }));
  },
  async addFontImage(file: File): Promise<FontEntry> {
    const fd = new FormData(); fd.append("image", file);
    return j(await authFetch(`${BASE}/font-library/image`, { method: "POST", body: fd }));
  },
  async addFontFile(file: File): Promise<FontEntry> {
    const fd = new FormData(); fd.append("font", file);
    return j(await authFetch(`${BASE}/font-library/font`, { method: "POST", body: fd }));
  },
  async approveFont(id: string): Promise<FontEntry> {
    return j(await authFetch(`${BASE}/font-library/${id}/approve`, { method: "POST" }));
  },
  async deleteFont(id: string): Promise<{ ok: boolean; id: string; state: string }> {
    return j(await authFetch(`${BASE}/font-library/${id}`, { method: "DELETE" }));
  },
  fontFileUrl(id: string, candidate = false): string {
    return candidate ? `${BASE}/font-library/candidates/${id}/file` : `${BASE}/font-library/fonts/${id}/file`;
  },
  async getMyEffects(): Promise<any> {
    return j(await authFetch(`${BASE}/my-effects`));
  },
  async putMyEffects(data: any): Promise<any> {
    return j(await authFetch(`${BASE}/my-effects`, {
      method: "PUT", headers: { "content-type": "application/json" },
      body: JSON.stringify(data),
    }));
  },
  async getRafieiStyles(): Promise<RafieiStyle> {
    return j(await authFetch(`${BASE}/rafiei-styles`));
  },
  async selectRafieiStyle(styleId: string | null): Promise<{ ok: boolean; selected_rafiei_style: string | null }> {
    return j(await authFetch(`${BASE}/my-effects/select-rafiei`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ style_id: styleId }),
    }));
  },
  async getCorrections(id: string, signal?: AbortSignal): Promise<Corrections> {
    return j(await authFetch(`${BASE}/jobs/${id}/corrections`, { signal }));
  },
  async acceptCorrection(id: string, body: {
    base_key: string; index: number; old: string; new: string;
    start?: number; end?: number; save_to_glossary?: boolean;
  }): Promise<any> {
    return j(await authFetch(`${BASE}/jobs/${id}/corrections/accept`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    }));
  },
  async rejectCorrection(id: string, body: { index: number; old: string }): Promise<any> {
    return j(await authFetch(`${BASE}/jobs/${id}/corrections/reject`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    }));
  },
  async render(id: string, preview: boolean, loudnorm = true): Promise<{ status: string }> {
    return j(await authFetch(`${BASE}/jobs/${id}/render?preview=${preview}&loudnorm=${loudnorm}`, { method: "POST" }));
  },
  async renderStatus(id: string, signal?: AbortSignal) {
    return j<{
      status: string; progress: number; message: string;
      output?: string; preview: boolean; versions: string[];
    }>(await authFetch(`${BASE}/jobs/${id}/render/status`, { signal }));
  },
  premiereUrl(id: string) { return `${BASE}/jobs/${id}/premiere`; },
  premiereXmlUrl(id: string) { return `${BASE}/jobs/${id}/premiere.xml`; },
  premiereCaptionsUrl(id: string) { return `${BASE}/jobs/${id}/premiere/captions`; },
  premiereReportUrl(id: string) { return `${BASE}/jobs/${id}/premiere/report`; },
  async premiereReport(id: string, signal?: AbortSignal) {
    return j<any>(await authFetch(`${BASE}/jobs/${id}/premiere/report`, { signal }));
  },
  async premiereStatus(id: string) {
    return j<PremiereStatus>(await authFetch(`${BASE}/jobs/${id}/premiere/status`));
  },
  async openPremiere(id: string, mode: PremiereMode, confirmPreview = false) {
    return j<{ status: string; message: string }>(await authFetch(`${BASE}/jobs/${id}/premiere/open`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ mode, confirm_preview: confirmPreview }),
    }));
  },
  async linkPremiereProject(id: string) {
    return j<{ status: string; project_name: string; message?: string }>(await authFetch(`${BASE}/jobs/${id}/premiere/link-project`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ project_name: `ai-render-${id}-clean.prproj` }),
    }));
  },
  async startPremiereBridge(id: string, forceRefresh = false) {
    return j<{ operation_id: string; pairing_code: string; state: string; expires_in_seconds: number; bridge_kind: string }>(
      await authFetch(`${BASE}/jobs/${id}/premiere/bridge/session`, {
        method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ force_refresh: forceRefresh }),
      }));
  },
  async runQC(id: string): Promise<{ status: string }> {
    return j(await authFetch(`${BASE}/jobs/${id}/qc/run`, { method: "POST" }));
  },
  async qcStatus(id: string) {
    return j<{
      status: string; message: string; current_round: number;
      total_issues: number; fixed_issues: number;
      issues: any[]; changes: any[];
    }>(await authFetch(`${BASE}/jobs/${id}/qc/status`));
  },
  async applyQCFixes(id: string, issueIndices?: number[]): Promise<{ ok: boolean; changes: any[]; plan: any }> {
    return j(await authFetch(`${BASE}/jobs/${id}/qc/apply`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ issue_indices: issueIndices ?? null }),
    }));
  },
  async uploadMusic(id: string, file: File): Promise<{ ok: boolean; path: string }> {
    const fd = new FormData();
    fd.append("file", file);
    return j(await authFetch(`${BASE}/jobs/${id}/music/upload`, { method: "POST", body: fd }));
  },
  async generateMusic(id: string, prompt: string): Promise<{ ok: boolean; path: string }> {
    return j(await authFetch(`${BASE}/jobs/${id}/music/generate`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ prompt }),
    }));
  },
  async importLibraryMusic(id: string, filename: string): Promise<{ ok: boolean; path: string }> {
    const response = await authFetch(`${BASE}/library/music/${encodeURIComponent(filename)}/preview`);
    if (!response.ok) throw new Error(`Could not read library track (${response.status})`);
    return api.uploadMusic(id, new File([await response.blob()], filename));
  },
  musicPreviewUrl(id: string, filename?: string) {
    return `${BASE}/jobs/${id}/music/preview${filename ? `?filename=${encodeURIComponent(filename)}` : ""}`;
  },
  // Background music mixed into the render
  async getMusicStatus(id: string, signal?: AbortSignal): Promise<MusicStatus> {
    return j(await authFetch(`${BASE}/jobs/${id}/music/status`, { signal }));
  },
  attachMusic(id: string, file: File, onProgress?: (percent: number) => void): Promise<MusicStatus> {
    const fd = new FormData();
    fd.append("file", file);
    return uploadWithProgress(`${BASE}/jobs/${id}/music`, fd, onProgress);
  },
  async mixMusic(id: string, settings: { volume_level: number; fade_in_seconds: number; fade_out_seconds: number }): Promise<{ status: string }> {
    return j(await authFetch(`${BASE}/jobs/${id}/music/mix`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify(settings),
    }));
  },
  async removeMusic(id: string): Promise<{ ok: boolean }> {
    return j(await authFetch(`${BASE}/jobs/${id}/music`, { method: "DELETE" }));
  },
  musicMixPreviewUrl(id: string, settings: { volume_level: number; fade_in_seconds: number; fade_out_seconds: number }, nonce: number) {
    const q = new URLSearchParams({
      volume_level: String(settings.volume_level), fade_in_seconds: String(settings.fade_in_seconds),
      fade_out_seconds: String(settings.fade_out_seconds), t: String(nonce),
    });
    return `${BASE}/jobs/${id}/music/preview?${q}`;
  },
  // ── Denoise ──
  async startDenoise(id: string, strength = 0.5): Promise<{ status: string }> {
    return j(await authFetch(`${BASE}/jobs/${id}/denoise/start`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ strength }),
    }));
  },
  async triggerDenoise(id: string, strength: "light" | "medium" | "heavy", preserveVoice: boolean): Promise<{ status: string }> {
    return j(await authFetch(`${BASE}/jobs/${id}/denoise`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ strength, preserve_voice: preserveVoice }),
    }));
  },
  async getDenoiseCompare(id: string): Promise<{ original_url: string; denoised_url: string }> {
    return j(await authFetch(`${BASE}/jobs/${id}/denoise/compare`));
  },
  async applyDenoise(id: string): Promise<any> {
    return j(await authFetch(`${BASE}/jobs/${id}/denoise/apply`, { method: "POST" }));
  },
  async getDenoiseStatus(id: string): Promise<any> {
    return j(await authFetch(`${BASE}/jobs/${id}/denoise/status`));
  },
  async getDenoiseSamples(id: string): Promise<{ original_url: string; cleaned_url: string; offset_s: number; duration_s: number }> {
    return j(await authFetch(`${BASE}/jobs/${id}/denoise/samples`));
  },
  async approveDenoise(id: string): Promise<any> {
    return j(await authFetch(`${BASE}/jobs/${id}/denoise/approve`, { method: "POST" }));
  },
  async bypassDenoise(id: string, bypass: boolean): Promise<any> {
    return j(await authFetch(`${BASE}/jobs/${id}/denoise/bypass`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ bypass }),
    }));
  },
  async adjustDenoise(id: string, strength: number): Promise<{ status: string }> {
    return j(await authFetch(`${BASE}/jobs/${id}/denoise/adjust`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ strength }),
    }));
  },
  denoiseAudioUrl(id: string, which: "original" | "cleaned"): string {
    return `${BASE}/jobs/${id}/denoise/sample/${which}`;
  },

  rawUrl(id: string) { return `${BASE}/jobs/${id}/raw`; },
  exportUrl(id: string, fname: string) { return `${BASE}/jobs/${id}/exports/${fname}`; },
  planUrl(id: string) { return `${BASE}/jobs/${id}/plan.json`; },

  // ── Localization (Dropshipping) ──
  async listLocalize(): Promise<LocalizeSummary[]> {
    return j(await authFetch(`${BASE}/localize`));
  },
  async getLocalize(id: string): Promise<LocalizeProject> {
    return j(await authFetch(`${BASE}/localize/${id}`));
  },
  async createLocalize(video: File, ctaNumber: string, music: string | null,
    onProgress?: (percent: number) => void): Promise<LocalizeProject> {
    const fd = new FormData();
    fd.append("video", video);
    fd.append("cta_number", ctaNumber);
    if (music) fd.append("music", music);
    return uploadWithProgress(`${BASE}/localize`, fd, onProgress);
  },
  /** Narrators and speaking styles the person can pick for a Persian voice-over. */
  async localizeVoices(): Promise<{ voices: { id: string; name: string; note: string; clone?: boolean }[]; styles: { id: string; label: string }[] }> {
    return j(await authFetch(`${BASE}/localize/voices`));
  },
  /** Clone a voice from a recording made in the app or from an audio/video file; returns the job to poll. */
  async cloneVoice(file: Blob, filename: string, name: string, kind: "recording" | "file", onProgress?: (percent: number) => void): Promise<{ job: string }> {
    const fd = new FormData();
    fd.append("file", file, filename);
    fd.append("name", name);
    fd.append("kind", kind);
    fd.append("consent", "true");
    return uploadWithProgress(`${BASE}/localize/voices/clone`, fd, onProgress);
  },
  async cloneVoiceStatus(job: string): Promise<{ status: "working" | "done" | "failed"; message: string; error: string | null; voice: { id: string; name: string } | null }> {
    return j(await authFetch(`${BASE}/localize/voices/clone/${job}`));
  },
  async renameVoice(id: string, name: string): Promise<{ id: string; name: string }> {
    return j(await authFetch(`${BASE}/localize/voices/${encodeURIComponent(id)}`, { method: "PATCH", headers: { "content-type": "application/json" }, body: JSON.stringify({ name }) }));
  },
  /** The person's own text read by a narrator (ElevenLabs, Gemini or their cloned voice) in a delivery style; returns an object URL of the audio. */
  async previewVoice(id: string, text: string, style = ""): Promise<string> {
    const response = await authFetch(`${BASE}/localize/voices/${encodeURIComponent(id)}/preview`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ text, style }) });
    if (!response.ok) { let detail = ""; try { detail = (await response.json()).detail; } catch { /* no body */ } throw new Error(typeof detail === "string" && detail ? detail : `HTTP ${response.status}`); }
    return URL.createObjectURL(await response.blob());
  },
  async deleteVoice(id: string): Promise<void> {
    await j(await authFetch(`${BASE}/localize/voices/${encodeURIComponent(id)}`, { method: "DELETE" }));
  },
  fontSpecimenUrl(id: string): string { return `${BASE}/fonts/pro/specimen/${encodeURIComponent(id)}`; },
  async proFonts(): Promise<{ fonts: ProFont[] }> {
    return j(await authFetch(`${BASE}/fonts/pro`));
  },
  async editLocalize(id: string, body: Partial<Pick<LocalizeProject, "title" | "title_emojis" | "cta_number" | "music" | "voice_provider" | "voice_id" | "voice_style" | "caption_box" | "title_box" | "end_card" | "end_card_seconds">>
    & { lines?: { i: number; fa?: string; kind?: LocalizeLine["kind"] }[] }): Promise<LocalizeProject> {
    return j(await authFetch(`${BASE}/localize/${id}`, {
      method: "PATCH", headers: { "content-type": "application/json" }, body: JSON.stringify(body),
    }));
  },
  async analyzeLocalize(id: string): Promise<LocalizeProject> {
    return j(await authFetch(`${BASE}/localize/${id}/analyze`, { method: "POST" }));
  },
  async renderLocalize(id: string): Promise<LocalizeProject> {
    return j(await authFetch(`${BASE}/localize/${id}/render`, { method: "POST" }));
  },
  async pauseLocalize(id: string): Promise<LocalizeProject> {
    return j(await authFetch(`${BASE}/localize/${id}/pause`, { method: "POST" }));
  },
  async resumeLocalize(id: string): Promise<LocalizeProject> {
    return j(await authFetch(`${BASE}/localize/${id}/resume`, { method: "POST" }));
  },
  async cancelLocalize(id: string): Promise<LocalizeProject> {
    return j(await authFetch(`${BASE}/localize/${id}/cancel`, { method: "POST" }));
  },
  async deleteLocalize(id: string): Promise<void> {
    return j(await authFetch(`${BASE}/localize/${id}`, { method: "DELETE" }));
  },
  async getTalkingEffects(jobId: string): Promise<TalkingEffects> {
    return j(await authFetch(`${BASE}/jobs/${jobId}/talking-reel/effects`));
  },
  async previewTalkingEffect(jobId: string, item: TalkingEffect, t: number): Promise<string> {
    const response = await authFetch(`${BASE}/jobs/${jobId}/talking-reel/effects/preview`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ item, t }) });
    if (!response.ok) {
      const message = await response.json().then(value => String(value?.detail || ""), () => "");
      throw new Error(message || `${response.status} ${response.statusText}`);
    }
    return URL.createObjectURL(await response.blob());
  },
  async getTalkingReel(jobId: string): Promise<TalkingReelState> {
    return j(await authFetch(`${BASE}/jobs/${jobId}/talking-reel`));
  },
  async editTalkingReel(jobId: string, body: Partial<Pick<TalkingReelState, "hook" | "hook2" | "hook_highlight" | "name" | "title" | "music" | "cta" | "style" | "captions" | "storyboard" | "render_settings" | "key_moments">>): Promise<TalkingReelState> {
    return j(await authFetch(`${BASE}/jobs/${jobId}/talking-reel`, {
      method: "PATCH", headers: { "content-type": "application/json" }, body: JSON.stringify(body),
    }));
  },
  async renderTalkingReel(jobId: string, regenerate = false): Promise<TalkingReelState> {
    return j(await authFetch(`${BASE}/jobs/${jobId}/talking-reel/render?regenerate=${regenerate}`, { method: "POST" }));
  },
  async analyzeTalkingReel(jobId: string, style?: string): Promise<TalkingReelState> {
    const query = style ? `?style=${encodeURIComponent(style)}` : "";
    return j(await authFetch(`${BASE}/jobs/${jobId}/talking-reel/analyze${query}`, { method: "POST" }));
  },
  async pauseTalkingReel(jobId: string): Promise<TalkingReelState> {
    return j(await authFetch(`${BASE}/jobs/${jobId}/talking-reel/pause`, { method: "POST" }));
  },
  async resumeTalkingReel(jobId: string): Promise<TalkingReelState> {
    return j(await authFetch(`${BASE}/jobs/${jobId}/talking-reel/resume`, { method: "POST" }));
  },
  async cancelTalkingReel(jobId: string): Promise<TalkingReelState> {
    return j(await authFetch(`${BASE}/jobs/${jobId}/talking-reel/cancel`, { method: "POST" }));
  },
  async talkingReelMedia(jobId: string): Promise<string[]> {
    return j(await authFetch(`${BASE}/jobs/${jobId}/talking-reel/media`));
  },
  async uploadTalkingReelMedia(jobId: string, files: File[]): Promise<{ saved: string[]; media: string[] }> {
    const fd = new FormData();
    files.forEach(f => fd.append("files", f));
    return j(await authFetch(`${BASE}/jobs/${jobId}/talking-reel/media`, { method: "POST", body: fd }));
  },
  async deleteTalkingReelMedia(jobId: string, name: string): Promise<void> {
    return j(await authFetch(`${BASE}/jobs/${jobId}/talking-reel/media/${encodeURIComponent(name)}`, { method: "DELETE" }));
  },
  async uploadTalkingReelLogo(jobId: string, file: File): Promise<{ logo_uploaded: boolean }> {
    const fd = new FormData(); fd.append("file", file);
    return j(await authFetch(`${BASE}/jobs/${jobId}/talking-reel/logo`, { method: "POST", body: fd }));
  },
  async deleteTalkingReelLogo(jobId: string): Promise<void> {
    return j(await authFetch(`${BASE}/jobs/${jobId}/talking-reel/logo`, { method: "DELETE" }));
  },
  talkingReelLogoUrl(jobId: string): string { return `${BASE}/jobs/${jobId}/talking-reel/logo`; },
  async talkingReelStyles(): Promise<{ id: string; label: string }[]> {
    return j(await authFetch(`${BASE}/talking-reels/styles`));
  },
  async listTalkingReels(): Promise<TalkingReelSummary[]> {
    return j(await authFetch(`${BASE}/talking-reels`));
  },
  talkingReelOutputUrl(jobId: string): string { return `${BASE}/jobs/${jobId}/talking-reel/output`; },
  localizeOutputUrl(id: string): string { return `${BASE}/localize/${id}/output`; },
  localizeSourceUrl(id: string): string { return `${BASE}/localize/${id}/source`; },

  // ── Asset Library ──
  async getLibrary(): Promise<LibraryData> {
    return j(await authFetch(`${BASE}/library`));
  },
  async rescanLibrary(): Promise<{ ok: boolean; counts: Record<string, number> }> {
    return j(await authFetch(`${BASE}/library/rescan`, { method: "POST" }));
  },
  async uploadLibraryAsset(file: File, category: string, tags: string,
    mood?: string, energy?: number, description?: string): Promise<LibraryAsset> {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("category", category);
    fd.append("tags", tags);
    if (mood) fd.append("mood", mood);
    if (energy != null) fd.append("energy", String(energy));
    if (description) fd.append("description", description);
    return j(await authFetch(`${BASE}/library/upload`, { method: "POST", body: fd }));
  },
  async updateLibraryAsset(category: string, filename: string,
    body: { tags?: string[]; mood?: string; energy?: number; description?: string }): Promise<LibraryAsset> {
    return j(await authFetch(`${BASE}/library/${category}/${encodeURIComponent(filename)}`, {
      method: "PUT", headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    }));
  },
  async deleteLibraryAsset(category: string, filename: string): Promise<{ ok: boolean }> {
    return j(await authFetch(`${BASE}/library/${category}/${encodeURIComponent(filename)}`, { method: "DELETE" }));
  },
  libraryPreviewUrl(category: string, filename: string): string {
    return `${BASE}/library/${category}/${encodeURIComponent(filename)}/preview`;
  },
  // ── Style Learner ──
  async analyzeReference(file: File, onProgress?: (percent: number) => void): Promise<any> {
    const fd = new FormData(); fd.append("file", file);
    return uploadWithProgress(`${BASE}/style/analyze`, fd, onProgress);
  },
  async getLearnedProfile(): Promise<LearnedStyleProfile> {
    return j(await authFetch(`${BASE}/style/profile`));
  },
  async updateLearnedProfile(body: any): Promise<{ ok: boolean }> {
    return j(await authFetch(`${BASE}/style/profile`, {
      method: "PUT", headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    }));
  },
  async rebuildLearnedProfile(): Promise<any> {
    return j(await authFetch(`${BASE}/style/rebuild`, { method: "POST" }));
  },
  async resetLearnedProfile(): Promise<{ ok: boolean }> {
    return j(await authFetch(`${BASE}/style/reset`, { method: "POST" }));
  },
  async getFeedbackSummary(): Promise<any> {
    return j(await authFetch(`${BASE}/style/feedback`));
  },
  async getFewShotExamples(): Promise<{ examples: any[] }> {
    return j(await authFetch(`${BASE}/style/examples`));
  },
  async postPlanFeedback(id: string, events: any[]): Promise<{ ok: boolean; logged: number }> {
    return j(await authFetch(`${BASE}/jobs/${id}/feedback`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ events }),
    }));
  },
  async listReferenceAnalyses(): Promise<{ analyses: any[] }> {
    return j(await authFetch(`${BASE}/style/analyses`));
  },
  styleReferenceVideoUrl(refId: string): string {
    return `${BASE}/style/analyses/${encodeURIComponent(refId)}/video`;
  },
  async deleteReferenceAnalysis(filename: string): Promise<{ ok: boolean }> {
    return j(await authFetch(`${BASE}/style/analyses/${encodeURIComponent(filename)}`, { method: "DELETE" }));
  },

  async matchBroll(query: string, minDuration = 0): Promise<LibraryAsset[]> {
    const fd = new FormData();
    fd.append("query", query);
    fd.append("min_duration", String(minDuration));
    return j(await authFetch(`${BASE}/library/match/broll`, { method: "POST", body: fd }));
  },

  // ── Content Creator ──
  async createContent(prompt: string, content_type: string, language: string, style: string, provider: string,
                      creative_brief: { audience?: string; goal?: string; brand?: string; avoid?: string } = {}): Promise<{ job_id: string; storyboard: { scenes?: any[]; is_fallback?: boolean; [key: string]: any } }> {
    const result = await j<{ job_id: string; storyboard: { scenes?: any[]; is_fallback?: boolean; [key: string]: any } }>(await authFetch(`${BASE}/content/create`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ prompt, content_type, language, style, provider, creative_brief }),
    }));
    invalidateJobCache();
    return result;
  },
  async getStoryboard(id: string): Promise<any> {
    return j(await authFetch(`${BASE}/jobs/${id}/storyboard`));
  },
  async updateStoryboard(id: string, scenes: any[]): Promise<any> {
    return j(await authFetch(`${BASE}/jobs/${id}/storyboard`, {
      method: "PUT", headers: { "content-type": "application/json" },
      body: JSON.stringify({ scenes }),
    }));
  },
  async approveStoryboard(id: string, provider?: string, retryConfirmed = false): Promise<{ status: string }> {
    return j(await authFetch(`${BASE}/jobs/${id}/storyboard/approve`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ ...(provider ? { provider } : {}), retry_confirmed: retryConfirmed }),
    }));
  },
  async motionScenes(id: string): Promise<any> {
    return j(await authFetch(`${BASE}/jobs/${id}/motion-scenes`));
  },
  async createMotionScene(id:string, body:unknown):Promise<any> {
    return j(await authFetch(`${BASE}/jobs/${id}/motion-scenes`,{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(body)}));
  },
  async placeMotionScene(id:string,key:string,at:number,duration:number,sentenceIndex?:number):Promise<any> {
    return j(await authFetch(`${BASE}/jobs/${id}/motion-scenes/${key}/timeline`,{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({at,duration,sentence_index:sentenceIndex})}));
  },
  async getStoryboardStatus(id: string): Promise<{ state: string; scenes_done: number; scenes_total: number; cost_so_far: number | null; error?: string; warnings?: string[] } | null> {
    return j(await authFetch(`${BASE}/jobs/${id}/storyboard/status`));
  },
  async getProviders(signal?: AbortSignal): Promise<any[]> {
    return j(await authFetch(`${BASE}/content/providers`, { signal }));
  },
  async exportImage(id: string): Promise<Blob> {
    const r = await authFetch(`${BASE}/content/export-image/${id}`, { method: "POST" });
    if (!r.ok) throw new Error(`${r.status}`);
    return r.blob();
  },

  // ── Chat-first Video Studio ──
  /** The guide page's advisor: which engine fits what the person wants, why, and a ready prompt. */
  async engineAdvice(messages: { role: "user" | "assistant"; content: string }[]): Promise<{ steps: string[]; reply: string;
    question: { text: string; options: string[] } | null;
    recommendation: { engine: "lite" | "medium" | "pro" | "claude"; title: string; why: string; prompt: string; attach: string; tips: string[] } | null }> {
    return j(await authFetch(`${BASE}/studio/engine-advice`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ messages }) }));
  },
  async createStudioConversation(title = "گفتگوی جدید"): Promise<StudioConversation> {
    return j(await authFetch(`${BASE}/studio/conversations`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ title }) }));
  },
  async deleteStudioConversation(id: string): Promise<void> {
    await j(await authFetch(`${BASE}/studio/conversations/${id}`, { method: "DELETE" }));
  },
  async deleteStudioProject(id: string): Promise<void> {
    await j(await authFetch(`${BASE}/studio/projects/${id}`, { method: "DELETE" }));
  },
  async transcriptionPreferences(): Promise<TranscriptionPrefs> { return j(await authFetch(`${BASE}/studio/transcription-preferences`)); },
  async saveTranscriptionPreferences(engine: TranscriptionPrefs["engine"], whisper_model: string): Promise<TranscriptionPrefs> {
    return j(await authFetch(`${BASE}/studio/transcription-preferences`, { method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify({ engine, whisper_model }) }));
  },
  async studioFiles(): Promise<StudioFiles> { return j(await authFetch(`${BASE}/studio/files`)); },
  async deleteStudioFile(id: string): Promise<void> {
    await j(await authFetch(`${BASE}/studio/files/${encodeURIComponent(id)}`, { method: "DELETE" }));
  },
  /** The composer has the clip, or the person removed it: the chat stops waiting for it. */
  async settleStudioFile(conversationId: string, fileId: string): Promise<void> {
    await authFetch(`${BASE}/studio/conversations/${conversationId}/attachments/library/settle`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ file_id: fileId }) });
  },
  async attachStudioFile(conversationId: string, fileId: string, name = ""): Promise<StudioAttachment> {
    const url = `${BASE}/studio/conversations/${conversationId}/attachments/library`;
    const isClip = fileId.startsWith("clip:");
    const body = JSON.stringify({ file_id: fileId, defer: isClip, name: name.slice(0, 300) });
    const deadline = Date.now() + 10 * 60 * 1000;
    do {
      const response = await authFetch(url, {
        method: "POST", headers: { "content-type": "application/json" }, body,
        ...(isClip && { signal: AbortSignal.timeout(18_000) }),
      });
      if (response.status !== 202) return j(response);
      await response.body?.cancel();
      await new Promise(resolve => window.setTimeout(resolve, 3000));
    } while (Date.now() < deadline);
    throw new Error("آماده‌سازی کلیپ هنوز تمام نشده است. کمی بعد دوباره انتخابش کنید.");
  },
  async listStudioConversations(): Promise<StudioConversation[]> {
    return j(await authFetch(`${BASE}/studio/conversations`));
  },
  async openLegacyInStudio(engine: "motion" | "talking" | "localize", external_ref: string, title: string): Promise<StudioConversation> {
    return j(await authFetch(`${BASE}/studio/legacy/open`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ engine, external_ref, title }) }));
  },
  /** `messages` asks for only the newest N messages (the rest page in as the reader scrolls up); without it the whole chat comes back. */
  async getStudioConversation(id: string, options: { messages?: number } = {}): Promise<StudioConversation> {
    return j(await authFetch(`${BASE}/studio/conversations/${id}${options.messages ? `?messages=${options.messages}` : ""}`));
  },
  async olderStudioMessages(id: string, before: number | string, limit = 30): Promise<{ messages: StudioMessage[]; has_more: boolean; events_from: number }> {
    return j(await authFetch(`${BASE}/studio/conversations/${id}/messages?before=${before}&limit=${limit}`));
  },
  async motionEditable(id: string): Promise<MotionEditable> { return j(await authFetch(`${BASE}/studio/motion/${id}/editable`)); },
  async motionEdit(id: string, changes: Record<string, string | number>): Promise<{ changed: string[]; summary: string[] }> {
    return j(await authFetch(`${BASE}/studio/motion/${id}/edit`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ changes }) }));
  },
  async studioInstagram(signal?: AbortSignal): Promise<InstagramSummary> {
    return j(await authFetch(`${BASE}/studio/instagpt`, { signal }));
  },
  async studioHomeSuggestions(signal?: AbortSignal): Promise<{ suggestions: HomeSuggestion[] }> {
    return j(await authFetch(`${BASE}/studio/home/suggestions`, { signal }));
  },
  async studioHome(signal?: AbortSignal): Promise<StudioHome> {
    return j(await authFetch(`${BASE}/studio/home`, { signal }));
  },
  // DirectGPT (direct.rafiei.co): publish a finished video on Instagram with a smart comment / DM
  async directStatus(): Promise<DirectStatus> { return j(await authFetch(`${BASE}/integrations/direct/status`)); },
  async directStart(return_to: string): Promise<{url: string}> {
    return j(await authFetch(`${BASE}/integrations/direct/start`, {method: "POST", headers: {"content-type": "application/json"}, body: JSON.stringify({return_to})}));
  },
  async directComplete(body: {code: string; state: string; error: string}): Promise<{connected: boolean; cancelled?: boolean; message?: string; return_to: string; workspace?: {id: string; name: string}}> {
    return j(await authFetch(`${BASE}/integrations/direct/complete`, {method: "POST", headers: {"content-type": "application/json"}, body: JSON.stringify(body)}));
  },
  async directUnlink(): Promise<{connected: boolean}> { return j(await authFetch(`${BASE}/integrations/direct/link`, {method: "DELETE"})); },
  async directSuggest(source: DirectSource): Promise<DirectSuggestion> {
    return j(await authFetch(`${BASE}/integrations/direct/suggest`, {method: "POST", headers: {"content-type": "application/json"}, body: JSON.stringify({source})}));
  },
  async directHandoff(body: Record<string, unknown>): Promise<DirectJob> {
    return j(await authFetch(`${BASE}/integrations/direct/handoff`, {method: "POST", headers: {"content-type": "application/json"}, body: JSON.stringify(body)}));
  },
  async directPost(body: Record<string, unknown>): Promise<DirectJob> {
    return j(await authFetch(`${BASE}/integrations/direct/posts`, {method: "POST", headers: {"content-type": "application/json"}, body: JSON.stringify(body)}));
  },
  async directJob(kind: "posts" | "handoffs", id: string): Promise<DirectJob> { return j(await authFetch(`${BASE}/integrations/direct/jobs/${kind}/${encodeURIComponent(id)}`)); },
  async agentPreferences(): Promise<{default_agent_mode: AgentMode}> {
    return j(await authFetch(`${BASE}/studio/agent-preferences`));
  },
  async saveAgentPreferences(default_agent_mode: AgentMode): Promise<{default_agent_mode: AgentMode}> {
    return j(await authFetch(`${BASE}/studio/agent-preferences`, {method:"PUT",headers:{"content-type":"application/json"},body:JSON.stringify({default_agent_mode})}));
  },
  async resumeAgentRun(id: string, decision: "approve" | "retry" | "cancel") {
    return j(await authFetch(`${BASE}/studio/agent-runs/${id}/resume`, {method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({decision})}));
  },
  async updateStudioConversation(id: string, patch: { title?: string; status_voice_enabled?: boolean; execution_mode?: "auto" | "manual"; agent_mode?: AgentMode }): Promise<StudioConversation> {
    return j(await authFetch(`${BASE}/studio/conversations/${id}`, { method: "PATCH", headers: { "content-type": "application/json" }, body: JSON.stringify(patch) }));
  },
  async cloudProviders(): Promise<{ providers: CloudProvider[] }> { return j(await authFetch(`${BASE}/studio/cloud/providers`)); },
  async cloudFiles(provider: string, query: { folder?: string; q?: string; media?: string; page_token?: string | null; sort?: string }): Promise<{ files: CloudFile[]; next_page_token: string | null }> {
    const params = new URLSearchParams();
    Object.entries(query).forEach(([key, value]) => { if (value) params.set(key, value); });
    return j(await authFetch(`${BASE}/studio/cloud/${provider}/files?${params}`));
  },
  async cloudImport(provider: string, conversationId: string, fileIds: string[]): Promise<{ transfers: CloudTransfer[]; errors: { file_id: string; code: string; message: string }[] }> {
    return j(await authFetch(`${BASE}/studio/cloud/${provider}/import`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ conversation_id: conversationId, file_ids: fileIds }) }));
  },
  async cloudTransfer(conversationId: string, id: string): Promise<CloudTransfer> { return j(await authFetch(`${BASE}/studio/cloud/transfers/${id}?conversation_id=${encodeURIComponent(conversationId)}`)); },
  async cloudCancel(conversationId: string, id: string): Promise<CloudTransfer> { return j(await authFetch(`${BASE}/studio/cloud/transfers/${id}/cancel?conversation_id=${encodeURIComponent(conversationId)}`, { method: "POST" })); },
  async cloudRetry(conversationId: string, id: string): Promise<CloudTransfer> { return j(await authFetch(`${BASE}/studio/cloud/transfers/${id}/retry?conversation_id=${encodeURIComponent(conversationId)}`, { method: "POST" })); },
  /** Small files go in one request; big ones are sent in resumable pieces (up to 10 GB of video). */
  async uploadStudioMedia(id: string, file: File, onProgress?: (value: number) => void, signal?: AbortSignal): Promise<StudioAttachment> {
    if (file.size <= RESUMABLE_FROM) return this.uploadStudioAttachment(id, file, onProgress);
    const metadata = JSON.stringify({ filename: file.name, size: file.size, content_type: file.type || "application/octet-stream", last_modified: file.lastModified || 0 });
    if (/\.(mp4|mov|m4v|webm|mkv)$/i.test(file.name)) {
      const direct = `${BASE}/studio/conversations/${id}/r2-uploads`;
      const response = await authFetch(direct, {
        method: "POST", headers: { "content-type": "application/json" }, body: metadata, signal,
      });
      if (response.status !== 404 && response.status !== 503) {
        const started = await j<{ id: string; attachment?: StudioAttachment; parts: { start: number; end: number; url: string }[] }>(response);
        if (started.attachment) { onProgress?.(100); return started.attachment; }
        const pending = [...started.parts];
        let sendingParts = true;                                    // a failure while the pieces travel to storage (the phone cannot reach it) falls back to the server's own upload
        let processed = file.size - pending.reduce((bytes, part) => bytes + part.end - part.start, 0);
        onProgress?.(Math.floor(processed / file.size * 95));
        // Each piece goes with XMLHttpRequest so the bar moves with the bytes that left the phone (a piece is 16 MB: on a slow mobile upload one piece takes minutes,
        // and a bar that only moves when a whole piece is done sits at 0%). A piece that sends nothing for 20 s is a failed try.
        const total = file.size;
        const inFlight = new Map<number, number>();
        const shown = () => { let sent = processed; inFlight.forEach(value => { sent += value; }); onProgress?.(Math.min(95, Math.floor(sent / total * 95))); };
        const putPiece = (part: { start: number; end: number; url: string }) => new Promise<void>((resolve, reject) => {
          const xhr = new XMLHttpRequest();
          let stall: ReturnType<typeof setTimeout>;
          const arm = () => { clearTimeout(stall); stall = setTimeout(() => { xhr.abort(); reject(new Error("Storage is not receiving data from this network")); }, 20000); };
          const cancel = () => { clearTimeout(stall); xhr.abort(); reject(new Error("Upload was cancelled")); };
          const finish = (fn: () => void) => { clearTimeout(stall); signal?.removeEventListener("abort", cancel); inFlight.delete(part.start); fn(); };
          if (signal?.aborted) { reject(new Error("Upload was cancelled")); return; }
          signal?.addEventListener("abort", cancel, { once: true });
          xhr.open("PUT", part.url);
          xhr.upload.onprogress = event => { arm(); inFlight.set(part.start, event.loaded); shown(); };
          xhr.onload = () => finish(() => xhr.status >= 200 && xhr.status < 300 ? resolve() : reject(new Error(`Storage did not accept the video part (${xhr.status})`)));
          xhr.onerror = () => finish(() => reject(new Error("Storage connection failed")));
          xhr.onabort = () => finish(() => reject(new Error("Storage connection was aborted")));
          arm();
          xhr.send(file.slice(part.start, part.end));
        });
        try {
          await Promise.all(Array.from({ length: 6 }, async () => {
            for (let part = pending.shift(); part; part = pending.shift()) {
              for (let attempt = 0; ; attempt++) {
                try { await putPiece(part); break; }
                catch (error) {
                  if (signal?.aborted || attempt >= 3) throw error;
                  await new Promise(resolve => setTimeout(resolve, 600 * 2 ** attempt));
                }
              }
              processed += part.end - part.start;
              shown();
            }
          }));
          sendingParts = false;
          const statusUrl = `${direct}/${started.id}`;
          let result = await j<{ attachment?: StudioAttachment }>(await authFetch(`${statusUrl}/complete`, { method: "POST", signal }));
          while (!result.attachment) {
            await new Promise(resolve => setTimeout(resolve, 2000));
            result = await j(await authFetch(statusUrl, { signal }));
          }
          onProgress?.(100);
          return result.attachment;
        } catch (error) {
          if (signal?.aborted || !sendingParts) { if (signal?.aborted) await authFetch(`${direct}/${started.id}`, { method: "DELETE" }).catch(() => {}); throw error; }
          await authFetch(`${direct}/${started.id}`, { method: "DELETE" }).catch(() => {});
          onProgress?.(0);                                          // storage was unreachable from here: send the same file through the server instead
        }
      }
    }
    const base = `${BASE}/studio/conversations/${id}/uploads`;
    const started = await j<{ id: string; received: number; chunk_size: number }>(await authFetch(base, {
      method: "POST", headers: { "content-type": "application/json" },
      body: metadata }));
    let received = started.received;
    const chunk = started.chunk_size || 8 * 1024 ** 2;
    let failures = 0;
    onProgress?.(Math.round(received / file.size * 100));
    while (true) {
      if (signal?.aborted) { await authFetch(`${base}/${started.id}`, { method: "DELETE" }).catch(() => {}); throw new Error("Upload was cancelled"); }
      const end = Math.min(received + chunk, file.size);
      let response: Response;
      try {
        response = await putChunk(`${base}/${started.id}?offset=${received}`, file.slice(received, end), sent => onProgress?.(Math.min(99, Math.round((received + sent) / file.size * 100))), signal);
      } catch (error) {
        if (signal?.aborted) throw error;
        if (++failures > 8) throw new Error("Upload failed: the connection kept dropping. Choose the same file again to continue.");
        await new Promise(resolve => setTimeout(resolve, Math.min(15000, 1000 * 2 ** failures)));
        // The piece may or may not have arrived: ask the server where it is.
        const where = await authFetch(`${base}/${started.id}`).then(r => r.ok ? r.json() : null).catch(() => null);
        if (where) received = where.received;
        continue;
      }
      if (response.status === 409) { received = (await response.json().catch(() => ({})))?.detail?.received ?? received; continue; }
      if (response.status >= 500 && ++failures <= 8) { await new Promise(resolve => setTimeout(resolve, Math.min(15000, 1000 * 2 ** failures))); continue; }
      const result = await j<{ done: boolean; received?: number; attachment?: StudioAttachment }>(response);
      failures = 0;
      if (result.done && result.attachment) { onProgress?.(100); return result.attachment; }
      received = result.received ?? end;
      onProgress?.(Math.min(99, Math.round(received / file.size * 100)));
    }
  },
  async uploadStudioAttachment(id: string, file: File, onProgress?: (value: number) => void): Promise<StudioAttachment> {
    const form = new FormData(); form.append("file", file);
    return uploadWithProgress(`${BASE}/studio/conversations/${id}/attachments`, form, onProgress);
  },
  async studioProjectsOverview(): Promise<{ items: ProjectCard[] }> { return j(await authFetch(`${BASE}/studio/projects-overview`)); },
  async creditsMe(): Promise<CreditsState> { return j(await authFetch(`${BASE}/studio/credits`)); },
  async creditsUsage(page = 1, size = 30): Promise<CreditsUsage> { return j(await authFetch(`${BASE}/studio/credits/usage?page=${page}&size=${size}`)); },
  async creditsProject(id: string): Promise<CreditsBreakdown> { return j(await authFetch(`${BASE}/studio/credits/projects/${encodeURIComponent(id)}`)); },
  async creditsOrder(packageId: string): Promise<CreditOrder & { message: string; payment_url?: string; payment?: string }> { return j(await authFetch(`${BASE}/studio/credits/orders`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ package_id: packageId }) })); },
  async creditsCheck(id: string): Promise<CreditOrder> { return j(await authFetch(`${BASE}/studio/credits/orders/${encodeURIComponent(id)}/check`, { method: "POST" })); },
  async creditsOrders(): Promise<{ items: CreditOrder[] }> { return j(await authFetch(`${BASE}/studio/credits/orders`)); },
  async sendStudioMessage(id: string, content: string, attachment_ids: string[], options: { execution_mode?: "auto" | "manual"; manual_question_id?: string; render_target?: "server" | "browser"; agent_mode?: AgentMode } = {}): Promise<StudioMessage> {
    return j(await authFetch(`${BASE}/studio/conversations/${id}/messages`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ content, attachment_ids, ...options }) }));
  },
  async setProjectRenderTarget(id: string, target: "server" | "browser"): Promise<StudioProject> {
    return j(await authFetch(`${BASE}/studio/projects/${id}/render-target`, {method:"PATCH",headers:{"content-type":"application/json"},body:JSON.stringify({target})}));
  },
  async projectRenderCapabilities(): Promise<{device_render_hold:boolean}> {
    return j(await authFetch(`${BASE}/studio/render-capabilities`));
  },
  async browserProject(id: string): Promise<{renderer:string;revision:string;width:number;height:number;fps:number;durationInFrames:number;props:Record<string,unknown>;assets:{id:string;bytes:number}[]}> {
    return j(await authFetch(`${BASE}/studio/projects/${id}/browser-render`));
  },
  async saveBrowserProject(id: string, revision: string, blob: Blob) {
    const form=new FormData();form.append("file",blob,"device.mp4");
    return j(await authFetch(`${BASE}/studio/projects/${id}/browser-render/output?revision=${encodeURIComponent(revision)}`,{method:"POST",body:form}));
  },
  async confirmStudioAction(id: string): Promise<StudioAction> {
    return j(await authFetch(`${BASE}/studio/actions/${id}/confirm`, { method: "POST" }));
  },
  async cancelStudioAction(id: string): Promise<StudioAction> {
    return j(await authFetch(`${BASE}/studio/actions/${id}/cancel`, { method: "POST" }));
  },
  async cancelStudioProject(id: string): Promise<any> {
    return j(await authFetch(`${BASE}/studio/projects/${id}/cancel`, { method: "POST" }));
  },
  async acceptStudioOutput(id: string, candidate: string): Promise<any> {
    return j(await authFetch(`${BASE}/studio/projects/${id}/accept-output`, {method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({candidate})}));
  },
  async studioOutputs(id: string): Promise<{file: string; version: number}[]> {
    return j(await authFetch(`${BASE}/studio/projects/${id}/outputs`));
  },
  async resumeStudioProject(id: string, retryConfirmed: boolean = false): Promise<any> {
    return j(await authFetch(`${BASE}/studio/projects/${id}/resume`, { method: "POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({retry_confirmed:retryConfirmed}) }));
  },
  async updateStudioStoryboard(id: string, scenes: any[], voice?: { narrator?: string; voice_style?: string }): Promise<StudioProject> {
    return j(await authFetch(`${BASE}/studio/projects/${id}/storyboard`, { method: "PATCH", headers: { "content-type": "application/json" }, body: JSON.stringify({ scenes, ...voice }) }));
  },
  async chooseStudioDesign(id: string, body: { choice?: string; text?: string }): Promise<{ ok: boolean }> {
    return j(await authFetch(`${BASE}/studio/projects/${id}/design-choice`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) }));
  },
  async approveStudioPlan(id: string, versionId: string): Promise<StudioProject> {
    return j(await authFetch(`${BASE}/studio/projects/${id}/plan/approve`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ version_id: versionId }) }));
  },
  async editStudioPlan(id: string, versionId: string, edits: PlanEdits): Promise<StudioProject> {
    return j(await authFetch(`${BASE}/studio/projects/${id}/plan`, { method: "PATCH", headers: { "content-type": "application/json" }, body: JSON.stringify({ version_id: versionId, edits }) }));
  },
  async editStudioPictures(id: string, versionId: string, ops: PictureOp[]): Promise<StudioProject> {
    return j(await authFetch(`${BASE}/studio/projects/${id}/pictures`, { method: "PATCH", headers: { "content-type": "application/json" }, body: JSON.stringify({ version_id: versionId, ops }) }));
  },
  async uploadStudioPicture(id: string, file: File): Promise<{ name: string; size: number }> {
    const form = new FormData(); form.append("file", file);
    return j(await authFetch(`${BASE}/studio/projects/${id}/media`, { method: "POST", body: form }));
  },
  async panelMusic(): Promise<{path: string; name?: string; label?: string}[]> {
    return j(await authFetch(`${BASE}/studio/music`));
  },
  studioMusicUrl(path: string): string { return `${BASE}/studio/music/${encodeURIComponent(path.split("/").pop() || "")}`; },
  studioPictureUrl(id: string, slot: number): string { return `${BASE}/studio/projects/${id}/pictures/${slot}`; },
  async libraryPictures(): Promise<LibraryPicture[]> {
    return j(await authFetch(`${BASE}/studio/library/pictures`));
  },
  async editStudioTimeline(id: string, versionId: string, ops: TimelineOp[]): Promise<StudioProject> {
    return j(await authFetch(`${BASE}/studio/projects/${id}/timeline`, { method: "PATCH", headers: { "content-type": "application/json" }, body: JSON.stringify({ version_id: versionId, ops }) }));
  },
  /** Localize: where captions sit on the frame. Saved on the project only; it starts no render and no voice generation. */
  async editLocalizeCaptions(id: string, ops: TimelineOp[]): Promise<void> {
    await j(await authFetch(`${BASE}/studio/projects/${id}/localize-captions`, { method: "PATCH", headers: { "content-type": "application/json" }, body: JSON.stringify({ ops }) }));
  },
  async creditResume(id: string): Promise<{ resumed: boolean }> { return j(await authFetch(`${BASE}/studio/conversations/${id}/credit-resume`, { method: "POST" })); },
  async stopConversation(id: string): Promise<{ stopped: string[] }> { return j(await authFetch(`${BASE}/studio/conversations/${id}/stop`, { method: "POST" })); },
  async motionView(id: string): Promise<MotionGraphic> { return j(await authFetch(`${BASE}/studio/motion/${id}`)); },
  async motionRetry(id: string): Promise<void> { await j(await authFetch(`${BASE}/studio/motion/${id}/retry`, { method: "POST" })); },
  async motionStop(id: string): Promise<void> { await j(await authFetch(`${BASE}/studio/motion/${id}/stop`, { method: "POST" })); },
  async motionRevise(id: string, change: string): Promise<void> {
    await j(await authFetch(`${BASE}/studio/motion/${id}/revise`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ change }) }));
  },
  motionStepMediaUrl(id: string, path: string): string { return `${BASE}/studio/motion/${id}/step-media?path=${encodeURIComponent(path)}`; },
  motionSnapshotUrl(id: string, n: number): string { return `${BASE}/studio/motion/${id}/snapshot/${n}`; },
  motionMediaUrl(id: string, kind: "video" | "thumb" | "source" | "voice", version?: number): string { return `${BASE}/studio/motion/${id}/${kind}${version ? `?v=${version}` : ""}`; },
  async conversationDiscovery(conversationId: string): Promise<{ analysis: DiscoveryAnalysis | null }> {
    return j(await authFetch(`${BASE}/studio/conversations/${conversationId}/discovery`));
  },
  async discoveryView(id: string): Promise<DiscoveryAnalysis> { return j(await authFetch(`${BASE}/studio/discovery/${id}`)); },
  async discoveryResume(id: string): Promise<void> { await j(await authFetch(`${BASE}/studio/discovery/${id}/resume`, { method: "POST" })); },
  async discoveryStop(id: string): Promise<void> { await j(await authFetch(`${BASE}/studio/discovery/${id}/stop`, { method: "POST" })); },
  async discoveryMore(id: string, focus: string): Promise<void> {
    await j(await authFetch(`${BASE}/studio/discovery/${id}/more`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ focus }) }));
  },
  async editCandidate(id: string, candidateId: string, changes: Partial<Pick<DiscoveryCandidate, "title" | "hook" | "summary" | "category" | "hidden">> & { ranges?: [number, number][] }): Promise<DiscoveryCandidate> {
    return j(await authFetch(`${BASE}/studio/discovery/${id}/candidates/${candidateId}`, { method: "PATCH", headers: { "content-type": "application/json" }, body: JSON.stringify(changes) }));
  },
  async startCandidate(id: string, candidateId: string): Promise<{ conversation_id: string; created: boolean }> {
    return j(await authFetch(`${BASE}/studio/discovery/${id}/candidates/${candidateId}/start`, { method: "POST" }));
  },
  discoveryThumbUrl(id: string, candidateId: string): string { return `${BASE}/studio/discovery/${id}/candidates/${candidateId}/thumb`; },
  discoveryPreviewUrl(id: string, candidateId: string, version: number): string { return `${BASE}/studio/discovery/${id}/candidates/${candidateId}/preview?v=${version}`; },
  async studioDocument(id: string): Promise<ProjectDocument> {
    return j(await authFetch(`${BASE}/studio/projects/${id}/document`));
  },
  async startStudioCleanBase(id: string): Promise<CleanBase> {
    return j(await authFetch(`${BASE}/studio/projects/${id}/clean-base`, { method: "POST" }));
  },
  async studioCleanBase(id: string): Promise<CleanBase> {
    return j(await authFetch(`${BASE}/studio/projects/${id}/clean-base`));
  },
  studioCleanBaseUrl(id: string, key: string): string { return `${BASE}/studio/projects/${id}/clean-base?key=${encodeURIComponent(key)}`; },
  async studioFont(name: string): Promise<ArrayBuffer> {
    const response = await authFetch(`${BASE}/studio/fonts/${encodeURIComponent(name)}`);
    if (!response.ok) throw new Error("font");
    return response.arrayBuffer();
  },
  studioPlanFrameUrl(id: string, frame: string): string { return `${BASE}/studio/projects/${id}/plan/frames/${frame}`; },
  async getBrandProfile(): Promise<BrandProfile> {
    return j(await authFetch(`${BASE}/studio/profile`));
  },
  async updateBrandProfile(patch: Partial<Pick<BrandProfile, "name" | "tagline" | "cta" | "accent_color" | "caption_font" | "logo_motion">>): Promise<BrandProfile> {
    return j(await authFetch(`${BASE}/studio/profile`, { method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify(patch) }));
  },
  async uploadBrandLogo(file: File): Promise<BrandProfile> {
    const form = new FormData(); form.append("file", file);
    return j(await authFetch(`${BASE}/studio/profile/logo`, { method: "POST", body: form }));
  },
  brandLogoUrl(): string { return `${BASE}/studio/profile/logo`; },
  async previewStudioVoice(id: string, body: { text: string; narrator: string; voice_style: string }): Promise<string> {
    const response = await authFetch(`${BASE}/studio/projects/${id}/voice-preview`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
    if (!response.ok) throw new Error(`${response.status} ${(await response.text().catch(() => "")) || response.statusText}`);
    return URL.createObjectURL(await response.blob());
  },
  studioJobFileUrl(id: string, file: string): string { return `${BASE}/studio/projects/${id}/job-files/${file.split('/').map(encodeURIComponent).join('/')}`; },
  studioSceneAudioUrl(id: string, index: number): string { return `${BASE}/studio/projects/${id}/scenes/${index}/audio`; },
  studioOutputUrl(id: string): string { return `${BASE}/studio/projects/${id}/output`; },
  /** The same media URL served as an attachment (the server sets Content-Disposition for `download=1`): the browser saves it at once, in its own download bar. */
  downloadUrl(url: string, filename: string): string {
    return `${url}${url.includes("?") ? "&" : "?"}download=1&name=${encodeURIComponent(filename)}`;
  },
  async prepareMediaPlayback(): Promise<void> {
    await j(await authFetch(`${BASE}/studio/media-session`, {method:"POST", credentials:"same-origin"}));
  },
  studioAssetUrl(id: string, index: number): string { return `${BASE}/studio/projects/${id}/assets/${index}`; },
  studioAttachmentUrl(conversationId: string, attachmentId: string): string { return `${BASE}/studio/conversations/${conversationId}/attachments/${attachmentId}`; },
  studioEventAudioUrl(conversationId: string, eventSeq: number): string { return `${BASE}/studio/conversations/${conversationId}/events/${eventSeq}/audio`; },
  async streamStudioEvents(id: string, after: number, onEvent: (event: StudioEvent) => void, signal: AbortSignal): Promise<void> {
    const response = await authFetch(`${BASE}/studio/conversations/${id}/events?after=${after}`, { signal, headers: { "Last-Event-ID": String(after) } });
    if (!response.ok || !response.body) throw new Error(`${response.status} Could not connect to live events`);
    const reader = response.body.getReader(); const decoder = new TextDecoder(); let buffer = "";
    while (!signal.aborted) {
      const { value, done } = await reader.read(); if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let boundary: number;
      while ((boundary = buffer.indexOf("\n\n")) >= 0) {
        const block = buffer.slice(0, boundary); buffer = buffer.slice(boundary + 2);
        const line = block.split("\n").find(item => item.startsWith("data: "));
        if (line) { try { onEvent(JSON.parse(line.slice(6))); } catch { /* ignore malformed event */ } }
      }
    }
    // A proxy may close an otherwise healthy SSE response. Avoid a tight
    // reconnect loop that would repeatedly authenticate and query PostgreSQL.
    if (!signal.aborted) await new Promise(resolve => setTimeout(resolve, 750));
  },
  async studioEventHistory(id: string, after: number, signal: AbortSignal, before?: number): Promise<StudioEvent[]> {
    return j(await authFetch(`${BASE}/studio/conversations/${id}/event-history?after=${after}${before === undefined ? "" : `&before=${before}`}`, {signal}));
  },
};

export type CreditPackage = { id: string; title: string; credits: number; price: number; currency: string; active: boolean; sort: number };
export type CreditsState = { user_id: string; balance: number; used_total: number; granted_total: number; unlimited: boolean; tracked: boolean; enforce: boolean; initial_grant: number; exhausted: boolean; paid?: boolean; packages: CreditPackage[] };
export type CreditOrder = { id: string; user_id: string; package_id: string | null; credits: number; price: number; currency: string; status: "pending" | "paid" | "cancelled"; gateway: string | null; created_at: string; paid_at: string | null };
export type CreditEntry = { id: number; at: string; kind: string; amount: number; balance_after: number; request_id: string | null; route: string | null; model: string | null; conversation_id: string | null; project_id: string | null; project_kind: string | null; input_tokens: number | null; output_tokens: number | null; cache_tokens: number | null; note: string | null; actor: string | null };
export type CreditGroup = { id: string; title?: string | null; kind?: string | null; credits: number; calls: number; input_tokens: number; output_tokens: number; last_at: string };
export type CreditsUsage = { chats: CreditGroup[]; projects: CreditGroup[]; items: CreditEntry[]; total: number };
export type CreditsBreakdown = { by_model: { key: string | null; credits: number; calls: number; input_tokens: number; output_tokens: number; cache_tokens: number }[]; by_route: { key: string | null; credits: number; calls: number; input_tokens: number; output_tokens: number; cache_tokens: number }[]; total: number };

export type ProjectCard = { id: string; title: string; updated_at: string | null; kind: string; kind_label: string; status: "running" | "needs_input" | "failed" | "ready" | "draft"; status_label: string; thumb: string | null; projects: number; refs: string[] };
