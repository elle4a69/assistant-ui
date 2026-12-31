const getApiBase = () => {

  if (typeof window !== 'undefined') {

    // The native booking bundle can be embedded on a different website. In

    // that case its API must remain the booking application's API, rather than

    // resolving requests against the host website's origin.

    const bookingContainer = document.getElementById('booking-container');

    const configuredApiBase = bookingContainer?.dataset.apiBase?.trim();

    if (configuredApiBase) {

      return configuredApiBase.replace(/\/+$/, '');

    }



    const isLocalBrowser = window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1';

    // A production build must never call localhost on the viewer's computer,

    // even if a developer's VITE_API_BASE was present when the bundle was built.

    if (!isLocalBrowser) {

      return window.location.origin;

    }

    if (import.meta.env.VITE_API_BASE && import.meta.env.VITE_API_BASE.trim() !== '') {

      return import.meta.env.VITE_API_BASE;

    }

    return `${window.location.protocol}//${window.location.hostname}:8025`;

  }

  if (import.meta.env.VITE_API_BASE && import.meta.env.VITE_API_BASE.trim() !== '') {

    return import.meta.env.VITE_API_BASE;

  }

  return 'http://localhost:8025';

};



export const API_BASE = getApiBase();

export function getProviderAvatarUrl(pathOrUrl?: string): string {
  const target = pathOrUrl?.trim() || '/api/public/provider-avatar';
  if (/^https?:\/\//i.test(target)) {
    return target;
  }
  const normalizedPath = target.startsWith('/') ? target : `/${target}`;
  return `${API_BASE}${normalizedPath}`;
}

export function getParkingImageUrl(pathOrUrl?: string): string {
  const target = pathOrUrl?.trim();
  if (!target) {
    return '';
  }
  if (/^https?:\/\//i.test(target)) {
    return target;
  }
  const normalizedPath = target.startsWith('/') ? target : `/${target}`;
  return `${API_BASE}${normalizedPath}`;
}

export function getArrivalAssetUrl(pathOrUrl?: string): string {
  const target = pathOrUrl?.trim();
  if (!target) {
    return '';
  }
  if (/^https?:\/\//i.test(target)) {
    return target;
  }
  const normalizedPath = target.startsWith('/') ? target : `/${target}`;
  return `${API_BASE}${normalizedPath}`;
}

export function getApiAssetUrl(pathOrUrl?: string | null): string {
  return getArrivalAssetUrl(pathOrUrl ?? undefined);
}



export function extractApiErrorMessage(payload: unknown, fallback: string): string {
  const detail =
    payload && typeof payload === 'object' && 'detail' in payload
      ? (payload as { detail?: unknown }).detail
      : undefined;
  if (typeof detail === 'string' && detail.trim()) {
    return detail;
  }
  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) => {
        if (typeof item === 'string') return item.trim();
        if (item && typeof item === 'object') {
          const record = item as { msg?: unknown; message?: unknown };
          if (typeof record.msg === 'string' && record.msg.trim()) return record.msg.trim();
          if (typeof record.message === 'string' && record.message.trim()) return record.message.trim();
        }
        return '';
      })
      .filter((msg) => msg.length > 0);
    if (messages.length > 0) {
      return messages.join('; ');
    }
    return fallback;
  }
  if (detail && typeof detail === 'object') {
    const record = detail as { msg?: unknown; message?: unknown };
    if (typeof record.msg === 'string' && record.msg.trim()) return record.msg;
    if (typeof record.message === 'string' && record.message.trim()) return record.message;
    try {
      return JSON.stringify(detail);
    } catch {
      return fallback;
    }
  }
  return fallback;
}

const nativeFetch = globalThis.fetch.bind(globalThis);



async function apiFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {

  const response = await nativeFetch(input, init);

  const url = typeof input === 'string' ? input : input.toString();

  if (response.status === 401 && !url.includes('/api/auth/login')) {

    window.dispatchEvent(new Event('admin-auth-required'));

  }

  return response;

}



export type AuthRole = 'admin' | 'user' | null;

function normalizeAuthRole(role: unknown, fallback: AuthRole = null): AuthRole {
  if (role === 'admin' || role === 'user') return role;
  if (role === 'employee') return 'user';
  return fallback;
}

export interface AuthStatusResponse {
  authenticated: boolean;
  role?: AuthRole;
  username?: string | null;
  canLogout?: boolean;
}

export async function getAdminAuthStatus(): Promise<AuthStatusResponse> {
  const response = await apiFetch(`${API_BASE}/api/auth/status`, {
    credentials: 'same-origin',
    cache: 'no-store',
  });
  if (response.status === 401) {
    return { authenticated: false, role: null, username: null, canLogout: false };
  }
  if (!response.ok) {
    throw new Error(`Auth status check failed (HTTP ${response.status})`);
  }
  const payload = await response.json();
  const authenticated = Boolean(payload?.authenticated);
  const role = normalizeAuthRole(payload?.role, authenticated ? 'admin' : null);
  return {
    authenticated,
    role,
    username: typeof payload?.username === 'string' ? payload.username : null,
    canLogout: typeof payload?.canLogout === 'boolean' ? payload.canLogout : (authenticated && role !== 'user'),
  };
}

export const getAuthStatus = getAdminAuthStatus;

export async function loginAdmin(username: string, password: string): Promise<AuthStatusResponse> {
  const response = await apiFetch(`${API_BASE}/api/auth/login`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password }),
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || 'Login failed.');
  }
  const payload = await response.json().catch(() => ({ authenticated: true, role: 'admin', canLogout: true }));
  const role = normalizeAuthRole(payload?.role, 'admin');
  return {
    authenticated: Boolean(payload?.authenticated ?? true),
    role,
    username: typeof payload?.username === 'string' ? payload.username : username,
    canLogout: typeof payload?.canLogout === 'boolean' ? payload.canLogout : role !== 'user',
  };
}



export async function logoutAdmin(): Promise<void> {

  await apiFetch(`${API_BASE}/api/auth/logout`, { method: 'POST', credentials: 'same-origin' });

}





export interface ThreadSLA {

  dueAt: string;

  level: string;

}



export interface ThreadReview {
  queue?: 'action' | 'issues' | 'history';
  label: string;
  reason: string;
  requestId?: string;
}

export interface ThreadListItem {
  review?: ThreadReview | null;

  id: string;

  customerPhone: string;
  clientId?: string | null;

  smsAccountKey: 'primary';

  lastMessageAt: string;

  lastMessageText: string;

  lastMessageRole: Message['role'] | null;

  lastArrivalAt: string | null;

  lastArrivalEventId: string | null;

  lastArrivalSessionId: string | null;

  pendingArrivalSessionId: string | null;

  pendingArrivalEventId: string | null;

  pendingArrivalAt: string | null;

  unreadCount: number;

  priority: string;

  status: string;

  assignedAgentName: string | null;

  assignedAgentId: string | null;

  sla: ThreadSLA;

  autoReplyEnabled: boolean;

  pinned: boolean;

  blocked: boolean;

}



export interface Message {
  id: string;
  role: 'customer' | 'agent' | 'system' | 'draft';
  text: string;
  at: string;
  deliveryStatus?: string | null;
  imageUrl?: string | null;
}



export interface Note {

  id: string;

  agentId: string;

  text: string;

  at: string;

}



export interface ThreadEvent {

  id: string;

  type: string;

  agentId: string | null;

  at: string;

  meta: Record<string, any>;

}



export interface ThreadDetail {
  review?: ThreadReview | null;

  id: string;

  customerPhone: string;
  clientId?: string | null;

  smsAccountKey: 'primary';

  state: string;

  assignedAgent: { id: string; name: string } | null;

  sla: {

    dueAt: string;

    level: string;

    status: 'ok' | 'breaching' | 'breached';

  };

  messages: Message[];

  notes: Note[];

  events: ThreadEvent[];

  autoReplyEnabled: boolean;

  pinned: boolean;

  blocked: boolean;

  pendingArrivalSessionId: string | null;

  pendingArrivalEventId: string | null;

  pendingArrivalAt: string | null;

}



export type ArrivalWindowState = 'too_early' | 'open' | 'expired' | 'closed';

export interface CalendarBooking {
  id: string;
  customerPhone: string;
  providerOutcome?: 'confirmed' | 'local_only' | 'not_attempted';
  clientId?: string | null;
  clientIdentityConflict?: boolean;
  summary: string;
  clientName?: string;
  serviceName?: string;
  smsAccountKey?: 'primary' | null;
  threadId?: string | null;
  startTime: string;
  endTime: string;
  status?: 'scheduled' | 'arrived' | 'not_arrived' | 'completed' | 'no_show' | 'cancelled';
  notes?: string;
  providerName?: string | null;
  amount?: number | null;
  bufferMinutes?: number;
  arrived?: boolean;
  arrivedAt?: string | null;
}



export interface FreeBusySlot {

  startTime: string;

  endTime: string;

}



export interface BootcampPersona {

  id: string;

  name: string;

  category: string;

  description: string;

  prompt: string;

}



export type BootcampStyleProfile = Record<

  'flirtiness' | 'cheerfulness' | 'wit' | 'sarcasm' | 'warmth' | 'directness' | 'chattiness' | 'patience',

  number

>;



export interface BootcampMessage {

  id: string;

  role: 'persona' | 'tori';

  text: string;

  meta: Record<string, unknown>;

  createdAt: string;

}



export interface BootcampConversation {

  id: string;

  personaId: string;

  personaName: string;

  status: string;

  currentTurn: number;

  needsHandoff: boolean;

  handoffReason: string | null;

  messages: BootcampMessage[];

}



export interface BootcampRun {

  id: string;

  status: string;

  selectedPersonaIds: string[];

  maxTurns: number;

  styleProfile: BootcampStyleProfile;

  error: string | null;

  createdAt: string;

  updatedAt: string;

  conversations: BootcampConversation[];

}



export async function getBootcampPersonas(): Promise<BootcampPersona[]> {

  const response = await apiFetch(`${API_BASE}/api/bootcamp/personas`);

  if (!response.ok) throw new Error('Failed to load Boot Camp personas');

  return response.json();

}



export async function getBootcampProfile(): Promise<{

  active: BootcampStyleProfile;

  defaults: BootcampStyleProfile;

  isApplied: boolean;

  canUndo: boolean;

}> {

  const response = await apiFetch(`${API_BASE}/api/bootcamp/profile`);

  if (!response.ok) throw new Error('Failed to load Tori style profile');

  return response.json();

}



export async function applyBootcampProfile(styleProfile: BootcampStyleProfile) {

  const response = await apiFetch(`${API_BASE}/api/bootcamp/profile/apply`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({ styleProfile }),

  });

  if (!response.ok) throw new Error('Failed to apply profile');

  return response.json();

}



export async function undoBootcampProfile() {

  const response = await apiFetch(`${API_BASE}/api/bootcamp/profile/undo`, { method: 'POST' });

  if (!response.ok) throw new Error('Failed to restore previous profile');

  return response.json();

}



export async function startBootcampRun(

  personaIds: string[],

  maxTurns: number,

  styleProfile: BootcampStyleProfile,

): Promise<BootcampRun> {

  const response = await apiFetch(`${API_BASE}/api/bootcamp/runs`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({ personaIds, maxTurns, styleProfile }),

  });

  if (!response.ok) throw new Error(await response.text());

  return response.json();

}



export async function getLatestBootcampRun(): Promise<BootcampRun | null> {

  const response = await apiFetch(`${API_BASE}/api/bootcamp/runs/latest`);

  if (!response.ok) throw new Error('Failed to load Boot Camp run');

  const payload = await response.json();

  return payload.run;

}



export async function controlBootcampRun(runId: string, operation: 'pause' | 'resume' | 'stop') {

  const response = await apiFetch(`${API_BASE}/api/bootcamp/runs/${runId}/control`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({ operation }),

  });

  if (!response.ok) throw new Error('Failed to control Boot Camp run');

  return response.json() as Promise<BootcampRun>;

}



export async function resetBootcampRuns() {

  const response = await apiFetch(`${API_BASE}/api/bootcamp/runs`, { method: 'DELETE' });

  if (!response.ok) throw new Error(await response.text());

  return response.json();

}



export interface ListThreadsParams {

  search?: string;

  filterStatus?: string;

  filterPriority?: string;

  onlyUnread?: boolean;

}



export async function listThreads(params: ListThreadsParams = {}): Promise<ThreadListItem[]> {

  const url = new URL(`${API_BASE}/api/threads`);

  if (params.search) url.searchParams.append('search', params.search);

  if (params.filterStatus) url.searchParams.append('filterStatus', params.filterStatus);

  if (params.filterPriority) url.searchParams.append('filterPriority', params.filterPriority);

  if (params.onlyUnread !== undefined) url.searchParams.append('onlyUnread', String(params.onlyUnread));



  const response = await apiFetch(url.toString(), { cache: 'no-store' });

  if (!response.ok) {

    throw new Error(`Failed to list threads: ${response.statusText}`);

  }

  return response.json();

}



export interface CatchUpResult {

  processed: boolean;

  threadId?: string;

  outcome: 'sent' | 'information-request' | 'complete';

  remaining: number;

}



export interface ArrivalMessage {
  id: string;
  sender: 'client' | 'provider' | 'system';
  text: string;
  imageUrl?: string;
  createdAt: string;
}

export interface ArrivalVoiceCallState {
  id: string;
  sessionId: string;
  caller: 'client' | 'provider';
  status: 'ringing' | 'connected' | 'declined' | 'ended' | 'missed';
  offerSdp: string | null;
  answerSdp: string | null;
  clientCandidates: Record<string, unknown>[];
  providerCandidates: Record<string, unknown>[];
  smsWakeSent: boolean;
  createdAt: string;
  answeredAt: string | null;
  endedAt: string | null;
  updatedAt: string;
}

export interface ArrivalClientBookingSummary {
  id?: string | null;
  summary: string;
  clientName?: string | null;
  serviceName?: string | null;
  providerName?: string | null;
  customerPhone?: string | null;
  clientId?: string | null;
  startTime: string | null;
  endTime: string | null;
  status?: string | null;
  durationMinutes?: number;
  amount?: number | null;
  rescheduleCount?: number;
  alreadyRescheduled?: boolean;
}

export interface ArrivalSession {
  id: string;
  bookingId: string;
  threadId?: string | null;
  smsAccountKey?: 'primary' | null;
  arrivalEventId: string | null;
  status: 'invited' | 'active' | 'closed' | 'expired';
  windowState?: ArrivalWindowState;
  windowOpensAt?: string | null;
  windowClosesAt?: string | null;
  canCheckIn?: boolean;
  canModifyBooking?: boolean;
  canMessage?: boolean;
  canVoiceCall?: boolean;
  clientOnline?: boolean;
  activeCall?: ArrivalVoiceCallState | null;
  webrtcIceServers?: RTCIceServer[];
  webrtcForceRelay?: boolean;
  expiresAt: string;
  activatedAt: string | null;
  confirmedArrived?: boolean;
  acknowledgedAt: string | null;
  roomDetailsSentAt?: string | null;
  followupAlertAt?: string | null;
  followupReason?: string | null;
  followupAlertActive?: boolean;
  bookingEndAlarmAt?: string | null;
  bookingEndAlarmActive?: boolean;
  bookingEndAlarmAckedAt?: string | null;
  bookingEndAlarmCount?: number;
  deferredLoudAlertAt?: string | null;
  voiceGuardUntil?: string | null;
  lastAlertAt: string | null;
  nextAlertAt: string | null;
  alertCount: number;
  closedAt: string | null;
  lastActivityAt: string;
  booking: ArrivalClientBookingSummary;
  messages?: ArrivalMessage[];
}

export function formatArrivalExpiryLabel(
  session: Pick<ArrivalSession, 'status' | 'expiresAt' | 'roomDetailsSentAt'>,
  nowMs: number = Date.now(),
): string | null {
  if (session.status !== 'active' || !session.expiresAt) {
    return null;
  }
  const expiresMs = Date.parse(session.expiresAt);
  if (!Number.isFinite(expiresMs)) {
    return null;
  }
  const remainingMs = Math.max(0, expiresMs - nowMs);
  const remainingText = remainingMs < 60_000 ? '<1m' : `${Math.ceil(remainingMs / 60_000)}m`;
  return session.roomDetailsSentAt
    ? `Room details sent · closes in ${remainingText}`
    : `Auto-closes in ${remainingText}`;
}

export function redactPhoneText(text: string | null | undefined): string {
  if (!text) return '';
  const preserved: string[] = [];
  const protectedText = String(text).replace(
    /(?:\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b|\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?\b|\/[ac]\/[0-9A-Za-z]{6,17}\b)/g,
    (value) => `\u0000STAFF_KEEP_${preserved.push(value) - 1}\u0000`,
  );
  const numericScrubbed = protectedText
    .replace(/(?<![A-Za-z0-9_])\+[1-9](?:[\s().-]*\d){6,14}(?![A-Za-z0-9_])/g, '[redacted-phone]')
    .replace(/(?<![A-Za-z0-9_])61[\s().-]*0?[23478](?:[\s().-]*\d){8}(?![A-Za-z0-9_])/g, '[redacted-phone]')
    .replace(/(?<![A-Za-z0-9_])\(?0[23478]\)?(?:[\s().-]*\d){8}(?![A-Za-z0-9_])/g, '[redacted-phone]')
    .replace(/(?<![A-Za-z0-9+/=_-])(?:\(\d{2,4}\)[\s.-]*)?\d(?:[\s.-]?\d){7,14}(?![A-Za-z0-9+/=_-])/g, '[redacted-phone]');
  // Staff chat can also receive a number written as digit words. Keep this
  // display-only: the original speech path and customer messages are untouched.
  const redacted = numericScrubbed.replace(
    /(?<![A-Za-z0-9_])(?:zero|oh|one|two|three|four|five|six|seven|eight|nine|\d+)(?:[ \t,()./\-]+(?:zero|oh|one|two|three|four|five|six|seven|eight|nine|\d+)){1,20}(?![A-Za-z0-9_])/gi,
    (candidate) => {
      const tokens = candidate.match(/zero|oh|one|two|three|four|five|six|seven|eight|nine|\d+/gi) || [];
      const isDigitWord = (token: string) => /^(?:zero|oh|one|two|three|four|five|six|seven|eight|nine)$/i.test(token);
      if (!tokens.some(isDigitWord)) return candidate;
      const digits = tokens.reduce((count, token) => count + (isDigitWord(token) ? 1 : token.length), 0);
      // Consecutive numbers may be one candidate; long candidates are not safe to restore.
      return digits >= 8 ? '[redacted-phone]' : candidate;
    },
  );
  return redacted.replace(/\u0000STAFF_KEEP_(\d+)\u0000/g, (_match, index: string) => preserved[Number(index)] ?? '');
}

