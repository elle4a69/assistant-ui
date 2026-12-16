import { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertCircle,
  Calendar,
  CalendarClock,
  CheckCircle2,
  Clock3,
  DollarSign,
  Loader2,
  MapPin,
  Mic,
  MicOff,
  PhoneCall,
  PhoneIncoming,
  PhoneOff,
  Send,
  Volume2,
  VolumeX,
  XCircle,
} from 'lucide-react';
import {
  activateArrival,
  type ArrivalClientBookingSummary,
  type ArrivalInviteStatusResponse,
  type ArrivalRescheduleSlot,
  type ArrivalSession,
  type ArrivalWindowState,
  cancelArrivalBooking,
  computeArrivalWindow,
  getArrivalAssetUrl,
  getArrivalInviteStatus,
  getClientArrivalSession,
  getParkingImageUrl,
  getProviderAvatarUrl,
  listArrivalRescheduleSlots,
  parseBookingSummaryParts,
  rescheduleArrivalBooking,
  sendClientArrivalMessage,
} from './api';
import { unlockVoiceRingtoneAudio } from './incomingMessageAlarm';
import { useArrivalVoiceCall } from './useArrivalVoiceCall';

export const INVITE_TOKEN_STORAGE_KEY = 'arrival.inviteToken';
export const SESSION_ID_KEY = 'arrival.sessionId';
export const SESSION_TOKEN_KEY = 'arrival.clientToken';

const BUSINESS_TIME_ZONE = 'Australia/Hobart';

