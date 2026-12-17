import { ChangeEvent, FormEvent, PointerEvent as ReactPointerEvent, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertCircle,
  BellRing,
  CheckCircle2,
  Clock3,
  DoorOpen,
  Image as ImageIcon,
  Loader2,
  MapPin,
  MessageCircle,
  Mic,
  MicOff,
  PhoneCall,
  PhoneIncoming,
  PhoneOff,
  RefreshCw,
  Send,
  Volume2,
  VolumeX,
  X,
  XCircle,
} from 'lucide-react';
import {
  acknowledgeArrivalSession,
  acknowledgeBookingEndWarning,
  ArrivalQuickReplyItem,
  ArrivalSession,
  closeArrivalSession,
  computeArrivalWindow,
  deleteArrivalQuickReplyImage,
  formatArrivalExpiryLabel,
  getAdminArrivalSession,
  getArrivalAssetUrl,
  getUserAppConfig,
  listArrivalSessions,
  parseBookingSummaryParts,
  redactPhoneText,
  sendAdminArrivalMessage,
  updateArrivalQuickReplies,
  uploadArrivalQuickReplyImage,
} from './api';
import { getArrivalStatusBadges } from './arrivalStatusBadges';
import {
  dismissArrivalPushNotification,
  isSessionDeferredNow,
  stopBookingEndRingtone,
  stopIncomingAlarm,
} from './incomingMessageAlarm';
import PwaControls from './PwaControls';
import { getUserNativeBridge, useArrivalVoiceCall } from './useArrivalVoiceCall';

const BUSINESS_TIME_ZONE = 'Australia/Hobart';
const LONG_PRESS_MS = 500;

const DEFAULT_ARRIVAL_QUICK_REPLIES: ArrivalQuickReplyItem[] = [
  { slot: 0, label: '5min', message: "I'll be about 5 minutes, thank you for waiting." },
  { slot: 1, label: '10min', message: "I'll be about 10 minutes, thank you for waiting." },
  { slot: 2, label: '15min', message: "I'll be about 15 minutes, thank you for waiting." },
  { slot: 3, label: "I'm ready", message: "I'm ready for you now! Please come in." },
  { slot: 4, label: 'Door', message: 'Please head to the entrance door now — I am letting you in.' },
  { slot: 5, label: 'Call me', message: 'Please tap the Call button on your arrival page to speak with me.' },
];

const QUICK_REPLY_COLOR_CLASSES: Record<number, string> = {
  0: 'border-amber-600/20 bg-amber-500 text-white hover:bg-amber-600',
  1: 'border-orange-600/20 bg-orange-500 text-white hover:bg-orange-600',
  2: 'border-rose-600/20 bg-rose-500 text-white hover:bg-rose-600',
  3: 'border-emerald-700/20 bg-emerald-600 text-white hover:bg-emerald-700',
  4: 'border-sky-700/20 bg-sky-600 text-white hover:bg-sky-700',
  5: 'border-indigo-700/20 bg-indigo-600 text-white hover:bg-indigo-700',
};

function normalizeQuickReplies(items?: ArrivalQuickReplyItem[]): ArrivalQuickReplyItem[] {
  const bySlot = new Map<number, ArrivalQuickReplyItem>();
  if (Array.isArray(items)) {
    for (const item of items) {
      if (item && typeof item.slot === 'number' && item.slot >= 0 && item.slot < 6) {
        const imageUrl = typeof item.imageUrl === 'string' ? item.imageUrl.trim() : '';
        bySlot.set(item.slot, {
          slot: item.slot,
          label: String(item.label || '').trim() || DEFAULT_ARRIVAL_QUICK_REPLIES[item.slot].label,
          message: String(item.message || '').trim() || DEFAULT_ARRIVAL_QUICK_REPLIES[item.slot].message,
          ...(imageUrl ? { imageUrl } : {}),
        });
      }
    }
  }
  return DEFAULT_ARRIVAL_QUICK_REPLIES.map(fallback => bySlot.get(fallback.slot) ?? fallback);
}

function formatBusinessDateTime(value: string | null | undefined): string {
  if (!value) return '';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleString('en-AU', {
    timeZone: BUSINESS_TIME_ZONE,
    day: 'numeric',
    month: 'short',
    hour: 'numeric',
    minute: '2-digit',
    hour12: true,
  });
}

function formatBusinessClock(value: string | null | undefined): string {
  if (!value) return '';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleTimeString('en-AU', {
    timeZone: BUSINESS_TIME_ZONE,
    hour: 'numeric',
    minute: '2-digit',
    hour12: true,
  });
}

function readDeepLinkParams(): { sessionId: string | null; callId: string | null } {
  if (typeof window === 'undefined') return { sessionId: null, callId: null };
  const params = new URLSearchParams(window.location.search);
  return {
    sessionId: params.get('session'),
    callId: params.get('call'),
  };
}