export function parseBookingSummaryParts(
  summary: string | null | undefined,
  explicitClientName?: string | null,
  explicitServiceName?: string | null,
): { clientName: string; serviceName: string } {
  const cleanedSummary = redactPhoneText(summary || 'Appointment')
    .replace(/\s*\((?:Tori|Anonymous)\)\s*$/i, '')
    .trim();
  const cleanClient = redactPhoneText(explicitClientName || '').trim();
  const cleanService = redactPhoneText(explicitServiceName || '')
    .replace(/\s*\((?:Tori|Anonymous)\)\s*$/i, '')
    .trim();
  if (cleanClient && cleanService) {
    return { clientName: cleanClient, serviceName: cleanService };
  }
  const sepMatch = cleanedSummary.match(/^(.+?)\s+[-–—]\s+(.+)$/);
  if (sepMatch) {
    return {
      clientName: cleanClient || sepMatch[1].trim() || 'Client',
      serviceName: cleanService || sepMatch[2].trim() || 'Appointment',
    };
  }
  return {
    clientName: cleanClient || 'Client',
    serviceName: cleanService || cleanedSummary || 'Appointment',
  };
}

export function computeArrivalWindow(params: {
  startTime: string | null | undefined;
  beforeMinutes?: number;
  afterMinutes?: number;
  nowMs?: number;
  bookingStatus?: string | null;
  sessionStatus?: string | null;
}): {
  windowState: ArrivalWindowState;
  windowOpensAt: string | null;
  windowClosesAt: string | null;
} {
  const nowMs = params.nowMs ?? Date.now();
  const beforeMin = params.beforeMinutes ?? 30;
  const afterMin = params.afterMinutes ?? 30;
  const bStatus = (params.bookingStatus || '').toLowerCase();
  if (bStatus === 'cancelled' || bStatus === 'canceled' || params.sessionStatus === 'closed') {
    return { windowState: 'closed', windowOpensAt: null, windowClosesAt: null };
  }
  const startMs = params.startTime ? Date.parse(params.startTime) : NaN;
  if (!Number.isFinite(startMs)) {
    return {
      windowState: params.sessionStatus === 'expired' ? 'expired' : 'open',
      windowOpensAt: null,
      windowClosesAt: null,
    };
  }
  const opensMs = startMs - beforeMin * 60_000;
  const closesMs = startMs + afterMin * 60_000;
  const windowOpensAt = new Date(opensMs).toISOString();
  const windowClosesAt = new Date(closesMs).toISOString();
  if (params.sessionStatus === 'active') {
    return { windowState: 'open', windowOpensAt, windowClosesAt };
  }
  if (nowMs < opensMs) {
    return { windowState: 'too_early', windowOpensAt, windowClosesAt };
  }
  if (nowMs <= closesMs) {
    return { windowState: 'open', windowOpensAt, windowClosesAt };
  }
  return { windowState: 'expired', windowOpensAt, windowClosesAt };
}



export async function catchUpMissedMessage(): Promise<CatchUpResult> {

  const response = await apiFetch(`${API_BASE}/api/threads/catch-up`, { method: 'POST' });

  if (!response.ok) {

    const payload = await response.json().catch(() => null);

    throw new Error(payload?.detail || 'Failed to catch up missed messages');

  }

  return response.json();

}



export async function getThread(id: string): Promise<ThreadDetail> {

  const response = await apiFetch(`${API_BASE}/api/threads/${id}`, { cache: 'no-store' });

  if (!response.ok) {

    throw new Error(`Failed to get thread detail: ${response.statusText}`);

  }

  return response.json();

}



export interface ClearThreadReviewFlagsResult {

  status: string;

  cleared: boolean;

  state: string;

}



export async function clearThreadReviewFlags(id: string): Promise<ClearThreadReviewFlagsResult> {

  const response = await apiFetch(`${API_BASE}/api/threads/${id}/review-flags`, {

    method: 'DELETE',

  });

  if (!response.ok) {

    const payload = await response.json().catch(() => null);

    throw new Error(payload?.detail || `Failed to clear review flags: ${response.statusText}`);

  }

  return response.json();

}



export async function takeOverThread(id: string, agentId: string): Promise<{ status: string; state: string; assignedAgentId: string }> {

  const response = await apiFetch(`${API_BASE}/api/threads/${id}/takeover`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({ agentId }),

  });

  if (!response.ok) {

    throw new Error(`Failed to takeover thread: ${response.statusText}`);

  }

  return response.json();

}



export async function sendThreadReply(

  id: string,

  agentId: string,

  text: string,

  clientRequestId: string,

): Promise<Message> {

  const response = await apiFetch(`${API_BASE}/api/threads/${id}/reply`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({ agentId, text, clientRequestId }),

  });

  if (!response.ok) {

    const payload = await response.json().catch(() => null);

    throw new Error(payload?.detail || `Failed to send reply: ${response.statusText}`);

  }

  return response.json();

}

export async function sendThreadMmsReply(
  threadId: string,
  file: File,
  text: string,
  options?: { agentId?: string; clientRequestId?: string },
): Promise<{ status: string; duplicate?: boolean; message: Message }> {
  const formData = new FormData();
  formData.append('file', file, file.name?.trim() ? file.name : 'upload.jpg');
  formData.append('text', text);
  if (options?.agentId) {
    formData.append('agentId', options.agentId);
  }
  if (options?.clientRequestId) {
    formData.append('clientRequestId', options.clientRequestId);
  }
  const response = await apiFetch(
    `${API_BASE}/api/threads/${encodeURIComponent(threadId)}/reply-mms`,
    {
      method: 'POST',
      body: formData,
    },
  );
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, 'Could not send MMS photo.'));
  }
  return response.json();
}



export type BulkSmsCampaignStatus =
  | 'scheduled'
  | 'waiting_window'
  | 'running'
  | 'paused'
  | 'completed'
  | 'completed_with_failures'
  | 'cancelled';

export type BulkSmsRecipientStatus =
  | 'pending'
  | 'sending'
  | 'sent'
  | 'failed'
  | 'skipped_opted_out'
  | 'skipped_blocked'
  | 'cancelled';

export interface BulkSmsSendOptions {
  recipients: string[];
  message: string;
  ratePerMinute?: number;
  scheduledStartAt?: string | null;
  windowStartTime?: string | null;
  windowEndTime?: string | null;
  includeOptOutFooter?: boolean;
  hideFromThread?: boolean;
  clientRequestId: string;
  smsAccountKey?: 'primary' | 'secondary';
}

export interface BulkSmsCampaign {
  id: string;
  clientRequestId: string;
  smsAccountKey: 'primary' | 'secondary';
  message: string;
  renderedMessage: string;
  includeOptOutFooter: boolean;
  hideFromThread: boolean;
  ratePerMinute: number;
  scheduledStartAt: string | null;
  windowStartTime: string | null;
  windowEndTime: string | null;
  status: BulkSmsCampaignStatus;
  totalRecipients: number;
  sentCount: number;
  failedCount: number;
  skippedCount: number;
  pendingCount: number;
  lastSentAt: string | null;
  nextSendAt: string | null;
  createdAt: string | null;
  updatedAt: string | null;
  completedAt: string | null;
  duplicate?: boolean;
}

export type BulkSmsResult = BulkSmsCampaign;

export interface BulkSmsCampaignListResponse {
  campaigns: BulkSmsCampaign[];
  total: number;
  limit: number;
  offset: number;
}

export interface BulkSmsCampaignRecipient {
  id: string;
  customerPhone: string;
  status: BulkSmsRecipientStatus;
  error: string | null;
  providerMessageId: string | null;
  gatewayMessageId: string | null;
  attemptCount: number;
  sentAt: string | null;
  updatedAt: string | null;
}

export interface BulkSmsCampaignDetail extends BulkSmsCampaign {
  recipients: BulkSmsCampaignRecipient[];
  recipientsTotal: number;
  limit: number;
  offset: number;
}

export interface BulkSmsOptOutItem {
  id: string;
  smsAccountKey: 'primary' | 'secondary';
  customerPhone: string;
  source: string;
  triggerText: string | null;
  optedOutAt: string | null;
}

export interface BulkSmsOptOutListResponse {
  optOuts: BulkSmsOptOutItem[];
  total: number;
  limit: number;
  offset: number;
}

async function parseBulkSmsApiError(response: Response, fallback: string): Promise<string> {
  const payload = await response.json().catch(() => null);
  const detail = typeof payload?.detail === 'string'
    ? payload.detail
    : Array.isArray(payload?.detail)
      ? payload.detail.map((item: { msg?: string }) => item.msg).filter(Boolean).join('; ')
      : '';
  return detail || fallback;
}

export async function sendBulkSms(
  options: BulkSmsSendOptions,
): Promise<BulkSmsResult> {
  const response = await apiFetch(`${API_BASE}/api/settings/bulk-sms`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      recipients: options.recipients,
      message: options.message,
      smsAccountKey: options.smsAccountKey ?? 'primary',
      clientRequestId: options.clientRequestId,
      ratePerMinute: options.ratePerMinute ?? 6,
      scheduledStartAt: options.scheduledStartAt ?? null,
      windowStartTime: options.windowStartTime ?? null,
      windowEndTime: options.windowEndTime ?? null,
      includeOptOutFooter: options.includeOptOutFooter ?? true,
      hideFromThread: options.hideFromThread ?? true,
    }),
  });
  if (!response.ok) {
    throw new Error(await parseBulkSmsApiError(response, 'Bulk SMS could not be sent.'));
  }
  return response.json();
}

export async function fetchBulkSmsCampaigns(
  limit = 50,
  offset = 0,
): Promise<BulkSmsCampaignListResponse> {
  const params = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
  });
  const response = await apiFetch(`${API_BASE}/api/settings/bulk-sms/campaigns?${params.toString()}`, {
    credentials: 'same-origin',
  });
  if (!response.ok) {
    throw new Error(await parseBulkSmsApiError(response, 'Failed to load bulk SMS campaigns.'));
  }
  return response.json();
}

export async function fetchBulkSmsCampaignDetail(
  campaignId: string,
  params?: { limit?: number; offset?: number; status?: string },
): Promise<BulkSmsCampaignDetail> {
  const query = new URLSearchParams();
  if (params?.limit !== undefined) query.set('limit', String(params.limit));
  if (params?.offset !== undefined) query.set('offset', String(params.offset));
  if (params?.status) query.set('status', params.status);
  const qs = query.toString();
  const response = await apiFetch(
    `${API_BASE}/api/settings/bulk-sms/campaigns/${encodeURIComponent(campaignId)}${qs ? `?${qs}` : ''}`,
    { credentials: 'same-origin' },
  );
  if (!response.ok) {
    throw new Error(await parseBulkSmsApiError(response, 'Failed to load campaign details.'));
  }
  return response.json();
}

async function postBulkSmsCampaignAction(
  campaignId: string,
  action: 'pause' | 'resume' | 'cancel' | 'retry-failed',
  fallbackError: string,
): Promise<BulkSmsCampaign> {
  const response = await apiFetch(
    `${API_BASE}/api/settings/bulk-sms/campaigns/${encodeURIComponent(campaignId)}/${action}`,
    {
      method: 'POST',
      credentials: 'same-origin',
    },
  );
  if (!response.ok) {
    throw new Error(await parseBulkSmsApiError(response, fallbackError));
  }
  return response.json();
}

export function pauseBulkSmsCampaign(campaignId: string): Promise<BulkSmsCampaign> {
  return postBulkSmsCampaignAction(campaignId, 'pause', 'Failed to pause bulk SMS campaign.');
}

export function resumeBulkSmsCampaign(campaignId: string): Promise<BulkSmsCampaign> {
  return postBulkSmsCampaignAction(campaignId, 'resume', 'Failed to resume bulk SMS campaign.');
}

export function cancelBulkSmsCampaign(campaignId: string): Promise<BulkSmsCampaign> {
  return postBulkSmsCampaignAction(campaignId, 'cancel', 'Failed to cancel bulk SMS campaign.');
}

export function retryFailedBulkSmsCampaign(campaignId: string): Promise<BulkSmsCampaign> {
  return postBulkSmsCampaignAction(campaignId, 'retry-failed', 'Failed to retry failed recipients.');
}

export interface BulkSmsAudienceFilters {
  startDate?: string;
  endDate?: string;
  includeKeywords?: string;
  excludeKeywords?: string;
  sortOrder?: 'asc' | 'desc';
  smsAccountKey?: 'primary' | 'secondary';
}

export interface BulkSmsAudienceRecipient {
  phone: string;
  lastMessageAt: string;
  messageCount: number;
  sampleText: string;
}

export interface BulkSmsAudiencePreview {
  totalMatchedMessages: number;
  totalCleanRecipients: number;
  excludedOptedOut: number;
  excludedBlocked: number;
  excludedInvalid: number;
  recipients: BulkSmsAudienceRecipient[];
}

function buildBulkSmsAudienceParams(
  filters?: BulkSmsAudienceFilters,
  includeAccountKey = false,
): URLSearchParams {
  const params = new URLSearchParams();
  if (!filters) return params;
  if (filters.startDate?.trim()) params.set('startDate', filters.startDate.trim());
  if (filters.endDate?.trim()) params.set('endDate', filters.endDate.trim());
  if (filters.includeKeywords?.trim()) params.set('includeKeywords', filters.includeKeywords.trim());
  if (filters.excludeKeywords?.trim()) params.set('excludeKeywords', filters.excludeKeywords.trim());
  if (filters.sortOrder) params.set('sortOrder', filters.sortOrder);
  if (includeAccountKey && filters.smsAccountKey) {
    params.set('smsAccountKey', filters.smsAccountKey);
  }
  return params;
}

export async function previewBulkSmsAudience(
  filters?: BulkSmsAudienceFilters,
): Promise<BulkSmsAudiencePreview> {
  const params = buildBulkSmsAudienceParams(filters, true);
  const qs = params.toString();
  const response = await apiFetch(
    `${API_BASE}/api/settings/bulk-sms/audience-preview${qs ? `?${qs}` : ''}`,
    { credentials: 'same-origin' },
  );
  if (!response.ok) {
    throw new Error(await parseBulkSmsApiError(response, 'Failed to preview bulk SMS audience.'));
  }
  return response.json();
}

export async function fetchBulkSmsOptOuts(
  smsAccountKey?: 'primary' | 'secondary',
  limit = 100,
  offset = 0,
): Promise<BulkSmsOptOutListResponse> {
  const params = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
  });
  if (smsAccountKey) params.set('smsAccountKey', smsAccountKey);
  const response = await apiFetch(`${API_BASE}/api/settings/bulk-sms/opt-outs?${params.toString()}`, {
    credentials: 'same-origin',
  });
  if (!response.ok) {
    throw new Error(await parseBulkSmsApiError(response, 'Failed to load opted-out numbers.'));
  }
  return response.json();
}

export async function addBulkSmsOptOut(
  phone: string,
  reason?: string,
  smsAccountKey: 'primary' | 'secondary' = 'primary',
): Promise<BulkSmsOptOutItem> {
  const response = await apiFetch(`${API_BASE}/api/settings/bulk-sms/opt-outs`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      phone,
      smsAccountKey,
      reason: reason?.trim() || null,
    }),
  });
  if (!response.ok) {
    throw new Error(await parseBulkSmsApiError(response, 'Failed to add opt-out number.'));
  }
  return response.json();
}

export async function removeBulkSmsOptOut(
  phone: string,
  smsAccountKey: 'primary' | 'secondary' = 'primary',
): Promise<{ status: string; optedOut: boolean }> {
  const params = new URLSearchParams({
    phone,
    smsAccountKey,
  });
  const response = await apiFetch(`${API_BASE}/api/settings/bulk-sms/opt-outs?${params.toString()}`, {
    method: 'DELETE',
    credentials: 'same-origin',
  });
  if (!response.ok) {
    throw new Error(await parseBulkSmsApiError(response, 'Failed to remove opt-out number.'));
  }
  return response.json();
}



export async function respondToBootcampInformationRequest(

  conversationId: string,

  information: string,

): Promise<{

  status: string;

  conversation: BootcampConversation;

  knowledgeSource: string;

  knowledgeSummary: string;

}> {

  const response = await apiFetch(`${API_BASE}/api/bootcamp/conversations/${conversationId}/information-request/respond`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({ information }),

  });

  if (!response.ok) {

    const payload = await response.json().catch(() => null);

    throw new Error(payload?.detail || 'Tori could not use that information. Nothing was saved.');

  }

  return response.json();

}



export interface InformationRequestResult {

  status: string;

  message: Message | string | null;

  knowledgeSource?: string;

  knowledgeSummary?: string;

  knowledgeSaved?: boolean;

  replySent?: boolean;

  reason?: string;

}



export async function respondToInformationRequest(

  threadId: string,

  requestEventId: string,

  agentId: string,

  information: string,

): Promise<InformationRequestResult> {

  const response = await apiFetch(`${API_BASE}/api/threads/${threadId}/information-request/respond`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({ requestEventId, agentId, information }),

  });

  if (!response.ok) {

    const payload = await response.json().catch(() => null);

    throw new Error(payload?.detail || 'The information could not be saved and no reply was sent.');

  }

  return response.json();

}



export async function deleteThread(
  threadId: string,
): Promise<{ status: string; deletedThreadId: string }> {
  const response = await apiFetch(`${API_BASE}/api/threads/${encodeURIComponent(threadId)}`, {
    method: 'DELETE',
    credentials: 'include',
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || `Failed to delete thread (${response.status})`);
  }
  return response.json();
}

