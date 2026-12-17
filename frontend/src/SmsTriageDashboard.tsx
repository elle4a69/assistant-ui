import React, { useState, useEffect, useMemo, useCallback, useRef } from 'react';
import {
  listThreads,
  getThread,
  takeOverThread,
  sendThreadMmsReply,
  sendThreadReply,
  getApiAssetUrl,
  addThreadNote,
  escalateThread,
  resolveThread,
  listArrivalSessions,
  listBookings,
  getFreeBusy,
  approveDraft,
  discardDraft,
  updateDraft,
  clearThreadReviewFlags,
  dismissInformationRequest,
  respondToInformationRequest,
  acknowledgeThreadArrival,
  deleteBooking,
  deleteMessage,
  deleteThread,
  ThreadListItem,
  ThreadDetail,
  Message,
  CalendarBooking,
  FreeBusySlot
} from './api';
import { useExternalStoreRuntime, AssistantRuntimeProvider, ThreadPrimitive } from "@assistant-ui/react";
import {
  Search,
  CheckCircle2,
  AlertCircle,
  AlertTriangle,
  User,
  Clock,
  Send,
  FileText,
  Plus,
  Phone,
  Filter,
  Calendar,
  CalendarCheck,
  ArrowLeft,
  ChevronLeft,
  ChevronRight,
  ChevronDown,
  FlagOff,
  Trash2,
  X,
  DoorOpen,
  ImagePlus
} from 'lucide-react';
import { formatMessageTimestamp } from './messageTimestamp';
import { getDeliveryStatusBadge } from './deliveryStatus';
import { dismissArrivalPushNotification, stopIncomingAlarm } from './incomingMessageAlarm';
import { getMessageReviewNavigation } from './messageReviewNavigation';

const CURRENT_AGENT_ID = 'agent-1';

// Custom thread viewer using ThreadPrimitive
function SmsAssistantThread({
  messages,
  events = [],
  onApproveDraft,
  onDiscardDraft,
  onEditDraft,
  onDeleteMessage,
  deletingMessageId,
}: {
  messages: Message[];
  events?: any[];
  onApproveDraft?: (messageId: string) => void;
  onDiscardDraft?: (messageId: string) => void;
  onEditDraft?: (messageId: string, text: string) => void;
  onDeleteMessage?: (messageId: string) => Promise<void>;
  deletingMessageId?: string | null;
}) {
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  // Combine and sort messages & events chronologically
  const timeline = useMemo(() => {
    const items: Array<{ type: 'message' | 'event'; at: string; data: any }> = [];
    messages.forEach(m => items.push({ type: 'message', at: m.at, data: m }));
    events.forEach(e => items.push({ type: 'event', at: e.at, data: e }));
    return items.sort((a, b) => new Date(a.at).getTime() - new Date(b.at).getTime());
  }, [messages, events]);

  return (
    <ThreadPrimitive.Root className="flex flex-col flex-1 bg-slate-50 overflow-hidden">
      <ThreadPrimitive.Viewport
        autoScroll={false}
        scrollToBottomOnInitialize={false}
        scrollToBottomOnRunStart={false}
        scrollToBottomOnThreadSwitch={false}
        className="flex-1 overflow-y-auto p-4 flex flex-col gap-3 font-sans"
      >
        {timeline.length === 0 ? (
          <div className="flex-1 flex flex-col justify-center items-center text-slate-400 py-12 text-center">
            <p className="text-xs font-semibold">No messages in this conversation yet</p>
          </div>
        ) : (
          timeline.map((item, idx) => {
            if (item.type === 'event') {
              const e = item.data;
              const diagnosticTypes = new Set([
                'availability_lookup_started',
                'availability_lookup_completed',
                'availability_lookup_failed',
                'booking_decision',
                'booking_attempted',
                'booking_succeeded',
                'booking_conflict',
                'booking_failed',
              ]);
              if (diagnosticTypes.has(e.type)) {
                const correlation = String(e.meta?.correlation_id || 'unknown').slice(0, 8);
                const outcome = e.meta?.result_code || e.meta?.status_code || e.meta?.result?.available;
                const outcomeLabel = typeof outcome === 'boolean'
                  ? (outcome ? 'available' : 'unavailable')
                  : outcome;
                return (
                  <details key={`ev-${e.id || idx}`} className="group self-center my-1 w-full max-w-[85%] rounded-lg border border-slate-300 bg-slate-100 text-slate-700 shadow-2xs">
                    <summary className="flex cursor-pointer list-none items-center justify-between gap-2 px-2.5 py-1.5 text-[10px] font-semibold">
                      <span className="truncate">Diagnostics · {e.type.replaceAll('_', ' ')}</span>
                      <span className="shrink-0 font-mono text-[9px] text-slate-500">{correlation}{outcomeLabel !== undefined ? ` · ${outcomeLabel}` : ''}</span>
                    </summary>
                    <div className="border-t border-slate-300 px-2.5 py-2">
                      <dl className="grid grid-cols-[auto_1fr] gap-x-2 gap-y-1 text-[9px]">
                        <dt className="font-bold text-slate-500">Correlation</dt><dd className="break-all font-mono">{e.meta?.correlation_id || '—'}</dd>
                        <dt className="font-bold text-slate-500">Timestamp</dt><dd><time dateTime={e.at}>{e.at ? formatMessageTimestamp(e.at) : '—'}</time></dd>
                        <dt className="font-bold text-slate-500">Source message</dt><dd className="break-all font-mono">{e.meta?.source_message_id || '—'}</dd>
                        <dt className="font-bold text-slate-500">Local time</dt><dd>{e.meta?.requested_slot || e.meta?.interpreted_slot || '—'} · {e.meta?.timezone || '—'}</dd>
                        <dt className="font-bold text-slate-500">Binding</dt><dd>{[e.meta?.sms_line, e.meta?.service_id, e.meta?.provider_binding, e.meta?.calendar_binding].filter(Boolean).join(' · ') || '—'}</dd>
                        <dt className="font-bold text-slate-500">Result</dt><dd>{outcomeLabel ?? e.meta?.exception_classification ?? '—'}</dd>
                        <dt className="font-bold text-slate-500">Freshness</dt><dd>{[e.meta?.lookup_source, e.meta?.freshness, e.meta?.cache_status].filter(Boolean).join(' · ') || '—'}</dd>
                        <dt className="font-bold text-slate-500">Policy</dt><dd className="break-words font-mono">{e.meta?.policy_inputs ? JSON.stringify(e.meta.policy_inputs) : '—'}</dd>
                        <dt className="font-bold text-slate-500">Candidates</dt><dd className="break-words font-mono">{e.meta?.result?.candidate_range ? JSON.stringify(e.meta.result.candidate_range) : '—'}</dd>
                        <dt className="font-bold text-slate-500">Conflict</dt><dd className="break-words font-mono">{e.meta?.result?.conflict ? JSON.stringify(e.meta.result.conflict) : e.meta?.conflict ? JSON.stringify(e.meta.conflict) : '—'}</dd>
                        <dt className="font-bold text-slate-500">Pending</dt><dd className="break-words font-mono">{e.meta?.pending_transition ? JSON.stringify(e.meta.pending_transition) : e.meta?.pending_state ? JSON.stringify(e.meta.pending_state) : '—'}</dd>
                        <dt className="font-bold text-slate-500">Internal IDs</dt><dd className="break-all font-mono">{[e.meta?.lookup_id, e.meta?.internal_booking_id, e.meta?.external_booking_id, e.meta?.generated_reply_message_id].filter(Boolean).join(' · ') || '—'}</dd>
                        <dt className="font-bold text-slate-500">Elapsed</dt><dd>{e.meta?.elapsed_ms !== undefined ? `${e.meta.elapsed_ms} ms` : '—'}</dd>
                      </dl>
                    </div>
                  </details>
                );
              }
              let label = `Event: ${e.type}`;
              if (e.type === 'takeover') label = `👤 Agent ${e.agentId || ''} took over conversation`;
              else if (e.type === 'auto-reply-sent') label = `🤖 Tori sent auto-reply`;
              else if (e.type === 'escalation') label = `⚠️ Escalated by ${e.agentId || ''}`;
              else if (e.type === 'resolution') label = `✅ Resolved by ${e.agentId || ''}`;
              else if (e.type === 'customer-arrived') label = '🚪 Client arrived';
              else if (e.type === 'customer-arrival-acknowledged') label = '✓ Arrival acknowledged';

              return (
                <div key={`ev-${e.id || idx}`} className="self-center my-1 max-w-[85%] bg-slate-200/90 text-slate-600 text-[10px] font-semibold px-2.5 py-1 rounded-full border border-slate-300 flex items-center gap-1.5 shadow-2xs">
                  <span>{label}</span>
                  <time dateTime={e.at} className="text-[9px] opacity-60 ml-1">
                    {e.at ? formatMessageTimestamp(e.at) : ''}
                  </time>
                </div>
              );
            }

            const m = item.data;
            const isCustomer = m.role === 'customer';
            const isAgent = m.role === 'agent';
            const isDraft = m.role === 'draft';
            const deliveryBadge = !isCustomer && !isDraft ? getDeliveryStatusBadge(m.deliveryStatus) : null;

            return (
              <div
                key={`msg-${m.id || idx}`}
                className={`max-w-[85%] sm:max-w-[70%] p-3 text-xs shadow-sm rounded-2xl flex flex-col gap-1.5 ${
                  isCustomer
                    ? 'self-start bg-white text-slate-800 border border-slate-200 rounded-tl-xs'
                    : isAgent
                    ? 'self-end bg-purple-600 text-white rounded-tr-xs'
                    : isDraft
                    ? 'self-end bg-amber-50 border border-dashed border-amber-400 text-slate-800 rounded-tr-xs shadow-xs'
                    : 'self-end bg-indigo-600 text-white rounded-tr-xs'
                }`}
              >
                <div className={`flex items-center justify-between gap-3 text-[10px] font-bold border-b pb-1 ${isCustomer ? 'border-slate-100' : isDraft ? 'border-amber-200/50' : 'border-slate-100/30'}`}>
                  <span className={isCustomer ? 'text-emerald-600 font-extrabold' : isDraft ? 'text-amber-700 font-extrabold flex items-center gap-1' : 'text-white'}>
                    {isCustomer ? '📱 Client (Incoming)' : isAgent ? '👤 Agent Reply' : isDraft ? '🤖 Tori Draft (Needs Approve)' : '🤖 Tori (AI Auto-Reply)'}
                  </span>
                  <div className="flex items-center gap-1.5">
                    {deliveryBadge && (
                      <span className={`inline-flex items-center rounded-full px-1.5 py-0.5 text-[9px] font-bold leading-none ${deliveryBadge.className}`}>
                        {deliveryBadge.label}
                      </span>
                    )}
                    <time dateTime={m.at} className={`text-[9px] font-normal ${isCustomer ? 'text-slate-400' : isDraft ? 'text-amber-500' : 'text-indigo-100'}`}>
                      {m.at ? formatMessageTimestamp(m.at) : ''}
                    </time>
                    {onDeleteMessage && (
                      <button
                        type="button"
                        data-testid={`delete-message-${m.id}`}
                        onClick={() => setConfirmDeleteId(prev => (prev === m.id ? null : m.id))}
                        disabled={deletingMessageId === m.id}
                        aria-label="Delete message"
                        title="Delete message"
                        className={`rounded p-0.5 transition-colors cursor-pointer disabled:opacity-50 ${
                          isCustomer
                            ? 'text-slate-400 hover:bg-rose-50 hover:text-rose-600'
                            : isDraft
                            ? 'text-amber-600 hover:bg-rose-100 hover:text-rose-700'
                            : 'text-white/70 hover:bg-white/15 hover:text-white'
                        }`}
                      >
                        <Trash2 className="w-3 h-3" />
                      </button>
                    )}
                  </div>
                </div>
                {Boolean(m.imageUrl?.trim()) && (
                  <img
                    src={getApiAssetUrl(m.imageUrl)}
                    alt="MMS attachment"
                    className="mb-2 w-full max-w-[240px] rounded-xl object-cover"
                  />
                )}
                {m.text ? (
                  <p className="whitespace-pre-wrap font-medium leading-relaxed mt-0.5">{m.text}</p>
                ) : null}
                {onDeleteMessage && confirmDeleteId === m.id && (
                  <div className={`mt-1.5 flex items-center justify-end gap-1.5 border-t pt-1.5 ${
                    isCustomer ? 'border-slate-200' : isDraft ? 'border-amber-200' : 'border-white/20'
                  }`}>
                    <span className={`mr-auto text-[10px] font-bold ${
                      isCustomer ? 'text-rose-700' : isDraft ? 'text-rose-700' : 'text-white/90'
                    }`}>
                      Delete this message?
                    </span>
                    <button
                      type="button"
                      disabled={deletingMessageId === m.id}
                      onClick={() => setConfirmDeleteId(null)}
                      className="rounded border border-slate-300 bg-white px-2 py-0.5 text-[10px] font-bold text-slate-700 hover:bg-slate-50 disabled:opacity-50 cursor-pointer"
                    >
                      Cancel
                    </button>
                    <button
                      type="button"
                      data-testid={`confirm-delete-message-${m.id}`}
                      disabled={deletingMessageId === m.id}
                      onClick={() => {
                        void onDeleteMessage(m.id).finally(() => {
                          setConfirmDeleteId(prev => (prev === m.id ? null : prev));
                        });
                      }}
                      className="rounded bg-rose-600 px-2 py-0.5 text-[10px] font-bold text-white hover:bg-rose-700 disabled:opacity-50 cursor-pointer"
                    >
                      {deletingMessageId === m.id ? 'Deleting…' : 'Delete'}
                    </button>
                  </div>
                )}
                {isDraft && onApproveDraft && onDiscardDraft && (
                  <div className="flex items-center gap-2 mt-2 pt-2 border-t border-amber-200/50 justify-end">
                    {onEditDraft && (
                      <button
                        onClick={() => {
                          const edited = window.prompt('Edit draft reply', m.text);
                          if (edited !== null && edited.trim() && edited.trim() !== m.text) onEditDraft(m.id, edited.trim());
                        }}
                        className="px-2.5 py-1 text-[9px] font-extrabold bg-white hover:bg-slate-50 text-slate-700 border border-slate-200 rounded-md transition-colors cursor-pointer"
                      >
                        Edit
                      </button>
                    )}
                    <button
                      onClick={() => onDiscardDraft(m.id)}
                      className="px-2.5 py-1 text-[9px] font-extrabold bg-rose-50 hover:bg-rose-100 text-rose-700 border border-rose-200 rounded-md transition-colors cursor-pointer"
                    >
                      Discard
                    </button>
                    <button
                      onClick={() => onApproveDraft(m.id)}
                      className="px-2.5 py-1 text-[9px] font-extrabold bg-emerald-600 hover:bg-emerald-700 text-white rounded-md shadow-xs transition-colors cursor-pointer flex items-center gap-0.5"
                    >
                      Approve & Send
                    </button>
                  </div>
                )}
              </div>
            );
          })
        )}
      </ThreadPrimitive.Viewport>
    </ThreadPrimitive.Root>
  );
}