function getHobartDateISO(value: string | Date | null | undefined): string {
  const d = value instanceof Date ? value : value ? new Date(value) : null;
  if (!d || Number.isNaN(d.getTime())) return '';
  return new Intl.DateTimeFormat('en-CA', {
    timeZone: BUSINESS_TIME_ZONE,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(d);
}

function getSessionHobartDateISO(item: ArrivalSession): string {
  return getHobartDateISO(item.booking?.startTime || item.activatedAt || item.lastActivityAt);
}

export interface ArrivalProviderViewProps {
  role?: 'admin' | 'user';
  selectedDateStr?: string;
  hideHeader?: boolean;
  refreshKey?: number;
  onSyncDate?: (dateStr: string) => void;
}

export default function ArrivalProviderView({
  role = 'admin',
  selectedDateStr,
  hideHeader = false,
  refreshKey,
  onSyncDate,
}: ArrivalProviderViewProps) {
  const isUser = role === 'user';
  const [sessions, setSessions] = useState<ArrivalSession[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(() => readDeepLinkParams().sessionId);
  const [deepLinkCallId, setDeepLinkCallId] = useState<string | null>(() => readDeepLinkParams().callId);
  const [selected, setSelected] = useState<ArrivalSession | null>(null);
  const [text, setText] = useState('');
  const [sending, setSending] = useState(false);
  const [acknowledging, setAcknowledging] = useState(false);
  const [acknowledgingEndWarning, setAcknowledgingEndWarning] = useState(false);
  const [error, setError] = useState('');

  const [beforeMins, setBeforeMins] = useState(30);
  const [afterMins, setAfterMins] = useState(30);
  const [voiceCallEnabled, setVoiceCallEnabled] = useState(true);
  const [allowCallBeforeCheckin, setAllowCallBeforeCheckin] = useState(true);
  const [iceServers, setIceServers] = useState<RTCIceServer[]>([]);
  const [forceRelay, setForceRelay] = useState(false);
  const [nowMs, setNowMs] = useState(() => Date.now());

  const [quickReplies, setQuickReplies] = useState<ArrivalQuickReplyItem[]>(DEFAULT_ARRIVAL_QUICK_REPLIES);
  const [editingSlot, setEditingSlot] = useState<number | null>(null);
  const [draftLabel, setDraftLabel] = useState('');
  const [draftMessage, setDraftMessage] = useState('');
  const [draftImageUrl, setDraftImageUrl] = useState('');
  const [savingQuickReply, setSavingQuickReply] = useState(false);
  const [uploadingQuickReplyImage, setUploadingQuickReplyImage] = useState(false);
  const [quickReplyError, setQuickReplyError] = useState('');
  const pressTimerRef = useRef<number | null>(null);
  const longPressedSlotRef = useRef<number | null>(null);
  const pointerStartRef = useRef<{ x: number; y: number } | null>(null);
  const userClearedSelectionRef = useRef(false);
  const selectedIdRef = useRef<string | null>(selectedId);
  const syncedDeepLinkRef = useRef<string | null>(null);
  const prevSelectedDateStrRef = useRef<string | undefined>(selectedDateStr);
  const prevRefreshKeyRef = useRef<number | undefined>(refreshKey);
  const selectedDateStrRef = useRef<string | undefined>(selectedDateStr);
  selectedDateStrRef.current = selectedDateStr;

  useEffect(() => {
    selectedIdRef.current = selectedId;
  }, [selectedId]);

  useEffect(() => {
    const tick = window.setInterval(() => setNowMs(Date.now()), 15_000);
    return () => window.clearInterval(tick);
  }, []);

  const loadUserConfig = useCallback(async () => {
    try {
      const cfg = await getUserAppConfig();
      setBeforeMins(Number(cfg.arrivalWindowBeforeMinutes ?? 30));
      setAfterMins(Number(cfg.arrivalWindowAfterMinutes ?? 30));
      setVoiceCallEnabled(cfg.voiceCallEnabled !== false);
      setAllowCallBeforeCheckin(cfg.allowCallBeforeCheckin !== false);
      if (Array.isArray(cfg.webrtcIceServers)) {
        setIceServers(cfg.webrtcIceServers);
      }
      setForceRelay(Boolean(cfg.webrtcForceRelay));
      if (Array.isArray(cfg.arrivalQuickReplies)) {
        setQuickReplies(normalizeQuickReplies(cfg.arrivalQuickReplies));
      }
    } catch {
      // Safe defaults stay active if runtime config is unreachable.
    }
  }, []);

  useEffect(() => {
    void loadUserConfig();
  }, [loadUserConfig]);

  useEffect(() => {
    const syncFromUrl = () => {
      const next = readDeepLinkParams();
      if (next.sessionId) {
        userClearedSelectionRef.current = false;
        setSelectedId(next.sessionId);
      }
      setDeepLinkCallId(next.callId);
    };
    window.addEventListener('popstate', syncFromUrl);
    return () => window.removeEventListener('popstate', syncFromUrl);
  }, []);

  const refresh = useCallback(async () => {
    try {
      const next = await listArrivalSessions();
      setSessions(next);
      if (!selectedDateStrRef.current) {
        setSelectedId(current => {
          if (current) return current;
          if (userClearedSelectionRef.current) return null;
          return next.find(item => item.status === 'active' && !item.acknowledgedAt)?.id || null;
        });
      }
      const currentSelectedId = selectedIdRef.current;
      if (currentSelectedId) {
        const matched = next.find(item => item.id === currentSelectedId);
        if (matched) {
          setSelected(prev => {
            if (!prev || prev.id !== matched.id) return prev;
            return {
              ...prev,
              ...matched,
              messages: matched.messages ?? prev.messages,
            };
          });
        }
      }
    } catch {
      setError('Could not refresh arrival chats.');
    }
  }, []);

  const refreshSelected = useCallback(async () => {
    const targetId = selectedId;
    if (!targetId) {
      setSelected(null);
      return;
    }
    try {
      const detail = await getAdminArrivalSession(targetId);
      if (selectedIdRef.current !== targetId) return;
      setSelected(detail);
    } catch {
      if (selectedIdRef.current === targetId) {
        setError('Could not load that arrival session.');
      }
    }
  }, [selectedId]);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') void refresh();
    }, 6000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  useEffect(() => {
    void refreshSelected();
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') void refreshSelected();
    }, 2500);
    return () => window.clearInterval(timer);
  }, [refreshSelected]);

  useEffect(() => {
    const onNativeSse = (event: Event) => {
      void refresh();
      void refreshSelected();
      const detail = (event as CustomEvent<{ event?: string; type?: string }> | undefined)?.detail;
      const evtType = detail?.event || detail?.type;
      if (evtType === 'config_updated') {
        void loadUserConfig();
      }
    };
    window.addEventListener('user-native-sse', onNativeSse);
    window.addEventListener('employee-native-sse', onNativeSse);
    return () => {
      window.removeEventListener('user-native-sse', onNativeSse);
      window.removeEventListener('employee-native-sse', onNativeSse);
    };
  }, [loadUserConfig, refresh, refreshSelected]);

  useEffect(() => {
    if (refreshKey !== undefined && refreshKey !== prevRefreshKeyRef.current) {
      prevRefreshKeyRef.current = refreshKey;
      void refresh();
      void refreshSelected();
    }
  }, [refreshKey, refresh, refreshSelected]);

  const todayHobartISO = useMemo(() => getHobartDateISO(new Date(nowMs)), [nowMs]);

  // If deep-linked via /arrivals?session=<id> with a different date, sync the shared date picker once
  useEffect(() => {
    if (!selectedDateStr || !onSyncDate || !selectedId) return;
    const deepLinkedId = readDeepLinkParams().sessionId;
    if (!deepLinkedId || deepLinkedId !== selectedId) return;
    if (syncedDeepLinkRef.current === selectedId) return;
    const match =
      sessions.find(item => item.id === selectedId) ||
      (selected?.id === selectedId ? selected : null);
    if (!match) return;
    syncedDeepLinkRef.current = selectedId;
    const sessionDate = getSessionHobartDateISO(match);
    if (sessionDate && sessionDate !== selectedDateStr) {
      onSyncDate(sessionDate);
    }
  }, [selectedDateStr, onSyncDate, selectedId, sessions, selected]);

  // When the user changes the shared date picker, drop selection from a different day so quiet days show a clean empty state
  useEffect(() => {
    if (selectedDateStr === prevSelectedDateStrRef.current) return;
    prevSelectedDateStrRef.current = selectedDateStr;
    if (!selectedDateStr) return;
    const currentId = selectedIdRef.current;
    if (!currentId) return;
    const deepLinkedId = readDeepLinkParams().sessionId;
    if (deepLinkedId === currentId) {
      const match =
        sessions.find(item => item.id === currentId) ||
        (selected?.id === currentId ? selected : null);
      if (!match || getSessionHobartDateISO(match) === selectedDateStr) {
        return;
      }
    }
    const match =
      sessions.find(item => item.id === currentId) ||
      (selected?.id === currentId ? selected : null);
    if (match && getSessionHobartDateISO(match) !== selectedDateStr) {
      userClearedSelectionRef.current = false;
      setSelectedId(null);
      setSelected(null);
      window.history.replaceState(null, '', '/arrivals');
    }
  }, [selectedDateStr, sessions, selected]);

  const filteredSessions = useMemo(() => {
    if (!selectedDateStr) return sessions;
    return sessions.filter(item => {
      const sessionDate = getSessionHobartDateISO(item);
      if (sessionDate === selectedDateStr) return true;
      if (selectedDateStr === todayHobartISO && item.status === 'active' && !item.acknowledgedAt) {
        return true;
      }
      if (selectedId && item.id === selectedId) return true;
      return false;
    });
  }, [sessions, selectedDateStr, todayHobartISO, selectedId]);

  // Scope auto-selection to the date-filtered list when selectedDateStr is active
  useEffect(() => {
    if (!selectedDateStr) return;
    if (selectedId || userClearedSelectionRef.current) return;
    const autoCandidate = filteredSessions.find(
      item => item.status === 'active' && !item.acknowledgedAt,
    );
    if (autoCandidate) {
      setSelectedId(autoCandidate.id);
    }
  }, [selectedDateStr, selectedId, filteredSessions]);

  const activeCount = useMemo(
    () => filteredSessions.filter(item => item.status === 'active' && !item.acknowledgedAt).length,
    [filteredSessions],
  );

  const selectedWindow = useMemo(() => {
    if (!selected) {
      return { windowState: 'closed' as const, windowOpensAt: null, windowClosesAt: null };
    }
    const computed = computeArrivalWindow({
      startTime: selected.booking.startTime,
      beforeMinutes: beforeMins,
      afterMinutes: afterMins,
      nowMs,
      bookingStatus: selected.booking.status,
      sessionStatus: selected.status,
    });
    return {
      windowState: selected.windowState ?? computed.windowState,
      windowOpensAt: selected.windowOpensAt ?? computed.windowOpensAt,
      windowClosesAt: selected.windowClosesAt ?? computed.windowClosesAt,
    };
  }, [afterMins, beforeMins, nowMs, selected]);

  const canMessageSelected = Boolean(
    selected
      && (selected.status === 'invited' || selected.status === 'active')
      && (selected.canMessage ?? (selectedWindow.windowState === 'open')),
  );

  const canSendQuickReply = Boolean(selected && canMessageSelected && selected.status === 'active');

  const [voiceCallActive, setVoiceCallActive] = useState(false);

  const canCallSelected = Boolean(
    selected
      && voiceCallEnabled
      && (selected.status === 'invited' || selected.status === 'active')
      && selectedWindow.windowState === 'open'
      && (selected.canVoiceCall ?? (selected.status === 'active' || allowCallBeforeCheckin)),
  );

  const voiceCall = useArrivalVoiceCall({
    role: 'provider',
    sessionId: selected?.id ?? null,
    enabled: Boolean(
      (canCallSelected || voiceCallActive)
        && selected
        && (selected.status === 'invited' || selected.status === 'active')
        && selectedWindow.windowState === 'open'
        && voiceCallEnabled,
    ),
    iceServers: selected?.webrtcIceServers?.length ? selected.webrtcIceServers : iceServers,
    forceRelay: selected?.webrtcForceRelay ?? forceRelay,
  });

  useEffect(() => {
    setVoiceCallActive(voiceCall.phase !== 'idle');
  }, [voiceCall.phase]);

  const prevSelectedFollowupRef = useRef<{ id: string | null; active: boolean }>({ id: null, active: false });

  useEffect(() => {
    const currentId = selected?.id ?? null;
    const isFollowupActive = Boolean(selected?.followupAlertActive);
    const prev = prevSelectedFollowupRef.current;
    if (prev.id === currentId && prev.active && !isFollowupActive) {
      stopIncomingAlarm();
    }
    prevSelectedFollowupRef.current = { id: currentId, active: isFollowupActive };
  }, [selected?.id, selected?.followupAlertActive]);

  const handleAcknowledge = async () => {
    if (!selected || acknowledging) return;
    setAcknowledging(true);
    setError('');
    try {
      await acknowledgeArrivalSession(selected.id);
      stopIncomingAlarm();
      void dismissArrivalPushNotification(selected.id);
      await Promise.all([refresh(), refreshSelected()]);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not acknowledge arrival.');
    } finally {
      setAcknowledging(false);
    }
  };

  const handleAcknowledgeEndWarning = async () => {
    if (!selected || acknowledgingEndWarning) return;
    setAcknowledgingEndWarning(true);
    setError('');
    try {
      await acknowledgeBookingEndWarning(selected.id);
      stopBookingEndRingtone();
      await Promise.all([refresh(), refreshSelected()]);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not acknowledge booking end warning.');
    } finally {
      setAcknowledgingEndWarning(false);
    }
  };

  const send = async (event: FormEvent) => {
    event.preventDefault();
    const message = text.trim();
    if (!selected || !message || sending || acknowledging) return;
    setSending(true);
    setError('');
    try {
      await sendAdminArrivalMessage(selected.id, message);
      setText('');
      stopIncomingAlarm();
      void dismissArrivalPushNotification(selected.id);
      await Promise.all([refresh(), refreshSelected()]);
    } catch (err) {
      // Fail-closed: surface 502 SMS gateway failures clearly and preserve unsent text
      setError(err instanceof Error ? err.message : 'Message failed to send.');
    } finally {
      setSending(false);
    }
  };

  const sendQuickReply = async (preset: ArrivalQuickReplyItem) => {
    if (!selected || sending || acknowledging) return;
    setSending(true);
    setError('');
    try {
      const result = await sendAdminArrivalMessage(selected.id, preset.message, { quickReplySlot: preset.slot });
      if (preset.slot === 3) {
        getUserNativeBridge()?.refreshVoiceTrigger?.(result?.voiceGuardUntil ?? null);
      }
      stopIncomingAlarm();
      void dismissArrivalPushNotification(selected.id);
      await Promise.all([refresh(), refreshSelected()]);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Message failed to send.');
    } finally {
      setSending(false);
    }
  };

  const openQuickReplyEditor = (slot: number) => {
    const item = quickReplies.find(entry => entry.slot === slot) ?? DEFAULT_ARRIVAL_QUICK_REPLIES[slot];
    setEditingSlot(slot);
    setDraftLabel(item.label);
    setDraftMessage(item.message);
    setDraftImageUrl(item.imageUrl || '');
    setQuickReplyError('');
  };

  const clearPressTimer = () => {
    if (pressTimerRef.current !== null) window.clearTimeout(pressTimerRef.current);
    pressTimerRef.current = null;
    pointerStartRef.current = null;
  };

  useEffect(() => () => clearPressTimer(), []);

  const startLongPress = (event: ReactPointerEvent<HTMLButtonElement>, slot: number) => {
    if (event.pointerType === 'mouse' && event.button !== 0) return;
    clearPressTimer();
    longPressedSlotRef.current = null;
    pointerStartRef.current = { x: event.clientX, y: event.clientY };
    pressTimerRef.current = window.setTimeout(() => {
      longPressedSlotRef.current = slot;
      pointerStartRef.current = null;
      openQuickReplyEditor(slot);
      if ('vibrate' in navigator) navigator.vibrate?.(20);
    }, LONG_PRESS_MS);
  };

  const handlePointerMove = (event: ReactPointerEvent<HTMLButtonElement>) => {
    if (!pointerStartRef.current) return;
    const dx = event.clientX - pointerStartRef.current.x;
    const dy = event.clientY - pointerStartRef.current.y;
    if (Math.hypot(dx, dy) > 10) {
      clearPressTimer();
    }
  };

  const handleQuickReplyClick = (preset: ArrivalQuickReplyItem) => {
    if (longPressedSlotRef.current === preset.slot) {
      longPressedSlotRef.current = null;
      return;
    }
    if (canSendQuickReply) {
      void sendQuickReply(preset);
    } else {
      openQuickReplyEditor(preset.slot);
    }
  };

  const saveQuickReply = async (event: FormEvent) => {
    event.preventDefault();
    if (editingSlot === null || savingQuickReply || uploadingQuickReplyImage) return;
    const label = draftLabel.trim();
    const message = draftMessage.trim();
    if (!label || !message) {
      setQuickReplyError('Both button text and message are required.');
      return;
    }
    setSavingQuickReply(true);
    setQuickReplyError('');
    try {
      const nextItems = quickReplies.map(item => (
        item.slot === editingSlot
          ? { slot: item.slot, label, message, ...(draftImageUrl ? { imageUrl: draftImageUrl } : {}) }
          : item
      ));
      const updated = await updateArrivalQuickReplies(nextItems);
      setQuickReplies(normalizeQuickReplies(updated));
      setEditingSlot(null);
    } catch (err) {
      setQuickReplyError(err instanceof Error ? err.message : 'Could not save quick reply.');
    } finally {
      setSavingQuickReply(false);
    }
  };

  const handleQuickReplyImageUpload = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file || editingSlot === null || uploadingQuickReplyImage || savingQuickReply) return;
    setUploadingQuickReplyImage(true);
    setQuickReplyError('');
    try {
      const bytes = await file.arrayBuffer();
      const safeName = file.name?.trim() ? file.name : 'upload.jpg';
      const materializedFile = new File([bytes], safeName, { type: file.type || 'image/jpeg' });
      const res = await uploadArrivalQuickReplyImage(editingSlot, materializedFile);
      if (Array.isArray(res?.arrivalQuickReplies)) {
        const normalized = normalizeQuickReplies(res.arrivalQuickReplies);
        setQuickReplies(normalized);
        const updatedSlot = normalized.find(item => item.slot === editingSlot);
        setDraftImageUrl(updatedSlot?.imageUrl || res?.imageUrl || '');
      } else {
        const nextImageUrl = typeof res?.imageUrl === 'string' ? res.imageUrl.trim() : '';
        setQuickReplies(prev => prev.map(item => (
          item.slot === editingSlot
            ? { slot: item.slot, label: item.label, message: item.message, ...(nextImageUrl ? { imageUrl: nextImageUrl } : {}) }
            : item
        )));
        setDraftImageUrl(nextImageUrl);
      }
    } catch (err) {
      setQuickReplyError(err instanceof Error ? err.message : 'Could not upload quick-reply image.');
    } finally {
      setUploadingQuickReplyImage(false);
      event.target.value = '';
    }
  };

  const handleQuickReplyImageDelete = async () => {
    if (editingSlot === null || uploadingQuickReplyImage || savingQuickReply) return;
    setUploadingQuickReplyImage(true);
    setQuickReplyError('');
    try {
      const res = await deleteArrivalQuickReplyImage(editingSlot);
      if (Array.isArray(res?.arrivalQuickReplies)) {
        const normalized = normalizeQuickReplies(res.arrivalQuickReplies);
        setQuickReplies(normalized);
        const updatedSlot = normalized.find(item => item.slot === editingSlot);
        setDraftImageUrl(updatedSlot?.imageUrl || '');
      } else {
        setQuickReplies(prev => prev.map(item => (
          item.slot === editingSlot
            ? { slot: item.slot, label: item.label, message: item.message }
            : item
        )));
        setDraftImageUrl('');
      }
    } catch (err) {
      setQuickReplyError(err instanceof Error ? err.message : 'Could not remove quick-reply image.');
    } finally {
      setUploadingQuickReplyImage(false);
    }
  };

  const close = async () => {
    if (!selected || !window.confirm('Close this customer arrival session?')) return;
    setError('');
    try {
      await closeArrivalSession(selected.id);
      await Promise.all([refresh(), refreshSelected()]);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not close arrival session.');
    }
  };

  const selectSession = (id: string | null) => {
    userClearedSelectionRef.current = (id === null);
    setSelectedId(id);
    setDeepLinkCallId(null);
    if (id) {
      window.history.replaceState(null, '', `/arrivals?session=${encodeURIComponent(id)}`);
    } else {
      window.history.replaceState(null, '', '/arrivals');
    }
  };

  return (
    <div className={`flex min-h-0 w-full max-w-full min-w-0 flex-1 flex-col overflow-x-hidden bg-[#faf9f6] text-slate-800 ${hideHeader ? 'p-0' : 'px-0 pt-2 pb-0 sm:p-5'}`}>
      {/* Persistent audio element unlocked synchronously on Call / Answer tap */}
      <audio ref={voiceCall.remoteAudioRef} playsInline autoPlay className="hidden" />

      {!hideHeader && (
      <header className="mx-2 mb-3 flex shrink-0 flex-col items-stretch justify-between gap-3 rounded-2xl border border-slate-200 bg-white p-3 shadow-sm sm:mx-0 sm:mb-4 sm:flex-row sm:items-center sm:p-4">
        <div className="flex items-center gap-3">
          <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-emerald-50 text-emerald-600">
            <DoorOpen className="h-6 w-6" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-lg font-black">Customer arrivals</h1>
              <button
                type="button"
                onClick={() => {
                  void refresh();
                  void refreshSelected();
                }}
                aria-label="Refresh"
                title="Refresh"
                data-testid="arrival-refresh-button"
                className="inline-flex h-7 w-7 items-center justify-center rounded-full border border-slate-200 bg-white text-slate-700 shadow-sm transition hover:bg-slate-50 active:scale-95"
              >
                <RefreshCw className="h-3.5 w-3.5" />
              </button>
            </div>
            <p className="text-xs font-semibold text-slate-500">{activeCount} waiting now</p>
          </div>
        </div>
        {!isUser && (
          <div className="flex flex-wrap items-center justify-end gap-2">
            <PwaControls onError={setError} />
          </div>
        )}
      </header>
      )}

      {error && (
        <div role="alert" className="mb-3 flex items-center justify-between gap-2 rounded-xl border border-rose-200 bg-rose-50 p-3 text-xs font-bold text-rose-700">
          <div className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{isUser ? redactPhoneText(error) : error}</span>
          </div>
          <button type="button" onClick={() => setError('')} className="text-rose-500 hover:text-rose-800">Dismiss</button>
        </div>
      )}

      <div className="grid min-h-0 w-full max-w-full min-w-0 flex-1 grid-cols-1 overflow-hidden rounded-none border-x-0 border-b-0 border-t border-slate-200 bg-white shadow-sm sm:rounded-2xl sm:border md:grid-cols-[320px_minmax(0,1fr)]">
        <aside className={`${selected ? 'hidden md:block' : 'block'} min-w-0 overflow-y-auto border-r border-slate-200`}>
          {filteredSessions.length === 0 && (
            <div className="p-10 text-center text-sm text-slate-400">
              <MapPin className="mx-auto mb-3 h-9 w-9 text-slate-200" />
              {selectedDateStr ? (
                <>No arrival sessions for this day.<br />Pick another date or open a booking from Bookings.</>
              ) : (
                <>No arrival sessions yet.<br />Open an active booking from Bookings.</>
              )}
            </div>
          )}
          {filteredSessions.map(item => {
            const parts = parseBookingSummaryParts(
              item.booking.summary,
              item.booking.clientName,
              item.booking.serviceName,
            );
            const titleText = isUser
              ? `${parts.clientName} · ${parts.serviceName}`
              : item.booking.summary;
            const isDeferred = item.status === 'active' && !item.acknowledgedAt && isSessionDeferredNow(item, nowMs);
            const { arrivedBadge, lifecycleBadge } = getArrivalStatusBadges({
              status: item.status,
              activatedAt: item.activatedAt,
              confirmedArrived: item.confirmedArrived,
              acknowledgedAt: item.acknowledgedAt,
              isDeferred,
            });
            const waitedMinutes =
              item.status === 'active' && !item.acknowledgedAt && item.activatedAt
                ? Math.floor((nowMs - Date.parse(item.activatedAt)) / 60_000)
                : 0;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => selectSession(item.id)}
                className={`w-full border-b border-slate-100 p-4 text-left hover:bg-slate-50 ${
                  selectedId === item.id ? 'bg-indigo-50' : ''
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate text-sm font-black">{titleText}</span>
                  <div className="flex shrink-0 items-center gap-1">
                    {arrivedBadge && (
                      <span
                        data-testid="arrival-item-arrived-badge"
                        className={`rounded-full px-2 py-0.5 text-[10px] font-black ${arrivedBadge.className}`}
                      >
                        {arrivedBadge.label}
                      </span>
                    )}
                    {lifecycleBadge && (
                      <span
                        data-testid="arrival-item-lifecycle-badge"
                        className={`rounded-full px-2 py-0.5 text-[10px] font-black ${lifecycleBadge.className}`}
                      >
                        {lifecycleBadge.label}
                      </span>
                    )}
                  </div>
                </div>
                {Number.isFinite(waitedMinutes) && waitedMinutes >= 1 && (
                  <p className="mt-1 text-[11px] font-bold text-amber-700">
                    Waiting {waitedMinutes} min
                  </p>
                )}
                <p className="mt-1 truncate text-xs text-slate-500">
                  {isUser
                    ? formatBusinessDateTime(item.booking.startTime) || 'Scheduled appointment'
                    : `${item.booking.customerPhone || 'No phone'} · ${formatBusinessDateTime(item.booking.startTime)}`}
                </p>
                <p className="mt-1 text-[11px] text-slate-400">
                  Updated {formatBusinessDateTime(item.lastActivityAt)}
                </p>
              </button>
            );
          })}
        </aside>

        <section className={`${selected ? 'flex' : 'hidden md:flex'} min-h-0 w-full max-w-full min-w-0 flex-col overflow-hidden`}>
          {!selected ? (
            <div className="m-auto text-center text-sm text-slate-400">
              <MessageCircle className="mx-auto mb-3 h-10 w-10 text-slate-200" />
              Select an arrival session
            </div>
          ) : (() => {
            const parts = parseBookingSummaryParts(
              selected.booking.summary,
              selected.booking.clientName,
              selected.booking.serviceName,
            );
            const opensLabel = formatBusinessClock(selectedWindow.windowOpensAt);
            const startMs = selected.booking.startTime ? Date.parse(selected.booking.startTime) : Number.NaN;
            const endMs = selected.booking.endTime ? Date.parse(selected.booking.endTime) : Number.NaN;
            const durationMinutes =
              typeof selected.booking.durationMinutes === 'number' && selected.booking.durationMinutes > 0
                ? selected.booking.durationMinutes
                : Number.isFinite(startMs) && Number.isFinite(endMs) && endMs > startMs
                  ? Math.round((endMs - startMs) / 60_000)
                  : null;
            const metaParts = [
              formatBusinessDateTime(selected.booking.startTime),
              selected.booking.amount !== null && selected.booking.amount !== undefined
                ? `$${selected.booking.amount}`
                : '',
              durationMinutes !== null ? `${durationMinutes}m` : '',
            ].filter(Boolean);
            const needsAck = Boolean(selected.activatedAt && !selected.acknowledgedAt && selected.status === 'active');
            const selectedIsDeferred = needsAck && isSessionDeferredNow(selected, nowMs);
            const selectedBadges = getArrivalStatusBadges({
              status: selected.status,
              activatedAt: selected.activatedAt,
              confirmedArrived: selected.confirmedArrived,
              acknowledgedAt: selected.acknowledgedAt,
              isDeferred: selectedIsDeferred,
            });
            const selectedWaitedMinutes =
              needsAck && selected.activatedAt
                ? Math.floor((nowMs - Date.parse(selected.activatedAt)) / 60_000)
                : 0;
            const expiryLabel = formatArrivalExpiryLabel(selected, nowMs);

            return (
              <>
                <div className="flex shrink-0 min-w-0 flex-col gap-2 border-b border-slate-200 px-3 py-2.5 sm:px-4 sm:py-3">
                  <div className="flex min-w-0 items-start justify-between gap-2">
                    <div className="min-w-0 flex-1">
                      <button
                        type="button"
                        onClick={() => {
                          setSelected(null);
                          selectSession(null);
                        }}
                        className="mb-0.5 text-xs font-bold text-indigo-600 md:hidden"
                      >
                        ← All arrivals
                      </button>
                      <h2 className="truncate text-base font-black text-slate-900">
                        {`${parts.clientName} · ${parts.serviceName}`}
                      </h2>
                      {metaParts.length > 0 && (
                        <p className="mt-0.5 truncate text-xs font-semibold text-slate-600">
                          {metaParts.join(' · ')}
                        </p>
                      )}
                      {(selectedBadges.arrivedBadge || selectedBadges.lifecycleBadge || (Number.isFinite(selectedWaitedMinutes) && selectedWaitedMinutes >= 1)) && (
                        <div className="mt-1 flex flex-wrap items-center gap-1.5">
                          {selectedBadges.arrivedBadge && (
                            <span
                              data-testid="arrival-session-arrived-badge"
                              className={`inline-flex items-center rounded-full px-2 py-0.5 text-[10px] font-black ${selectedBadges.arrivedBadge.className}`}
                            >
                              {selectedBadges.arrivedBadge.label}
                            </span>
                          )}
                          {selectedIsDeferred ? (
                            <span
                              data-testid="arrival-session-deferred-badge"
                              className="inline-flex items-center rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-[10px] font-black text-amber-800"
                            >
                              WAITING (IN-ROOM DEFERRED)
                            </span>
                          ) : selectedBadges.lifecycleBadge && (
                            <span
                              data-testid="arrival-session-lifecycle-badge"
                              className={`inline-flex items-center rounded-full px-2 py-0.5 text-[10px] font-black ${selectedBadges.lifecycleBadge.className}`}
                            >
                              {selectedBadges.lifecycleBadge.label}
                            </span>
                          )}
                          {Number.isFinite(selectedWaitedMinutes) && selectedWaitedMinutes >= 1 && (
                            <span
                              data-testid="arrival-session-waited-badge"
                              className="inline-flex items-center rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-bold text-amber-800"
                            >
                              Waiting {selectedWaitedMinutes} min
                            </span>
                          )}
                        </div>
                      )}
                    </div>
                    <div className="flex shrink-0 flex-wrap items-center justify-end gap-2">
                      {expiryLabel && (
                        <span
                          data-testid="arrival-session-expiry-badge"
                          className={`inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[11px] font-bold ${
                            selected.roomDetailsSentAt
                              ? 'bg-sky-100 text-sky-800'
                              : 'border border-amber-200 bg-amber-50 text-amber-800'
                          }`}
                        >
                          <Clock3 className="h-3 w-3" />
                          {expiryLabel}
                        </span>
                      )}
                      {selected.bookingEndAlarmActive && (
                        <button
                          type="button"
                          data-testid="arrival-ack-end-warning-button"
                          disabled={acknowledgingEndWarning}
                          onClick={() => void handleAcknowledgeEndWarning()}
                          className="flex items-center gap-1.5 rounded-xl bg-rose-600 px-3 py-1.5 text-xs font-black text-white shadow-sm hover:bg-rose-700 disabled:opacity-50"
                        >
                          <BellRing className="h-4 w-4" />
                          {acknowledgingEndWarning ? 'Acknowledging…' : 'OK — End Warning'}
                        </button>
                      )}
                      {needsAck && !canMessageSelected && (
                        <button
                          type="button"
                          disabled={acknowledging}
                          onClick={() => void handleAcknowledge()}
                          className="flex items-center gap-1.5 rounded-xl bg-emerald-600 px-3 py-1.5 text-xs font-black text-white shadow-sm hover:bg-emerald-700 disabled:opacity-50"
                        >
                          <CheckCircle2 className="h-4 w-4" />
                          {acknowledging ? 'Acknowledging…' : 'Acknowledge Arrival'}
                        </button>
                      )}
                      {(selected.status === 'active' || selected.status === 'invited') && (
                        <button
                          type="button"
                          onClick={() => void close()}
                          className="flex items-center gap-1.5 rounded-xl border border-slate-200 px-2.5 py-1.5 text-xs font-bold text-slate-600 hover:bg-slate-50"
                        >
                          <XCircle className="h-4 w-4" /> Close
                        </button>
                      )}
                    </div>
                  </div>

                  {/* WebRTC Anonymized Voice Call Bar */}
                  {((voiceCallEnabled && selectedWindow.windowState === 'open' && (selected.status === 'invited' || selected.status === 'active')) || voiceCall.phase !== 'idle') && (
                    <div
                      className={`rounded-2xl border p-3 ${
                        voiceCall.phase === 'incoming' || (deepLinkCallId && voiceCall.activeCall?.id === deepLinkCallId)
                          ? 'border-emerald-400 bg-emerald-50'
                          : voiceCall.phase === 'connected'
                            ? 'border-teal-300 bg-teal-50'
                            : 'border-slate-200 bg-slate-50'
                      }`}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <PhoneCall className={`h-4 w-4 ${voiceCall.phase === 'connected' ? 'text-teal-700' : 'text-indigo-600'}`} />
                          <div>
                            <p className="text-xs font-black text-slate-900">{voiceCall.statusLabel}</p>
                            <p className="text-[11px] text-slate-500">
                              {!canCallSelected
                                ? 'Available after client checks in'
                                : 'Audio-only browser call — phone numbers stay private'}
                            </p>
                          </div>
                        </div>

                        <div className="flex flex-wrap items-center gap-2">
                          {(voiceCall.phase === 'idle' || voiceCall.phase === 'ended' || voiceCall.phase === 'failed') && (
                            <button
                              type="button"
                              disabled={!canCallSelected}
                              onClick={() => void voiceCall.startCall()}
                              className={`inline-flex items-center gap-1.5 rounded-xl bg-teal-600 px-3.5 py-2 text-xs font-black text-white ${
                                canCallSelected ? 'hover:bg-teal-700' : 'cursor-not-allowed opacity-50'
                              }`}
                            >
                              <PhoneCall className="h-4 w-4" /> Call Client
                            </button>
                          )}

                          {voiceCall.phase === 'incoming' && (
                            <>
                              <button
                                type="button"
                                onClick={() => void voiceCall.answerCall()}
                                className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-3.5 py-2 text-xs font-black text-white hover:bg-emerald-700"
                              >
                                <PhoneIncoming className="h-4 w-4" /> Answer
                              </button>
                              <button
                                type="button"
                                onClick={() => void voiceCall.declineCall()}
                                className="inline-flex items-center gap-1.5 rounded-xl bg-rose-600 px-3.5 py-2 text-xs font-black text-white hover:bg-rose-700"
                              >
                                <PhoneOff className="h-4 w-4" /> Decline
                              </button>
                            </>
                          )}

                          {(voiceCall.phase === 'starting' || voiceCall.phase === 'ringing' || voiceCall.phase === 'connecting' || voiceCall.phase === 'connected') && (
                            <>
                              <button
                                type="button"
                                onClick={voiceCall.toggleMute}
                                className={`inline-flex items-center gap-1 rounded-xl border px-3 py-2 text-xs font-bold ${
                                  voiceCall.isMuted
                                    ? 'border-amber-300 bg-amber-100 text-amber-900'
                                    : 'border-slate-300 bg-white text-slate-700'
                                }`}
                              >
                                {voiceCall.isMuted ? <MicOff className="h-4 w-4" /> : <Mic className="h-4 w-4" />}
                                {voiceCall.isMuted ? 'Muted' : 'Mute'}
                              </button>
                              <button
                                type="button"
                                onClick={voiceCall.toggleSpeaker}
                                className={`inline-flex items-center gap-1 rounded-xl border px-3 py-2 text-xs font-bold ${
                                  voiceCall.speakerEnabled
                                    ? 'border-indigo-300 bg-indigo-100 text-indigo-900'
                                    : 'border-slate-300 bg-white text-slate-700'
                                }`}
                              >
                                {voiceCall.speakerEnabled ? <Volume2 className="h-4 w-4" /> : <VolumeX className="h-4 w-4" />}
                                {voiceCall.speakerEnabled ? 'Speaker' : 'Earpiece'}
                              </button>
                              <button
                                type="button"
                                onClick={() => void voiceCall.hangUp()}
                                className="inline-flex items-center gap-1.5 rounded-xl bg-rose-600 px-3.5 py-2 text-xs font-black text-white hover:bg-rose-700"
                              >
                                <PhoneOff className="h-4 w-4" /> Hang Up
                              </button>
                            </>
                          )}
                        </div>
                      </div>

                      {voiceCall.error && (
                        <div role="alert" className="mt-2 flex items-center justify-between gap-2 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-bold text-rose-700">
                          <span>{isUser ? redactPhoneText(voiceCall.error) : voiceCall.error}</span>
                          <button type="button" onClick={voiceCall.clearError} className="text-rose-500 hover:text-rose-800">
                            Dismiss
                          </button>
                        </div>
                      )}
                    </div>
                  )}
                </div>

                {/* Chat Transcript */}
                <div className="min-h-0 min-w-0 flex-1 space-y-3 overflow-y-auto bg-slate-50 p-4">
                  {selected.activatedAt && !(selected.messages || []).some(m => m.sender === 'system') && (
                    <div className="mx-auto max-w-[90%] rounded-full border border-slate-200 bg-slate-100 px-3 py-1 text-center text-[11px] font-semibold text-slate-600">
                      Customer arrived · {formatBusinessDateTime(selected.activatedAt)}
                    </div>
                  )}
                  {(selected.messages || []).map(message => (
                    message.sender === 'system' ? (
                      <div
                        key={message.id}
                        className="mx-auto max-w-[90%] rounded-full border border-slate-200 bg-slate-100 px-3 py-1 text-center text-[11px] font-semibold text-slate-600"
                      >
                        {`${isUser ? redactPhoneText(message.text) : message.text} · ${formatBusinessDateTime(message.createdAt)}`}
                      </div>
                    ) : (
                      <div
                        key={message.id}
                        className={`flex flex-col ${message.sender === 'provider' ? 'items-end' : 'items-start'}`}
                      >
                        <div
                          className={`max-w-[82%] rounded-2xl px-4 py-3 text-sm shadow-sm ${
                            message.sender === 'provider'
                              ? 'rounded-br-md bg-indigo-600 text-white'
                              : 'rounded-bl-md bg-white text-slate-800'
                          }`}
                        >
                          {Boolean(message.imageUrl?.trim()) && (
                            <img
                              src={getArrivalAssetUrl(message.imageUrl)}
                              alt="Arrival attachment"
                              className="mb-2 w-full max-w-[240px] rounded-xl object-cover"
                            />
                          )}
                          {isUser ? redactPhoneText(message.text) : message.text}
                        </div>
                        <span className="mt-1 px-1 text-[10px] font-medium text-slate-400">
                          {formatBusinessDateTime(message.createdAt)}
                        </span>
                      </div>
                    )
                  ))}
                  {(!selected.messages || selected.messages.length === 0) && !selected.activatedAt && (
                    <p className="py-8 text-center text-xs font-semibold text-slate-400">
                      No messages yet for this arrival window. Replies send via real SMS and appear on the client arrival page.
                    </p>
                  )}
                </div>

                {canMessageSelected ? (
                  <div className="min-w-0 shrink-0 border-t border-slate-200 bg-white">
                    <form onSubmit={send} className="flex min-w-0 gap-2 px-2 py-1.5 sm:p-3">
                      <input
                        autoFocus
                        value={text}
                        onChange={event => setText(event.target.value)}
                        maxLength={2000}
                        placeholder="Wait time or entry instructions (delivered via SMS & chat)…"
                        className="min-w-0 flex-1 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-sm outline-none focus:border-indigo-400 sm:px-4 sm:py-3"
                      />
                      <button
                        type="submit"
                        disabled={!text.trim() || sending || acknowledging}
                        className="flex h-9 shrink-0 items-center justify-center gap-2 rounded-xl bg-indigo-600 px-4 font-bold text-white disabled:bg-slate-300 sm:h-11"
                      >
                        {sending ? <Loader2 className="h-5 w-5 animate-spin" /> : <Send className="h-5 w-5" />}
                        <span>Send</span>
                      </button>
                    </form>
                  </div>
                ) : (
                  <div className="shrink-0 border-t p-4 text-center text-xs font-bold text-slate-400">
                    {selectedWindow.windowState === 'too_early'
                      ? `Two-way arrival messaging opens at ${opensLabel || 'the arrival window'}.`
                      : selectedWindow.windowState === 'open' && selected.status === 'invited'
                        ? 'Chat and calling unlock after the client checks in.'
                        : 'This arrival window is closed.'}
                  </div>
                )}
              </>
            );
          })()}
        </section>
      </div>

      <div className="min-w-0 shrink-0 border-t border-slate-200 bg-slate-50/70 p-0.5 pt-0.5 sm:mt-3 sm:rounded-2xl sm:border sm:shadow-sm">
        {!canSendQuickReply && (
          <div
            data-testid="arrival-quick-replies-edit-hint"
            className="px-1.5 py-0.5 text-center text-[10px] font-medium text-slate-500"
          >
            Quick Replies — tap any button to edit text &amp; image
          </div>
        )}
        <div className="grid min-w-0 grid-cols-3 gap-0.5">
          {quickReplies.slice(0, 6).map(preset => (
            <button
              key={preset.slot}
              type="button"
              disabled={canSendQuickReply && (sending || acknowledging)}
              onPointerDown={event => startLongPress(event, preset.slot)}
              onPointerMove={handlePointerMove}
              onPointerUp={clearPressTimer}
              onPointerCancel={clearPressTimer}
              onPointerLeave={clearPressTimer}
              onContextMenu={event => {
                event.preventDefault();
                clearPressTimer();
                longPressedSlotRef.current = preset.slot;
                openQuickReplyEditor(preset.slot);
              }}
              onClick={() => handleQuickReplyClick(preset)}
              style={{ touchAction: 'manipulation', WebkitTouchCallout: 'none', WebkitUserSelect: 'none' }}
              className={`h-7 min-h-7 min-w-0 w-full select-none rounded-md border px-1 py-0.5 text-center text-[11px] font-black shadow-sm transition active:scale-[0.97] disabled:cursor-not-allowed disabled:opacity-50 ${QUICK_REPLY_COLOR_CLASSES[preset.slot] ?? ''}`}
            >
              <span className="flex items-center justify-center gap-1 truncate">
                {preset.imageUrl && <ImageIcon className="w-3.5 h-3.5 shrink-0 opacity-80" />}
                <span className="truncate">{preset.label}</span>
              </span>
            </button>
          ))}
        </div>
      </div>

      {editingSlot !== null && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/60 p-4 backdrop-blur-xs"
          onClick={() => {
            if (!savingQuickReply && !uploadingQuickReplyImage) setEditingSlot(null);
          }}
        >
          <form
            onSubmit={saveQuickReply}
            onClick={event => event.stopPropagation()}
            className="w-full max-w-sm rounded-2xl border border-slate-200 bg-white p-5 shadow-2xl"
          >
            <div className="mb-3 flex items-center justify-between gap-2">
              <h3 className="text-sm font-black text-slate-900">Edit Quick Reply Button</h3>
              <button
                type="button"
                disabled={savingQuickReply || uploadingQuickReplyImage}
                onClick={() => setEditingSlot(null)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                aria-label="Close"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {quickReplyError && (
              <p className="mb-3 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-bold text-rose-700">
                {quickReplyError}
              </p>
            )}

            <div className="space-y-3">
              <div>
                <label className="mb-1 block text-xs font-black text-slate-700" htmlFor="arrival-quick-reply-label">
                  Button Text
                </label>
                <input
                  id="arrival-quick-reply-label"
                  type="text"
                  required
                  maxLength={20}
                  value={draftLabel}
                  onChange={event => setDraftLabel(event.target.value)}
                  className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-sm font-bold text-slate-900 outline-none focus:border-indigo-400"
                  placeholder="e.g. 5min"
                />
              </div>

              <div>
                <label className="mb-1 block text-xs font-black text-slate-700" htmlFor="arrival-quick-reply-message">
                  Message
                </label>
                <textarea
                  id="arrival-quick-reply-message"
                  required
                  rows={3}
                  maxLength={2000}
                  value={draftMessage}
                  onChange={event => setDraftMessage(event.target.value)}
                  className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-900 outline-none focus:border-indigo-400"
                  placeholder="Message sent to client via SMS & arrival chat…"
                />
              </div>

              <div>
                <span className="mb-1 block text-xs font-black text-slate-700">
                  Attachment Image (Optional)
                </span>
                <input
                  id="arrival-quick-reply-image-input"
                  type="file"
                  accept="image/jpeg,image/png,image/webp"
                  disabled={savingQuickReply || uploadingQuickReplyImage}
                  className="sr-only"
                  onChange={handleQuickReplyImageUpload}
                />
                <div className="flex items-center gap-3">
                  {draftImageUrl && (
                    <img
                      src={getArrivalAssetUrl(draftImageUrl)}
                      alt="Quick reply attachment"
                      className="w-20 h-20 aspect-square rounded-xl border border-slate-200 object-cover"
                    />
                  )}
                  <div className="flex flex-wrap items-center gap-2">
                    <label
                      htmlFor="arrival-quick-reply-image-input"
                      data-testid="quick-reply-image-upload-btn"
                      className={`inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs font-bold text-slate-700 hover:bg-slate-100 ${
                        savingQuickReply || uploadingQuickReplyImage
                          ? 'pointer-events-none opacity-50'
                          : 'cursor-pointer'
                      }`}
                    >
                      {uploadingQuickReplyImage ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <ImageIcon className="h-3.5 w-3.5" />
                      )}
                      Upload Image
                    </label>
                    {draftImageUrl && (
                      <button
                        type="button"
                        data-testid="quick-reply-image-delete-btn"
                        disabled={savingQuickReply || uploadingQuickReplyImage}
                        onClick={handleQuickReplyImageDelete}
                        className="inline-flex items-center gap-1.5 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-bold text-rose-700 hover:bg-rose-100 disabled:opacity-50"
                      >
                        Remove Image
                      </button>
                    )}
                  </div>
                </div>
              </div>
            </div>

            <div className="mt-4 flex items-center justify-end gap-2">
              <button
                type="button"
                disabled={savingQuickReply || uploadingQuickReplyImage}
                onClick={() => setEditingSlot(null)}
                className="rounded-xl border border-slate-200 px-3.5 py-2 text-xs font-bold text-slate-600 hover:bg-slate-50 disabled:opacity-50"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={savingQuickReply || uploadingQuickReplyImage || !draftLabel.trim() || !draftMessage.trim()}
                className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 px-4 py-2 text-xs font-black text-white hover:bg-indigo-700 disabled:opacity-50"
              >
                {savingQuickReply && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                Save
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