export async function deleteMessage(
  messageId: string,
): Promise<{ status: string; deletedMessageId: string; threadId?: string | null; threadState?: string | null }> {
  const response = await apiFetch(`${API_BASE}/api/messages/${encodeURIComponent(messageId)}`, {
    method: 'DELETE',
    credentials: 'include',
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || `Failed to delete message (${response.status})`);
  }
  return response.json();
}

export async function addThreadNote(id: string, agentId: string, text: string): Promise<Note> {

  const response = await apiFetch(`${API_BASE}/api/threads/${id}/notes`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({ agentId, text }),

  });

  if (!response.ok) {

    throw new Error(`Failed to add note: ${response.statusText}`);

  }

  return response.json();

}



export async function escalateThread(id: string, agentId: string, reason: string): Promise<{ status: string; state: string }> {

  const response = await apiFetch(`${API_BASE}/api/threads/${id}/escalate`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({ agentId, reason }),

  });

  if (!response.ok) {

    throw new Error(`Failed to escalate thread: ${response.statusText}`);

  }

  return response.json();

}



export async function resolveThread(id: string, agentId: string, resolution: string): Promise<{ status: string; state: string }> {

  const response = await apiFetch(`${API_BASE}/api/threads/${id}/resolve`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({ agentId, resolution }),

  });

  if (!response.ok) {

    throw new Error(`Failed to resolve thread: ${response.statusText}`);

  }

  return response.json();

}



export async function toggleAutoresponder(threadId: string, enabled: boolean): Promise<{ status: string; autoReplyEnabled: boolean }> {

  const response = await apiFetch(`${API_BASE}/api/threads/${threadId}/autoresponder`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({ enabled }),

  });

  if (!response.ok) {

    throw new Error(`Failed to toggle autoresponder: ${response.statusText}`);

  }

  return response.json();

}



export async function sendCustomerSms(

  customerPhone: string,

  body: string,

  smsAccountKey: 'primary',

): Promise<{ status: string; thread_id: string; customer_phone: string; sms_account_key: 'primary'; provider_sends: 0 }> {

  const response = await apiFetch(`${API_BASE}/api/admin/sms-simulator`, {

    method: 'POST',

    credentials: 'same-origin',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({

      customer_phone: customerPhone,

      body,

      sms_account_key: smsAccountKey,

    }),

  });

  if (!response.ok) {

    const payload = await response.json().catch(() => null);

    const detail = typeof payload?.detail === 'string'

      ? payload.detail

      : Array.isArray(payload?.detail)

        ? payload.detail.map((item: { msg?: string }) => item.msg).filter(Boolean).join('; ')

        : '';

    throw new Error(detail || `SMS simulation failed (${response.status}).`);

  }

  return response.json();

}



export async function listBookings(options: { includePast?: boolean; signal?: AbortSignal } = {}): Promise<CalendarBooking[]> {
  const query = options.includePast ? '?includePast=true' : '';
  const response = await apiFetch(`${API_BASE}/api/calendar/bookings${query}`, {
    signal: options.signal,
  });
  if (!response.ok) {
    throw new Error(`Failed to list calendar bookings: ${response.statusText}`);
  }
  const rows: CalendarBooking[] = await response.json();
  return rows.map(row => ({
    ...row,
    customerPhone: row.customerPhone || '',
  }));
}







export class BookingUpdateError extends Error {
  constructor(message: string, readonly localSaved: boolean) {
    super(message);
    this.name = 'BookingUpdateError';
  }
}

export async function updateBooking(id: string, payload: Partial<CalendarBooking>): Promise<CalendarBooking> {

  const response = await apiFetch(`${API_BASE}/api/calendar/bookings/${id}`, {

    method: 'PUT',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify(payload),

  });

  if (!response.ok) {
    const errorPayload = await response.json().catch(() => null);
    const detail = errorPayload && typeof errorPayload === 'object' ? errorPayload.detail : null;
    const localSaved = !!detail && typeof detail === 'object' && detail.code === 'calendar_update_unknown';
    throw new BookingUpdateError(extractApiErrorMessage(errorPayload, `Failed to update booking: ${response.statusText}`), localSaved);
  }

  return response.json();

}



export async function deleteBooking(id: string): Promise<{ status: string }> {

  const response = await apiFetch(`${API_BASE}/api/calendar/bookings/${id}`, {

    method: 'DELETE',

  });

  if (!response.ok) {

    throw new Error(`Failed to delete booking: ${response.statusText}`);

  }

  return response.json();

}





export async function getFreeBusy(duration?: number, bufferMinutes = 0): Promise<FreeBusySlot[]> {

  const url = new URL(`${API_BASE}/api/calendar/freebusy`);

  if (duration !== undefined) {

    url.searchParams.append('duration', String(duration));

  }

  if (bufferMinutes > 0) {

    url.searchParams.append('bufferMinutes', String(Math.max(0, Math.round(bufferMinutes))));

  }

  const response = await apiFetch(url.toString());

  if (!response.ok) {

    throw new Error(`Failed to get free/busy calendar slots: ${response.statusText}`);

  }

  return response.json();

}



export interface DismissInformationRequestResult {

  status: string;

  state: string;

  sent: false;

}



export async function dismissInformationRequest(

  threadId: string,

  requestEventId: string,

): Promise<DismissInformationRequestResult> {

  const response = await apiFetch(`${API_BASE}/api/threads/${threadId}/information-request/${requestEventId}`, {

    method: 'DELETE',

  });

  if (!response.ok) {

    const payload = await response.json().catch(() => null);

    throw new Error(payload?.detail || 'The information request could not be removed.');

  }

  return response.json();

}



export interface QuickReply {

  label: string;

  content: string;

}



export async function getQuickReplies(accountKey: 'primary'): Promise<QuickReply[]> {

  const response = await apiFetch(`${API_BASE}/api/settings/quick-replies/${accountKey}`, { cache: 'no-store' });

  if (!response.ok) {

    throw new Error(`Failed to load quick replies: ${response.statusText}`);

  }

  const payload: { replies: QuickReply[] } = await response.json();

  return payload.replies;

}



export async function saveQuickReply(

  accountKey: 'primary',

  slotIndex: number,

  reply: QuickReply,

): Promise<QuickReply[]> {

  const response = await apiFetch(`${API_BASE}/api/settings/quick-replies/${accountKey}/${slotIndex}`, {

    method: 'PUT',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify(reply),

  });

  if (!response.ok) {

    const payload = await response.json().catch(() => null);

    throw new Error(payload?.detail || `Failed to save quick reply: ${response.statusText}`);

  }

  const payload: { replies: QuickReply[] } = await response.json();

  return payload.replies;

}



export interface SystemSettings {

  openaiApiKey: string;

  systemPrompt: string;

  userPrompt: string;

  hasGoogleCredentials: boolean;

  autoReplyGlobalEnabled?: boolean;

  trainingModeEnabled?: boolean;

  showMessageAvatars?: boolean;

  catchUpLookbackDays?: number;

  publicWebpageEnabled?: boolean;
  providerAvatarUrl?: string;
  hasCustomProviderAvatar?: boolean;

}



export interface KnowledgeFile {

  name: string;

  sizeBytes: number;

}



export async function createArrivalInvite(

  booking: CalendarBooking,

  smsAccountKey: 'primary',

  threadId?: string,

): Promise<{ session: ArrivalSession; link: string }> {

  const response = await apiFetch(`${API_BASE}/api/arrival/admin/bookings/${encodeURIComponent(booking.id)}/invite`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({

      summary: booking.summary,

      customerPhone: booking.customerPhone || null,

      smsAccountKey,

      threadId: threadId || null,

      startTime: booking.startTime,

      endTime: booking.endTime,

    }),

  });

  if (!response.ok) throw new Error((await response.json().catch(() => null))?.detail || 'Could not create arrival link.');

  const result = await response.json();
  if (typeof window !== 'undefined') {

    const generated = new URL(result.link, window.location.origin);

    result.link = generated.pathname.startsWith('/a/')

      ? `${window.location.origin}${generated.pathname}`

      : `${window.location.origin}/arrival${generated.hash}`;

  }

  return result;

}



export async function activateArrival(inviteToken: string): Promise<{ alreadyActivated: boolean; clientToken: string; session: ArrivalSession }> {

  const response = await apiFetch(`${API_BASE}/api/arrival/activate`, {

    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ inviteToken }),

  });

  if (!response.ok) throw new Error((await response.json().catch(() => null))?.detail || 'This arrival link is not valid.');

  return response.json();

}



export const DEFAULT_ARRIVAL_WELCOME_MESSAGE =
  "You'll receive instructions to find my apartment. I'll send instructions here, so don't close this window.";

export interface ArrivalInviteStatusResponse {
  active: boolean;
  sessionId: string | null;
  clientToken: string | null;
  windowState: ArrivalWindowState;
  windowOpensAt: string | null;
  windowClosesAt: string | null;
  arrivalWindowBeforeMinutes?: number;
  arrivalWindowAfterMinutes?: number;
  canCheckIn: boolean;
  canModifyBooking: boolean;
  canSelfManage: boolean;
  selfManageCutoffAt: string | null;
  canMessage: boolean;
  canVoiceCall: boolean;
  arrivalChatEnabled?: boolean;
  allowCallBeforeCheckin: boolean;
  requireCheckinForChatAndCall?: boolean;
  webrtcIceServers: RTCIceServer[];
  webrtcForceRelay: boolean;
  rescheduleCount?: number;
  alreadyRescheduled?: boolean;
  arrivalAddress?: string;
  arrivalParkingInstructions?: string;
  arrivalGoogleMapsUrl?: string;
  parkingImageUrl?: string;
  arrivalWelcomeMessage?: string;
  booking: ArrivalClientBookingSummary | null;
  session: ArrivalSession | null;
  activeCall: ArrivalVoiceCallState | null;
}

export function normalizeArrivalStatusResponse(raw: Record<string, any>): ArrivalInviteStatusResponse {
  const canSelfManage = Boolean(raw.canSelfManage ?? raw.canModifyBooking);
  const windowState = (raw.windowState ?? (raw.active ? 'open' : 'open')) as ArrivalWindowState;
  return {
    active: Boolean(raw.active),
    sessionId: raw.sessionId ?? raw.session?.id ?? null,
    clientToken: raw.clientToken ?? null,
    windowState,
    windowOpensAt: raw.windowOpensAt ?? null,
    windowClosesAt: raw.windowClosesAt ?? null,
    arrivalWindowBeforeMinutes: raw.arrivalWindowBeforeMinutes,
    arrivalWindowAfterMinutes: raw.arrivalWindowAfterMinutes,
    canCheckIn: Boolean(raw.canCheckIn ?? (windowState === 'open')),
    canModifyBooking: canSelfManage,
    canSelfManage,
    selfManageCutoffAt: raw.selfManageCutoffAt ?? null,
    canMessage: Boolean(raw.canMessage ?? (windowState === 'open')),
    canVoiceCall: Boolean(raw.canVoiceCall ?? false),
    arrivalChatEnabled: raw.arrivalChatEnabled !== false,
    allowCallBeforeCheckin: Boolean(raw.allowCallBeforeCheckin ?? raw.canVoiceCall ?? true),
    requireCheckinForChatAndCall: raw.requireCheckinForChatAndCall !== false,
    webrtcIceServers: Array.isArray(raw.webrtcIceServers) ? raw.webrtcIceServers : [],
    webrtcForceRelay: Boolean(raw.webrtcForceRelay),
    rescheduleCount: typeof raw.rescheduleCount === 'number' ? raw.rescheduleCount : undefined,
    alreadyRescheduled: typeof raw.alreadyRescheduled === 'boolean'
      ? raw.alreadyRescheduled
      : (typeof raw.rescheduleCount === 'number' ? raw.rescheduleCount >= 1 : undefined),
    arrivalAddress: String(raw.arrivalAddress ?? ''),
    arrivalParkingInstructions: String(raw.arrivalParkingInstructions ?? ''),
    arrivalGoogleMapsUrl: String(raw.arrivalGoogleMapsUrl ?? ''),
    parkingImageUrl: String(raw.parkingImageUrl ?? ''),
    arrivalWelcomeMessage:
      raw.arrivalWelcomeMessage === undefined || raw.arrivalWelcomeMessage === null
        ? DEFAULT_ARRIVAL_WELCOME_MESSAGE
        : String(raw.arrivalWelcomeMessage),
    booking: raw.booking ?? raw.session?.booking ?? null,
    session: raw.session ?? null,
    activeCall: raw.activeCall ?? null,
  };
}

export async function getArrivalInviteStatus(inviteToken: string): Promise<ArrivalInviteStatusResponse> {
  const response = await apiFetch(`${API_BASE}/api/arrival/status`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ inviteToken }),
  });
  if (!response.ok) {
    throw new Error((await response.json().catch(() => null))?.detail || 'This arrival link is not valid.');
  }
  return normalizeArrivalStatusResponse(await response.json());
}

export interface ArrivalRescheduleSlot {
  startTime: string;
  endTime: string;
}

export interface ArrivalRescheduleSlotsResponse {
  durationMinutes: number;
  slots: ArrivalRescheduleSlot[];
  allSlots: ArrivalRescheduleSlot[];
}

function getHobartDateKey(isoTimestamp: string): string {
  const parsed = new Date(isoTimestamp);
  if (Number.isNaN(parsed.getTime())) return isoTimestamp.slice(0, 10);
  const parts = new Intl.DateTimeFormat('en-AU', {
    timeZone: 'Australia/Hobart',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(parsed);
  const get = (t: Intl.DateTimeFormatPartTypes) => parts.find(p => p.type === t)?.value || '';
  return `${get('year')}-${get('month')}-${get('day')}`;
}

export async function listArrivalRescheduleSlots(
  inviteToken: string,
  date?: string,
): Promise<ArrivalRescheduleSlotsResponse> {
  const response = await apiFetch(`${API_BASE}/api/arrival/slots`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ inviteToken, ...(date ? { date } : {}) }),
  });
  if (!response.ok) {
    throw new Error((await response.json().catch(() => null))?.detail || 'Could not load available times.');
  }
  const payload = await response.json();
  const rawList: any[] = Array.isArray(payload) ? payload : (Array.isArray(payload?.slots) ? payload.slots : []);
  const durationMinutes = Number(payload?.durationMinutes || 60);
  const allSlots: ArrivalRescheduleSlot[] = rawList
    .map(item => {
      if (typeof item === 'string') {
        const endIso = new Date(Date.parse(item) + durationMinutes * 60_000).toISOString();
        return { startTime: item, endTime: endIso };
      }
      return {
        startTime: String(item.startTime || ''),
        endTime: String(item.endTime || item.startTime || ''),
      };
    })
    .filter(item => Boolean(item.startTime));
  const filtered = date
    ? allSlots.filter(slot => getHobartDateKey(slot.startTime) === date)
    : allSlots;
  return {
    durationMinutes,
    slots: filtered,
    allSlots,
  };
}

export interface ArrivalRescheduleResponse extends ArrivalInviteStatusResponse {
  status: string;
  smsSent?: boolean;
  smsError?: string | null;
}

export async function rescheduleArrivalBooking(
  inviteToken: string,
  newStartTime: string,
): Promise<ArrivalRescheduleResponse> {
  const response = await apiFetch(`${API_BASE}/api/arrival/reschedule`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      inviteToken,
      startTime: newStartTime,
      newStartTime,
    }),
  });
  if (!response.ok) {
    const detail = (await response.json().catch(() => null))?.detail || 'Could not reschedule booking.';
    const err = new Error(detail) as Error & { status?: number };
    err.status = response.status;
    throw err;
  }
  const raw = await response.json();
  return {
    status: String(raw?.status || 'rescheduled'),
    smsSent: typeof raw?.smsSent === 'boolean' ? raw.smsSent : undefined,
    smsError: raw?.smsError ?? null,
    ...normalizeArrivalStatusResponse(raw),
  };
}

export async function cancelArrivalBooking(
  inviteToken: string,
): Promise<{
  status: string;
  windowState: ArrivalWindowState;
  booking: ArrivalClientBookingSummary | null;
}> {
  const response = await apiFetch(`${API_BASE}/api/arrival/cancel`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ inviteToken }),
  });
  if (!response.ok) {
    throw new Error((await response.json().catch(() => null))?.detail || 'Could not cancel booking.');
  }
  const raw = await response.json();
  return {
    status: String(raw?.status || 'cancelled'),
    windowState: (raw?.windowState || 'closed') as ArrivalWindowState,
    booking: raw?.booking ?? null,
  };
}



export async function acknowledgeThreadArrival(threadId: string, sessionId: string): Promise<void> {

  const response = await apiFetch(

    `${API_BASE}/api/threads/${encodeURIComponent(threadId)}/arrivals/${encodeURIComponent(sessionId)}/acknowledge`,

    { method: 'POST' },

  );

  if (!response.ok) {

    const payload = await response.json().catch(() => null);

    throw new Error(payload?.detail || 'Could not acknowledge the customer arrival.');

  }

}



export async function getClientArrivalSession(sessionId: string, token: string): Promise<ArrivalSession> {

  const response = await apiFetch(`${API_BASE}/api/arrival/client/${encodeURIComponent(sessionId)}`, {

    headers: { Authorization: `Arrival ${token}` },

  });

  if (!response.ok) throw new Error((await response.json().catch(() => null))?.detail || 'Arrival chat unavailable.');

  return response.json();

}