// Component wrapper for assistant-ui Thread
function CustomThreadWrapper({
  messages,
  events,
  onSendReply,
  isSendDisabled,
  onApproveDraft,
  onDiscardDraft,
  onEditDraft,
  onDeleteMessage,
  deletingMessageId,
}: {
  messages: Message[];
  events?: any[];
  onSendReply: (text: string) => void;
  isSendDisabled: boolean;
  onApproveDraft?: (messageId: string) => void;
  onDiscardDraft?: (messageId: string) => void;
  onEditDraft?: (messageId: string, text: string) => void;
  onDeleteMessage?: (messageId: string) => Promise<void>;
  deletingMessageId?: string | null;
}) {
  const convertedMessages = useMemo(() => {
    return messages.map((m) => {
      let role: "user" | "assistant" | "system" = "system";
      if (m.role === 'customer') role = 'user';
      else if (m.role === 'agent') role = 'assistant';
      else if (m.role === 'system') role = 'system';

      return {
        id: m.id,
        role,
        content: [{ type: "text" as const, text: m.text }]
      };
    });
  }, [messages]);

  const runtime = useExternalStoreRuntime({
    messages: convertedMessages,
    convertMessage: (msg: any) => msg,
    setMessages: () => {},
    onNew: async (msg) => {
      const textPart = msg.content[0];
      if (textPart && textPart.type === "text") {
        onSendReply(textPart.text);
      }
    },
    isSendDisabled: isSendDisabled
  });

  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <div className="flex-1 h-full overflow-hidden border border-slate-200 rounded-lg bg-white flex flex-col">
        <SmsAssistantThread
          messages={messages}
          events={events}
          onApproveDraft={onApproveDraft}
          onDiscardDraft={onDiscardDraft}
          onEditDraft={onEditDraft}
          onDeleteMessage={onDeleteMessage}
          deletingMessageId={deletingMessageId}
        />
      </div>
    </AssistantRuntimeProvider>
  );
}