export function extractFragmentInvite(hash: string): string {
  const params = new URLSearchParams((hash || '').replace(/^#/, ''));
  return (params.get('invite') || '').trim();
}

export function resolveAndPersistArrivalInviteToken(
  hash: string,
  storage: Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>,
  replaceHistoryUrl?: () => void,
): string {
  const fromHash = extractFragmentInvite(hash);
  if (fromHash) {
    const previousInvite = storage.getItem(INVITE_TOKEN_STORAGE_KEY);
    if (previousInvite && previousInvite !== fromHash) {
      storage.removeItem(SESSION_ID_KEY);
      storage.removeItem(SESSION_TOKEN_KEY);
    }
    // Persist invite token BEFORE window.history.replaceState removes #invite=...
    storage.setItem(INVITE_TOKEN_STORAGE_KEY, fromHash);
    replaceHistoryUrl?.();
    return fromHash;
  }
  return (
    storage.getItem(INVITE_TOKEN_STORAGE_KEY)
    || storage.getItem(SESSION_TOKEN_KEY)
    || ''
  ).trim();
}

export function getArrivalPollingIntervalMs(
  windowState: ArrivalWindowState,
  isActive: boolean,
): number | null {
  if (isActive) return 2_000;
  if (windowState === 'open' || windowState === 'too_early') return 15_000;
  return null;
}

function buildSafeGoogleMapsUrl(rawUrl?: string, address?: string): string | null {
  const trimmedUrl = (rawUrl || '').trim();
  if (trimmedUrl) {
    try {
      const parsed = new URL(trimmedUrl);
      if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
        return parsed.toString();
      }
    } catch {
      // Fall back to address query if custom URL is malformed
    }
  }
  const trimmedAddress = (address || '').trim();
  if (trimmedAddress) {
    return `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(trimmedAddress)}`;
  }
  return null;
}

function formatHobartDateTimeRange(
  startIso: string | null | undefined,
  endIso?: string | null | undefined,
): string {
  if (!startIso) return 'Scheduled time pending';
  const start = new Date(startIso);
  if (Number.isNaN(start.getTime())) return startIso;

  const datePart = start.toLocaleDateString('en-AU', {
    timeZone: BUSINESS_TIME_ZONE,
    weekday: 'short',
    day: 'numeric',
    month: 'short',
    year: 'numeric',
  });
  const startClock = start.toLocaleTimeString('en-AU', {
    timeZone: BUSINESS_TIME_ZONE,
    hour: 'numeric',
    minute: '2-digit',
    hour12: true,
  });

  if (!endIso) return `${datePart} · ${startClock}`;
  const end = new Date(endIso);
  if (Number.isNaN(end.getTime())) return `${datePart} · ${startClock}`;

  const endClock = end.toLocaleTimeString('en-AU', {
    timeZone: BUSINESS_TIME_ZONE,
    hour: 'numeric',
    minute: '2-digit',
    hour12: true,
  });
  return `${datePart} · ${startClock} – ${endClock}`;
}

function getHobartDateKey(isoValue: string): string {
  const parsed = new Date(isoValue);
  if (Number.isNaN(parsed.getTime())) return isoValue.slice(0, 10);
  const parts = new Intl.DateTimeFormat('en-AU', {
    timeZone: BUSINESS_TIME_ZONE,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(parsed);
  const pick = (t: Intl.DateTimeFormatPartTypes) => parts.find(p => p.type === t)?.value || '';
  return `${pick('year')}-${pick('month')}-${pick('day')}`;
}

function formatHobartDateChip(dateKey: string): string {
  const [y, m, d] = dateKey.split('-').map(Number);
  if (!y || !m || !d) return dateKey;
  const utcMidday = new Date(Date.UTC(y, m - 1, d, 12, 0, 0));
  return utcMidday.toLocaleDateString('en-AU', {
    timeZone: 'UTC',
    weekday: 'short',
    day: 'numeric',
    month: 'short',
  });
}

function formatHobartSlotTime(isoValue: string): string {
  const parsed = new Date(isoValue);
  if (Number.isNaN(parsed.getTime())) return isoValue;
  return parsed.toLocaleTimeString('en-AU', {
    timeZone: BUSINESS_TIME_ZONE,
    hour: 'numeric',
    minute: '2-digit',
    hour12: true,
  });
}

export default function ArrivalClientView() {
  const [inviteToken] = useState<string>(() => {
    if (typeof window === 'undefined') return '';
    return resolveAndPersistArrivalInviteToken(
      window.location.hash,
      window.sessionStorage,
      () => window.history.replaceState(null, '', '/arrival'),
    );
  });

  const [statusData, setStatusData] = useState<ArrivalInviteStatusResponse | null>(null);
  const [session, setSession] = useState<ArrivalSession | null>(null);
  const [loadingInitial, setLoadingInitial] = useState<boolean>(Boolean(inviteToken));
  const [activating, setActivating] = useState(false);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [text, setText] = useState('');
  const [speakReplies, setSpeakReplies] = useState(false);
  const [avatarLoadFailed, setAvatarLoadFailed] = useState(false);
  const [parkingImageLoadFailed, setParkingImageLoadFailed] = useState(false);
  const [nowMs, setNowMs] = useState<number>(() => Date.now());

  // Self-service Reschedule & Cancel UI state
  const [rescheduleOpen, setRescheduleOpen] = useState(false);
  const [loadingSlots, setLoadingSlots] = useState(false);
  const [availableSlots, setAvailableSlots] = useState<ArrivalRescheduleSlot[]>([]);
  const [selectedDateKey, setSelectedDateKey] = useState<string>('');
  const [selectedSlotStart, setSelectedSlotStart] = useState<string>('');
  const [rescheduling, setRescheduling] = useState(false);
  const [rescheduleLimitOpen, setRescheduleLimitOpen] = useState(false);
  const [rescheduleSuccessModal, setRescheduleSuccessModal] = useState<{
    formattedTime: string;
    smsSent: boolean;
  } | null>(null);
  const [voiceCallActive, setVoiceCallActive] = useState(false);

  const [rescheduleWarningOpen, setRescheduleWarningOpen] = useState(false);
  const [cancelConfirmOpen, setCancelConfirmOpen] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [cancelledBookingSnapshot, setCancelledBookingSnapshot] = useState<ArrivalClientBookingSummary | null>(null);
  const [arrivalConfirmOpen, setArrivalConfirmOpen] = useState(false);
  const [tooEarlyModalOpen, setTooEarlyModalOpen] = useState(false);
  const [windowClosedModalOpen, setWindowClosedModalOpen] = useState(false);

  const seenProviderMessages = useRef(new Set<string>());
  const unlockedRefreshTriggeredRef = useRef(false);

  // Unlock Web Audio ringtone on first user gesture anywhere on the page
  useEffect(() => {
    const unlock = () => {
      unlockVoiceRingtoneAudio();
    };
    window.addEventListener('pointerdown', unlock, { once: true, passive: true });
    window.addEventListener('keydown', unlock, { once: true, passive: true });
    return () => {
      window.removeEventListener('pointerdown', unlock);
      window.removeEventListener('keydown', unlock);
    };
  }, []);

  // Tick local clock so check-in unlocks live the exact second now >= windowOpensAt
  useEffect(() => {
    const timer = window.setInterval(() => {
      setNowMs(Date.now());
    }, 1_000);
    return () => window.clearInterval(timer);
  }, []);

  const syncSessionCredentials = useCallback((nextSessionId: string | null, nextToken: string | null) => {
    if (typeof window === 'undefined') return;
    if (nextSessionId && nextToken) {
      window.sessionStorage.setItem(SESSION_ID_KEY, nextSessionId);
      window.sessionStorage.setItem(SESSION_TOKEN_KEY, nextToken);
    }
  }, []);

  const refreshStatusAndSession = useCallback(async (isInitial = false) => {
    if (!inviteToken) {
      if (isInitial) setLoadingInitial(false);
      return;
    }
    try {
      const nextStatus = await getArrivalInviteStatus(inviteToken);
      setStatusData(nextStatus);

      const resolvedSessionId = nextStatus.sessionId || nextStatus.session?.id || null;
      const resolvedClientToken = nextStatus.clientToken || inviteToken;

      if (resolvedSessionId && (nextStatus.windowState === 'open' || nextStatus.active)) {
        syncSessionCredentials(resolvedSessionId, resolvedClientToken);
        try {
          const fullSession = await getClientArrivalSession(resolvedSessionId, resolvedClientToken);
          setSession(fullSession);
        } catch {
          if (nextStatus.session) {
            setSession(nextStatus.session);
          }
        }
      } else {
        setSession(nextStatus.session ?? null);
      }
      setError('');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'This arrival link is no longer valid.');
    } finally {
      if (isInitial) setLoadingInitial(false);
    }
  }, [inviteToken, syncSessionCredentials]);

  useEffect(() => {
    void refreshStatusAndSession(true);
  }, [refreshStatusAndSession]);

  const booking: ArrivalClientBookingSummary | null = useMemo(() => {
    return cancelledBookingSnapshot ?? session?.booking ?? statusData?.booking ?? null;
  }, [cancelledBookingSnapshot, session?.booking, statusData?.booking]);

  const isBookingCancelled = useMemo(() => {
    if (cancelledBookingSnapshot) return true;
    const rawStatus = (booking?.status || '').toLowerCase();
    return rawStatus === 'cancelled' || rawStatus === 'canceled';
  }, [booking?.status, cancelledBookingSnapshot]);

  const effectiveWindow = useMemo(() => {
    if (isBookingCancelled) {
      return {
        windowState: 'closed' as ArrivalWindowState,
        windowOpensAt: null,
        windowClosesAt: null,
      };
    }
    const beforeMinutes = statusData?.arrivalWindowBeforeMinutes ?? 30;
    const afterMinutes = statusData?.arrivalWindowAfterMinutes ?? 30;
    const localCalc = computeArrivalWindow({
      startTime: booking?.startTime,
      beforeMinutes,
      afterMinutes,
      nowMs,
      bookingStatus: booking?.status,
      sessionStatus: session?.status ?? (statusData?.active ? 'active' : undefined),
    });

    if (statusData?.windowState === 'closed') {
      return {
        windowState: 'closed' as ArrivalWindowState,
        windowOpensAt: statusData.windowOpensAt ?? localCalc.windowOpensAt,
        windowClosesAt: statusData.windowClosesAt ?? localCalc.windowClosesAt,
      };
    }

    // Live auto-unlock when local clock crosses windowOpensAt
    const opensAtIso = statusData?.windowOpensAt ?? localCalc.windowOpensAt;
    const closesAtIso = statusData?.windowClosesAt ?? localCalc.windowClosesAt;
    if (statusData?.windowState === 'too_early' && opensAtIso) {
      const opensMs = Date.parse(opensAtIso);
      const closesMs = closesAtIso ? Date.parse(closesAtIso) : Infinity;
      if (Number.isFinite(opensMs) && nowMs >= opensMs && nowMs <= closesMs) {
        return {
          windowState: 'open' as ArrivalWindowState,
          windowOpensAt: opensAtIso,
          windowClosesAt: closesAtIso,
        };
      }
    }

    return {
      windowState: statusData?.windowState ?? localCalc.windowState,
      windowOpensAt: opensAtIso,
      windowClosesAt: closesAtIso,
    };
  }, [
    booking?.startTime,
    booking?.status,
    isBookingCancelled,
    nowMs,
    session?.status,
    statusData?.active,
    statusData?.arrivalWindowAfterMinutes,
    statusData?.arrivalWindowBeforeMinutes,
    statusData?.windowClosesAt,
    statusData?.windowOpensAt,
    statusData?.windowState,
  ]);

  // Immediately pull fresh session credentials when a 'too_early' link crosses into 'open'
  useEffect(() => {
    if (
      statusData?.windowState === 'too_early'
      && effectiveWindow.windowState === 'open'
      && !unlockedRefreshTriggeredRef.current
    ) {
      unlockedRefreshTriggeredRef.current = true;
      void refreshStatusAndSession(false);
    } else if (statusData?.windowState !== 'too_early') {
      unlockedRefreshTriggeredRef.current = false;
    }
  }, [effectiveWindow.windowState, refreshStatusAndSession, statusData?.windowState]);

  const isCheckedIn = Boolean(
    !isBookingCancelled
    && (statusData?.active || session?.status === 'active'),
  );

  // Adaptive visibility-gated polling (2s when open/active, 15s when too_early)
  useEffect(() => {
    if (!inviteToken || loadingInitial) return undefined;
    const intervalMs = getArrivalPollingIntervalMs(effectiveWindow.windowState, isCheckedIn);
    if (intervalMs === null) return undefined;

    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') {
        void refreshStatusAndSession(false);
      }
    }, intervalMs);

    const handleVisibilityChange = () => {
      if (document.visibilityState === 'visible') {
        void refreshStatusAndSession(false);
      }
    };
    document.addEventListener('visibilitychange', handleVisibilityChange);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', handleVisibilityChange);
    };
  }, [effectiveWindow.windowState, inviteToken, isCheckedIn, loadingInitial, refreshStatusAndSession]);

  // Optional speech synthesis for incoming provider replies
  useEffect(() => {
    if (!session?.messages) return;
    for (const message of session.messages) {
      if (message.sender === 'provider' && !seenProviderMessages.current.has(message.id)) {
        if (speakReplies && 'speechSynthesis' in window) {
          window.speechSynthesis.speak(new SpeechSynthesisUtterance(message.text));
        }
        seenProviderMessages.current.add(message.id);
      }
    }
  }, [session?.messages, speakReplies]);

  const activeSessionId = useMemo(() => {
    if (typeof window === 'undefined') return session?.id ?? statusData?.sessionId ?? null;
    return (
      session?.id
      || statusData?.sessionId
      || window.sessionStorage.getItem(SESSION_ID_KEY)
      || null
    );
  }, [session?.id, statusData?.sessionId]);

  const activeClientToken = useMemo(() => {
    if (typeof window === 'undefined') return statusData?.clientToken || inviteToken;
    return (
      statusData?.clientToken
      || window.sessionStorage.getItem(SESSION_TOKEN_KEY)
      || inviteToken
    );
  }, [inviteToken, statusData?.clientToken]);

  const canVoiceCall = Boolean(
    !isBookingCancelled
    && effectiveWindow.windowState === 'open'
    && activeSessionId
    && activeClientToken
    && isCheckedIn
    && (statusData?.canVoiceCall ?? true),
  );

  const canMessage = Boolean(
    !isBookingCancelled
    && effectiveWindow.windowState === 'open'
    && activeSessionId
    && activeClientToken
    && isCheckedIn
    && (statusData?.canMessage ?? true)
    && statusData?.arrivalChatEnabled !== false,
  );

  const alreadyRescheduled = Boolean(
    statusData?.alreadyRescheduled
    || booking?.alreadyRescheduled
    || (statusData?.rescheduleCount ?? booking?.rescheduleCount ?? 0) >= 1,
  );

  const canSelfManage = Boolean(
    !isBookingCancelled
    && !isCheckedIn
    && effectiveWindow.windowState !== 'closed'
    && (statusData?.canSelfManage ?? statusData?.canModifyBooking),
  );

  const voiceCall = useArrivalVoiceCall({
    role: 'client',
    sessionId: activeSessionId,
    clientToken: activeClientToken,
    enabled: Boolean(
      (canVoiceCall || voiceCallActive)
      && !isBookingCancelled
      && effectiveWindow.windowState === 'open'
      && activeSessionId
      && activeClientToken,
    ),
    iceServers: session?.webrtcIceServers?.length
      ? session.webrtcIceServers
      : statusData?.webrtcIceServers,
    forceRelay: session?.webrtcForceRelay ?? statusData?.webrtcForceRelay ?? false,
  });

  useEffect(() => {
    setVoiceCallActive(voiceCall.phase !== 'idle');
  }, [voiceCall.phase]);

  useEffect(() => {
    setParkingImageLoadFailed(false);
  }, [statusData?.parkingImageUrl]);

  const handleActivate = async () => {
    unlockVoiceRingtoneAudio();
    if (
      !inviteToken
      || activating
      || isBookingCancelled
      || effectiveWindow.windowState === 'too_early'
      || effectiveWindow.windowState === 'closed'
      || effectiveWindow.windowState === 'expired'
    ) {
      return;
    }
    setActivating(true);
    setError('');
    setNotice('');
    try {
      const result = await activateArrival(inviteToken);
      syncSessionCredentials(result.session.id, result.clientToken);
      setSession(result.session);
      setArrivalConfirmOpen(false);
      setRescheduleOpen(false);
      setCancelConfirmOpen(false);
      await refreshStatusAndSession(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Check-in could not be completed.');
    } finally {
      setActivating(false);
    }
  };

  const handleSendMessage = async (event: FormEvent) => {
    event.preventDefault();
    const message = text.trim();
    if (!message || !activeSessionId || !activeClientToken || sending) return;
    setSending(true);
    setError('');
    try {
      await sendClientArrivalMessage(activeSessionId, activeClientToken, message);
      setText('');
      await refreshStatusAndSession(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Message failed to send.');
    } finally {
      setSending(false);
    }
  };

  const openReschedulePicker = async () => {
    unlockVoiceRingtoneAudio();
    if (!inviteToken) return;
    if (alreadyRescheduled) {
      setCancelConfirmOpen(false);
      setRescheduleOpen(false);
      setRescheduleLimitOpen(true);
      return;
    }
    setCancelConfirmOpen(false);
    setRescheduleOpen(true);
    setLoadingSlots(true);
    setError('');
    setNotice('');
    try {
      const response = await listArrivalRescheduleSlots(inviteToken);
      setAvailableSlots(response.allSlots);
      const dates = Array.from(new Set(response.allSlots.map(s => getHobartDateKey(s.startTime))));
      setSelectedDateKey(dates[0] || '');
      setSelectedSlotStart('');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not load available reschedule times.');
    } finally {
      setLoadingSlots(false);
    }
  };

  const slotsByDate = useMemo(() => {
    const grouped = new Map<string, ArrivalRescheduleSlot[]>();
    for (const slot of availableSlots) {
      const key = getHobartDateKey(slot.startTime);
      const list = grouped.get(key) || [];
      list.push(slot);
      grouped.set(key, list);
    }
    return grouped;
  }, [availableSlots]);

  const dateKeys = useMemo(() => Array.from(slotsByDate.keys()), [slotsByDate]);
  const slotsForSelectedDate = useMemo(
    () => slotsByDate.get(selectedDateKey) || [],
    [selectedDateKey, slotsByDate],
  );

  const handleConfirmReschedule = async () => {
    if (!inviteToken || !selectedSlotStart || rescheduling) return;
    setRescheduling(true);
    setError('');
    setNotice('');
    try {
      const updated = await rescheduleArrivalBooking(inviteToken, selectedSlotStart);
      setStatusData(updated);
      setSession(updated.session ?? null);
      if (updated.sessionId && updated.clientToken) {
        syncSessionCredentials(updated.sessionId, updated.clientToken);
      }
      const formattedTime = formatHobartDateTimeRange(
        updated.booking?.startTime || selectedSlotStart,
        updated.booking?.endTime,
      );
      setRescheduleOpen(false);
      setSelectedSlotStart('');
      setNotice('Your booking time has been updated.');
      setRescheduleSuccessModal({
        formattedTime,
        smsSent: updated.smsSent !== false,
      });
    } catch (err) {
      const status = (err as { status?: number })?.status;
      const msg = err instanceof Error ? err.message : 'Could not reschedule booking.';
      if (status === 409 || /already changed/i.test(msg)) {
        setRescheduleOpen(false);
        setRescheduleLimitOpen(true);
      } else {
        setError(msg);
      }
    } finally {
      setRescheduling(false);
    }
  };

  const handleConfirmCancel = async () => {
    if (!inviteToken || cancelling) return;
    setCancelling(true);
    setError('');
    setNotice('');
    try {
      const cancelled = await cancelArrivalBooking(inviteToken);
      setCancelledBookingSnapshot(cancelled.booking ?? booking);
      setStatusData(prev => (prev ? {
        ...prev,
        active: false,
        windowState: 'closed',
        canCheckIn: false,
        canModifyBooking: false,
        canSelfManage: false,
        canMessage: false,
        canVoiceCall: false,
        booking: cancelled.booking ?? prev.booking,
      } : null));
      setCancelConfirmOpen(false);
      setRescheduleOpen(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not cancel booking.');
    } finally {
      setCancelling(false);
    }
  };

  const summaryParts = useMemo(() => {
    if (!booking) return { clientName: 'Client', serviceName: 'Appointment' };
    return parseBookingSummaryParts(booking.summary, booking.clientName, booking.serviceName);
  }, [booking]);

  if (!inviteToken) {
    return (
      <main className="flex min-h-0 flex-1 w-full items-center justify-center overflow-y-auto bg-black px-5 py-8 text-white">
        <section className="w-full max-w-md rounded-3xl border border-white/15 bg-zinc-950 p-6 text-center shadow-2xl">
          <div className="mx-auto mb-5 flex h-16 w-16 items-center justify-center rounded-2xl bg-white/10 text-white">
            <MapPin className="h-8 w-8" />
          </div>
          <h1 className="text-2xl font-black text-white">Appointment Arrival</h1>
          <p className="mt-2 text-sm leading-6 text-zinc-300">
            Open the private link sent in your booking confirmation SMS to view your appointment, manage your time, or check in when you arrive.
          </p>
        </section>
      </main>
    );
  }

  const visibleMessages = (session?.messages || []).filter(msg => msg.sender !== 'system');
  const arrivalAddress = (statusData?.arrivalAddress || '').trim();
  const arrivalParkingInstructions = (statusData?.arrivalParkingInstructions || '').trim();
  const safeMapsUrl = buildSafeGoogleMapsUrl(statusData?.arrivalGoogleMapsUrl, arrivalAddress);
  const parkingImageUrl = getParkingImageUrl(statusData?.parkingImageUrl);
  const arrivalWelcomeMessage = (statusData?.arrivalWelcomeMessage ?? '').trim();
  const beforeMinutes = statusData?.arrivalWindowBeforeMinutes ?? 30;
  const bookingTimeLabel = booking?.startTime
    ? formatHobartDateTimeRange(booking.startTime)
    : 'your scheduled time';
  const earliestCheckInLabel = effectiveWindow.windowOpensAt
    ? formatHobartSlotTime(effectiveWindow.windowOpensAt)
    : null;
  const isBeforeCheckInWindow = Boolean(
    effectiveWindow.windowOpensAt
    && Number.isFinite(Date.parse(effectiveWindow.windowOpensAt))
    && nowMs < Date.parse(effectiveWindow.windowOpensAt),
  );
  const showStage1PreArrival = Boolean(
    !loadingInitial
    && !isCheckedIn
    && !isBookingCancelled
    && (statusData || session)
    && effectiveWindow.windowState !== 'closed'
    && effectiveWindow.windowState !== 'expired',
  );
  const showWindowClosedCard = Boolean(
    !loadingInitial
    && !isCheckedIn
    && !isBookingCancelled
    && (statusData || session)
    && (effectiveWindow.windowState === 'closed' || effectiveWindow.windowState === 'expired'),
  );

  return (
    <main className="flex min-h-0 flex-1 w-full flex-col overflow-y-auto bg-black text-white">
      {/* Persistent audio element unlocked synchronously inside Call / Answer click gesture */}
      <audio ref={voiceCall.remoteAudioRef} playsInline autoPlay className="hidden" />

      {/* Top Booking Summary Header — always prominent even days before check-in opens */}
      <header className="shrink-0 bg-black border-b border-white/10 px-4 py-3 text-white shadow-md">
        <div className="mx-auto w-full max-w-2xl">
          <div className="flex items-start justify-between gap-3">
            {!avatarLoadFailed && (
              <img
                src={getProviderAvatarUrl()}
                alt="Provider"
                onError={() => setAvatarLoadFailed(true)}
                className="size-11 sm:size-12 shrink-0 rounded-full object-cover border border-white/15"
              />
            )}
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <span
                  className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11px] font-black uppercase tracking-wide ${
                    isBookingCancelled
                      ? 'bg-rose-500/20 text-rose-200 border border-rose-400/30'
                      : isCheckedIn
                        ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-400/30'
                        : effectiveWindow.windowState === 'open'
                          ? 'bg-teal-500/20 text-teal-200 border border-teal-400/30'
                          : effectiveWindow.windowState === 'too_early'
                            ? 'bg-indigo-500/20 text-indigo-200 border border-indigo-400/30'
                            : 'bg-zinc-800 text-zinc-300 border border-white/10'
                  }`}
                >
                  {isBookingCancelled
                    ? 'Cancelled'
                    : isCheckedIn
                      ? (session?.acknowledgedAt ? 'Acknowledged' : 'Checked In')
                      : effectiveWindow.windowState === 'open'
                        ? 'Check-In Open'
                        : effectiveWindow.windowState === 'too_early'
                          ? 'Upcoming Booking'
                          : 'Window Closed'}
                </span>

                {booking?.amount !== null && booking?.amount !== undefined && (
                  <span
                    data-testid="arrival-booking-price"
                    className="inline-flex items-center gap-0.5 rounded-full border border-emerald-400/30 bg-emerald-500/15 px-2.5 py-0.5 text-xs font-black text-emerald-200"
                  >
                    <DollarSign className="h-3.5 w-3.5" />
                    {booking.amount}
                  </span>
                )}
              </div>

              <h1 data-testid="arrival-booking-service" className="mt-2 truncate text-lg font-black text-white sm:text-xl">
                {booking ? summaryParts.serviceName : (loadingInitial ? 'Loading appointment…' : 'Appointment')}
              </h1>

              {booking && (
                <p data-testid="arrival-booking-datetime" className="mt-1 flex items-center gap-1.5 text-xs font-semibold text-zinc-200 sm:text-sm">
                  <Calendar className="h-4 w-4 shrink-0 text-zinc-300" />
                  <span>{formatHobartDateTimeRange(booking.startTime, booking.endTime)}</span>
                </p>
              )}
            </div>

            {effectiveWindow.windowState === 'open' && !isBookingCancelled && (
              <button
                type="button"
                onClick={() => setSpeakReplies(prev => !prev)}
                className="shrink-0 rounded-xl border border-white/15 bg-white/5 p-2.5 text-zinc-200 hover:bg-white/10"
                title="Read replies aloud"
                aria-label="Read replies aloud"
              >
                {speakReplies ? <Volume2 className="h-5 w-5" /> : <VolumeX className="h-5 w-5" />}
              </button>
            )}
          </div>
        </div>
      </header>

      <section className="mx-auto flex w-full max-w-2xl flex-1 flex-col space-y-3 px-4 pt-1.5 pb-4">
        {loadingInitial && (
          <div className="flex items-center justify-center gap-2 rounded-2xl border border-white/15 bg-zinc-950 p-6 text-sm font-bold text-zinc-300 shadow-sm">
            <Loader2 className="h-5 w-5 animate-spin text-amber-300" />
            <span>Loading your booking details…</span>
          </div>
        )}

        {notice && (
          <div role="status" className="flex items-center justify-between gap-2 rounded-2xl border border-emerald-500/30 bg-emerald-950/60 px-4 py-3 text-xs font-bold text-emerald-200">
            <div className="flex items-center gap-2">
              <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />
              <span>{notice}</span>
            </div>
            <button type="button" onClick={() => setNotice('')} className="text-emerald-300 hover:text-white">Dismiss</button>
          </div>
        )}

        {error && (
          <div role="alert" className="flex items-center justify-between gap-2 rounded-2xl border border-rose-500/30 bg-rose-950/60 px-4 py-3 text-xs font-bold text-rose-200">
            <div className="flex items-center gap-2">
              <AlertCircle className="h-4 w-4 shrink-0 text-rose-400" />
              <span>{error}</span>
            </div>
            <button type="button" onClick={() => setError('')} className="text-rose-300 hover:text-white">Dismiss</button>
          </div>
        )}

        {/* Cancelled Booking Clean Confirmation Card */}
        {!loadingInitial && isBookingCancelled && (
          <div data-testid="arrival-cancelled-card" className="rounded-3xl border border-rose-500/30 bg-zinc-950 p-6 text-center shadow-sm">
            <div className="mx-auto mb-3 flex h-14 w-14 items-center justify-center rounded-2xl bg-rose-500/15 text-rose-400">
              <XCircle className="h-8 w-8" />
            </div>
            <h2 className="text-xl font-black text-white">Booking Cancelled</h2>
            <p className="mt-2 text-sm text-zinc-300">
              Your appointment{booking ? ` for ${summaryParts.serviceName}` : ''} has been cancelled. Check-in, chat, and calling are closed for this link.
            </p>
          </div>
        )}

        {/* Stage 1: Pre-Arrival View */}
        {showStage1PreArrival && (
          <div className="flex flex-col space-y-3">
            {arrivalAddress && (
              <div
                data-testid="arrival-address-card"
                className="rounded-2xl border border-white/10 bg-black px-2.5 py-1.5 shadow-sm"
              >
                <div className="flex items-center gap-2">
                  <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-white/10 text-white">
                    <MapPin className="h-4 w-4" />
                  </div>
                  <p className="whitespace-pre-line text-sm font-bold text-white">{arrivalAddress}</p>
                </div>
              </div>
            )}

            {safeMapsUrl && (
              <a
                href={safeMapsUrl}
                target="_blank"
                rel="noopener noreferrer"
                data-testid="arrival-maps-button"
                className="flex w-full items-center justify-center gap-2 rounded-2xl border border-white/70 bg-gradient-to-b from-zinc-100 via-zinc-300 to-zinc-400 px-4 py-3.5 text-sm font-black tracking-wide text-zinc-950 shadow-[0_6px_24px_rgba(255,255,255,0.12)] transition hover:brightness-105 active:scale-[0.98]"
              >
                <MapPin className="h-4 w-4 shrink-0" />
                <span>Tap here for Google Maps navigation</span>
              </a>
            )}

            <button
              type="button"
              onClick={() => {
                unlockVoiceRingtoneAudio();
                if (effectiveWindow.windowState === 'too_early' || isBeforeCheckInWindow) {
                  setTooEarlyModalOpen(true);
                } else if (effectiveWindow.windowState === 'expired' || effectiveWindow.windowState === 'closed') {
                  setWindowClosedModalOpen(true);
                } else {
                  setArrivalConfirmOpen(true);
                }
              }}
              disabled={activating}
              data-testid="arrival-checkin-button"
              className="flex w-full items-center justify-center gap-2 whitespace-nowrap rounded-2xl border border-amber-200/80 bg-gradient-to-b from-amber-200 via-yellow-400 to-amber-500 py-3.5 px-4 text-base sm:text-xl font-black tracking-wide text-zinc-950 shadow-[0_8px_28px_rgba(245,158,11,0.28)] transition hover:brightness-105 active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-60"
            >
              {activating && <Loader2 className="h-5 w-5 animate-spin" />}
              <span>{activating ? 'Checking in…' : "Once you've arrived, tap here"}</span>
            </button>

            {/* Self-Service Reschedule & Cancel Buttons */}
            {canSelfManage && (
              <div className="space-y-3">
                <div className={`grid gap-2.5 ${!alreadyRescheduled ? 'grid-cols-2' : 'grid-cols-1'}`}>
                  {!alreadyRescheduled && (
                    <button
                      type="button"
                      onClick={() => {
                        unlockVoiceRingtoneAudio();
                        if (rescheduleOpen) {
                          setRescheduleOpen(false);
                        } else {
                          setRescheduleWarningOpen(true);
                        }
                      }}
                      data-testid="arrival-reschedule-toggle"
                      className="flex w-full items-center justify-center gap-1.5 rounded-2xl border border-white/20 bg-zinc-900 px-4 py-3 text-sm font-black text-white shadow-sm transition hover:bg-zinc-800 active:scale-[0.98]"
                    >
                      <CalendarClock className="h-4 w-4 shrink-0 text-amber-300" />
                      <span>Reschedule</span>
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => {
                      unlockVoiceRingtoneAudio();
                      setRescheduleOpen(false);
                      setCancelConfirmOpen(true);
                    }}
                    data-testid="arrival-cancel-toggle"
                    className="flex w-full items-center justify-center gap-1.5 rounded-2xl border border-rose-500/40 bg-rose-950/60 px-4 py-3 text-sm font-black text-rose-200 shadow-sm transition hover:bg-rose-900/70 active:scale-[0.98]"
                  >
                    <XCircle className="h-4 w-4 shrink-0 text-rose-400" />
                    <span>Cancel</span>
                  </button>
                </div>

                {rescheduleOpen && (
                  <div className="rounded-2xl border border-white/15 bg-zinc-950 p-4 text-left shadow-sm">
                    {loadingSlots ? (
                      <div className="flex items-center justify-center gap-2 py-6 text-xs font-bold text-zinc-300">
                        <Loader2 className="h-4 w-4 animate-spin text-amber-300" />
                        <span>Checking live availability…</span>
                      </div>
                    ) : dateKeys.length === 0 ? (
                      <p className="py-4 text-center text-xs font-semibold text-zinc-400">
                        No alternative slots are currently open online.
                      </p>
                    ) : (
                      <div className="space-y-4">
                        <div>
                          <p className="mb-2 text-[11px] font-black uppercase tracking-wider text-zinc-400">1. Choose Date</p>
                          <div className="flex gap-2 overflow-x-auto pb-1">
                            {dateKeys.map(dateKey => (
                              <button
                                key={dateKey}
                                type="button"
                                onClick={() => {
                                  setSelectedDateKey(dateKey);
                                  setSelectedSlotStart('');
                                }}
                                className={`shrink-0 rounded-xl border px-3 py-2 text-xs font-bold transition ${
                                  selectedDateKey === dateKey
                                    ? 'border-amber-300 bg-amber-400 text-zinc-950'
                                    : 'border-white/15 bg-zinc-950 text-zinc-200 hover:border-white/40'
                                }`}
                              >
                                {formatHobartDateChip(dateKey)}
                              </button>
                            ))}
                          </div>
                        </div>

                        <div>
                          <p className="mb-2 text-[11px] font-black uppercase tracking-wider text-zinc-400">2. Choose New Time</p>
                          <div className="grid grid-cols-3 gap-2 sm:grid-cols-4">
                            {slotsForSelectedDate.map(slot => (
                              <button
                                key={slot.startTime}
                                type="button"
                                onClick={() => setSelectedSlotStart(slot.startTime)}
                                className={`rounded-xl border px-2.5 py-2 text-xs font-bold transition ${
                                  selectedSlotStart === slot.startTime
                                    ? 'border-amber-300 bg-amber-400 text-zinc-950'
                                    : 'border-white/15 bg-zinc-950 text-zinc-200 hover:border-white/40'
                                }`}
                              >
                                {formatHobartSlotTime(slot.startTime)}
                              </button>
                            ))}
                          </div>
                        </div>

                        <div className="flex items-center justify-end gap-2 border-t border-white/15 pt-3">
                          <button
                            type="button"
                            onClick={() => setRescheduleOpen(false)}
                            className="rounded-xl border border-white/15 bg-zinc-900 px-3.5 py-2 text-xs font-bold text-zinc-200 hover:bg-zinc-800"
                          >
                            Cancel
                          </button>
                          <button
                            type="button"
                            disabled={!selectedSlotStart || rescheduling}
                            onClick={() => void handleConfirmReschedule()}
                            data-testid="arrival-reschedule-confirm"
                            className="inline-flex items-center gap-1.5 rounded-xl bg-white px-4 py-2 text-xs font-black text-black hover:bg-zinc-200 disabled:opacity-50"
                          >
                            {rescheduling && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                            {rescheduling ? 'Updating…' : 'Confirm New Time'}
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}

            {Boolean((parkingImageUrl && !parkingImageLoadFailed) || arrivalParkingInstructions) && (
              <div
                data-testid="arrival-parking-card"
                className="rounded-2xl border border-white/10 bg-black px-3 py-1.5"
              >
                <p className="text-xs font-black uppercase tracking-widest text-white">Parking Instructions</p>
              </div>
            )}

            {parkingImageUrl && !parkingImageLoadFailed && (
              <img
                src={parkingImageUrl}
                alt="Parking instructions"
                data-testid="arrival-parking-image"
                onError={() => setParkingImageLoadFailed(true)}
                className="w-full max-w-sm mx-auto h-auto rounded-2xl object-contain shadow-sm"
              />
            )}
          </div>
        )}

        {/* Expired / Closed Window Card */}
        {showWindowClosedCard && (
          <div data-testid="arrival-window-closed" className="rounded-3xl border border-white/15 bg-zinc-950 p-6 text-center shadow-sm">
            <div className="mx-auto mb-2 flex h-12 w-12 items-center justify-center rounded-2xl bg-white/10 text-zinc-300">
              <Clock3 className="h-6 w-6" />
            </div>
            <h2 className="text-base font-black text-white">Arrival Window Closed</h2>
            <p className="mt-1 text-xs text-zinc-300">
              Check-in, chat, and browser voice calling are no longer active for this appointment window.
            </p>
          </div>
        )}

        {/* Stage 2: Built-In Anonymized WebRTC Voice Call Bar (visible while incoming/active/ended) */}
        {!loadingInitial && !isBookingCancelled && voiceCall.phase !== 'idle' && (
          <div
            data-testid="arrival-voice-call-bar"
            className={`rounded-3xl border p-4 shadow-sm ${
              voiceCall.phase === 'incoming'
                ? 'border-emerald-400/50 bg-emerald-950/50'
                : voiceCall.phase === 'connected'
                  ? 'border-teal-400/50 bg-teal-950/50'
                  : 'border-white/15 bg-zinc-950'
            }`}
          >
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-2.5">
                <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-teal-500/15 text-teal-300">
                  <PhoneCall className="h-5 w-5" />
                </div>
                <div>
                  <p className="text-sm font-black text-white">
                    {voiceCall.phase === 'connected'
                      ? `Connected · ${voiceCall.formattedDuration}`
                      : voiceCall.statusLabel}
                  </p>
                  <p className="text-xs text-zinc-300">
                    Private browser audio call — no phone number shared
                  </p>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {voiceCall.phase === 'incoming' && (
                  <>
                    <button
                      type="button"
                      onClick={() => void voiceCall.answerCall()}
                      data-testid="arrival-call-answer"
                      className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2.5 text-xs font-black text-white hover:bg-emerald-700"
                    >
                      <PhoneIncoming className="h-4 w-4" /> Answer
                    </button>
                    <button
                      type="button"
                      onClick={() => void voiceCall.declineCall()}
                      data-testid="arrival-call-decline"
                      className="inline-flex items-center gap-1.5 rounded-xl bg-rose-600 px-4 py-2.5 text-xs font-black text-white hover:bg-rose-700"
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
                          ? 'border-amber-400/50 bg-amber-500/20 text-amber-200'
                          : 'border-white/15 bg-black text-zinc-200'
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
                          ? 'border-indigo-400/50 bg-indigo-500/20 text-indigo-200'
                          : 'border-white/15 bg-black text-zinc-200'
                      }`}
                    >
                      {voiceCall.speakerEnabled ? <Volume2 className="h-4 w-4" /> : <VolumeX className="h-4 w-4" />}
                      <span>Speaker</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => void voiceCall.hangUp()}
                      data-testid="arrival-call-hangup"
                      className="inline-flex items-center gap-1.5 rounded-xl bg-rose-600 px-3.5 py-2 text-xs font-black text-white hover:bg-rose-700"
                    >
                      <PhoneOff className="h-4 w-4" /> Hang Up
                    </button>
                  </>
                )}
              </div>
            </div>

            {voiceCall.error && (
              <div role="alert" className="mt-3 flex items-center justify-between gap-2 rounded-xl border border-rose-500/30 bg-rose-950/50 px-3 py-2 text-xs font-bold text-rose-200">
                <span>{voiceCall.error}</span>
                <button type="button" onClick={voiceCall.clearError} className="text-rose-300 hover:text-white">
                  Dismiss
                </button>
              </div>
            )}
          </div>
        )}

        {/* Stage 2 Fallback if both chat and voice calling are disabled */}
        {!loadingInitial && !isBookingCancelled && isCheckedIn && !canMessage && !canVoiceCall && (
          <div
            data-testid="arrival-checkedin-fallback"
            className="rounded-3xl border border-emerald-500/30 bg-zinc-950 p-5 text-center shadow-sm"
          >
            <p className="text-sm font-black text-white">You&apos;re checked in. Your provider has been notified.</p>
          </div>
        )}

        {/* Stage 2: Live Two-Way Arrival Chat */}
        {!loadingInitial && !isBookingCancelled && isCheckedIn && canMessage && (
          <div className="flex min-h-[280px] flex-1 flex-col overflow-hidden rounded-3xl border border-white/15 bg-zinc-950 shadow-sm">
            <div className="border-b border-white/10 px-4 py-3">
              <p className="text-xs font-black uppercase tracking-wider text-zinc-300">Live Arrival Chat</p>
            </div>
            <div className="flex-1 space-y-3 overflow-y-auto bg-black/60 p-4">
              {visibleMessages.map(message => (
                <div key={message.id} className={`flex ${message.sender === 'client' ? 'justify-end' : 'justify-start'}`}>
                  <div
                    className={`max-w-[85%] rounded-2xl px-4 py-3 text-sm leading-5 shadow-sm ${
                      message.sender === 'client'
                        ? 'rounded-br-md bg-indigo-600 text-white'
                        : 'rounded-bl-md bg-zinc-900 text-zinc-100 border border-white/15'
                    }`}
                  >
                    {Boolean(message.imageUrl?.trim()) && (
                      <img
                        src={getArrivalAssetUrl(message.imageUrl)}
                        alt="Arrival instructions"
                        className="mb-2 w-full max-w-[240px] rounded-xl object-cover"
                      />
                    )}
                    {message.text}
                  </div>
                </div>
              ))}
              {visibleMessages.length === 0 && (
                arrivalWelcomeMessage ? (
                  <div className="flex justify-start">
                    <div className="max-w-[85%] rounded-2xl rounded-bl-md border border-white/15 bg-zinc-900 px-4 py-3 text-sm leading-5 text-zinc-100 shadow-sm">
                      {arrivalWelcomeMessage}
                    </div>
                  </div>
                ) : (
                  <p className="px-4 py-8 text-center text-sm text-zinc-400">
                    Send a message here if you need entry instructions or want to let us know where you parked.
                  </p>
                )
              )}
            </div>
            <form
              onSubmit={handleSendMessage}
              className="flex gap-2 border-t border-white/15 bg-zinc-950 p-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]"
            >
              <input
                value={text}
                onChange={event => setText(event.target.value)}
                maxLength={2000}
                placeholder="Type a message…"
                className="min-w-0 flex-1 rounded-2xl border border-white/15 bg-black px-4 py-3 text-base text-white placeholder:text-zinc-500 outline-none focus:border-amber-400/60"
              />
              <button
                type="submit"
                disabled={!text.trim() || sending}
                className="flex h-12 shrink-0 items-center justify-center gap-2 rounded-2xl bg-indigo-600 px-4 font-bold text-white disabled:bg-zinc-800 disabled:text-zinc-500"
              >
                {sending ? <Loader2 className="h-5 w-5 animate-spin" /> : <Send className="h-5 w-5" />}
                <span>Send</span>
              </button>
            </form>
          </div>
        )}
      </section>

      {tooEarlyModalOpen && (
        <div
          data-testid="arrival-too-early-modal"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          aria-labelledby="arrival-too-early-title"
          onClick={() => setTooEarlyModalOpen(false)}
        >
          <div
            className="w-full max-w-sm rounded-3xl border border-amber-400/30 bg-zinc-950 p-6 text-center shadow-2xl"
            onClick={event => event.stopPropagation()}
          >
            <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-amber-500/15 text-amber-300">
              <Clock3 className="h-6 w-6" />
            </div>
            <h2 id="arrival-too-early-title" className="mt-3 text-lg font-black text-white">
              Check-In Not Open Yet
            </h2>
            <p className="mt-2 text-sm leading-6 text-zinc-300">
              Your booking is at <strong className="text-white">{bookingTimeLabel}</strong>. You can&apos;t check in yet — your earliest check-in time is{' '}
              <strong className="text-amber-300">{earliestCheckInLabel ?? `${beforeMinutes} minutes before your booking`}</strong>{' '}
              ({beforeMinutes} minutes before your booking).
            </p>
            <button
              type="button"
              onClick={() => setTooEarlyModalOpen(false)}
              className="mt-5 w-full rounded-2xl bg-white px-4 py-3 text-sm font-black text-black hover:bg-zinc-200"
            >
              OK, Got It
            </button>
          </div>
        </div>
      )}

      {windowClosedModalOpen && (
        <div
          data-testid="arrival-window-closed-modal"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          aria-labelledby="arrival-window-closed-modal-title"
          onClick={() => setWindowClosedModalOpen(false)}
        >
          <div
            className="w-full max-w-sm rounded-3xl border border-white/15 bg-zinc-950 p-6 text-center shadow-2xl"
            onClick={event => event.stopPropagation()}
          >
            <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-white/10 text-zinc-300">
              <Clock3 className="h-6 w-6" />
            </div>
            <h2 id="arrival-window-closed-modal-title" className="mt-3 text-lg font-black text-white">
              Check-In Window Closed
            </h2>
            <p className="mt-2 text-sm leading-6 text-zinc-300">
              Your booking was at <strong className="text-white">{bookingTimeLabel}</strong>. The check-in window for this appointment has closed.
            </p>
            <button
              type="button"
              onClick={() => setWindowClosedModalOpen(false)}
              className="mt-5 w-full rounded-2xl bg-white px-4 py-3 text-sm font-black text-black hover:bg-zinc-200"
            >
              OK
            </button>
          </div>
        </div>
      )}

      {rescheduleWarningOpen && (
        <div
          data-testid="arrival-reschedule-warning-modal"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          aria-labelledby="arrival-reschedule-warning-title"
          onClick={() => setRescheduleWarningOpen(false)}
        >
          <div
            className="w-full max-w-sm rounded-3xl border border-amber-400/30 bg-zinc-950 p-6 text-center shadow-2xl"
            onClick={event => event.stopPropagation()}
          >
            <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-amber-500/15 text-amber-300">
              <CalendarClock className="h-6 w-6" />
            </div>
            <h2 id="arrival-reschedule-warning-title" className="mt-3 text-lg font-black text-white">
              Reschedule Booking?
            </h2>
            <p className="mt-2 text-sm text-zinc-300">
              Are you sure you want to reschedule your booking?
            </p>
            <div className="mt-5 flex flex-col gap-2 sm:flex-row-reverse">
              <button
                type="button"
                onClick={() => {
                  setRescheduleWarningOpen(false);
                  void openReschedulePicker();
                }}
                data-testid="arrival-reschedule-warning-confirm"
                className="w-full rounded-2xl bg-amber-400 px-4 py-3 text-sm font-black text-zinc-950 hover:bg-amber-300"
              >
                Yes, Reschedule
              </button>
              <button
                type="button"
                onClick={() => setRescheduleWarningOpen(false)}
                className="w-full rounded-2xl border border-white/15 bg-black px-4 py-3 text-sm font-bold text-zinc-200 hover:bg-zinc-900"
              >
                Keep Booking
              </button>
            </div>
          </div>
        </div>
      )}

      {cancelConfirmOpen && (
        <div
          data-testid="arrival-cancel-warning-modal"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          aria-labelledby="arrival-cancel-warning-title"
          onClick={() => !cancelling && setCancelConfirmOpen(false)}
        >
          <div
            className="w-full max-w-sm rounded-3xl border border-rose-500/30 bg-zinc-950 p-6 text-center shadow-2xl"
            onClick={event => event.stopPropagation()}
          >
            <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-rose-500/15 text-rose-400">
              <XCircle className="h-6 w-6" />
            </div>
            <h2 id="arrival-cancel-warning-title" className="mt-3 text-lg font-black text-white">
              Cancel Booking?
            </h2>
            <p className="mt-2 text-sm text-zinc-300">
              Are you sure you want to cancel your booking? This immediately releases your booked time slot and cannot be undone.
            </p>
            <div className="mt-5 flex flex-col gap-2 sm:flex-row-reverse">
              <button
                type="button"
                disabled={cancelling}
                onClick={() => void handleConfirmCancel()}
                data-testid="arrival-cancel-confirm"
                className="inline-flex w-full items-center justify-center gap-1.5 rounded-2xl bg-rose-600 px-4 py-3 text-sm font-black text-white hover:bg-rose-500 disabled:opacity-50"
              >
                {cancelling && <Loader2 className="h-4 w-4 animate-spin" />}
                {cancelling ? 'Cancelling…' : 'Yes, Cancel Booking'}
              </button>
              <button
                type="button"
                disabled={cancelling}
                onClick={() => setCancelConfirmOpen(false)}
                className="w-full rounded-2xl border border-white/15 bg-black px-4 py-3 text-sm font-bold text-zinc-200 hover:bg-zinc-900 disabled:opacity-50"
              >
                Keep Booking
              </button>
            </div>
          </div>
        </div>
      )}

      {arrivalConfirmOpen && (
        <div
          data-testid="arrival-confirm-modal"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          aria-labelledby="arrival-confirm-title"
          onClick={() => !activating && setArrivalConfirmOpen(false)}
        >
          <div
            className="w-full max-w-sm rounded-3xl border border-white/15 bg-zinc-950 p-6 text-center shadow-2xl"
            onClick={event => event.stopPropagation()}
          >
            <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-emerald-500/15 text-emerald-300">
              <CheckCircle2 className="h-6 w-6" />
            </div>
            <h2 id="arrival-confirm-title" className="mt-3 text-lg font-black text-white">
              Confirm Arrival
            </h2>
            <p className="mt-2 text-sm text-zinc-300">
              Are you actually parked and ready now? This will notify your provider immediately.
            </p>
            <div className="mt-5 flex flex-col gap-2 sm:flex-row-reverse">
              <button
                type="button"
                disabled={activating}
                onClick={() => void handleActivate()}
                data-testid="arrival-confirm-submit"
                className="inline-flex w-full items-center justify-center gap-1.5 rounded-2xl bg-emerald-600 px-4 py-3 text-sm font-black text-white hover:bg-emerald-500 disabled:opacity-50"
              >
                {activating && <Loader2 className="h-4 w-4 animate-spin" />}
                {activating ? 'Checking in…' : "Yes, I'm here and ready"}
              </button>
              <button
                type="button"
                disabled={activating}
                onClick={() => setArrivalConfirmOpen(false)}
                className="w-full rounded-2xl border border-white/15 bg-black px-4 py-3 text-sm font-bold text-zinc-200 hover:bg-zinc-900 disabled:opacity-50"
              >
                Not yet
              </button>
            </div>
          </div>
        </div>
      )}

      {rescheduleLimitOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          aria-labelledby="reschedule-limit-title"
          onClick={() => setRescheduleLimitOpen(false)}
        >
          <div
            className="w-full max-w-sm rounded-3xl border border-white/15 bg-zinc-950 p-6 text-center shadow-2xl"
            onClick={event => event.stopPropagation()}
          >
            <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-amber-500/15 text-amber-300">
              <CalendarClock className="h-6 w-6" />
            </div>
            <h2 id="reschedule-limit-title" className="mt-3 text-lg font-black text-white">
              Booking Already Changed
            </h2>
            <p className="mt-2 text-sm text-zinc-300">
              You have already changed your booking time once and cannot move it again online. Please message directly if you need further help.
            </p>
            <button
              type="button"
              onClick={() => setRescheduleLimitOpen(false)}
              className="mt-5 w-full rounded-2xl bg-white px-4 py-3 text-sm font-black text-black hover:bg-zinc-200"
            >
              OK
            </button>
          </div>
        </div>
      )}

      {rescheduleSuccessModal && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          aria-labelledby="reschedule-success-title"
          onClick={() => setRescheduleSuccessModal(null)}
        >
          <div
            className="w-full max-w-sm rounded-3xl border border-emerald-500/30 bg-zinc-950 p-6 text-center shadow-2xl"
            onClick={event => event.stopPropagation()}
          >
            <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-emerald-500/15 text-emerald-300">
              <CheckCircle2 className="h-6 w-6" />
            </div>
            <h2 id="reschedule-success-title" className="mt-3 text-lg font-black text-white">
              Booking Time Updated
            </h2>
            <p className="mt-2 text-sm font-bold text-amber-300">
              {rescheduleSuccessModal.formattedTime}
            </p>
            <p className="mt-2 text-sm text-zinc-300">
              {rescheduleSuccessModal.smsSent
                ? 'An SMS confirmation has been sent to your phone.'
                : 'Your updated booking time is confirmed above.'}
            </p>
            <button
              type="button"
              onClick={() => setRescheduleSuccessModal(null)}
              className="mt-5 w-full rounded-2xl bg-emerald-600 px-4 py-3 text-sm font-black text-white hover:bg-emerald-500"
            >
              Done
            </button>
          </div>
        </div>
      )}
    </main>
  );
}