export async function sendClientArrivalMessage(sessionId: string, token: string, text: string): Promise<void> {

  const response = await apiFetch(`${API_BASE}/api/arrival/client/${encodeURIComponent(sessionId)}/messages`, {

    method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Arrival ${token}` }, body: JSON.stringify({ text }),

  });

  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, 'Message failed to send.'));
  }

}



export async function listArrivalSessions(): Promise<ArrivalSession[]> {

  const response = await apiFetch(`${API_BASE}/api/arrival/admin/sessions`);

  if (!response.ok) throw new Error('Could not load arrival chats.');

  return response.json();

}



export async function getAdminArrivalSession(sessionId: string): Promise<ArrivalSession> {

  const response = await apiFetch(`${API_BASE}/api/arrival/admin/sessions/${encodeURIComponent(sessionId)}`);

  if (!response.ok) throw new Error('Could not load arrival chat.');

  return response.json();

}



export async function sendAdminArrivalMessage(
  sessionId: string,
  text: string,
  options?: { quickReplySlot?: number },
): Promise<{ message: ArrivalMessage; voiceGuardUntil?: string | null }> {

  const response = await apiFetch(`${API_BASE}/api/arrival/admin/sessions/${encodeURIComponent(sessionId)}/messages`, {

    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      text,
      ...(options?.quickReplySlot !== undefined ? { quickReplySlot: options.quickReplySlot } : {}),
    }),

  });

  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, 'Message failed to send.'));
  }

  return response.json();

}



export async function closeArrivalSession(sessionId: string): Promise<ArrivalSession> {
  const response = await apiFetch(`${API_BASE}/api/arrival/admin/sessions/${encodeURIComponent(sessionId)}/close`, { method: 'POST' });
  if (!response.ok) throw new Error('Could not close arrival chat.');
  return response.json();
}

export async function acknowledgeArrivalSession(
  sessionId: string,
): Promise<{ status: string; sessionId: string; acknowledgedAt: string | null }> {
  const response = await apiFetch(
    `${API_BASE}/api/arrival/admin/sessions/${encodeURIComponent(sessionId)}/acknowledge`,
    { method: 'POST' },
  );
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, 'Could not acknowledge arrival.'));
  }
  return response.json();
}

export async function acknowledgeBookingEndWarning(sessionId: string): Promise<ArrivalSession> {
  const response = await apiFetch(
    `${API_BASE}/api/arrival/admin/sessions/${encodeURIComponent(sessionId)}/ack-end-warning`,
    { method: 'POST' },
  );
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, 'Could not acknowledge booking end warning.'));
  }
  return response.json();
}

export interface ArrivalQuickReplyItem {
  slot: number;
  label: string;
  message: string;
  imageUrl?: string;
}

export interface ArrivalQuickReplyImageResponse {
  slot?: number;
  imageUrl?: string;
  arrivalQuickReplies?: ArrivalQuickReplyItem[];
}

export async function uploadArrivalQuickReplyImage(
  slot: number,
  file: File,
): Promise<ArrivalQuickReplyImageResponse> {
  const formData = new FormData();
  formData.append('file', file, file.name?.trim() ? file.name : 'upload.jpg');
  const response = await apiFetch(`${API_BASE}/api/arrival/admin/quick-replies/${slot}/image`, {
    method: 'POST',
    body: formData,
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, 'Could not upload quick-reply image.'));
  }
  return response.json();
}

export async function deleteArrivalQuickReplyImage(
  slot: number,
): Promise<ArrivalQuickReplyImageResponse> {
  const response = await apiFetch(`${API_BASE}/api/arrival/admin/quick-replies/${slot}/image`, {
    method: 'DELETE',
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, 'Could not remove quick-reply image.'));
  }
  return response.json();
}

export async function updateArrivalQuickReplies(
  items: ArrivalQuickReplyItem[],
): Promise<ArrivalQuickReplyItem[]> {
  const response = await apiFetch(`${API_BASE}/api/arrival/admin/quick-replies`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ arrivalQuickReplies: items }),
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || 'Could not update arrival quick replies.');
  }
  const payload = await response.json().catch(() => null);
  return Array.isArray(payload?.arrivalQuickReplies) ? payload.arrivalQuickReplies : items;
}

export async function ensureBookingArrivalSession(
  bookingId: string,
): Promise<{ session: ArrivalSession; created: boolean }> {
  const response = await apiFetch(
    `${API_BASE}/api/arrival/admin/sessions/for-booking/${encodeURIComponent(bookingId)}`,
    { method: 'POST' },
  );
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || 'Could not open arrival session for this booking.');
  }
  return response.json();
}

export interface ArrivalCallSnapshotResponse {
  call: ArrivalVoiceCallState | null;
  webrtcIceServers?: RTCIceServer[];
  webrtcForceRelay?: boolean;
  smsWakeSent?: boolean;
}

function normalizeCallSnapshot(raw: any): ArrivalCallSnapshotResponse {
  const callObj = raw?.call !== undefined ? raw.call : (raw?.id ? raw : null);
  return {
    call: callObj ?? null,
    webrtcIceServers: Array.isArray(raw?.webrtcIceServers) ? raw.webrtcIceServers : undefined,
    webrtcForceRelay: typeof raw?.webrtcForceRelay === 'boolean' ? raw.webrtcForceRelay : undefined,
    smsWakeSent: Boolean(callObj?.smsWakeSent ?? raw?.smsWakeSent),
  };
}

export async function getProviderArrivalCall(sessionId: string): Promise<ArrivalCallSnapshotResponse> {
  const response = await apiFetch(
    `${API_BASE}/api/arrival/admin/sessions/${encodeURIComponent(sessionId)}/call`,
    { cache: 'no-store' },
  );
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || 'Could not load voice call state.');
  }
  return normalizeCallSnapshot(await response.json());
}

export async function startProviderArrivalCallOffer(
  sessionId: string,
  sdp: string,
): Promise<ArrivalCallSnapshotResponse> {
  const response = await apiFetch(
    `${API_BASE}/api/arrival/admin/sessions/${encodeURIComponent(sessionId)}/call/offer`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ sdp, type: 'offer' }),
    },
  );
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || 'Could not start voice call.');
  }
  return normalizeCallSnapshot(await response.json());
}

export async function answerProviderArrivalCall(
  sessionId: string,
  callId: string,
  sdp: string,
): Promise<ArrivalCallSnapshotResponse> {
  const response = await apiFetch(
    `${API_BASE}/api/arrival/admin/sessions/${encodeURIComponent(sessionId)}/call/${encodeURIComponent(callId)}/answer`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ sdp, type: 'answer' }),
    },
  );
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || 'Could not answer voice call.');
  }
  return normalizeCallSnapshot(await response.json());
}

export async function sendProviderArrivalCallIce(
  sessionId: string,
  callId: string,
  candidates: Record<string, unknown>[],
): Promise<ArrivalCallSnapshotResponse> {
  const response = await apiFetch(
    `${API_BASE}/api/arrival/admin/sessions/${encodeURIComponent(sessionId)}/call/${encodeURIComponent(callId)}/ice`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ candidates }),
    },
  );
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || 'Could not submit ICE candidates.');
  }
  return normalizeCallSnapshot(await response.json());
}

export async function hangupProviderArrivalCall(
  sessionId: string,
  callId: string,
): Promise<ArrivalCallSnapshotResponse> {
  const response = await apiFetch(
    `${API_BASE}/api/arrival/admin/sessions/${encodeURIComponent(sessionId)}/call/${encodeURIComponent(callId)}/hangup`,
    { method: 'POST' },
  );
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || 'Could not end voice call.');
  }
  return normalizeCallSnapshot(await response.json());
}

export async function getClientArrivalCall(
  sessionId: string,
  token: string,
): Promise<ArrivalCallSnapshotResponse> {
  const response = await apiFetch(
    `${API_BASE}/api/arrival/client/${encodeURIComponent(sessionId)}/call`,
    {
      headers: { Authorization: `Arrival ${token}` },
      cache: 'no-store',
    },
  );
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || 'Could not load voice call state.');
  }
  return normalizeCallSnapshot(await response.json());
}

export async function startClientArrivalCallOffer(
  sessionId: string,
  token: string,
  sdp: string,
): Promise<ArrivalCallSnapshotResponse> {
  const response = await apiFetch(
    `${API_BASE}/api/arrival/client/${encodeURIComponent(sessionId)}/call/offer`,
    {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Arrival ${token}`,
      },
      body: JSON.stringify({ sdp, type: 'offer' }),
    },
  );
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || 'Could not start voice call.');
  }
  return normalizeCallSnapshot(await response.json());
}

export async function answerClientArrivalCall(
  sessionId: string,
  token: string,
  callId: string,
  sdp: string,
): Promise<ArrivalCallSnapshotResponse> {
  const response = await apiFetch(
    `${API_BASE}/api/arrival/client/${encodeURIComponent(sessionId)}/call/${encodeURIComponent(callId)}/answer`,
    {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Arrival ${token}`,
      },
      body: JSON.stringify({ sdp, type: 'answer' }),
    },
  );
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || 'Could not answer voice call.');
  }
  return normalizeCallSnapshot(await response.json());
}

export async function sendClientArrivalCallIce(
  sessionId: string,
  token: string,
  callId: string,
  candidates: Record<string, unknown>[],
): Promise<ArrivalCallSnapshotResponse> {
  const response = await apiFetch(
    `${API_BASE}/api/arrival/client/${encodeURIComponent(sessionId)}/call/${encodeURIComponent(callId)}/ice`,
    {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Arrival ${token}`,
      },
      body: JSON.stringify({ candidates }),
    },
  );
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || 'Could not submit ICE candidates.');
  }
  return normalizeCallSnapshot(await response.json());
}

export async function hangupClientArrivalCall(
  sessionId: string,
  token: string,
  callId: string,
): Promise<ArrivalCallSnapshotResponse> {
  const response = await apiFetch(
    `${API_BASE}/api/arrival/client/${encodeURIComponent(sessionId)}/call/${encodeURIComponent(callId)}/hangup`,
    {
      method: 'POST',
      headers: { Authorization: `Arrival ${token}` },
    },
  );
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || 'Could not end voice call.');
  }
  return normalizeCallSnapshot(await response.json());
}



export interface PushConfig {

  supported: boolean;

  configured: boolean;

  publicKey: string;

  activeSubscriptions: number;

}



export async function getPushConfig(): Promise<PushConfig> {

  const response = await apiFetch(`${API_BASE}/api/push/config`, { cache: 'no-store' });

  if (!response.ok) throw new Error('Could not load push notification settings.');

  return response.json();

}



export async function savePushSubscription(subscription: PushSubscriptionJSON): Promise<void> {

  const response = await apiFetch(`${API_BASE}/api/push/subscriptions`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify(subscription),

  });

  if (!response.ok) throw new Error((await response.json().catch(() => null))?.detail || 'Could not enable push alerts.');

}



export async function deletePushSubscription(subscription: PushSubscriptionJSON): Promise<void> {

  const response = await apiFetch(`${API_BASE}/api/push/subscriptions`, {

    method: 'DELETE',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify(subscription),

  });

  if (!response.ok) throw new Error('Could not disable push alerts.');

}



export interface ManualLearningEntry {

  id: string;

  type: 'manual_guidance';

  topic: string;

  applies_when: string;

  instruction: string;

  example_reply: string;

  owner_topic: string;

  owner_guidance: string;

  text: string;

  created_at: string;

  updated_at: string;

  scope?: 'shared';

}



export async function setThreadPinned(threadId: string, pinned: boolean): Promise<{ status: string; pinned: boolean }> {

  const response = await apiFetch(`${API_BASE}/api/threads/${threadId}/pin`, {

    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ pinned }),

  });

  if (!response.ok) throw new Error(`Failed to update pin: ${response.statusText}`);

  return response.json();

}



export async function setThreadBlocked(threadId: string, blocked: boolean): Promise<{ status: string; blocked: boolean }> {

  const response = await apiFetch(`${API_BASE}/api/threads/${threadId}/block`, {

    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ blocked }),

  });

  if (!response.ok) throw new Error(`Failed to update blocked contact: ${response.statusText}`);

  return response.json();

}



export interface BlockedContact {

  id: string;

  smsAccountKey: 'primary';

  customerPhone: string;

  blockedAt: string;

}



export async function listBlockedContacts(): Promise<BlockedContact[]> {

  const response = await apiFetch(`${API_BASE}/api/settings/blocked-contacts`, { cache: 'no-store' });

  if (!response.ok) throw new Error(`Failed to list blocked contacts: ${response.statusText}`);

  return response.json();

}



export async function unblockContact(smsAccountKey: 'primary', customerPhone: string): Promise<void> {

  const query = new URLSearchParams({ smsAccountKey, customerPhone });

  const response = await apiFetch(`${API_BASE}/api/settings/blocked-contacts?${query}`, { method: 'DELETE' });

  if (!response.ok) throw new Error(`Failed to unblock contact: ${response.statusText}`);

}



export interface SmsLineProfile {

  displayName: string;

  providerName: string;

  informationUrl: string;

  autoReplyEnabled: boolean;

  timezone?: string;

}



export async function getSmsLineProfiles(): Promise<Record<'primary', SmsLineProfile>> {

  const response = await apiFetch(`${API_BASE}/api/settings/line-profiles`, { cache: 'no-store' });

  if (!response.ok) throw new Error(`Failed to load line settings: ${response.statusText}`);

  return (await response.json()).profiles;

}



export async function saveSmsLineProfiles(profiles: Record<'primary', SmsLineProfile>): Promise<void> {

  const response = await apiFetch(`${API_BASE}/api/settings/line-profiles`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify(profiles),

  });

  if (!response.ok) {

    const error = await response.json().catch(() => null);

    throw new Error(error?.detail || `Failed to save line settings: ${response.statusText}`);

  }

}



export async function saveSmsLineAutoReply(

  accountKey: 'primary',

  enabled: boolean,

): Promise<{ status: string; accountKey: 'primary'; autoReplyEnabled: boolean }> {

  const response = await apiFetch(`${API_BASE}/api/settings/line-profiles/${accountKey}/auto-reply`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({ enabled }),

  });

  if (!response.ok) {

    const error = await response.json().catch(() => null);

    throw new Error(error?.detail || `Failed to save auto-reply for ${accountKey}.`);

  }

  return response.json();

}



export interface LearnedInformationEntry extends Omit<ManualLearningEntry, 'scope'> {

  scope: 'primary' | 'shared' | 'internal';
  review_status?: 'pending' | 'approved';

  retrieval_enabled?: boolean;

  category?: string;

  review_note?: string;

  review_source?: 'ai-drafted' | 'ai-redrafted' | 'staff-edited-reply' | 'message-correction' | 'sms-pair-template';

}



export interface KnowledgeCuratorRecordRef {

  id: string;

  revision: number;

}



export interface KnowledgeCuratorRecordPreview extends KnowledgeCuratorRecordRef {

  reference_status: 'current' | 'stale' | 'missing' | 'malformed';

  expected_revision?: number | null;

  current_revision?: number | null;

  position?: number | null;

  reason_code?: string;

  scope?: string;

  sms_line?: string;

  source_type?: string;

  topic?: string;

  canonical_key?: string;

  customer_message?: string;

  applies_when?: string;

  approved_reply?: string;

  instruction?: string;

  example_reply?: string;

  knowledge_text?: string;

  status?: string;

  review_status?: string;

  retrieval_enabled?: boolean;

  created_at?: string;

  updated_at?: string;

  metadata_issues?: { missing_fields: string[]; invalid_fields: string[] };

}



export type KnowledgeCuratorResolution =

  | 'keep_all_examples' | 'select_current_rule' | 'create_merged_draft' | 'needs_manual_investigation'

  | 'keep_both_distinct' | 'create_consolidation_draft' | 'create_metadata_repair_draft'

  | 'add_safe_replacement_draft' | 'not_an_issue' | 'dismiss_for_now';



export interface KnowledgeCuratorProposal {

  id: string;

  fingerprint: string;

  canonical_key: string;

  scope: 'shared' | 'internal';

  finding_type: string;

  records: KnowledgeCuratorRecordRef[];

  reason_codes: string[];

  evidence: { reason_codes: string[]; record_count: number; missing_fields?: string[]; invalid_fields?: string[]; dynamic_type?: string; same_applicability?: boolean; applicability_status?: string; source_role?: string; trigger_excerpt?: string };

  proposed_action: 'no_action' | 'ask_owner' | 'draft_replacement' | 'draft_supersession' | 'quarantine_for_review' | 'merge_duplicate';

  confidence: string;

  owner_questions: string[];

  status: 'proposed' | 'accepted' | 'rejected' | 'dismissed' | 'applied' | 'resolved' | 'resolved_not_an_issue' | 'resolved_no_longer_detected';

  created_at: string;

  updated_at: string;

  draft_entry_id?: string | null;

  resolution?: KnowledgeCuratorResolution;

  selected_record_ids?: string[];

  record_previews?: KnowledgeCuratorRecordPreview[];

  actionable?: boolean;

}



export interface KnowledgeCuratorRun {

  id: string;

  status: 'completed' | 'completed_with_warning';

  error_code?: string | null;

  message: string;

  started_at: string;

  completed_at: string;

  finding_counts: Record<string, number>;

  finding_count: number;

  created_proposals: number;

  safe_repairs_completed?: number;

  ai_helper_status?: string | null;

}



export interface KnowledgeCuratorState {

  runs: KnowledgeCuratorRun[];

  proposals: KnowledgeCuratorProposal[];

}



export interface SmsLearningPreviewItem {

  id: string;

  account_key: 'primary';

  customer: string;

  reply: string;

  reason: string;

  topic?: string;

  applies_when?: string;

  instruction?: string;

  example_reply?: string;

}



export interface SmsLearningPreview {

  sampled: number;

  candidates: SmsLearningPreviewItem[];

  rejected: SmsLearningPreviewItem[];

}



export async function getSettings(): Promise<SystemSettings> {

  const response = await apiFetch(`${API_BASE}/api/settings`, { cache: 'no-store' });

  if (!response.ok) {

    throw new Error(`Failed to get settings: ${response.statusText}`);

  }

  return response.json();

}



export async function downloadMessagesCsv(
  filters?: BulkSmsAudienceFilters,
): Promise<{ blob: Blob; filename: string }> {
  const params = buildBulkSmsAudienceParams(filters, false);
  const qs = params.toString();
  const response = await apiFetch(
    `${API_BASE}/api/settings/messages/export.csv${qs ? `?${qs}` : ''}`,
    {
      credentials: 'same-origin',
    },
  );
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || `Message export failed: ${response.statusText}`);
  }
  const disposition = response.headers.get('content-disposition') || '';
  const filename = disposition.match(/filename="?([^";]+)"?/i)?.[1] || 'messages-export.csv';
  return { blob: await response.blob(), filename };
}