function NotesPanelContent({
  notes,
  noteText,
  setNoteText,
  onSaveNote
}: {
  notes: any[];
  noteText: string;
  setNoteText: (val: string) => void;
  onSaveNote: (e: React.FormEvent) => void;
}) {
  return (
    <>
      {/* Notes List */}
      <div className="flex-1 overflow-y-auto p-3 flex flex-col gap-2.5">
        {notes.length === 0 ? (
          <div className="text-center py-6 text-xs text-slate-400">
            No internal notes yet. Keep track of customer triage details here.
          </div>
        ) : (
          notes.map((note) => (
            <div key={note.id} className="bg-white p-2.5 rounded border border-slate-200 shadow-sm flex flex-col gap-1">
              <div className="flex justify-between items-center text-[10px] text-slate-400">
                <span className="font-semibold text-slate-600 text-slate-500">Agent {note.agentId}</span>
                <span>{new Date(note.at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</span>
              </div>
              <p className="text-xs text-slate-700 whitespace-pre-wrap font-medium">{note.text}</p>
            </div>
          ))
        )}
      </div>

      {/* Add Note Form */}
      <form onSubmit={onSaveNote} className="p-3 border-t border-slate-200 bg-white flex flex-col gap-2 shrink-0">
        <textarea
          value={noteText}
          onChange={(e) => setNoteText(e.target.value)}
          placeholder="Add internal agent note..."
          className="w-full h-16 p-2 text-xs border border-slate-300 rounded focus:outline-none focus:ring-1 focus:ring-indigo-500 resize-none"
        />
        <button
          type="submit"
          disabled={!noteText.trim()}
          className="w-full bg-slate-800 hover:bg-slate-900 text-white text-xs py-1.5 rounded font-semibold flex items-center justify-center gap-1 transition-colors disabled:bg-slate-300 disabled:cursor-not-allowed cursor-pointer border border-transparent"
        >
          <Plus className="w-3.5 h-3.5" />
          Save Note
        </button>
      </form>
    </>
  );
}

export default function SmsTriageDashboard() {
  // Filters & Search
  const [searchQuery, setSearchQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState('needs-review');
  const [priorityFilter, setPriorityFilter] = useState('all');
  const [showUnreadOnly, setShowUnreadOnly] = useState(false);

  // Thread Data
  const [threads, setThreads] = useState<ThreadListItem[]>([]);
  const [selectedThreadId, setSelectedThreadId] = useState<string | null>(null);
  const [selectedThread, setSelectedThread] = useState<ThreadDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [clearingReviewFlags, setClearingReviewFlags] = useState(false);
  const [deletingMessageId, setDeletingMessageId] = useState<string | null>(null);
  const [messageError, setMessageError] = useState<string | null>(null);
  const [confirmDeleteThreadOpen, setConfirmDeleteThreadOpen] = useState(false);
  const [deletingThread, setDeletingThread] = useState(false);

  // Form Inputs
  const [replyText, setReplyText] = useState('');
  const [selectedPhoto, setSelectedPhoto] = useState<File | null>(null);
  const [selectedPhotoPreviewUrl, setSelectedPhotoPreviewUrl] = useState<string | null>(null);
  const [sendingReply, setSendingReply] = useState(false);

  useEffect(() => {
    return () => {
      if (selectedPhotoPreviewUrl) {
        URL.revokeObjectURL(selectedPhotoPreviewUrl);
      }
    };
  }, [selectedPhotoPreviewUrl]);

  const clearSelectedPhoto = useCallback(() => {
    setSelectedPhoto(null);
    setSelectedPhotoPreviewUrl(null);
  }, []);

  const handlePhotoSelect = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const input = event.currentTarget;
    const file = input.files?.[0];
    if (!file) return;
    try {
      const buffer = await file.arrayBuffer();
      const materialized = new globalThis.File([buffer], file.name || 'upload.jpg', {
        type: file.type || 'image/jpeg',
        lastModified: file.lastModified || Date.now(),
      });
      const previewUrl = URL.createObjectURL(materialized);
      setSelectedPhoto(materialized);
      setSelectedPhotoPreviewUrl(previewUrl);
    } catch (err) {
      alert(err instanceof Error ? err.message : 'Could not read selected photo');
    } finally {
      input.value = '';
    }
  };
  const [noteText, setNoteText] = useState('');
  const [requestedInformation, setRequestedInformation] = useState('');
  const [submittingInformation, setSubmittingInformation] = useState(false);
  const [dismissingInformationRequest, setDismissingInformationRequest] = useState(false);
  const [informationRequestOpen, setInformationRequestOpen] = useState(false);
  const [informationNotice, setInformationNotice] = useState('');
  const [showNotesMobile, setShowNotesMobile] = useState(false);
  const sendingReplyRef = useRef(false);
  const reviewingDraftRef = useRef<string | null>(null);
  const threadListRequestRef = useRef(0);
  const threadDetailRequestRef = useRef(0);
  const selectedThreadIdRef = useRef(selectedThreadId);
  const navigationAnchorRef = useRef(0);
  const acknowledgedArrivalsRef = useRef(new Set<string>());
  const arrivalOpenIntentRef = useRef<{ threadId: string; sessionId: string } | null>(null);
  selectedThreadIdRef.current = selectedThreadId;

  // Tab switcher
  const [dashboardTab, setDashboardTab] = useState<'triage' | 'calendar'>('triage');

  // Calendar data
  const [bookings, setBookings] = useState<CalendarBooking[]>([]);
  const [freeBusySlots, setFreeBusySlots] = useState<FreeBusySlot[]>([]);
  const [deleteConfirmBookingId, setDeleteConfirmBookingId] = useState<string | null>(null);

  // Fetch threads list
  const fetchThreadsList = useCallback(async () => {
    const requestId = ++threadListRequestRef.current;
    const searching = searchQuery.trim().length > 0;
    try {
      const list = await listThreads({
        // Search is an inbox-wide lookup. Keeping the default "Needs Review"
        // filter here made valid text matches in normal conversations disappear.
        search: searching ? searchQuery.trim() : undefined,
        filterStatus: searching || statusFilter === 'all' ? undefined : statusFilter,
        filterPriority: searching || priorityFilter === 'all' ? undefined : priorityFilter,
        onlyUnread: searching ? undefined : (showUnreadOnly ? true : undefined)
      });
      if (requestId !== threadListRequestRef.current) return;
      setThreads(list);
    } catch (err) {
      console.error('Failed to load threads list:', err);
    }
  }, [searchQuery, statusFilter, priorityFilter, showUnreadOnly]);

  const acknowledgeArrival = useCallback(async (threadId: string, sessionId: string) => {
    if (acknowledgedArrivalsRef.current.has(sessionId)) return;
    acknowledgedArrivalsRef.current.add(sessionId);
    try {
      await new Promise<void>(resolve => window.requestAnimationFrame(() => resolve()));
      await acknowledgeThreadArrival(threadId, sessionId);
      const sessions = await listArrivalSessions().catch(() => null);
      const remainingCount = sessions?.filter(item => (
        item.status === 'active' && !item.acknowledgedAt
      )).length;
      if (remainingCount === 0) stopIncomingAlarm();
      await dismissArrivalPushNotification(sessionId, remainingCount);
      setSelectedThread(current => current?.id === threadId ? {
        ...current,
        pendingArrivalSessionId: null,
        pendingArrivalEventId: null,
        pendingArrivalAt: null,
      } : current);
      await fetchThreadsList();
    } catch {
      acknowledgedArrivalsRef.current.delete(sessionId);
    }
  }, [fetchThreadsList]);

  // Fetch single thread detail
  const fetchThreadDetail = useCallback(async (id: string, isSilent = false) => {
    const requestId = ++threadDetailRequestRef.current;
    if (!isSilent) setLoadingDetail(true);
    try {
      const detail = await getThread(id);
      if (requestId !== threadDetailRequestRef.current || selectedThreadIdRef.current !== id) return;
      setSelectedThread(detail);
      const openIntent = arrivalOpenIntentRef.current;
      const arrivalSessionId = openIntent?.threadId === id
        && openIntent.sessionId === detail.pendingArrivalSessionId
        ? openIntent.sessionId
        : null;
      if (
        arrivalSessionId
        && document.visibilityState === 'visible'
        && document.hasFocus()
      ) {
        arrivalOpenIntentRef.current = null;
        await acknowledgeArrival(id, arrivalSessionId);
      }
    } catch (err) {
      console.error(`Failed to load thread ${id} details:`, err);
    } finally {
      if (!isSilent && requestId === threadDetailRequestRef.current) setLoadingDetail(false);
    }
  }, [acknowledgeArrival]);

  // Fetch calendar bookings and slots
  const fetchCalendarData = useCallback(async () => {
    try {
      const [bList, fbList] = await Promise.all([
        listBookings().catch(err => {
          console.error("Failed to list bookings:", err);
          return [] as CalendarBooking[];
        }),
        getFreeBusy().catch(err => {
          console.error("Failed to get freebusy:", err);
          return [] as FreeBusySlot[];
        })
      ]);
      setBookings(bList);
      setFreeBusySlots(fbList);
    } catch (err) {
      console.error('Failed to load calendar data:', err);
    }
  }, []);

  // Poll thread list without overlapping requests. Overlapping responses can
  // arrive out of order and hide replies sent from another browser session.
  useEffect(() => {
    let active = true;
    let timeout: number | undefined;
    const poll = async () => {
      if (document.visibilityState === 'visible') await fetchThreadsList();
      if (active) timeout = window.setTimeout(poll, document.visibilityState === 'visible' ? 8000 : 30000);
    };
    void poll();
    return () => {
      active = false;
      threadDetailRequestRef.current += 1;
      if (timeout !== undefined) window.clearTimeout(timeout);
    };
  }, [fetchThreadsList]);

  // Poll selected thread details
  useEffect(() => {
    if (!selectedThreadId) {
      setSelectedThread(null);
      return;
    }
    let active = true;
    let timeout: number | undefined;
    const poll = async (isSilent: boolean) => {
      if (document.visibilityState === 'visible') await fetchThreadDetail(selectedThreadId, isSilent);
      if (active) timeout = window.setTimeout(() => void poll(true), document.visibilityState === 'visible' ? 6000 : 30000);
    };
    void poll(false);
    return () => {
      active = false;
      if (timeout !== undefined) window.clearTimeout(timeout);
    };
  }, [selectedThreadId, fetchThreadDetail]);

  // Poll calendar data
  useEffect(() => {
    let interval: any;
    if (dashboardTab === 'calendar') {
      fetchCalendarData();
      interval = setInterval(() => {
        if (document.visibilityState === 'visible') void fetchCalendarData();
      }, 15000);
    }
    return () => {
      if (interval) clearInterval(interval);
    };
  }, [dashboardTab, fetchCalendarData]);

  // Handlers
  const handleSelectThread = (thread: ThreadListItem) => {
    const listIndex = threads.findIndex(item => item.id === thread.id);
    if (listIndex >= 0) navigationAnchorRef.current = listIndex;
    arrivalOpenIntentRef.current = thread.pendingArrivalSessionId
      ? { threadId: thread.id, sessionId: thread.pendingArrivalSessionId }
      : null;
    selectedThreadIdRef.current = thread.id;
    setSelectedThreadId(thread.id);
    setSelectedThread(null);
    setShowNotesMobile(false);
  };

  const navigation = getMessageReviewNavigation(
    threads.map(thread => thread.id),
    selectedThreadId,
    navigationAnchorRef.current,
  );

  const navigateToThreadIndex = (index: number | null) => {
    if (index === null) return;
    const thread = threads[index];
    if (thread) handleSelectThread(thread);
  };

  const handleClearReviewFlags = async () => {
    if (!selectedThreadId || clearingReviewFlags) return;
    const selectedIndex = threads.findIndex(thread => thread.id === selectedThreadId);
    if (selectedIndex >= 0) navigationAnchorRef.current = selectedIndex;
    setClearingReviewFlags(true);
    try {
      const result = await clearThreadReviewFlags(selectedThreadId);
      setSelectedThread(current => current?.id === selectedThreadId
        ? { ...current, state: result.state }
        : current);
      await Promise.all([fetchThreadsList(), fetchThreadDetail(selectedThreadId, true)]);
    } catch (err) {
      alert(err instanceof Error ? err.message : 'Failed to clear review flags');
    } finally {
      setClearingReviewFlags(false);
    }
  };

  const handleTakeOver = async () => {
    if (!selectedThreadId) return;
    try {
      await takeOverThread(selectedThreadId, CURRENT_AGENT_ID);
      await Promise.all([fetchThreadsList(), fetchThreadDetail(selectedThreadId, true)]);
    } catch (err) {
      alert('Failed to take over thread');
    }
  };

  const handleSendReply = async (text: string) => {
    const trimmed = text.trim();
    if (!selectedThreadId || (!trimmed && !selectedPhoto) || sendingReplyRef.current) return;
    const photoToSend = selectedPhoto;
    sendingReplyRef.current = true;
    setSendingReply(true);
    try {
      if (selectedThread && selectedThread.state !== 'taken-over' && selectedThread.state !== 'escalated') {
        await takeOverThread(selectedThreadId, CURRENT_AGENT_ID);
      }
      if (photoToSend) {
        await sendThreadMmsReply(selectedThreadId, photoToSend, trimmed, {
          agentId: CURRENT_AGENT_ID,
          clientRequestId: crypto.randomUUID(),
        });
        clearSelectedPhoto();
      } else {
        await sendThreadReply(selectedThreadId, CURRENT_AGENT_ID, text, crypto.randomUUID());
      }
      setReplyText('');
      await Promise.all([fetchThreadsList(), fetchThreadDetail(selectedThreadId, true)]);
    } catch (err) {
      alert(err instanceof Error ? err.message : 'Failed to send reply');
    } finally {
      sendingReplyRef.current = false;
      setSendingReply(false);
    }
  };

  const pendingInformationRequest = useMemo(() => {
    if (selectedThread?.state !== 'needs-review') return null;
    return [...(selectedThread?.events ?? [])].reverse().find(event =>
      (event.type === 'information-request' || event.type === 'catch-up-handoff')
      && event.meta?.status !== 'resolved'
    ) ?? null;
  }, [selectedThread?.state, selectedThread?.events]);

  useEffect(() => {
    setInformationRequestOpen(false);
    setRequestedInformation('');
  }, [pendingInformationRequest?.id]);

  const handleInformationRequest = async () => {
    if (!selectedThreadId || !pendingInformationRequest || !requestedInformation.trim() || submittingInformation) return;
    setSubmittingInformation(true);
    try {
      const result = await respondToInformationRequest(
        selectedThreadId,
        pendingInformationRequest.id,
        CURRENT_AGENT_ID,
        requestedInformation.trim(),
      );
      setRequestedInformation('');
      if (result.status === 'saved_only' || (result.replySent === false && result.knowledgeSaved === true)) {
        setInformationNotice(
          typeof result.message === 'string' && result.message.trim()
            ? result.message
            : 'Saved to learned knowledge for next time (skipped sending SMS because the conversation already moved on).',
        );
      } else if (result.replySent === false) {
        setInformationNotice('Saved to learned knowledge. Reply was saved as a draft or needs manual follow-up.');
      } else {
        setInformationNotice('Reply sent and saved to learned knowledge.');
      }
      await Promise.all([fetchThreadsList(), fetchThreadDetail(selectedThreadId, true)]);
    } catch (err) {
      alert(err instanceof Error ? err.message : 'The information could not be used. No reply was sent.');
    } finally {
      setSubmittingInformation(false);
    }
  };

  const handleApproveDraft = async (messageId: string) => {
    if (!selectedThreadId || reviewingDraftRef.current) return;
    reviewingDraftRef.current = messageId;
    try {
      await approveDraft(messageId);
      await Promise.all([fetchThreadsList(), fetchThreadDetail(selectedThreadId, true)]);
    } catch (err) {
      alert(err instanceof Error ? err.message : 'Failed to approve draft message');
    } finally {
      reviewingDraftRef.current = null;
    }
  };

  const handleDiscardDraft = async (messageId: string) => {
    if (!selectedThreadId) return;
    try {
      await discardDraft(messageId);
      await Promise.all([fetchThreadsList(), fetchThreadDetail(selectedThreadId, true)]);
    } catch (err) {
      alert('Failed to discard draft message');
    }
  };

  const dismissInformationRequestPanel = async () => {
    if (!selectedThreadId || !pendingInformationRequest || dismissingInformationRequest) return;
    setDismissingInformationRequest(true);
    try {
      await dismissInformationRequest(selectedThreadId, pendingInformationRequest.id);
      setRequestedInformation('');
      setInformationRequestOpen(false);
      await Promise.all([fetchThreadsList(), fetchThreadDetail(selectedThreadId, true)]);
    } catch (err) {
      alert(err instanceof Error ? err.message : 'The information request could not be removed.');
    } finally {
      setDismissingInformationRequest(false);
    }
  };

  const handleEditDraft = async (messageId: string, text: string) => {
    if (!selectedThreadId) return;
    try {
      await updateDraft(messageId, text);
      await fetchThreadDetail(selectedThreadId, true);
    } catch (err) {
      alert(err instanceof Error ? err.message : 'Failed to update draft message');
    }
  };

  const handleAddNote = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedThreadId || !noteText.trim()) return;
    try {
      await addThreadNote(selectedThreadId, CURRENT_AGENT_ID, noteText);
      setNoteText('');
      await fetchThreadDetail(selectedThreadId, true);
    } catch (err) {
      alert('Failed to add note');
    }
  };

  const handleEscalate = async () => {
    if (!selectedThreadId) return;
    const reason = prompt('Please enter a reason for escalation:');
    if (reason === null) return; // cancelled
    try {
      await escalateThread(selectedThreadId, CURRENT_AGENT_ID, reason || 'Escalated by agent');
      await Promise.all([fetchThreadsList(), fetchThreadDetail(selectedThreadId, true)]);
    } catch (err) {
      alert('Failed to escalate thread');
    }
  };

  const handleResolve = async () => {
    if (!selectedThreadId) return;
    const resolution = prompt('Please enter a resolution note:');
    if (resolution === null) return; // cancelled
    try {
      await resolveThread(selectedThreadId, CURRENT_AGENT_ID, resolution || 'Resolved by agent');
      await Promise.all([fetchThreadsList(), fetchThreadDetail(selectedThreadId, true)]);
    } catch (err) {
      alert('Failed to resolve thread');
    }
  };

  const handleDeleteMessage = async (messageId: string) => {
    if (!selectedThreadId || deletingMessageId) return;
    setDeletingMessageId(messageId);
    setMessageError(null);
    try {
      await deleteMessage(messageId);
      await Promise.all([fetchThreadsList(), fetchThreadDetail(selectedThreadId, true)]);
    } catch (err) {
      setMessageError(err instanceof Error ? err.message : 'Failed to delete message.');
    } finally {
      setDeletingMessageId(null);
    }
  };

  const handleConfirmDeleteThread = async () => {
    if (!selectedThreadId || deletingThread) return;
    setDeletingThread(true);
    setMessageError(null);
    try {
      await deleteThread(selectedThreadId);
      setConfirmDeleteThreadOpen(false);
      selectedThreadIdRef.current = null;
      setSelectedThreadId(null);
      setSelectedThread(null);
      await fetchThreadsList();
    } catch (err) {
      setMessageError(err instanceof Error ? err.message : 'Failed to delete conversation.');
      setConfirmDeleteThreadOpen(false);
    } finally {
      setDeletingThread(false);
    }
  };

  const confirmDeleteBooking = async (id: string) => {
    try {
      await deleteBooking(id);
      await fetchCalendarData();
    } catch (err) {
      alert('Failed to delete booking');
    }
  };


  // Helper styles for badges
  const getStatusBadgeClass = (status: string) => {
    switch (status) {
      case 'auto-reply':
        return 'bg-blue-100 text-blue-800 border border-blue-200';
      case 'needs-review':
        return 'bg-yellow-100 text-yellow-800 border border-yellow-200';
      case 'taken-over':
        return 'bg-purple-100 text-purple-800 border border-purple-200';
      case 'escalated':
        return 'bg-red-100 text-red-800 border border-red-200';
      case 'resolved':
        return 'bg-green-100 text-green-800 border border-green-200';
      default:
        return 'bg-slate-100 text-slate-800 border border-slate-200';
    }
  };

  const getPriorityBadgeClass = (priority: string) => {
    switch (priority) {
      case 'high':
        return 'bg-rose-100 text-rose-700 font-semibold';
      case 'medium':
        return 'bg-amber-100 text-amber-700';
      case 'low':
        return 'bg-slate-100 text-slate-600';
      default:
        return 'bg-slate-100 text-slate-600';
    }
  };

  const getSlaBadgeClass = (slaStatus: string) => {
    switch (slaStatus) {
      case 'breached':
        return 'bg-rose-600 text-white font-bold animate-pulse';
      case 'breaching':
        return 'bg-amber-500 text-white font-semibold';
      case 'ok':
        return 'bg-emerald-600 text-white';
      default:
        return 'bg-slate-500 text-white';
    }
  };

  const isReplyEnabled = selectedThread !== null;

  return (
    <div className="flex h-full w-full overflow-hidden bg-slate-100 font-sans">
      {/* Sidebar */}
      <div className={`w-full md:w-80 flex flex-col bg-white border-r border-slate-200 shrink-0 ${selectedThreadId ? 'hidden md:flex' : 'flex'}`}>
        {/* Title */}
        <div className="p-4 border-b border-slate-200 flex items-center gap-2 shrink-0">
          <Phone className="w-5 h-5 text-indigo-600" />
          <h1 className="text-lg font-bold text-slate-800">SMS Triage Dashboard</h1>
        </div>

        {/* Filters */}
        <div className="p-4 border-b border-slate-200 flex flex-col gap-3 shrink-0">
          {/* Search */}
          <div className="relative">
            <Search className="w-4 h-4 text-slate-400 absolute left-3 top-2.5" />
            <input
              type="text"
              placeholder="Search message text..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="w-full pl-9 pr-3 py-1.5 text-sm bg-slate-50 border border-slate-300 rounded-md focus:outline-none focus:ring-2 focus:ring-indigo-500 focus:bg-white text-slate-800"
            />
          </div>

          <div className="grid grid-cols-2 gap-2">
            {/* Status Filter */}
            <div>
              <label className="block text-[10px] font-bold text-slate-500 mb-1 flex items-center gap-1 uppercase tracking-wider">
                <Filter className="w-3 h-3" /> Status
              </label>
              <select
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
                className="w-full text-xs bg-slate-50 border border-slate-300 rounded p-1.5 focus:outline-none focus:ring-2 focus:ring-indigo-500 text-slate-700 font-medium"
              >
                <option value="all">All States</option>
                <option value="auto-reply">Auto Reply</option>
                <option value="needs-review">Needs Review</option>
                <option value="taken-over">Taken Over</option>
                <option value="escalated">Escalated</option>
                <option value="resolved">Resolved</option>
              </select>
            </div>

            {/* Priority Filter */}
            <div>
              <label className="block text-[10px] font-bold text-slate-500 mb-1 flex items-center gap-1 uppercase tracking-wider">
                <Filter className="w-3 h-3" /> Priority
              </label>
              <select
                value={priorityFilter}
                onChange={(e) => setPriorityFilter(e.target.value)}
                className="w-full text-xs bg-slate-50 border border-slate-300 rounded p-1.5 focus:outline-none focus:ring-2 focus:ring-indigo-500 text-slate-700 font-medium"
              >
                <option value="all">All Priorities</option>
                <option value="low">Low</option>
                <option value="medium">Medium</option>
                <option value="high">High</option>
              </select>
            </div>
          </div>

          {/* Unread Toggle */}
          <label className="flex items-center gap-2 text-xs font-semibold text-slate-700 cursor-pointer pt-1">
            <input
              type="checkbox"
              checked={showUnreadOnly}
              onChange={(e) => setShowUnreadOnly(e.target.checked)}
              className="rounded text-indigo-600 focus:ring-indigo-500 w-4 h-4 cursor-pointer border-slate-300"
            />
            <span>Show Unread Only</span>
          </label>
        </div>

        {/* Thread List */}
        <div className="flex-1 overflow-y-auto divide-y divide-slate-100">
          {threads.length === 0 ? (
            <div className="p-8 text-center text-sm text-slate-400 font-medium">
              No threads found
            </div>
          ) : (
            threads.map((t) => (
              <div
                key={t.id}
                onClick={() => handleSelectThread(t)}
                className={`p-3.5 cursor-pointer transition-colors flex flex-col gap-2 hover:bg-slate-50 ${
                  t.pendingArrivalSessionId
                    ? 'bg-emerald-50 border-l-4 border-emerald-500 pl-2.5 motion-safe:animate-pulse'
                    : selectedThreadId === t.id
                      ? 'bg-indigo-50/60 border-l-4 border-indigo-600 pl-2.5'
                      : ''
                }`}
              >
                <div className="flex justify-between items-center">
                  <span className="font-bold text-slate-800 text-sm tracking-tight">{t.customerPhone}</span>
                  {t.unreadCount > 0 && (
                    <span className="bg-rose-500 text-white text-[9px] font-extrabold px-2 py-0.5 rounded-full shadow-xs">
                      {t.unreadCount} unread
                    </span>
                  )}
                </div>

                <div className="flex items-center gap-1.5 flex-wrap">
                  <span className="inline-flex rounded-full border border-indigo-200 bg-indigo-50 px-2 py-0.5 text-[9px] font-black uppercase tracking-wide text-indigo-700">
                    SMS
                  </span>
                  {t.pendingArrivalSessionId && (
                    <span className="inline-flex items-center gap-1 rounded-full bg-emerald-600 px-2 py-0.5 text-[9px] font-black uppercase tracking-wide text-white shadow-sm">
                      <DoorOpen className="h-3 w-3" /> Arrived
                    </span>
                  )}
                  {(t.lastMessageRole === 'draft' || t.status === 'needs-review') && (
                    <span
                      title={t.lastMessageRole === 'draft' ? 'Unsent AI draft waiting for approval' : 'This conversation needs a human answer'}
                      className="inline-flex items-center gap-1 rounded-full border border-rose-200 bg-rose-50 px-2 py-0.5 text-[9px] font-black uppercase tracking-wide text-rose-700"
                    >
                      <span className="grid h-3.5 w-3.5 place-items-center rounded-full bg-rose-600 text-[10px] leading-none text-white">?</span>
                      {t.lastMessageRole === 'draft' ? 'Draft waiting' : 'Answer needed'}
                    </span>
                  )}
                  <span className={`text-[9px] font-bold px-2 py-0.5 rounded-full shadow-2xs ${getStatusBadgeClass(t.status)}`}>
                    {t.status}
                  </span>
                  <span className={`text-[9px] font-bold px-2 py-0.5 rounded-full uppercase shadow-2xs ${getPriorityBadgeClass(t.priority)}`}>
                    {t.priority}
                  </span>
                </div>

                <div className="flex items-center justify-between text-[10px] text-slate-400 font-semibold mt-0.5">
                  <span className="flex items-center gap-1">
                    <Clock className="w-3.5 h-3.5 text-slate-300" />
                    {t.lastMessageAt ? new Date(t.lastMessageAt).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : ''}
                  </span>
                  {t.assignedAgentName && (
                    <span className="truncate max-w-[120px] font-bold text-indigo-500">
                      👤 {t.assignedAgentName}
                    </span>
                  )}
                </div>
              </div>
            ))
          )}
        </div>
      </div>

      {/* Main Panel */}
      <div className={`flex-1 flex flex-col overflow-hidden bg-slate-50 ${selectedThreadId ? 'flex' : 'hidden md:flex'}`}>
        {/* Workspace Tab Bar */}
        <div className="bg-slate-900 text-white px-4 py-2.5 flex flex-col sm:flex-row justify-between items-center gap-2 shadow-sm shrink-0 border-b border-slate-700">
          <span className="text-xs font-bold tracking-wider uppercase text-slate-400">Triage Workspace</span>
          <div className="flex bg-slate-800 p-0.5 rounded border border-slate-700 shrink-0">
            <button
              onClick={() => setDashboardTab('triage')}
              className={`px-3 py-1 rounded text-[11px] font-bold transition-all cursor-pointer ${
                dashboardTab === 'triage' ? 'bg-indigo-600 text-white shadow-xs' : 'text-slate-400 hover:text-white'
              }`}
            >
              Conversation Inbox
            </button>
            <button
              onClick={() => setDashboardTab('calendar')}
              className={`px-3 py-1 rounded text-[11px] font-bold transition-all cursor-pointer flex items-center gap-1 ${
                dashboardTab === 'calendar' ? 'bg-indigo-600 text-white shadow-xs' : 'text-slate-400 hover:text-white'
              }`}
            >
              <Calendar className="w-3.5 h-3.5" />
              Calendar Manager
            </button>
          </div>
        </div>

        {dashboardTab === 'calendar' ? (
          <div className="flex-1 flex flex-col md:flex-row overflow-y-auto md:overflow-hidden p-4 md:p-6 gap-4 md:gap-6 bg-slate-50">
            {/* Upcoming Bookings column */}
            <div className="flex-1 flex flex-col bg-white rounded-xl shadow-sm border border-slate-200 overflow-hidden min-h-[350px] md:min-h-0">
              <div className="p-4 border-b border-slate-200 bg-slate-50/50 flex items-center gap-2 shrink-0">
                <CalendarCheck className="w-5 h-5 text-indigo-600" />
                <h3 className="font-bold text-slate-800 text-sm">Upcoming Appointments</h3>
              </div>
              <div className="flex-1 overflow-y-auto p-4 flex flex-col gap-3">
                {bookings.length === 0 ? (
                  <div className="flex-1 flex flex-col items-center justify-center text-slate-400 py-12">
                    <Calendar className="w-12 h-12 text-slate-300 stroke-[1.5] mb-2" />
                    <p className="text-xs font-semibold">No bookings scheduled yet</p>
                    <p className="text-[10px] text-slate-400">Appointments scheduled by AI or agents will appear here.</p>
                  </div>
                ) : (
                  bookings.map((booking) => (
                    <div
                      key={booking.id}
                      className="bg-white border-l-4 border-indigo-600 border border-slate-200 rounded-lg p-3.5 shadow-xs hover:shadow-sm transition-shadow flex flex-col gap-1.5"
                    >
                      <div className="flex justify-between items-start">
                        <span className="font-bold text-slate-800 text-sm">{booking.summary}</span>
                      </div>
                      <div className="flex flex-col gap-1 text-xs text-slate-500">
                        <span className="flex items-center gap-1.5 font-semibold text-slate-700">
                          <Phone className="w-3.5 h-3.5 text-slate-400" /> {booking.customerPhone || 'N/A'}
                        </span>
                        <span className="flex items-center gap-1.5 font-medium">
                          <Clock className="w-3.5 h-3.5 text-slate-400" />
                          {new Date(booking.startTime).toLocaleString('en-AU', { timeZone: 'Australia/Hobart', dateStyle: 'short', timeStyle: 'short' })} - {new Date(booking.endTime).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', timeZone: 'Australia/Hobart' })}
                        </span>
                      </div>
                      <div className="flex justify-between items-center mt-2 pt-2 border-t border-slate-100 shrink-0">
                        <span className="text-[10px] text-slate-400">ID: {booking.id.slice(0, 8)}</span>
                        <button
                          onClick={() => setDeleteConfirmBookingId(booking.id)}
                          className="text-[10.5px] font-bold text-rose-600 hover:text-rose-800 hover:underline cursor-pointer bg-transparent border-none p-0"
                        >
                          Cancel Appointment
                        </button>
                      </div>

                    </div>
                  ))
                )}
              </div>
            </div>

            {/* Free/Busy Slots column */}
            <div className="w-full md:w-80 flex flex-col bg-white rounded-xl shadow-sm border border-slate-200 overflow-hidden min-h-[350px] md:min-h-0">
              <div className="p-4 border-b border-slate-200 bg-slate-50/50 flex items-center gap-2 shrink-0">
                <Clock className="w-5 h-5 text-indigo-600" />
                <h3 className="font-bold text-slate-800 text-sm">Free/Busy Availability</h3>
              </div>
              <div className="flex-1 overflow-y-auto p-4 flex flex-col gap-2.5">
                {freeBusySlots.length === 0 ? (
                  <div className="text-center py-12 text-xs text-slate-400 font-medium">
                    No active slots defined on the calendar.
                  </div>
                ) : (
                  freeBusySlots.map((slot, index) => (
                    <div
                      key={index}
                      className="bg-emerald-50/50 border border-emerald-200 rounded-lg p-2.5 flex flex-col gap-1.5"
                    >
                      <div className="flex items-center gap-1.5">
                        <span className="w-2 h-2 rounded-full bg-emerald-500"></span>
                        <span className="text-xs font-bold text-emerald-800">Available Slot</span>
                      </div>
                      <div className="text-[11px] text-slate-600 font-medium flex flex-col">
                        <span>Start: {new Date(slot.startTime).toLocaleString('en-AU', { timeZone: 'Australia/Hobart', dateStyle: 'short', timeStyle: 'short' })}</span>
                        <span>End: {new Date(slot.endTime).toLocaleString('en-AU', { timeZone: 'Australia/Hobart', dateStyle: 'short', timeStyle: 'short' })}</span>
                      </div>
                    </div>
                  ))
                )}
              </div>
            </div>
          </div>
        ) : !selectedThread ? (
          <div className="flex-1 flex flex-col justify-center items-center text-slate-400 p-8 text-center">
            <Phone className="w-16 h-16 mb-4 text-slate-300 stroke-[1.5]" />
            <h2 className="text-xl font-semibold text-slate-600 mb-1">No conversation selected</h2>
            <p className="text-sm max-w-xs">Select a thread from the sidebar list to begin triage, internal notes, and replies.</p>
          </div>
        ) : (
          <>
            {/* Header */}
            <div className="bg-white border-b border-slate-200 p-3 sm:p-4 flex flex-wrap justify-between items-center gap-3 shadow-2xs shrink-0">
              <div className="flex items-center gap-2">
                {/* Mobile Back Button */}
                <button
                  onClick={() => setSelectedThreadId(null)}
                  className="p-1.5 rounded-full hover:bg-slate-100 text-slate-500 hover:text-slate-700 md:hidden cursor-pointer shrink-0 transition-colors"
                >
                  <ArrowLeft className="w-5.5 h-5.5" />
                </button>
                <div className="flex flex-col gap-0.5 sm:gap-1">
                  <div className="flex items-center gap-1.5 sm:gap-2">
                    <h2 className="text-sm sm:text-lg font-bold text-slate-800 tracking-tight">{selectedThread.customerPhone}</h2>
                    <span className="rounded-full border border-indigo-200 bg-indigo-50 px-2 py-0.5 text-[9px] font-black uppercase tracking-wide text-indigo-700">
                      SMS
                    </span>
                    <span className={`text-[9px] sm:text-xs px-2 py-0.5 rounded-full font-bold shadow-2xs ${getStatusBadgeClass(selectedThread.state)}`}>
                      {selectedThread.state}
                    </span>
                  </div>
                  <div className="flex items-center gap-1.5 sm:gap-3 text-[10px] sm:text-xs text-slate-500 flex-wrap font-semibold">
                    <span className="flex items-center gap-1 text-slate-500">
                      <User className="w-3.5 h-3.5 text-slate-400" />
                      Assigned: {selectedThread.assignedAgent ? selectedThread.assignedAgent.name : 'Unassigned'}
                    </span>
                    <span className="hidden sm:inline opacity-40">•</span>
                    <span className="flex items-center gap-1 text-slate-400">
                      <Clock className="w-3.5 h-3.5 text-slate-300" />
                      SLA: {new Date(selectedThread.sla.dueAt).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
                    </span>
                  </div>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-1.5 sm:gap-2 w-full sm:w-auto justify-end sm:justify-start">
                <nav className="flex items-center gap-1" aria-label="Message review navigation">
                  <button
                    type="button"
                    onClick={() => navigateToThreadIndex(navigation.previousIndex)}
                    disabled={navigation.previousIndex === null}
                    aria-label="Previous message"
                    className="inline-flex items-center gap-1 rounded border border-slate-300 bg-white px-2 py-1.5 text-[10px] font-bold text-slate-700 hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-40 sm:text-xs"
                  >
                    <ChevronLeft className="h-3.5 w-3.5" /> Previous
                  </button>
                  <span className="sr-only" aria-live="polite">
                    {navigation.position === null
                      ? `${navigation.total} messages available in the current list`
                      : `Message ${navigation.position} of ${navigation.total}`}
                  </span>
                  <button
                    type="button"
                    onClick={() => navigateToThreadIndex(navigation.nextIndex)}
                    disabled={navigation.nextIndex === null}
                    aria-label="Next message"
                    className="inline-flex items-center gap-1 rounded border border-slate-300 bg-white px-2 py-1.5 text-[10px] font-bold text-slate-700 hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-40 sm:text-xs"
                  >
                    Next <ChevronRight className="h-3.5 w-3.5" />
                  </button>
                </nav>

                {selectedThread.state === 'needs-review' && (
                  <button
                    type="button"
                    onClick={handleClearReviewFlags}
                    disabled={clearingReviewFlags}
                    aria-label="Clear all flags from this message"
                    className="inline-flex items-center gap-1 rounded border border-rose-200 bg-rose-50 px-2.5 py-1.5 text-[10px] font-bold text-rose-700 hover:bg-rose-100 disabled:cursor-not-allowed disabled:opacity-50 sm:text-xs"
                  >
                    <FlagOff className="h-3.5 w-3.5" />
                    {clearingReviewFlags ? 'Clearing…' : 'Clear all flags'}
                  </button>
                )}

                {/* Mobile Notes Button */}
                <button
                  onClick={() => setShowNotesMobile(true)}
                  className="flex items-center gap-1 bg-slate-100 hover:bg-slate-200 text-slate-700 text-[10px] sm:text-xs px-2.5 py-1.5 rounded font-bold border border-slate-200 lg:hidden cursor-pointer transition-colors mr-auto sm:mr-0"
                >
                  <FileText className="w-3.5 h-3.5 text-slate-500" />
                  <span>Notes ({selectedThread.notes.length})</span>
                </button>

                {/* SLA Badge */}
                <div className={`text-[10px] sm:text-xs px-2 py-1.5 rounded font-bold flex items-center gap-1 ${getSlaBadgeClass(selectedThread.sla.status)}`}>
                  {selectedThread.sla.status === 'breached' && <AlertCircle className="w-3.5 h-3.5 text-white animate-pulse" />}
                  {selectedThread.sla.status === 'breaching' && <AlertTriangle className="w-3.5 h-3.5 text-white" />}
                  {selectedThread.sla.status === 'ok' && <CheckCircle2 className="w-3.5 h-3.5 text-white" />}
                  SLA: {selectedThread.sla.status.toUpperCase()}
                </div>

                {/* Quick actions container */}
                <div className="flex gap-1">
                  {selectedThread.state !== 'taken-over' && (
                    <button
                      onClick={handleTakeOver}
                      className="bg-indigo-600 hover:bg-indigo-700 text-white text-[10px] sm:text-xs px-2.5 py-1.5 rounded font-semibold shadow-2xs transition-colors cursor-pointer"
                    >
                      Take Over
                    </button>
                  )}

                  {selectedThread.state !== 'resolved' && (
                    <>
                      <button
                        onClick={handleEscalate}
                        className="bg-amber-500 hover:bg-amber-600 text-white text-[10px] sm:text-xs px-2.5 py-1.5 rounded font-semibold shadow-2xs transition-colors cursor-pointer"
                      >
                        Escalate
                      </button>
                      <button
                        onClick={handleResolve}
                        className="bg-emerald-600 hover:bg-emerald-700 text-white text-[10px] sm:text-xs px-2.5 py-1.5 rounded font-semibold shadow-2xs transition-colors cursor-pointer"
                      >
                        Resolve
                      </button>
                    </>
                  )}
                  <button
                    type="button"
                    data-testid="delete-thread-button"
                    onClick={() => setConfirmDeleteThreadOpen(true)}
                    disabled={deletingThread}
                    className="inline-flex items-center gap-1 bg-rose-600 hover:bg-rose-700 text-white text-[10px] sm:text-xs px-2.5 py-1.5 rounded font-semibold shadow-2xs transition-colors cursor-pointer disabled:opacity-50"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                    <span>Delete Thread</span>
                  </button>
                </div>
              </div>
            </div>

            {/* Split Content Area */}
            <div className="flex-1 flex overflow-hidden relative">
              {/* Conversation Area */}
              <div className="flex-1 flex flex-col p-3 sm:p-4 overflow-hidden gap-3 sm:gap-4">
                {messageError && (
                  <div role="alert" className="flex items-center justify-between gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-bold text-rose-800 shrink-0">
                    <span>{messageError}</span>
                    <button type="button" onClick={() => setMessageError(null)} className="text-rose-500 hover:text-rose-800 cursor-pointer">
                      <X className="w-4 h-4" />
                    </button>
                  </div>
                )}
                {/* Assistant UI Thread */}
                {loadingDetail ? (
                  <div className="flex-1 flex items-center justify-center text-slate-400 font-semibold">
                    Loading messages...
                  </div>
                ) : (
                  <CustomThreadWrapper
                    messages={selectedThread.messages}
                    events={selectedThread.events}
                    onSendReply={handleSendReply}
                    isSendDisabled={!isReplyEnabled || sendingReply}
                    onApproveDraft={handleApproveDraft}
                    onDiscardDraft={handleDiscardDraft}
                    onEditDraft={handleEditDraft}
                    onDeleteMessage={handleDeleteMessage}
                    deletingMessageId={deletingMessageId}
                  />
                )}

                {pendingInformationRequest && (
                  <section className="shrink-0 -mx-3 border-y border-red-800 bg-white sm:-mx-4">
                    <button
                      type="button"
                      onClick={() => setInformationRequestOpen(open => !open)}
                      aria-expanded={informationRequestOpen}
                      aria-controls="dashboard-information-request"
                      className="relative flex min-h-12 w-full items-center justify-center bg-red-700 px-12 py-3 text-center text-sm font-black uppercase tracking-wide text-white transition-colors hover:bg-red-800 focus:outline-none focus-visible:ring-2 focus-visible:ring-red-300 focus-visible:ring-inset"
                    >
                      <span>Information Request</span>
                      <ChevronDown className={`absolute right-4 h-5 w-5 transition-transform ${informationRequestOpen ? 'rotate-180' : ''}`} aria-hidden="true" />
                    </button>
                    {informationRequestOpen && (
                      <div id="dashboard-information-request" className="border-t border-red-200 px-3 py-3 sm:px-4">
                        <p className="text-xs font-semibold text-slate-800">
                          Tori needs: {String(pendingInformationRequest.meta?.reason || 'More business information to answer this message safely.')}
                        </p>
                        <p className="mt-1 text-[10px] text-slate-500">Nothing has been sent. Supply the missing facts and Tori will format them, save reusable knowledge, and reply.</p>
                        <div className="mt-2 flex flex-col gap-2 sm:flex-row">
                          <textarea
                            value={requestedInformation}
                            onChange={(event) => setRequestedInformation(event.target.value)}
                            rows={2}
                            maxLength={6000}
                            placeholder="Type the information Tori needs..."
                            className="min-h-[52px] flex-1 resize-none rounded-lg border border-slate-300 bg-slate-50 p-2 text-xs outline-none focus:ring-2 focus:ring-red-500"
                          />
                          <button
                            type="button"
                            onClick={handleInformationRequest}
                            disabled={!requestedInformation.trim() || submittingInformation || dismissingInformationRequest}
                            className="rounded-lg bg-red-700 px-4 py-2 text-xs font-bold text-white hover:bg-red-800 disabled:bg-slate-300"
                          >
                            {submittingInformation ? 'Preparing...' : 'Save Knowledge & Send'}
                          </button>
                          <button
                            type="button"
                            onClick={dismissInformationRequestPanel}
                            disabled={submittingInformation || dismissingInformationRequest}
                            className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-xs font-bold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                          >
                            {dismissingInformationRequest ? 'Removing…' : 'Remove request'}
                          </button>
                        </div>
                      </div>
                    )}
                  </section>
                )}

                {informationNotice && (
                  <div
                    role="status"
                    aria-live="polite"
                    data-testid="dashboard-information-notice"
                    className="shrink-0 flex items-center justify-between gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs font-semibold text-emerald-800"
                  >
                    <span>{informationNotice}</span>
                    <button
                      type="button"
                      onClick={() => setInformationNotice('')}
                      className="rounded px-1.5 py-0.5 text-[10px] font-bold text-emerald-700 hover:bg-emerald-100"
                    >
                      Dismiss
                    </button>
                  </div>
                )}

                {/* Custom Human Reply Composer */}
                <div className="bg-white p-3 border border-slate-200 rounded-lg shadow-2xs flex flex-col gap-2 shrink-0">
                  <div className="flex justify-between items-center text-[10px] sm:text-xs text-slate-500 border-b border-slate-100 pb-1.5 font-semibold">
                    <span className="font-bold text-slate-700">Agent SMS Composer</span>
                    <span>
                      {isReplyEnabled
                        ? `Sending as Agent ${CURRENT_AGENT_ID}`
                        : 'Takeover thread or escalate to compose'}
                    </span>
                  </div>
                  {selectedPhotoPreviewUrl && (
                    <div className="flex items-center gap-2 rounded-md border border-slate-200 bg-slate-50 px-2.5 py-1.5">
                      <img
                        src={selectedPhotoPreviewUrl}
                        alt="Selected MMS preview"
                        className="h-10 w-10 rounded object-cover"
                      />
                      <span className="min-w-0 flex-1 truncate text-xs font-medium text-slate-700">
                        {selectedPhoto?.name || 'Photo attachment'}
                      </span>
                      <button
                        type="button"
                        onClick={clearSelectedPhoto}
                        disabled={sendingReply}
                        aria-label="Remove attached photo"
                        className="rounded p-1 text-slate-500 hover:bg-slate-200 hover:text-slate-700 disabled:opacity-50 cursor-pointer"
                      >
                        <X className="w-4 h-4" />
                      </button>
                    </div>
                  )}
                  <div className="flex gap-2">
                    <label
                      htmlFor="triage-mms-input"
                      data-testid="triage-mms-attach-btn"
                      aria-label="Attach photo"
                      title="Attach photo"
                      className={`flex items-center justify-center px-2.5 rounded-md border border-slate-300 bg-slate-50 text-slate-600 hover:bg-slate-100 cursor-pointer transition-colors ${!isReplyEnabled || sendingReply ? 'pointer-events-none opacity-50' : ''}`}
                    >
                      <ImagePlus className="w-4 h-4" />
                      <input
                        id="triage-mms-input"
                        type="file"
                        accept="image/jpeg,image/png,image/webp"
                        className="sr-only"
                        disabled={!isReplyEnabled || sendingReply}
                        onChange={handlePhotoSelect}
                      />
                    </label>
                    <textarea
                      value={replyText}
                      onChange={(e) => setReplyText(e.target.value)}
                      disabled={!isReplyEnabled || sendingReply}
                      placeholder={
                        isReplyEnabled
                          ? 'Type your SMS reply here...'
                          : 'SMS composition is disabled. Please Take Over this conversation.'
                      }
                      className="flex-1 min-h-[40px] max-h-[120px] p-2 text-xs sm:text-sm border border-slate-300 rounded-md focus:outline-none focus:ring-2 focus:ring-indigo-500 disabled:bg-slate-50 disabled:text-slate-400 resize-none font-medium text-slate-800"
                    />
                    <button
                      onClick={() => handleSendReply(replyText)}
                      disabled={!isReplyEnabled || (!replyText.trim() && !selectedPhoto) || sendingReply}
                      className="bg-indigo-600 hover:bg-indigo-700 text-white text-xs sm:text-sm px-3.5 sm:px-4 rounded-md font-semibold flex items-center gap-1.5 transition-colors disabled:bg-slate-300 disabled:cursor-not-allowed cursor-pointer"
                    >
                      <Send className="w-3.5 sm:w-4 sm:h-4 h-3.5" />
                      <span>{sendingReply ? 'Sending...' : 'Send'}</span>
                    </button>
                  </div>
                </div>
              </div>

              {/* Notes Panel (Inline desktop version) */}
              <div className="w-80 border-l border-slate-200 bg-slate-50 hidden lg:flex flex-col overflow-hidden">
                <div className="p-3 border-b border-slate-200 bg-white flex items-center gap-1.5 shrink-0">
                  <FileText className="w-4 h-4 text-slate-600" />
                  <span className="font-bold text-sm text-slate-700">Internal Notes</span>
                </div>
                <NotesPanelContent
                  notes={selectedThread.notes}
                  noteText={noteText}
                  setNoteText={setNoteText}
                  onSaveNote={handleAddNote}
                />
              </div>

              {/* Mobile Notes Drawer Backdrop */}
              {showNotesMobile && (
                <div className="fixed inset-0 bg-slate-900/50 backdrop-blur-xs z-50 flex justify-end lg:hidden">
                  {/* Drawer Content */}
                  <div className="w-80 max-w-[85%] bg-white h-full shadow-2xl flex flex-col animate-slide-left">
                    {/* Drawer Header */}
                    <div className="p-4 border-b border-slate-200 flex justify-between items-center bg-slate-50 shrink-0">
                      <div className="flex items-center gap-2">
                        <FileText className="w-4 h-4 text-slate-700" />
                        <span className="font-bold text-sm text-slate-800">Internal Notes</span>
                      </div>
                      <button
                        onClick={() => setShowNotesMobile(false)}
                        className="p-1 rounded hover:bg-slate-200 text-slate-500 hover:text-slate-700 cursor-pointer transition-colors"
                      >
                        <X className="w-5 h-5" />
                      </button>
                    </div>

                    <NotesPanelContent
                      notes={selectedThread.notes}
                      noteText={noteText}
                      setNoteText={setNoteText}
                      onSaveNote={handleAddNote}
                    />
                  </div>
                </div>
              )}
            </div>
          </>
        )}
      </div>

      {confirmDeleteThreadOpen && selectedThread && (
        <div
          className="fixed inset-0 bg-slate-950/60 backdrop-blur-xs flex items-center justify-center p-4 z-50"
          role="dialog"
          aria-modal="true"
          aria-labelledby="delete-thread-title"
          onClick={() => { if (!deletingThread) setConfirmDeleteThreadOpen(false); }}
        >
          <div
            className="bg-white rounded-2xl border border-slate-150 p-6 shadow-2xl max-w-sm w-full flex flex-col gap-4"
            onClick={e => e.stopPropagation()}
          >
            <div className="flex items-center gap-3">
              <div className="w-10 h-10 rounded-full bg-rose-50 flex items-center justify-center text-rose-600">
                <Trash2 className="w-5.5 h-5.5" />
              </div>
              <h3 id="delete-thread-title" className="text-base font-bold text-slate-800">Delete this entire conversation?</h3>
            </div>
            <p className="text-xs text-slate-500 font-semibold leading-relaxed">
              This will permanently delete the conversation with {selectedThread.customerPhone} and all of its messages. This cannot be undone.
            </p>
            <div className="flex justify-end gap-2.5 mt-2">
              <button
                type="button"
                disabled={deletingThread}
                onClick={() => setConfirmDeleteThreadOpen(false)}
                className="px-4 py-2 rounded-xl border border-slate-200 text-xs font-bold text-slate-600 hover:bg-slate-50 transition-colors cursor-pointer bg-white disabled:opacity-50"
              >
                Cancel
              </button>
              <button
                type="button"
                data-testid="confirm-delete-thread-button"
                disabled={deletingThread}
                onClick={() => void handleConfirmDeleteThread()}
                className="px-4 py-2 rounded-xl bg-rose-600 hover:bg-rose-700 text-white text-xs font-bold transition-colors cursor-pointer disabled:opacity-50"
              >
                {deletingThread ? 'Deleting…' : 'Delete Thread'}
              </button>
            </div>
          </div>
        </div>
      )}

      {deleteConfirmBookingId !== null && (
        <div className="fixed inset-0 bg-slate-950/60 backdrop-blur-xs flex items-center justify-center p-4 z-50 animate-fadeIn" style={{ animation: 'stepFadeIn 0.2s ease both' }}>
          <div className="bg-white rounded-2xl border border-slate-150 p-6 shadow-2xl max-w-sm w-full flex flex-col gap-4">
            <div className="flex items-center gap-3">
              <div className="w-10 h-10 rounded-full bg-rose-50 flex items-center justify-center text-rose-600">
                <Trash2 className="w-5.5 h-5.5" />
              </div>
              <h3 className="text-base font-bold text-slate-800">Cancel Appointment?</h3>
            </div>
            <p className="text-xs text-slate-500 font-semibold leading-relaxed">
              Are you sure you want to cancel and delete this booking? This action is permanent and will reopen this slot on the calendar.
            </p>
            <div className="flex justify-end gap-2.5 mt-2">
              <button
                type="button"
                onClick={() => setDeleteConfirmBookingId(null)}
                className="px-4 py-2 rounded-xl border border-slate-200 text-xs font-bold text-slate-500 hover:bg-slate-50 active:bg-slate-100 transition-colors cursor-pointer bg-white"
              >
                No, Keep
              </button>
              <button
                type="button"
                onClick={() => {
                  const id = deleteConfirmBookingId;
                  setDeleteConfirmBookingId(null);
                  confirmDeleteBooking(id);
                }}
                className="px-4 py-2 rounded-xl bg-[#7a0b2e] hover:bg-[#5c0822] text-white text-xs font-bold transition-colors cursor-pointer"
              >
                Yes, Cancel Booking
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