export async function updateSettings(settings: { openaiApiKey?: string; systemPrompt?: string; userPrompt?: string; autoReplyGlobalEnabled?: boolean; trainingModeEnabled?: boolean; showMessageAvatars?: boolean; catchUpLookbackDays?: number; publicWebpageEnabled?: boolean }): Promise<{ status: string }> {

  const response = await apiFetch(`${API_BASE}/api/settings`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify(settings),

  });

  if (!response.ok) {

    throw new Error(`Failed to update settings: ${response.statusText}`);

  }

  const result = await response.json();

  if (typeof settings.showMessageAvatars === 'boolean') {

    window.dispatchEvent(new CustomEvent('message-avatar-setting-changed', {

      detail: { showMessageAvatars: settings.showMessageAvatars },

    }));

  }

  return result;

}



export interface BusinessVariable {

  key: string;

  token?: string;

  label: string;

  value: string;

  description?: string;

  required?: boolean;

  required_status?: string;

  readOnly?: boolean;

}



export interface RagStatus {

  enabled: boolean;

  feature_flag_enabled: boolean;

  rag_state: string;

  dataset_path?: string;

  validation_status: string;

  validation_error?: string | null;

  total_examples: number;

  intent_counts: Record<string, number>;

  dataset_hash?: string | null;

  last_validated_at?: string | null;

}



export async function getRagStatus(): Promise<RagStatus> {

  const response = await apiFetch(`${API_BASE}/api/admin/rag/status`);

  if (!response.ok) {

    throw new Error(`Failed to get RAG status: ${response.statusText}`);

  }

  return response.json();

}



export async function getBusinessVariables(): Promise<BusinessVariable[]> {

  const response = await apiFetch(`${API_BASE}/api/settings/business-variables`);

  if (!response.ok) {

    throw new Error(`Failed to get business variables: ${response.statusText}`);

  }

  const result: { variables: BusinessVariable[] } = await response.json();

  return result.variables;

}



export async function saveBusinessVariables(variables: BusinessVariable[]): Promise<{ status: string; variables: BusinessVariable[] }> {

  const response = await apiFetch(`${API_BASE}/api/settings/business-variables`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({ variables }),

  });

  if (!response.ok) {

    const error = await response.json().catch(() => null);

    throw new Error(error?.detail || `Failed to save business variables: ${response.statusText}`);

  }

  return response.json();

}



export async function listKnowledgeFiles(): Promise<KnowledgeFile[]> {

  const response = await apiFetch(`${API_BASE}/api/settings/knowledge-files`);

  if (!response.ok) {

    throw new Error(`Failed to list knowledge files: ${response.statusText}`);

  }

  return response.json();

}



export async function createManualLearning(

  topic: string,

  guidance: string,

  scope: 'shared',

): Promise<{ status: string; filename: string; entry: ManualLearningEntry }> {

  const response = await apiFetch(`${API_BASE}/api/settings/learnings`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({ topic, guidance, scope }),

  });

  if (!response.ok) {

    const payload = await response.json().catch(() => null);

    throw new Error(payload?.detail || 'The learning could not be structured. Nothing was saved.');

  }

  return response.json();

}



export async function listLearnedInformation(): Promise<LearnedInformationEntry[]> {

  const response = await apiFetch(`${API_BASE}/api/settings/learnings`);

  if (!response.ok) throw new Error('Failed to load learned rules.');

  return (await response.json()).entries;

}



export async function getKnowledgeCuratorState(): Promise<KnowledgeCuratorState> {

  const response = await apiFetch(`${API_BASE}/api/settings/knowledge-curator`, { cache: 'no-store' });

  if (!response.ok) throw new Error('Failed to load the knowledge curator.');

  return response.json();

}



export async function runKnowledgeCurator(): Promise<{ run: KnowledgeCuratorRun; proposals: KnowledgeCuratorProposal[] }> {

  const response = await apiFetch(`${API_BASE}/api/settings/knowledge-curator/run`, { method: 'POST' });

  if (!response.ok) throw new Error((await response.json().catch(() => null))?.detail || 'Knowledge audit could not run.');

  return response.json();

}



export async function acceptKnowledgeCuratorProposal(id: string): Promise<KnowledgeCuratorProposal> {

  const response = await apiFetch(`${API_BASE}/api/settings/knowledge-curator/proposals/${encodeURIComponent(id)}/accept`, { method: 'POST' });

  if (!response.ok) throw new Error((await response.json().catch(() => null))?.detail || 'Proposal could not be added to review.');

  return (await response.json()).proposal;

}



export async function transitionKnowledgeCuratorProposal(id: string, transition: 'reject' | 'dismiss'): Promise<KnowledgeCuratorProposal> {

  const response = await apiFetch(`${API_BASE}/api/settings/knowledge-curator/proposals/${encodeURIComponent(id)}/${transition}`, { method: 'POST' });

  if (!response.ok) throw new Error((await response.json().catch(() => null))?.detail || 'Proposal state could not be changed.');

  return (await response.json()).proposal;

}



export async function resolveKnowledgeCuratorProposal(id: string, resolution: KnowledgeCuratorResolution, selectedRecordIds: string[] = []): Promise<KnowledgeCuratorProposal> {

  const response = await apiFetch(`${API_BASE}/api/settings/knowledge-curator/proposals/${encodeURIComponent(id)}/resolve`, {

    method: 'POST', headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({ resolution, selected_record_ids: selectedRecordIds }),

  });

  if (!response.ok) throw new Error((await response.json().catch(() => null))?.detail || 'Proposal could not be resolved.');

  return (await response.json()).proposal;

}



export async function updateLearnedInformation(entry: LearnedInformationEntry): Promise<LearnedInformationEntry> {

  const response = await apiFetch(`${API_BASE}/api/settings/learnings/${encodeURIComponent(entry.id)}`, {

    method: 'PUT', headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({ topic: entry.topic || '', text: entry.text, scope: entry.scope }),

  });

  if (!response.ok) throw new Error((await response.json().catch(() => null))?.detail || 'Failed to save learned rule.');

  return (await response.json()).entry;

}



export async function approveLearnedInformation(id: string): Promise<LearnedInformationEntry> {

  const response = await apiFetch(`${API_BASE}/api/settings/learnings/${encodeURIComponent(id)}/approve`, { method: 'POST' });

  if (!response.ok) throw new Error((await response.json().catch(() => null))?.detail || 'Failed to approve learned rule.');

  return (await response.json()).entry;

}



export async function approvePendingLearnedInformation(): Promise<{ processed: number; active: number; restricted: number }> {

  const response = await apiFetch(`${API_BASE}/api/settings/learnings/approve-pending`, { method: 'POST' });

  if (!response.ok) throw new Error((await response.json().catch(() => null))?.detail || 'Failed to approve pending learned rules.');

  return response.json();

}



export async function approveSelectedLearnedInformation(entryIds: string[]): Promise<{ processed: number; active: number; restricted: number }> {

  const response = await apiFetch(`${API_BASE}/api/settings/learnings/approve-selected`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({ entry_ids: entryIds }),

  });

  if (!response.ok) throw new Error((await response.json().catch(() => null))?.detail || 'Failed to approve selected learned rules.');

  return response.json();

}



export async function previewSmsPairLearnings(limit = 50): Promise<SmsLearningPreview> {

  const response = await apiFetch(`${API_BASE}/api/settings/learnings/sms-pair-preview`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({ limit }),

  });

  if (!response.ok) throw new Error((await response.json().catch(() => null))?.detail || 'Failed to generate the SMS training preview.');

  return response.json();

}



export async function importSmsPairLearningCandidates(

  candidates: SmsLearningPreviewItem[],

): Promise<{ status: string; created: number; skipped: number }> {

  const response = await apiFetch(`${API_BASE}/api/settings/learnings/sms-pair-import`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({ candidates: candidates.map(({ id, account_key, topic, applies_when, instruction, example_reply }) => ({

      id,

      account_key,

      topic: topic || '',

      applies_when: applies_when || '',

      instruction: instruction || '',

      example_reply: example_reply || '',

    })) }),

  });

  if (!response.ok) throw new Error((await response.json().catch(() => null))?.detail || 'Failed to add SMS learning candidates to review.');

  return response.json();

}



export async function redraftLearnedInformation(id: string): Promise<LearnedInformationEntry> {

  const response = await apiFetch(`${API_BASE}/api/settings/learnings/${encodeURIComponent(id)}/redraft`, { method: 'POST' });

  if (!response.ok) throw new Error((await response.json().catch(() => null))?.detail || 'Failed to redraft learned rule.');

  return (await response.json()).entry;

}



export async function redraftPendingLearnedInformation(): Promise<{ processed: number; failed: number }> {

  const response = await apiFetch(`${API_BASE}/api/settings/learnings/redraft-pending`, { method: 'POST' });

  if (!response.ok) throw new Error((await response.json().catch(() => null))?.detail || 'Failed to redraft pending learned rules.');

  return response.json();

}



export async function moveAllLearnedInformationToReview(): Promise<number> {

  const response = await apiFetch(`${API_BASE}/api/settings/learnings/move-all-to-review`, { method: 'POST' });

  if (!response.ok) throw new Error((await response.json().catch(() => null))?.detail || 'Failed to move learned rules to review.');

  return (await response.json()).moved;

}



export async function archiveLearnedInformation(entryId: string): Promise<LearnedInformationEntry> {
  const response = await apiFetch(`${API_BASE}/api/settings/learnings/${encodeURIComponent(entryId)}/archive`, { method: 'POST' });
  if (!response.ok) throw new Error((await response.json().catch(() => null))?.detail || 'Failed to archive learned rule.');
  return (await response.json()).entry;
}

export async function deleteLearnedInformation(id: string): Promise<void> {

  const response = await apiFetch(`${API_BASE}/api/settings/learnings/${encodeURIComponent(id)}`, { method: 'DELETE' });

  if (!response.ok) throw new Error((await response.json().catch(() => null))?.detail || 'Failed to delete learned rule.');

}



export async function uploadKnowledgeFile(file: File): Promise<{ status: string; filename: string }> {

  const formData = new FormData();

  formData.append('file', file);



  const response = await apiFetch(`${API_BASE}/api/settings/upload-knowledge`, {

    method: 'POST',

    body: formData,

  });

  if (!response.ok) {

    throw new Error(`Failed to upload knowledge file: ${response.statusText}`);

  }

  return response.json();

}



export async function uploadCredentialsFile(file: File): Promise<{ status: string }> {

  const formData = new FormData();

  formData.append('file', file);



  const response = await apiFetch(`${API_BASE}/api/settings/upload-credentials`, {

    method: 'POST',

    body: formData,

  });

  if (!response.ok) {

    throw new Error(`Failed to upload credentials file: ${response.statusText}`);

  }

  return response.json();

}



export interface ProviderAvatarResponse {
  status?: string;
  providerAvatarUrl: string;
  hasCustomProviderAvatar: boolean;
}

export async function uploadProviderAvatar(file: File): Promise<ProviderAvatarResponse> {
  const formData = new FormData();
  formData.append('file', file, file.name?.trim() ? file.name : 'upload.jpg');

  const response = await apiFetch(`${API_BASE}/api/settings/provider-avatar`, {
    method: 'POST',
    body: formData,
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, `Failed to upload provider photo: ${response.statusText}`));
  }
  return response.json();
}

export async function deleteProviderAvatar(): Promise<ProviderAvatarResponse> {
  const response = await apiFetch(`${API_BASE}/api/settings/provider-avatar`, {
    method: 'DELETE',
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || `Failed to reset provider photo: ${response.statusText}`);
  }
  return response.json();
}

export interface ParkingImageResponse {
  status?: string;
  parkingImageUrl: string;
  hasParkingImage: boolean;
}

export async function getParkingImageSettings(): Promise<ParkingImageResponse> {
  const response = await apiFetch(`${API_BASE}/api/settings/parking-image`, {
    cache: 'no-store',
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || `Failed to load parking image settings: ${response.statusText}`);
  }
  return response.json();
}

export async function uploadParkingImage(file: File): Promise<ParkingImageResponse> {
  const formData = new FormData();
  formData.append('file', file, file.name?.trim() ? file.name : 'upload.jpg');

  const response = await apiFetch(`${API_BASE}/api/settings/parking-image`, {
    method: 'POST',
    body: formData,
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, `Failed to upload parking image: ${response.statusText}`));
  }
  return response.json();
}

export async function deleteParkingImage(): Promise<ParkingImageResponse> {
  const response = await apiFetch(`${API_BASE}/api/settings/parking-image`, {
    method: 'DELETE',
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, `Failed to remove parking image: ${response.statusText}`));
  }
  return response.json();
}

export interface LandingMediaItem {
  slotId: string;
  label: string;
  kind: 'image' | 'video';
  defaultUrl: string;
  url: string;
  isCustom: boolean;
  updatedAt: string | null;
  contentType: string;
  sizeBytes: number | null;
}

export async function getLandingMedia(): Promise<LandingMediaItem[]> {
  const response = await apiFetch(`${API_BASE}/api/settings/landing-media`, {
    cache: 'no-store',
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, `Failed to load landing media (${response.status})`));
  }
  const data = await response.json();
  return Array.isArray(data?.items) ? data.items : [];
}

export async function uploadLandingMedia(slotId: string, file: File): Promise<LandingMediaItem> {
  const formData = new FormData();
  formData.append('file', file, file.name?.trim() ? file.name : 'upload');
  const response = await apiFetch(`${API_BASE}/api/settings/landing-media/${encodeURIComponent(slotId)}`, {
    method: 'POST',
    body: formData,
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, `Failed to upload landing media (${response.status})`));
  }
  const data = await response.json();
  return data?.item ?? data;
}

export async function deleteLandingMedia(slotId: string): Promise<LandingMediaItem> {
  const response = await apiFetch(`${API_BASE}/api/settings/landing-media/${encodeURIComponent(slotId)}`, {
    method: 'DELETE',
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, `Failed to reset landing media (${response.status})`));
  }
  const data = await response.json();
  return data?.item ?? data;
}

export interface AiPhotoItem {
  id: string;
  label: string;
  mediaType: string;
  sizeBytes: number;
  createdAt: string;
  url: string;
  okToShare?: boolean;
}

export async function getAiPhotos(): Promise<AiPhotoItem[]> {
  const response = await apiFetch(`${API_BASE}/api/settings/ai-photos`, {
    cache: 'no-store',
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || `Failed to load AI photos (${response.status})`);
  }
  const data = await response.json();
  return Array.isArray(data) ? data : (Array.isArray(data?.photos) ? data.photos : []);
}

export async function uploadAiPhoto(file: File, label?: string): Promise<AiPhotoItem> {
  const formData = new FormData();
  formData.append('file', file);
  const trimmedLabel = (label || '').trim();
  if (trimmedLabel) {
    formData.append('label', trimmedLabel);
  }
  const response = await apiFetch(`${API_BASE}/api/settings/ai-photos`, {
    method: 'POST',
    body: formData,
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || `Failed to upload AI photo (${response.status})`);
  }
  const data = await response.json();
  return data?.photo ?? data;
}

export async function deleteAiPhoto(photoId: string): Promise<void> {
  const response = await apiFetch(`${API_BASE}/api/settings/ai-photos/${encodeURIComponent(photoId)}`, {
    method: 'DELETE',
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || `Failed to delete AI photo (${response.status})`);
  }
}

export async function updateAiPhoto(
  photoId: string,
  patch: { label?: string; okToShare?: boolean },
): Promise<AiPhotoItem> {
  const response = await apiFetch(`${API_BASE}/api/settings/ai-photos/${encodeURIComponent(photoId)}`, {
    method: 'PATCH',
    credentials: 'include',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify(patch),
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || `Failed to update AI photo (${response.status})`);
  }
  const data = await response.json();
  return data.photo ?? data;
}

export interface FileContentResponse {

  content: string;

}



export interface SearchResultItem {

  index: number;

  input: string;

  output: string;

}



export interface SearchFileResponse {

  results: SearchResultItem[];

  totalMatches: number;

}



export async function getKnowledgeFile(filename: string): Promise<FileContentResponse> {

  const response = await apiFetch(`${API_BASE}/api/settings/knowledge-files/${filename}`);

  if (!response.ok) {

    throw new Error(`Failed to read file content: ${response.statusText}`);

  }

  return response.json();

}



export async function saveKnowledgeFile(filename: string, content: string): Promise<{ status: string }> {

  const response = await apiFetch(`${API_BASE}/api/settings/knowledge-files/${filename}`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({ content }),

  });

  if (!response.ok) {

    throw new Error(`Failed to save file content: ${response.statusText}`);

  }

  return response.json();

}



export async function deleteKnowledgeFile(filename: string): Promise<{ status: string }> {

  const response = await apiFetch(`${API_BASE}/api/settings/knowledge-files/${filename}`, {

    method: 'DELETE',

  });

  if (!response.ok) {

    throw new Error(`Failed to delete file: ${response.statusText}`);

  }

  return response.json();

}



export async function searchKnowledgeFile(filename: string, query: string): Promise<SearchFileResponse> {

  const response = await apiFetch(`${API_BASE}/api/settings/knowledge-files/${filename}/search`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({ query }),

  });

  if (!response.ok) {

    throw new Error(`Failed to search file: ${response.statusText}`);

  }

  return response.json();

}



export async function purgeKnowledgeFile(filename: string, query?: string, indices?: number[]): Promise<{ status: string; purgedCount: number }> {

  const response = await apiFetch(`${API_BASE}/api/settings/knowledge-files/${filename}/purge`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({ query, indices }),

  });

  if (!response.ok) {

    throw new Error(`Failed to purge file content: ${response.statusText}`);

  }

  return response.json();

}



export interface Service {

  id: string;

  name: string;

  description: string;

  price: number;

  duration: number;

  bufferMinutes?: number;

  showDuration?: boolean;

  /** Hidden services remain saved but are unavailable for new bookings. */

  isActive?: boolean;

  addonIds?: string[];

}



export interface ServiceAddon {

  id: string;

  name: string;

  description: string;

  price: number;

  extraTime: number;

  /** Server-side name for the additional appointment time. */

  duration?: number;

  serviceIds: string[];

}





export interface BookingPayload {

  serviceId: string;

  addonIds?: string[];

  name: string;

  phone: string;

  startTime: string;

  notes?: string;

  providerKey?: 'tori';

}



export async function getServices(options: { activeOnly?: boolean } = {}): Promise<Service[]> {

  const query = options.activeOnly ? '?active_only=true' : '';

  const response = await apiFetch(`${API_BASE}/api/services${query}`);

  if (!response.ok) {

    throw new Error(`Failed to fetch services: ${response.statusText}`);

  }

  return response.json();

}



export async function saveServices(services: Service[]): Promise<{ status: string }> {

  const response = await apiFetch(`${API_BASE}/api/services`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({ services }),

  });

  if (!response.ok) {

    throw new Error(`Failed to save services: ${response.statusText}`);

  }

  return response.json();

}



export async function getSmsTemplate(): Promise<{ template: string }> {

  const response = await apiFetch(`${API_BASE}/api/settings/sms-confirmation`);

  if (!response.ok) {

    throw new Error(`Failed to fetch SMS template: ${response.statusText}`);

  }

  return response.json();

}



export async function saveSmsTemplate(template: string): Promise<{ status: string }> {

  const response = await apiFetch(`${API_BASE}/api/settings/sms-confirmation`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({ template }),

  });

  if (!response.ok) {

    throw new Error(`Failed to save SMS template: ${response.statusText}`);

  }

  return response.json();

}



export interface BookingReminderConfig {

  enabled: boolean;

  minutesBefore: number;

  template: string;

}



export async function getBookingReminderConfig(): Promise<BookingReminderConfig> {

  const response = await apiFetch(`${API_BASE}/api/settings/booking-reminder`, { cache: 'no-store' });

  if (!response.ok) throw new Error('Failed to load booking reminder settings');

  return response.json();

}



export async function saveBookingReminderConfig(config: BookingReminderConfig): Promise<{ status: string }> {

  const response = await apiFetch(`${API_BASE}/api/settings/booking-reminder`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify(config),

  });

  if (!response.ok) throw new Error('Failed to save booking reminder settings');

  return response.json();

}



export async function createBooking(booking: BookingPayload): Promise<{ status: string; smsSent: string; smsError?: string | null }> {

  const response = await apiFetch(`${API_BASE}/api/calendar/bookings`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify(booking),

  });

  if (!response.ok) {

    const payload = await response.json().catch(() => null);

    throw new Error(payload?.detail || `Failed to create manual booking: ${response.statusText}`);

  }

  return response.json();

}





export interface WorkingHourEntry {

  day: string;

  enabled: boolean;

  open: string;

  close: string;

}



export async function getWorkingHours(init?: RequestInit): Promise<WorkingHourEntry[]> {

  const response = await apiFetch(`${API_BASE}/api/settings/working-hours`, init);

  if (!response.ok) throw new Error(`Failed to fetch working hours: ${response.statusText}`);

  return response.json();

}



export async function saveWorkingHours(hours: WorkingHourEntry[]): Promise<{ status: string }> {

  const response = await apiFetch(`${API_BASE}/api/settings/working-hours`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({ hours }),

  });

  if (!response.ok) throw new Error(`Failed to save working hours: ${response.statusText}`);

  return response.json();

}



export interface AvailabilitySlotDay {

  day: string; // 'Monday', 'Tuesday', etc.

  enabled: boolean;

  open?: string;

  close?: string;

  slots: string[]; // ['09:00', '09:30', '10:00', ...]

}



export interface AvailabilityConfig {

  maxDaysAhead: number;

  minBookingNoticeMinutes?: number;

  weeklyHours: AvailabilitySlotDay[];

}



export async function getAvailabilityConfig(): Promise<AvailabilityConfig> {

  const response = await apiFetch(`${API_BASE}/api/settings/availability`, { cache: 'no-store' });

  if (!response.ok) {

    const payload = await response.json().catch(() => null);

    throw new Error(payload?.detail || `Failed to fetch availability config: ${response.statusText}`);

  }

  return response.json();

}



export async function saveAvailabilityConfig(config: AvailabilityConfig): Promise<{ status: string }> {

  const response = await apiFetch(`${API_BASE}/api/settings/availability`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify(config),

  });

  if (!response.ok) {

    const payload = await response.json().catch(() => null);

    throw new Error(payload?.detail || `Failed to save availability config: ${response.statusText}`);

  }

  return response.json();

}



export interface MobileMessageConfig {
  outboundProvider?: 'android_gateway' | 'mobilemessage';
  androidGatewayEnabled?: boolean;
  androidGatewayUrl?: string;
  androidGatewayUsername?: string;
  androidGatewayPassword?: string;
  hasAndroidGatewayPassword?: boolean;
  androidGatewaySimNumber?: number | null;
  androidGatewayWebhookSecret?: string;
  hasAndroidGatewayWebhookSecret?: boolean;
  clearAndroidGatewayWebhookSecret?: boolean;
  mobilemessageEnabled?: boolean;
  username: string;
  password: string;
  hasPassword?: boolean;
  sender?: string;
  enabled: boolean;
}

export async function getMobileMessageConfig(): Promise<MobileMessageConfig> {
  const response = await apiFetch(`${API_BASE}/api/settings/mobilemessage`, { cache: 'no-store' });
  if (!response.ok) throw new Error(`Failed to fetch SMS gateway settings: ${response.statusText}`);
  return response.json();
}

export async function saveMobileMessageConfig(config: MobileMessageConfig): Promise<{ status: string }> {
  const response = await apiFetch(`${API_BASE}/api/settings/mobilemessage`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(config),
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || `Failed to save SMS gateway settings: ${response.statusText}`);
  }
  return response.json();
}

export type UserSessionEventType = 'login' | 'logout' | 'online' | 'offline' | 'crash' | 'app_exit' | 'js_error';

export interface UserLoginHistoryItem {
  event?: UserSessionEventType;
  at: string;
  username: string;
  device: string;
  detail?: string;
}

export type UserAppDiagnosticEventType =
  | 'android_crash'
  | 'android_exit_reason'
  | 'android_task_removed'
  | 'webview_error'
  | 'webview_unhandled_rejection'
  | 'login'
  | 'logout'
  | 'offline';

export type UserAppDiagnosticSeverity = 'info' | 'warning' | 'error';
export type UserAppDiagnosticCategory = 'all' | 'auth' | 'crashes';

export interface UserAppDiagnosticItem {
  id: string;
  eventType: UserAppDiagnosticEventType | string;
  severity: UserAppDiagnosticSeverity | string;
  reason: string | null;
  detail: string | null;
  username: string | null;
  device: string | null;
  appVersion: string | null;
  osVersion: string | null;
  occurredAt: string | null;
  createdAt: string | null;
}

export interface UserAppDiagnosticReportPayload {
  eventType: UserAppDiagnosticEventType;
  severity?: UserAppDiagnosticSeverity;
  reason?: string;
  detail?: string;
  device?: string;
  appVersion?: string;
  osVersion?: string;
  occurredAt?: string;
}

export interface AdminUserDiagnosticsResponse {
  items: UserAppDiagnosticItem[];
  total: number;
}

export interface UserAppSettings {
  userEnabled: boolean;
  userUsername: string;
  userPassword?: string;
  hasUserPassword?: boolean;
  arrivalWindowBeforeMinutes: number;
  arrivalWindowAfterMinutes: number;
  clientManageCutoffMinutes: number;
  arrivalTriggerSmsNumbers: string[];
  arrivalTriggerSmsKeywords: string[];
  newBookingChimeCount: number;
  notifyOnlyDuringScheduledHours?: boolean;
  audioNotifyBeforeShiftMinutes?: number;
  muteAudioDuringActiveBooking?: boolean;
  voiceCallEnabled: boolean;
  arrivalChatEnabled?: boolean;
  allowCallBeforeCheckin: boolean;
  requireCheckinForChatAndCall?: boolean;
  webrtcStunUrls: string[];
  webrtcTurnUrls: string[];
  webrtcTurnUsername: string;
  webrtcTurnPassword?: string;
  webrtcTurnCredential?: string;
  hasWebrtcTurnPassword?: boolean;
  hasTurnCredential?: boolean;
  clearWebrtcTurnPassword?: boolean;
  webrtcForceRelay: boolean;
  arrivalAddress?: string;
  arrivalParkingInstructions?: string;
  arrivalGoogleMapsUrl?: string;
  parkingImageUrl?: string;
  arrivalWelcomeMessage?: string;
  voiceTriggerEnabled?: boolean;
  voiceTriggerPhrase?: string;
  voiceTriggerMessage1?: string;
  voiceTriggerMessage2?: string;
  appointmentWorkflowEnabled?: boolean;
  userAssistantAiEnabled: boolean;
  appointmentGraceMinutes?: number;
  appointmentFollowupIntervalMinutes?: number;
  appointmentMaxFollowups?: number;
  appointmentNoShowThresholdMinutes?: number;
  appointmentIgnoreBufferOnLateReschedule?: boolean;
  appointmentAutoRescheduleEnabled?: boolean;
  appointmentEscalateOnConflict?: boolean;
  userOnline: boolean;
  activeUserConnections: number;
  lastUserLoginAt: string | null;
  lastUserLoginDevice: string | null;
  lastUserLogoutAt?: string | null;
  userLoginHistory: UserLoginHistoryItem[];
  configVersion?: number;
}

export const DEFAULT_VOICE_TRIGGER_PHRASE = 'emergency';
export const DEFAULT_VOICE_TRIGGER_MESSAGE_1 =
  'Tori, your current location and request for assistance has been sent to Police.';
export const DEFAULT_VOICE_TRIGGER_MESSAGE_2 =
  'Monitoring continues. Help is on the way Tori.';

export interface VoiceTriggerSettings {
  voiceTriggerEnabled: boolean;
  voiceTriggerPhrase: string;
  voiceTriggerMessage1: string;
  voiceTriggerMessage2: string;
}

function normalizeVoiceTriggerSettings(raw: Record<string, any> | null | undefined): VoiceTriggerSettings {
  const data = raw ?? {};
  return {
    voiceTriggerEnabled: Boolean(data.voiceTriggerEnabled),
    voiceTriggerPhrase:
      data.voiceTriggerPhrase === undefined || data.voiceTriggerPhrase === null
        ? DEFAULT_VOICE_TRIGGER_PHRASE
        : String(data.voiceTriggerPhrase),
    voiceTriggerMessage1:
      data.voiceTriggerMessage1 === undefined || data.voiceTriggerMessage1 === null
        ? DEFAULT_VOICE_TRIGGER_MESSAGE_1
        : String(data.voiceTriggerMessage1),
    voiceTriggerMessage2:
      data.voiceTriggerMessage2 === undefined || data.voiceTriggerMessage2 === null
        ? DEFAULT_VOICE_TRIGGER_MESSAGE_2
        : String(data.voiceTriggerMessage2),
  };
}

function normalizeUserAppSettings(raw: Record<string, any>): UserAppSettings {
  const hasTurn = Boolean(raw.hasWebrtcTurnPassword ?? raw.hasTurnCredential);
  const voiceTrigger = normalizeVoiceTriggerSettings(raw);
  return {
    userEnabled: Boolean(raw.userEnabled ?? raw.employeeEnabled),
    userUsername: String(raw.userUsername || raw.employeeUsername || 'user'),
    hasUserPassword: Boolean(raw.hasUserPassword ?? raw.hasEmployeePassword),
    arrivalWindowBeforeMinutes: Number(raw.arrivalWindowBeforeMinutes ?? 30),
    arrivalWindowAfterMinutes: Number(raw.arrivalWindowAfterMinutes ?? 30),
    clientManageCutoffMinutes: Number(raw.clientManageCutoffMinutes ?? 0),
    arrivalTriggerSmsNumbers: Array.isArray(raw.arrivalTriggerSmsNumbers) ? raw.arrivalTriggerSmsNumbers : [],
    arrivalTriggerSmsKeywords: Array.isArray(raw.arrivalTriggerSmsKeywords) ? raw.arrivalTriggerSmsKeywords : [],
    newBookingChimeCount: Number(raw.newBookingChimeCount ?? 2),
    notifyOnlyDuringScheduledHours: raw.notifyOnlyDuringScheduledHours !== false,
    audioNotifyBeforeShiftMinutes: Number(raw.audioNotifyBeforeShiftMinutes ?? 30),
    muteAudioDuringActiveBooking: raw.muteAudioDuringActiveBooking !== false,
    voiceCallEnabled: raw.voiceCallEnabled !== false,
    arrivalChatEnabled: raw.arrivalChatEnabled !== false,
    allowCallBeforeCheckin: raw.allowCallBeforeCheckin === true,
    requireCheckinForChatAndCall: raw.requireCheckinForChatAndCall !== false,
    webrtcStunUrls: Array.isArray(raw.webrtcStunUrls)
      ? raw.webrtcStunUrls
      : ['stun:stun.l.google.com:19302', 'stun:stun.cloudflare.com:3478'],
    webrtcTurnUrls: Array.isArray(raw.webrtcTurnUrls) ? raw.webrtcTurnUrls : [],
    webrtcTurnUsername: String(raw.webrtcTurnUsername || ''),
    hasWebrtcTurnPassword: hasTurn,
    hasTurnCredential: hasTurn,
    webrtcForceRelay: Boolean(raw.webrtcForceRelay),
    arrivalAddress: String(raw.arrivalAddress ?? ''),
    arrivalParkingInstructions: String(raw.arrivalParkingInstructions ?? ''),
    arrivalGoogleMapsUrl: String(raw.arrivalGoogleMapsUrl ?? ''),
    parkingImageUrl: String(raw.parkingImageUrl ?? ''),
    arrivalWelcomeMessage:
      raw.arrivalWelcomeMessage === undefined || raw.arrivalWelcomeMessage === null
        ? DEFAULT_ARRIVAL_WELCOME_MESSAGE
        : String(raw.arrivalWelcomeMessage),
    ...voiceTrigger,
    appointmentWorkflowEnabled: Boolean(raw.appointmentWorkflowEnabled),
    userAssistantAiEnabled: raw.userAssistantAiEnabled !== false,
    appointmentGraceMinutes: Number(raw.appointmentGraceMinutes ?? 5),
    appointmentFollowupIntervalMinutes: Number(raw.appointmentFollowupIntervalMinutes ?? 10),
    appointmentMaxFollowups: Number(raw.appointmentMaxFollowups ?? 2),
    appointmentNoShowThresholdMinutes: Number(raw.appointmentNoShowThresholdMinutes ?? 25),
    appointmentIgnoreBufferOnLateReschedule: raw.appointmentIgnoreBufferOnLateReschedule !== false,
    appointmentAutoRescheduleEnabled: raw.appointmentAutoRescheduleEnabled !== false,
    appointmentEscalateOnConflict: raw.appointmentEscalateOnConflict !== false,
    userOnline: Boolean(raw.userOnline),
    activeUserConnections: Number(raw.activeUserConnections ?? 0),
    lastUserLoginAt: raw.lastUserLoginAt ? String(raw.lastUserLoginAt) : null,
    lastUserLoginDevice: raw.lastUserLoginDevice ? String(raw.lastUserLoginDevice) : null,
    lastUserLogoutAt: raw.lastUserLogoutAt ? String(raw.lastUserLogoutAt) : null,
    userLoginHistory: Array.isArray(raw.userLoginHistory)
      ? raw.userLoginHistory
          .filter((item): item is Record<string, any> => Boolean(item && typeof item === 'object' && item.at))
          .slice(0, 250)
          .map((item) => {
            const rawEvent = typeof item.event === 'string' ? item.event.trim().toLowerCase() : 'login';
            const event: UserSessionEventType =
              rawEvent === 'login' ||
              rawEvent === 'logout' ||
              rawEvent === 'online' ||
              rawEvent === 'offline' ||
              rawEvent === 'crash' ||
              rawEvent === 'app_exit' ||
              rawEvent === 'js_error'
                ? rawEvent
                : 'login';
            return {
              event,
              at: String(item.at),
              username: String(item.username || ''),
              device: String(item.device || 'Unknown device'),
              detail: typeof item.detail === 'string' && item.detail.trim() ? item.detail.trim() : undefined,
            };
          })
      : [],
    configVersion: Number(raw.configVersion ?? 1),
  };
}

export async function getVoiceTriggerSettings(): Promise<VoiceTriggerSettings> {
  const response = await apiFetch(`${API_BASE}/api/user/voice-trigger-settings`, { cache: 'no-store' });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || `Failed to load voice trigger settings: ${response.statusText}`);
  }
  return normalizeVoiceTriggerSettings(await response.json());
}

export async function saveVoiceTriggerSettings(
  payload: VoiceTriggerSettings,
): Promise<VoiceTriggerSettings> {
  const response = await apiFetch(`${API_BASE}/api/user/voice-trigger-settings`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    const errorPayload = await response.json().catch(() => null);
    throw new Error(errorPayload?.detail || `Failed to save voice trigger settings: ${response.statusText}`);
  }
  return normalizeVoiceTriggerSettings(await response.json());
}

export async function getUserAppSettings(): Promise<UserAppSettings> {
  const response = await apiFetch(`${API_BASE}/api/settings/user-app`, { cache: 'no-store' });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || `Failed to load User App settings: ${response.statusText}`);
  }
  return normalizeUserAppSettings(await response.json());
}

export async function reportUserAppDiagnostic(
  payload: UserAppDiagnosticReportPayload,
): Promise<{ ok: boolean; item: UserAppDiagnosticItem }> {
  const response = await apiFetch(`${API_BASE}/api/user/app-diagnostics`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    const errorPayload = await response.json().catch(() => null);
    throw new Error(errorPayload?.detail || `Failed to report app diagnostic: ${response.statusText}`);
  }
  return response.json();
}

export async function getAdminUserDiagnostics(
  limit = 100,
  category: UserAppDiagnosticCategory = 'all',
): Promise<AdminUserDiagnosticsResponse> {
  const params = new URLSearchParams({
    limit: String(Math.max(1, Math.min(250, Math.floor(limit)))),
    category,
  });
  const response = await apiFetch(`${API_BASE}/api/admin/user-diagnostics?${params.toString()}`, {
    cache: 'no-store',
  });
  if (!response.ok) {
    const errorPayload = await response.json().catch(() => null);
    throw new Error(errorPayload?.detail || `Failed to load user diagnostics: ${response.statusText}`);
  }
  const raw = await response.json();
  return {
    items: Array.isArray(raw?.items) ? raw.items : [],
    total: Number(raw?.total ?? 0),
  };
}

export async function saveUserAppSettings(
  settings: Partial<UserAppSettings>,
): Promise<UserAppSettings & { status: string }> {
  const turnPassword = settings.webrtcTurnPassword ?? settings.webrtcTurnCredential ?? '';
  const bodyPayload = {
    ...settings,
    webrtcTurnPassword: turnPassword,
  };
  const response = await apiFetch(`${API_BASE}/api/settings/user-app`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(bodyPayload),
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || `Failed to save User App settings: ${response.statusText}`);
  }
  const raw = await response.json();
  return {
    status: String(raw?.status || 'success'),
    ...normalizeUserAppSettings(raw),
  };
}

export interface UserRuntimeConfig {
  configVersion: number;
  frontendBuildId: string;
  arrivalTriggerSmsNumbers: string[];
  arrivalTriggerSmsKeywords: string[];
  newBookingChimeCount: number;
  arrivalWindowBeforeMinutes: number;
  arrivalWindowAfterMinutes: number;
  voiceCallEnabled: boolean;
  arrivalChatEnabled?: boolean;
  userAssistantAiEnabled: boolean;
  allowCallBeforeCheckin: boolean;
  requireCheckinForChatAndCall?: boolean;
  webrtcIceServers: RTCIceServer[];
  webrtcForceRelay: boolean;
  defaultStartPath: string;
  arrivalQuickReplies?: ArrivalQuickReplyItem[];
}

export async function getUserAppConfig(): Promise<UserRuntimeConfig> {
  const response = await apiFetch(`${API_BASE}/api/user/app-config`, { cache: 'no-store' });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || 'Failed to load user runtime configuration.');
  }
  return response.json();
}



export interface QARule {

  id: string;

  trigger: string;

  reply: string;

}



export async function getQARules(): Promise<QARule[]> {

  const response = await apiFetch(`${API_BASE}/api/qa-rules`);

  if (!response.ok) throw new Error(`Failed to fetch QA rules: ${response.statusText}`);

  return response.json();

}



export async function saveQARules(rules: QARule[]): Promise<{ status: string }> {

  const response = await apiFetch(`${API_BASE}/api/qa-rules`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify(rules),

  });

  if (!response.ok) throw new Error(`Failed to save QA rules: ${response.statusText}`);

  return response.json();

}



export interface FirstContactAutoresponderConfig {

  enabled: boolean;

  cooldownDays: number;

  delaySeconds: number;

  message: string;

}



export interface FirstContactAutoresponderSettings {

  accounts: {

    primary: FirstContactAutoresponderConfig;

  };

  labels: {

    primary: string;

  };

}



export async function getFirstContactAutoresponder(): Promise<FirstContactAutoresponderSettings> {

  const response = await apiFetch(`${API_BASE}/api/settings/first-contact-autoresponder`);

  if (!response.ok) throw new Error(`Failed to fetch first-contact auto-responder: ${response.statusText}`);

  return response.json();

}



export async function saveFirstContactAutoresponder(

  config: FirstContactAutoresponderSettings

): Promise<FirstContactAutoresponderConfig> {

  const response = await apiFetch(`${API_BASE}/api/settings/first-contact-autoresponder`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({ accounts: config.accounts }),

  });

  if (!response.ok) {

    const payload = await response.json().catch(() => null);

    throw new Error(payload?.detail || `Failed to save first-contact auto-responder: ${response.statusText}`);

  }

  const payload = await response.json();

  const primary = payload?.accounts?.primary;

  if (!primary || typeof primary !== 'object') {

    throw new Error('Server response missing saved first-contact auto-responder settings.');

  }

  return {

    enabled: Boolean(primary.enabled),

    cooldownDays: Number(primary.cooldownDays),

    delaySeconds: Number(primary.delaySeconds),

    message: typeof primary.message === 'string' ? primary.message : '',

  };

}



export async function approveDraft(messageId: string): Promise<{ status: string; learningSaved?: boolean; learningCuration?: 'applied' | 'kept_out_of_live_replies' | 'queued' | 'not_saved' }> {

  const response = await apiFetch(`${API_BASE}/api/messages/${messageId}/approve`, {

    method: 'POST',

  });

  if (!response.ok) {

    const payload = await response.json().catch(() => null);

    throw new Error(payload?.detail || `Failed to approve draft message: ${response.statusText}`);

  }

  return response.json();

}



export async function updateDraft(messageId: string, text: string): Promise<{ status: string }> {

  const response = await apiFetch(`${API_BASE}/api/messages/${messageId}/draft`, {

    method: 'PATCH',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({ text }),

  });

  if (!response.ok) {

    const payload = await response.json().catch(() => null);

    throw new Error(payload?.detail || `Failed to update draft message: ${response.statusText}`);

  }

  return response.json();

}



export async function getServiceAddons(): Promise<ServiceAddon[]> {

  const response = await apiFetch(`${API_BASE}/api/service-addons`, { cache: 'no-store' });

  if (!response.ok) throw new Error(`Failed to fetch service add-ons: ${response.statusText}`);

  const addons = await response.json();
  return addons.map((addon: ServiceAddon) => ({
    ...addon,
    extraTime: addon.extraTime ?? addon.duration ?? 0,
    serviceIds: addon.serviceIds ?? [],
  }));

}



export async function saveServiceAddons(addons: ServiceAddon[]): Promise<{ status: string }> {

  const response = await apiFetch(`${API_BASE}/api/service-addons`, {

    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      addons: addons.map(({ extraTime, serviceIds: _serviceIds, ...addon }) => ({
        ...addon,
        duration: extraTime,
      })),
    }),

  });

  if (!response.ok) throw new Error(`Failed to save service add-ons: ${response.statusText}`);

  return response.json();

}



export async function createMessageCorrection(

  messageId: string,

  correction: string,

  suggestedReply?: string,

): Promise<{ status: 'queued'; learningId: string; reviewStatus: 'applied' | 'kept_out_of_live_replies' | 'queued' | 'not_saved'; draftMessageId: string }> {

  const response = await apiFetch(`${API_BASE}/api/messages/${messageId}/corrections`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({ correction, suggested_reply: suggestedReply || undefined }),

  });

  if (!response.ok) {

    const payload = await response.json().catch(() => null);

    throw new Error(payload?.detail || `Failed to queue correction: ${response.statusText}`);

  }

  return response.json();

}



export async function discardDraft(messageId: string): Promise<{ status: string }> {

  const response = await apiFetch(`${API_BASE}/api/messages/${messageId}/discard`, {

    method: 'POST',

  });

  if (!response.ok) throw new Error(`Failed to discard draft message: ${response.statusText}`);

  return response.json();

}



export interface ClearPendingDraftsResult {

  status: string;

  removedDrafts: number;

  affectedThreads: number;

}



export async function clearPendingDrafts(): Promise<ClearPendingDraftsResult> {

  const response = await apiFetch(`${API_BASE}/api/messages/drafts/pending`, {

    method: 'DELETE',

  });

  if (!response.ok) {

    const payload = await response.json().catch(() => null);

    throw new Error(payload?.detail || `Failed to clear pending drafts: ${response.statusText}`);

  }

  return response.json();

}



export interface ClearReviewOnlyThreadsResult {

  status: string;

  clearedThreads: number;

  draftReviewThreads: number;

}



export async function clearReviewOnlyThreads(): Promise<ClearReviewOnlyThreadsResult> {

  const response = await apiFetch(`${API_BASE}/api/messages/review/pending`, {

    method: 'DELETE',

  });

  if (!response.ok) {

    const payload = await response.json().catch(() => null);

    throw new Error(payload?.detail || `Failed to clear review tags: ${response.statusText}`);

  }

  return response.json();

}



export interface OperationsChatMessage {

  id: string;

  role: 'user' | 'assistant';

  content: string;

  createdAt: string;

}



export interface OperationsChatCapabilities {

  readOnly: boolean;

  liveSnapshot: boolean;

  codeAccess: boolean;

  logAccess: boolean;

  diagnosticTools: boolean;

  messageSelfDiagnosis: boolean;

  webSearch: boolean;

  persistentMemory: boolean;

  controlledActions: boolean;

  requiresConfirmation: boolean;

}



export interface SupportTicket {

  id: string;

  source?: string | null;

  category: 'bug' | 'feature_request' | 'upgrade' | 'access' | 'security';

  title: string;

  affectedArea: string | null;

  status: string;

  resolutionSummary: string | null;

  codingTaskId: string | null;

  deploymentActionId: string | null;

  deploymentState: string | null;

  createdAt: string | null;

  updatedAt: string | null;

}

export interface SupportTicketDetail extends SupportTicket {

  observedBehavior: string;

  userImpact: string;

  evidence: string;

  desiredOutcome: string | null;

}

export interface UserSupportTicket {
  id: string;
  category: 'bug' | 'feature_request' | 'upgrade' | 'access' | 'security';
  title: string;
  affectedArea: string | null;
  observedBehavior: string;
  userImpact: string;
  desiredOutcome: string | null;
  status: string;
  resolutionSummary: string | null;
  createdAt: string | null;
  updatedAt: string | null;
}

export async function getUserSupportTickets(limit = 50): Promise<{ tickets: UserSupportTicket[] }> {
  const safeLimit = Math.min(100, Math.max(1, Math.trunc(limit)));
  const response = await apiFetch(`${API_BASE}/api/ui-agent/tickets?limit=${safeLimit}`, { cache: 'no-store' });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || `Failed to load tickets: ${response.statusText}`);
  }
  return response.json();
}



export async function getSupportTickets(): Promise<{ tickets: SupportTicket[] }> {

  const response = await apiFetch(`${API_BASE}/api/settings/support-tickets`, { cache: 'no-store' });

  if (!response.ok) {

    const payload = await response.json().catch(() => null);

    throw new Error(payload?.detail || `Failed to load support tickets: ${response.statusText}`);

  }

  return response.json();

}

export async function getSupportTicket(ticketId: string): Promise<{ ticket: SupportTicketDetail }> {

  const response = await apiFetch(`${API_BASE}/api/settings/support-tickets/${encodeURIComponent(ticketId)}`, { cache: 'no-store' });

  if (!response.ok) {

    const payload = await response.json().catch(() => null);

    throw new Error(payload?.detail || `Failed to load support ticket: ${response.statusText}`);

  }

  return response.json();

}



export async function approveSupportTicketDeployment(ticketId: string): Promise<{ status: string }> {

  const response = await apiFetch(`${API_BASE}/api/settings/support-tickets/${encodeURIComponent(ticketId)}/deploy`, {

    method: 'POST',

  });

  if (!response.ok) {

    const payload = await response.json().catch(() => null);

    throw new Error(payload?.detail || `Deployment approval failed: ${response.statusText}`);

  }

  return response.json();

}



export async function getOperationsChatMessages(): Promise<{ messages: OperationsChatMessage[] }> {

  const response = await apiFetch(`${API_BASE}/api/settings/operations-chat/messages`, {

    cache: 'no-store',

  });

  if (!response.ok) {

    const payload = await response.json().catch(() => null);

    throw new Error(payload?.detail || `Failed to load operations chat: ${response.statusText}`);

  }

  return response.json();

}

export async function clearOperationsChatMessages(): Promise<{ status: string; deleted: number }> {
  const response = await apiFetch(`${API_BASE}/api/settings/operations-chat/messages`, { method: 'DELETE' });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || `Could not clear conversation history: ${response.statusText}`);
  }
  return response.json();
}



export async function sendOperationsChatMessage(
  message: string,
  options?: { preApprovedForImplementation?: boolean; turboMode?: boolean },
): Promise<{
  userMessage: OperationsChatMessage;
  assistantMessage: OperationsChatMessage;
  capabilities: OperationsChatCapabilities;
}> {
  const response = await apiFetch(`${API_BASE}/api/settings/operations-chat/messages`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      message,
      ...(options?.preApprovedForImplementation !== undefined
        ? { preApprovedForImplementation: options.preApprovedForImplementation }
        : {}),
      ...(options?.turboMode !== undefined
        ? { turboMode: options.turboMode }
        : {}),
    }),
  });

  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || `Operations AI could not answer: ${response.statusText}`);
  }

  return response.json();
}



export async function createOperationsRealtimeSession(sdp: string): Promise<string> {

  const response = await apiFetch(`${API_BASE}/api/settings/operations-chat/realtime`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/sdp' },

    body: sdp,

  });

  if (!response.ok) {

    const payload = await response.json().catch(() => null);

    throw new Error(payload?.detail || `Realtime voice could not start: ${response.statusText}`);

  }

  return response.text();

}



export interface OperationsRealtimeTurn {

  sessionId: string;

  userItemId: string;

  responseId: string;

  userTranscript: string;

  assistantTranscript: string;

}



export async function persistOperationsRealtimeTurn(turn: OperationsRealtimeTurn): Promise<{

  persisted: boolean;

  messages: OperationsChatMessage[];

}> {

  const response = await apiFetch(`${API_BASE}/api/settings/operations-chat/realtime/turns`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify(turn),

  });

  if (!response.ok) {

    const payload = await response.json().catch(() => null);

    throw new Error(payload?.detail || `Voice conversation could not be saved: ${response.statusText}`);

  }

  return response.json();

}



export async function runOperationsRealtimeTool(

  name: string,

  args: Record<string, unknown>,

): Promise<Record<string, unknown>> {

  const response = await apiFetch(`${API_BASE}/api/settings/operations-chat/realtime/tool`, {

    method: 'POST',

    headers: { 'Content-Type': 'application/json' },

    body: JSON.stringify({ name, arguments: args }),

  });

  if (!response.ok) {

    const payload = await response.json().catch(() => null);

    throw new Error(payload?.detail || `Voice diagnostic failed: ${response.statusText}`);

  }

  return response.json();

}



export interface AgentConsoleRun {

  id: string;

  requestId: string;

  objective: string;

  status: 'starting' | 'running' | 'completed' | 'cancelled' | 'failed' | 'step_limit' | 'interrupted';

  stepCount: number;

  maxSteps: number;

  cancelRequested: boolean;

  finalSummary: string | null;

  error: string | null;

  createdAt: string;

  updatedAt: string;

  completedAt: string | null;

}



export async function listAgentConsoleRuns(limit = 12): Promise<{
  enabled: boolean;
  runs: AgentConsoleRun[];
}> {
  const response = await apiFetch(`${API_BASE}/api/settings/agent-console/runs?limit=${Math.max(1, Math.min(50, limit))}`, {
    cache: 'no-store',
  });

  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || `Could not load Operations Console runs: ${response.statusText}`);
  }

  return response.json();
}

export type CodingTaskLifecycleState =
  | 'queued'
  | 'claimed'
  | 'running'
  | 'test_failed'
  | 'review_ready'
  | 'stale'
  | 'deployment_awaiting_approval'
  | 'deploying'
  | 'deployed'
  | 'failed'
  | 'cancelled'
  | 'completed_no_changes';

export interface CodingTaskVerification {
  passed?: boolean;
  summary?: string;
  testsRun?: number;
  testsPassed?: number;
  testsFailed?: number;
  [key: string]: unknown;
}

export interface CodingTask {
  id: string;
  title: string;
  instructions: string;
  conflictKey: string | null;
  lifecycleState: CodingTaskLifecycleState;
  createdBy: string | null;
  createdAt: string;
  workerClaimedAt: string | null;
  workerRunUrl: string | null;
  branch: string | null;
  baseSha: string | null;
  commitSha: string | null;
  verification: CodingTaskVerification | string | null;
  reviewApprovedBy: string | null;
  reviewApprovedAt: string | null;
  deploymentActionId: string | null;
  deploymentConfirmationPhrase: string | null;
  deploymentApprovedBy: string | null;
  deploymentApprovedAt: string | null;
  finalDeploymentStatus: string | null;
  healthUrl: string | null;
  preApprovedForImplementation: boolean;
  turboMode?: boolean;
  error: string | null;
  finishedAt: string | null;
}

export interface OperationsNotification {
  id: string;
  taskId: string | null;
  eventType: string;
  title: string;
  message: string;
  severity: 'info' | 'success' | 'warning' | 'error' | string;
  readAt: string | null;
  createdAt: string;
}

export async function listCodingTasks(): Promise<CodingTask[]> {
  const response = await apiFetch(`${API_BASE}/api/settings/coding-tasks`, {
    cache: 'no-store',
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, `Failed to load coding tasks: ${response.statusText}`));
  }
  const data = await response.json();
  return Array.isArray(data) ? data : (data?.tasks ?? []);
}

export async function createCodingTask(input: {
  title: string;
  instructions: string;
  acceptanceTest?: string;
  conflictKey?: string;
  preApprovedForImplementation?: boolean;
  turboMode?: boolean;
}): Promise<{ status: string; task?: CodingTask }> {
  const response = await apiFetch(`${API_BASE}/api/settings/coding-tasks`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(input),
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, `Failed to create coding task: ${response.statusText}`));
  }
  return response.json();
}

export async function proposeCodingTaskRelease(taskId: string): Promise<{ status: string; task?: CodingTask }> {
  const response = await apiFetch(`${API_BASE}/api/settings/coding-tasks/${encodeURIComponent(taskId)}/propose-release`, {
    method: 'POST',
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, `Failed to propose release: ${response.statusText}`));
  }
  return response.json();
}

export async function approveCodingTaskDeployment(
  taskId: string,
  confirmation: string,
): Promise<{ status: string; task?: CodingTask }> {
  const response = await apiFetch(`${API_BASE}/api/settings/coding-tasks/${encodeURIComponent(taskId)}/deploy`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ confirmation }),
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, `Failed to approve deployment: ${response.statusText}`));
  }
  return response.json();
}

export async function requeueCodingTask(taskId: string): Promise<{ status: string; task?: CodingTask }> {
  const response = await apiFetch(`${API_BASE}/api/settings/coding-tasks/${encodeURIComponent(taskId)}/requeue`, {
    method: 'POST',
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, `Failed to requeue coding task: ${response.statusText}`));
  }
  return response.json();
}

export async function listOperationsNotifications(): Promise<{
  notifications: OperationsNotification[];
  unreadCount: number;
}> {
  const response = await apiFetch(`${API_BASE}/api/settings/operations-notifications`, {
    cache: 'no-store',
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, `Failed to load notifications: ${response.statusText}`));
  }
  return response.json();
}

export async function markOperationsNotificationRead(id: string): Promise<void> {
  const response = await apiFetch(`${API_BASE}/api/settings/operations-notifications/${encodeURIComponent(id)}/read`, {
    method: 'POST',
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, `Failed to mark notification read: ${response.statusText}`));
  }
}

export async function markAllOperationsNotificationsRead(): Promise<void> {
  const response = await apiFetch(`${API_BASE}/api/settings/operations-notifications/read-all`, {
    method: 'POST',
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, `Failed to mark all notifications read: ${response.statusText}`));
  }
}

export type AppointmentCaseActionType =
  | 'approve_reschedule'
  | 'reject_reschedule'
  | 'send_followup'
  | 'keep_slot'
  | 'cancel_booking'
  | 'dismiss';

export interface AppointmentAssistantActionOption {
  action: AppointmentCaseActionType;
  label: string;
  caseId?: string | null;
  bookingId?: string | null;
  proposedStartTime?: string | null;
  style?: 'primary' | 'danger' | 'secondary';
}

export interface AppointmentAssistantMessage {
  id: string;
  role: 'assistant' | 'user' | 'system';
  senderRole?: string | null;
  text: string;
  bookingId?: string | null;
  caseId?: string | null;
  bookingSummary?: string | null;
  metadata?: {
    actions?: AppointmentAssistantActionOption[];
    proposedStartTime?: string | null;
    proposedEndTime?: string | null;
    caseState?: string | null;
    [key: string]: unknown;
  } | null;
  createdAt: string;
}

export interface AppointmentWorkflowCase {
  id: string;
  bookingId: string;
  bookingSummary?: string | null;
  clientName?: string | null;
  serviceName?: string | null;
  startTime?: string | null;
  endTime?: string | null;
  state: string;
  etaMinutes?: number | null;
  etaAt?: string | null;
  proposedStartTime?: string | null;
  proposedEndTime?: string | null;
  followupCount: number;
  maxFollowups?: number | null;
  lastFollowupAt?: string | null;
  lastClientReply?: string | null;
  lastClientReplyAt?: string | null;
  conflictReason?: string | null;
  requiresUserDecision?: boolean;
  updatedAt: string;
  createdAt?: string;
}

export interface AppointmentAssistantAlert {
  id: string;
  caseId?: string | null;
  bookingId?: string | null;
  title: string;
  message: string;
  severity?: 'info' | 'warning' | 'urgent' | string;
  actionRequired?: boolean;
  ackedAt?: string | null;
  createdAt: string;
}

export interface AppointmentAuditLogEntry {
  id: string;
  bookingId: string;
  caseId?: string | null;
  eventType: string;
  actor?: string | null;
  summary: string;
  details?: Record<string, unknown> | null;
  createdAt: string;
}

export interface AppointmentWorkflowSettings {
  appointmentWorkflowEnabled: boolean;
  userAssistantAiEnabled: boolean;
  appointmentGraceMinutes: number;
  appointmentFollowupIntervalMinutes: number;
  appointmentMaxFollowups: number;
  appointmentNoShowThresholdMinutes: number;
  appointmentIgnoreBufferOnLateReschedule: boolean;
  appointmentAutoRescheduleEnabled: boolean;
  appointmentEscalateOnConflict: boolean;
}

export interface AppointmentAssistantThreadResponse {
  messages: AppointmentAssistantMessage[];
  cases: AppointmentWorkflowCase[];
  activeAlerts: AppointmentAssistantAlert[];
  settings: AppointmentWorkflowSettings;
}

export async function getAppointmentAssistantThread(
  limit = 100,
): Promise<AppointmentAssistantThreadResponse> {
  const response = await apiFetch(
    `${API_BASE}/api/appointment-assistant/messages?limit=${encodeURIComponent(String(limit))}`,
    { cache: 'no-store' },
  );
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, `Failed to load Appointment Assistant thread: ${response.statusText}`));
  }
  return response.json();
}

export async function sendAppointmentAssistantMessage(
  message: string,
  bookingId?: string | null,
): Promise<{
  userMessage: AppointmentAssistantMessage;
  assistantMessage: AppointmentAssistantMessage;
  cases: AppointmentWorkflowCase[];
  activeAlerts: AppointmentAssistantAlert[];
}> {
  const response = await apiFetch(`${API_BASE}/api/appointment-assistant/messages`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ message, bookingId: bookingId ?? null }),
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, `Failed to send message to Appointment Assistant: ${response.statusText}`));
  }
  return response.json();
}

export async function runAppointmentCaseAction(
  caseId: string,
  payload: {
    action: AppointmentCaseActionType;
    proposedStartTime?: string | null;
    note?: string | null;
  },
): Promise<{
  ok: boolean;
  case: AppointmentWorkflowCase;
  assistantMessage: AppointmentAssistantMessage;
}> {
  const response = await apiFetch(
    `${API_BASE}/api/appointment-assistant/cases/${encodeURIComponent(caseId)}/action`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        action: payload.action,
        proposedStartTime: payload.proposedStartTime ?? null,
        note: payload.note ?? null,
      }),
    },
  );
  if (!response.ok) {
    const errorPayload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(errorPayload, `Failed to run case action: ${response.statusText}`));
  }
  return response.json();
}

export async function acknowledgeAppointmentAssistantAlerts(payload: {
  alertId?: string | null;
  caseId?: string | null;
  ackAll?: boolean;
}): Promise<{ ok: boolean; ackedCount: number }> {
  const response = await apiFetch(`${API_BASE}/api/appointment-assistant/alerts/ack`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      alertId: payload.alertId ?? null,
      caseId: payload.caseId ?? null,
      ackAll: Boolean(payload.ackAll),
    }),
  });
  if (!response.ok) {
    const errorPayload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(errorPayload, `Failed to acknowledge alert: ${response.statusText}`));
  }
  return response.json();
}

export interface PendingInformationRequest {
  requestEventId: string;
  question: string;
  reason: string;
  clientName?: string | null;
  createdAt: string;
}

export async function getPendingInformationRequests(): Promise<{ items: PendingInformationRequest[] }> {
  const response = await apiFetch(
    `${API_BASE}/api/appointment-assistant/information-requests`,
    { cache: 'no-store' },
  );
  if (!response.ok) {
    const errorPayload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(errorPayload, `Failed to load pending information requests: ${response.statusText}`));
  }
  return response.json();
}

export async function respondToForwardedInformationRequest(
  requestEventId: string,
  answer: string,
): Promise<InformationRequestResult> {
  const response = await apiFetch(
    `${API_BASE}/api/appointment-assistant/information-requests/${encodeURIComponent(requestEventId)}/respond`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ answer }),
    },
  );
  if (!response.ok) {
    const errorPayload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(errorPayload, `Failed to submit answer: ${response.statusText}`));
  }
  return response.json();
}

export async function deleteForwardedInformationRequest(
  requestEventId: string,
): Promise<{ ok: boolean; requestEventId: string }> {
  const response = await apiFetch(
    `${API_BASE}/api/appointment-assistant/information-requests/${encodeURIComponent(requestEventId)}`,
    {
      method: 'DELETE',
      credentials: 'same-origin',
    },
  );
  if (!response.ok) {
    const errorPayload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(errorPayload, `Failed to delete question: ${response.statusText}`));
  }
  return response.json();
}

export async function getAppointmentAuditTrail(
  bookingId: string,
): Promise<{ bookingId: string; logs: AppointmentAuditLogEntry[] }> {
  const response = await apiFetch(
    `${API_BASE}/api/appointment-assistant/bookings/${encodeURIComponent(bookingId)}/audit`,
    { cache: 'no-store' },
  );
  if (!response.ok) {
    const errorPayload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(errorPayload, `Failed to load booking audit trail: ${response.statusText}`));
  }
  return response.json();
}

export type DailyAgentNoteExpiryPreset = 'end_of_today' | '24h' | '48h' | '7d' | 'never';

export interface DailyAgentNote {
  note: string;
  expiresAt: string | null;
  updatedAt: string | null;
  active: boolean;
}

export async function getDailyAgentNote(): Promise<DailyAgentNote> {
  const response = await apiFetch(`${API_BASE}/api/settings/daily-note`, {
    credentials: 'same-origin',
    cache: 'no-store',
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, `Failed to load daily agent note: ${response.statusText}`));
  }
  const data = await response.json();
  return {
    note: typeof data?.note === 'string' ? data.note : '',
    expiresAt: typeof data?.expiresAt === 'string' ? data.expiresAt : null,
    updatedAt: typeof data?.updatedAt === 'string' ? data.updatedAt : null,
    active: Boolean(data?.active),
  };
}

export async function saveDailyAgentNote(
  note: string,
  expiresPreset: DailyAgentNoteExpiryPreset,
): Promise<DailyAgentNote> {
  const response = await apiFetch(`${API_BASE}/api/settings/daily-note`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ note, expiresPreset }),
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, `Failed to save daily agent note: ${response.statusText}`));
  }
  const data = await response.json();
  return {
    note: typeof data?.note === 'string' ? data.note : '',
    expiresAt: typeof data?.expiresAt === 'string' ? data.expiresAt : null,
    updatedAt: typeof data?.updatedAt === 'string' ? data.updatedAt : null,
    active: Boolean(data?.active),
  };
}

export interface UserPhoneAlarmTriggerResponse {
  ok: boolean;
  action: 'triggered';
  alertId: string;
  message?: string;
  activeUserConnections: number;
}

export interface UserPhoneAlarmSilenceResponse {
  ok: boolean;
  action: 'silenced';
  clearedSessions: number;
  activeUserConnections: number;
}

export async function triggerUserPhoneAlarm(message?: string): Promise<UserPhoneAlarmTriggerResponse> {
  const trimmed = message?.trim() || undefined;
  const response = await apiFetch(`${API_BASE}/api/admin/user-alarm/trigger`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ message: trimmed }),
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, `Failed to trigger user phone alarm: ${response.statusText}`));
  }
  return response.json();
}

export async function silenceUserPhoneAlarm(): Promise<UserPhoneAlarmSilenceResponse> {
  const response = await apiFetch(`${API_BASE}/api/admin/user-alarm/silence`, {
    method: 'POST',
    credentials: 'same-origin',
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, `Failed to silence user phone alarm: ${response.statusText}`));
  }
  return response.json();
}

export type TestNotificationTriggerType =
  | 'new_booking'
  | 'customer_arrival'
  | 'booking_end_warning'
  | 'arrival_message'
  | 'appointment_assistant_alert'
  | 'test_notification_invite'
  | 'guided_voice_tour_invite';

export type TestNotificationRunStatus =
  | 'queued'
  | 'sent'
  | 'suppressed'
  | 'delivered_to_phone'
  | 'acknowledged_on_phone'
  | 'declined_by_user'
  | 'cancelled_by_decline';

export type TestNotificationAckMode =
  | 'popup_only'
  | 'popup_and_audio'
  | 'accepted'
  | 'declined';

export interface UserNotificationTestRunItem {
  id: string;
  eventType: TestNotificationTriggerType | string;
  alertId: string;
  userAppEventId: number | null;
  simulateInBooking: boolean;
  bypassQuietRules: boolean;
  status: TestNotificationRunStatus | string;
  suppressionReason: string | null;
  ackMode: TestNotificationAckMode | null;
  sequenceId: string | null;
  stepIndex: number | null;
  stepTotal: number | null;
  createdAt: string | null;
  deliveredAt: string | null;
  acknowledgedAt: string | null;
}

export interface TriggerTestNotificationsInputPayload {
  triggers: TestNotificationTriggerType[];
  simulateInBooking: boolean;
  bypassQuietRules: boolean;
}

export interface TriggerTestNotificationsResponse {
  ok: boolean;
  activeUserConnections: number;
  userOnline: boolean;
  runs: UserNotificationTestRunItem[];
}

export interface StartGuidedNotificationTestResponse {
  ok: boolean;
  sequenceId: string;
  activeUserConnections: number;
  userOnline: boolean;
  runs: UserNotificationTestRunItem[];
}

export interface TriggerGuidedVoiceTourResponse {
  ok: boolean;
  activeUserConnections: number;
  userOnline: boolean;
  run: UserNotificationTestRunItem;
}

export interface TestNotificationsStatusResponse {
  activeUserConnections: number;
  userOnline: boolean;
  runs: UserNotificationTestRunItem[];
}

export interface PendingUserTestNotificationsResponse {
  runs: UserNotificationTestRunItem[];
}

export interface AcknowledgeUserTestNotificationResponse {
  ok: boolean;
  run: UserNotificationTestRunItem;
  nextStep: UserNotificationTestRunItem | null;
}

export async function triggerAdminTestNotifications(
  input: TriggerTestNotificationsInputPayload
): Promise<TriggerTestNotificationsResponse> {
  const response = await apiFetch(`${API_BASE}/api/admin/test-notifications/trigger`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(input),
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, `Failed to trigger test notifications: ${response.statusText}`));
  }
  return response.json();
}

export async function startAdminGuidedNotificationTest(): Promise<StartGuidedNotificationTestResponse> {
  const response = await apiFetch(`${API_BASE}/api/admin/test-notifications/guided/start`, {
    method: 'POST',
    credentials: 'same-origin',
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, `Failed to start guided phone test: ${response.statusText}`));
  }
  return response.json();
}

export async function triggerAdminUserGuidedTour(): Promise<TriggerGuidedVoiceTourResponse> {
  const response = await apiFetch(`${API_BASE}/api/admin/user-guided-tour/trigger`, {
    method: 'POST',
    credentials: 'same-origin',
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, `Failed to send Rachel's guided voice tour: ${response.statusText}`));
  }
  return response.json();
}

export async function getAdminTestNotificationsStatus(): Promise<TestNotificationsStatusResponse> {
  const response = await apiFetch(`${API_BASE}/api/admin/test-notifications/status`, {
    method: 'GET',
    credentials: 'same-origin',
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, `Failed to load test notification status: ${response.statusText}`));
  }
  return response.json();
}

export async function getPendingUserTestNotifications(): Promise<PendingUserTestNotificationsResponse> {
  const response = await apiFetch(`${API_BASE}/api/user/test-notifications/pending`, {
    method: 'GET',
    credentials: 'same-origin',
    cache: 'no-store',
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, `Failed to load pending test notifications: ${response.statusText}`));
  }
  return response.json();
}

export async function acknowledgeUserTestNotification(
  testId: string,
  ackMode?: TestNotificationAckMode
): Promise<AcknowledgeUserTestNotificationResponse> {
  const response = await apiFetch(
    `${API_BASE}/api/user/test-notification-receipt/${encodeURIComponent(testId)}/ack`,
    {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(ackMode ? { ackMode } : {}),
    }
  );
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, `Failed to acknowledge test notification: ${response.statusText}`));
  }
  return response.json();
}

export interface AssistantSimulationCheck {
  label: string;
  passed: boolean;
  detail: string;
}

export interface AssistantSimulationTranscriptEntry {
  kind: 'client_sms' | 'ai_sms' | 'tori_chat' | 'assistant_reply' | 'calendar' | string;
  speaker: string;
  text: string;
  at?: string;
}

export interface AssistantSimulationScenario {
  id: string;
  title: string;
  summary: string;
  passed: boolean;
  checks: AssistantSimulationCheck[];
  transcript: AssistantSimulationTranscriptEntry[];
}

export interface AssistantSimulationResponse {
  ok: boolean;
  overallPassed: boolean;
  passedCount: number;
  totalCount: number;
  durationMs: number;
  scenarios: AssistantSimulationScenario[];
}

export async function runAdminAssistantSimulation(): Promise<AssistantSimulationResponse> {
  const response = await apiFetch(`${API_BASE}/api/admin/assistant-simulation/run`, {
    method: 'POST',
    credentials: 'same-origin',
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, `Failed to run Assistant simulation: ${response.statusText}`));
  }
  return response.json();
}

export type DemoSandboxAction =
  | 'simulate_booking'
  | 'simulate_arrival'
  | 'simulate_overlap_arrival'
  | 'simulate_question'
  | 'simulate_end_of_booking'
  | 'reset_demo';

export interface DemoSandboxStatus {
  activeDemo: boolean;
  counts: {
    bookings: number;
    arrivalSessions: number;
    pendingQuestions: number;
  };
  bookingIds: string[];
  sessionIds: string[];
  questionEventIds: string[];
}

export interface DemoSandboxRunResponse {
  ok: boolean;
  action: DemoSandboxAction;
  summary: string;
  bookingId?: string;
  bookingIds?: string[];
  sessionId?: string;
  sessionIds?: string[];
  requestEventId?: string;
  status: DemoSandboxStatus;
}

export async function getDemoSandboxStatus(): Promise<DemoSandboxStatus> {
  const response = await apiFetch(`${API_BASE}/api/demo-sandbox/status`, {
    method: 'GET',
    credentials: 'same-origin',
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, `Failed to load demo sandbox status: ${response.statusText}`));
  }
  return response.json();
}

export async function runDemoSandboxAction(action: DemoSandboxAction): Promise<DemoSandboxRunResponse> {
  const response = await apiFetch(`${API_BASE}/api/demo-sandbox/run`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action }),
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(extractApiErrorMessage(payload, `Demo sandbox action failed: ${response.statusText}`));
  }
  return response.json();
}
