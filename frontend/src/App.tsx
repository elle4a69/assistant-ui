import { Component, lazy, Suspense, useState, useEffect, useRef, type ErrorInfo, type FormEvent, type ReactNode } from 'react'
import SmsTriageDashboard from './SmsTriageDashboard'
import SmsClientView from './SmsClientView'
import SettingsView from './SettingsView'
import CustomerBookingView from './CustomerBookingView'
import BookingsView from './BookingsView'
import AvailabilityScheduleView from './AvailabilityScheduleView'
import DailyTallyView from './DailyTallyView'
import MobileInboxView from './MobileInboxView'
import BootcampView from './BootcampView'
import ArrivalClientView from './ArrivalClientView'
import ArrivalCallView from './ArrivalCallView'
import ArrivalProviderView from './ArrivalProviderView'
import AppointmentAssistantView from './AppointmentAssistantView'
import UserGuideModal from './UserGuideModal'
import {
  GhostCursor,
  GuidedTourBanner,
  RachelDiagnosticsModal,
  UiAgentProvider,
  UiAgentWidget,
  useVoice,
  type RouteInfo,
} from './ui-agent'
import {
  acknowledgeAppointmentAssistantAlerts,
  acknowledgeArrivalSession,
  acknowledgeBookingEndWarning,
  acknowledgeUserTestNotification,
  DEFAULT_VOICE_TRIGGER_MESSAGE_1,
  DEFAULT_VOICE_TRIGGER_MESSAGE_2,
  DEFAULT_VOICE_TRIGGER_PHRASE,
  getAdminAuthStatus,
  getAppointmentAssistantThread,
  getPendingUserTestNotifications,
  getUserAppSettings,
  getVoiceTriggerSettings,
  listArrivalSessions,
  listBookings,
  listThreads,
  loginAdmin,
  logoutAdmin,
  parseBookingSummaryParts,
  redactPhoneText,
  reportUserAppDiagnostic,
  saveVoiceTriggerSettings,
  silenceUserPhoneAlarm,
  triggerUserPhoneAlarm,
  type AppointmentAssistantAlert,
  type ArrivalSession,
  type AuthRole,
  type AuthStatusResponse,
  type CalendarBooking,
  type TestNotificationAckMode,
  type UserAppSettings,
  type UserNotificationTestRunItem,
  type UserSessionEventType,
  type VoiceTriggerSettings,
} from './api'
import {
  dismissArrivalPushNotification,
  isSessionDeferredNow,
  markArrivalAlertHandled,
  mergeArrivalAlertQueue,
  playBookingAlarm,
  playQuestionAlertBeeps,
  processArrivalSessionSnapshot,
  processArrivalThreadSnapshot,
  processBookingRescheduleSnapshot,
  processBookingSnapshot,
  rememberDismissedBooking,
  startBookingEndRingtone,
  startContinuousArrivalSiren,
  startManualWakeupAlarm,
  stopBookingEndRingtone,
  stopIncomingAlarm,
  stopManualWakeupAlarm,
  unlockIncomingAlarmAudio,
  type CustomerArrivalAlert,
} from './incomingMessageAlarm'
import { getUserNativeBridge } from './useArrivalVoiceCall'
import {
  UserCheck,
  Smartphone,
  Settings,
  Calendar,
  CalendarDays,
  ChevronLeft,
  ChevronRight,
  Clock,
  MessagesSquare,
  CalendarCheck,
  Bot,
  DoorOpen,
  LogOut,
  LockKeyhole,
  BellRing,
  BellOff,
  SquareTerminal,
  ShieldAlert,
  Sparkles,
  Mic,
  RefreshCw,
  X,
  ReceiptText,
  HelpCircle,
} from 'lucide-react'

const AgentConsole = lazy(() => import('./AgentConsole'))

class BootcampErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('Boot Camp render failure', error, info);
  }

  render() {
    if (this.state.failed) {
      return <div className="flex h-full flex-col items-center justify-center gap-4 bg-slate-950 p-6 text-center text-white"><h2 className="text-lg font-bold">Boot Camp needs to reload</h2><p className="text-sm text-slate-400">Your completed conversations are saved.</p><button onClick={() => window.location.reload()} className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-bold">Reload conversations</button></div>;
    }
    return this.props.children;
  }
}

type PortalView =
  | 'agent'
  | 'runner'
  | 'customer'
  | 'settings'
  | 'booking'
  | 'bookings'
  | 'availability'
  | 'tally'
  | 'chat'
  | 'bootcamp'
  | 'arrival'
  | 'call'
  | 'arrivals'
  | 'assistant';

const HUB_BUSINESS_TIME_ZONE = 'Australia/Hobart';

function getTodayHobartISO(): string {
  return new Intl.DateTimeFormat('en-CA', {
    timeZone: HUB_BUSINESS_TIME_ZONE,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(new Date());
}

function shiftHobartDateISO(dateStr: string, deltaDays: number): string {
  const [y, m, d] = dateStr.split('-').map(Number);
  if (!Number.isFinite(y) || !Number.isFinite(m) || !Number.isFinite(d)) {
    return getTodayHobartISO();
  }
  const shifted = new Date(Date.UTC(y, m - 1, d + deltaDays, 12, 0, 0));
  const yyyy = shifted.getUTCFullYear();
  const mm = String(shifted.getUTCMonth() + 1).padStart(2, '0');
  const dd = String(shifted.getUTCDate()).padStart(2, '0');
  return `${yyyy}-${mm}-${dd}`;
}

function resolveViewFromLocation(path: string, isUser: boolean): PortalView {
  if (path === '/arrival') return 'arrival';
  if (path === '/call') return 'call';
  if (isUser) {
    if (path === '/availability') return 'availability';
    if (path === '/tally') return 'tally';
    if (path === '/arrivals') return 'arrivals';
    if (path === '/assistant') return 'assistant';
    if (path === '/bookings') return 'bookings';
    return 'bookings';
  }
  if (path === '/booking' || path.startsWith('/v2')) return 'booking';
  if (path === '/bookings' || path === '/availability') return 'bookings';
  if (path === '/tally') return 'tally';
  if (path === '/arrivals') return 'arrivals';
  if (path === '/assistant') return 'assistant';
  if (path === '/chat') return 'chat';
  if (path === '/bootcamp') return 'bootcamp';
  if (path === '/agent-console') return 'runner';
  if (path === '/sim') return 'customer';
  if (path === '/settings') return 'settings';
  return 'agent';
}

function PortalApp({
  authRole,
  canLogout,
  authUsername,
  onLogout,
}: {
  authRole: AuthRole;
  canLogout: boolean;
  authUsername?: string | null;
  onLogout: () => void;
}) {
  void authUsername;
  const isUser = authRole === 'user';
  const isEmbeddedBooking = typeof window !== 'undefined' && window.location.pathname.startsWith('/v2');
  const isBookingRoute = typeof window !== 'undefined' && window.location.pathname === '/booking';
  const [bookingAdminAuthenticated, setBookingAdminAuthenticated] = useState(false);
  const isStandaloneBooking = isEmbeddedBooking || (isBookingRoute && !bookingAdminAuthenticated);
  const isStandaloneArrival = typeof window !== 'undefined' && (window.location.pathname === '/arrival' || window.location.pathname === '/call');
  const initialPath = typeof window !== 'undefined' ? window.location.pathname : '/';

  const getThreadIdFromUrl = () => {
    if (typeof window === 'undefined' || isUser) return null;
    const params = new URLSearchParams(window.location.search);
    return params.get('thread');
  };

  const [selectedThreadId, setSelectedThreadId] = useState<string | null>(getThreadIdFromUrl());
  const [newBookingAlert, setNewBookingAlert] = useState<CalendarBooking | null>(null);
  const [rescheduledBookingAlert, setRescheduledBookingAlert] = useState<CalendarBooking | null>(null);
  const [customerArrivalAlerts, setCustomerArrivalAlerts] = useState<CustomerArrivalAlert[]>([]);
  const [deferredArrivalSessions, setDeferredArrivalSessions] = useState<ArrivalSession[]>([]);
  const [dismissedDeferredIds, setDismissedDeferredIds] = useState<string[]>([]);
  const [arrivalNowMs, setArrivalNowMs] = useState<number>(() => Date.now());
  const [acknowledgingArrivalAlert, setAcknowledgingArrivalAlert] = useState(false);
  const hadFollowupAlertRef = useRef(false);
  const hadArrivalAlertRef = useRef(false);
  const [userAlarmBusy, setUserAlarmBusy] = useState<'trigger' | 'silence' | null>(null);
  const [userAlarmStatus, setUserAlarmStatus] = useState<{ tone: 'success' | 'error'; message: string } | null>(null);
  const userAlarmStatusTimerRef = useRef<number | null>(null);
  const [userAlarmModalOpen, setUserAlarmModalOpen] = useState(false);
  const [userAlarmMessage, setUserAlarmMessage] = useState('');
  const [userAlarmModalError, setUserAlarmModalError] = useState<string | null>(null);
  const [userAdminAlarmMessage, setUserAdminAlarmMessage] = useState<string | null>(null);
  const [pendingTestNotifications, setPendingTestNotifications] = useState<UserNotificationTestRunItem[]>([]);
  const [acknowledgingTestNotif, setAcknowledgingTestNotif] = useState(false);
  const [testNotifModalError, setTestNotifModalError] = useState<string | null>(null);
  const [guidedTestCompleteVisible, setGuidedTestCompleteVisible] = useState(false);
  const [adminUserStatus, setAdminUserStatus] = useState<Pick<
    UserAppSettings,
    'userOnline' | 'activeUserConnections' | 'lastUserLoginAt' | 'lastUserLoginDevice' | 'lastUserLogoutAt' | 'userLoginHistory'
  > | null>(null);
  const [adminUserStatusRefreshing, setAdminUserStatusRefreshing] = useState(false);
  const [adminUserStatusError, setAdminUserStatusError] = useState<string | null>(null);
  const [adminUserLogOpen, setAdminUserLogOpen] = useState(false);
  const adminUserLogRef = useRef<HTMLDivElement | null>(null);
  const [bookingEndWarnings, setBookingEndWarnings] = useState<ArrivalSession[]>([]);
  const [acknowledgingBookingEndWarning, setAcknowledgingBookingEndWarning] = useState(false);
  const [bookingEndWarningError, setBookingEndWarningError] = useState<string | null>(null);
  const triggeredBookingEndCyclesRef = useRef<Set<string>>(new Set());
  const [appointmentAssistantAlerts, setAppointmentAssistantAlerts] = useState<AppointmentAssistantAlert[]>([]);
  const [acknowledgingAssistantAlert, setAcknowledgingAssistantAlert] = useState(false);
  const [assistantAlertError, setAssistantAlertError] = useState<string | null>(null);
  const seenAssistantAlertIdsRef = useRef<Set<string>>(new Set());
  const [hubDateStr, setHubDateStr] = useState<string>(getTodayHobartISO);
  const [hubRefreshKey, setHubRefreshKey] = useState<number>(0);
  const nativeBridge = getUserNativeBridge();
  const [voiceAlertModalOpen, setVoiceAlertModalOpen] = useState(false);
  const [userGuideOpen, setUserGuideOpen] = useState(false);
  const [voiceAlertLoading, setVoiceAlertLoading] = useState(false);
  const [voiceAlertSaving, setVoiceAlertSaving] = useState(false);
  const [voiceAlertError, setVoiceAlertError] = useState('');
  const [voiceAlertSaved, setVoiceAlertSaved] = useState(false);
  const [voiceAlertForm, setVoiceAlertForm] = useState<VoiceTriggerSettings>({
    voiceTriggerEnabled: false,
    voiceTriggerPhrase: DEFAULT_VOICE_TRIGGER_PHRASE,
    voiceTriggerMessage1: DEFAULT_VOICE_TRIGGER_MESSAGE_1,
    voiceTriggerMessage2: DEFAULT_VOICE_TRIGGER_MESSAGE_2,
  });

  useEffect(() => {
    return () => {
      if (userAlarmStatusTimerRef.current !== null) {
        window.clearTimeout(userAlarmStatusTimerRef.current);
      }
    };
  }, []);

  const refreshAdminUserStatus = async () => {
    if (isUser || isStandaloneBooking || isStandaloneArrival) return;
    setAdminUserStatusRefreshing(true);
    try {
      const data = await getUserAppSettings();
      setAdminUserStatus({
        userOnline: data.userOnline,
        activeUserConnections: data.activeUserConnections,
        lastUserLoginAt: data.lastUserLoginAt,
        lastUserLoginDevice: data.lastUserLoginDevice,
        lastUserLogoutAt: data.lastUserLogoutAt ?? null,
        userLoginHistory: data.userLoginHistory,
      });
      setAdminUserStatusError(null);
    } catch (err) {
      console.error('Failed to load user online status:', err);
      setAdminUserStatusError(err instanceof Error ? err.message : 'Failed to load user status');
    } finally {
      setAdminUserStatusRefreshing(false);
    }
  };

  useEffect(() => {
    if (isUser || isStandaloneBooking || isStandaloneArrival) return;
    let active = true;
    const poll = async () => {
      if (!active) return;
      try {
        const data = await getUserAppSettings();
        if (!active) return;
        setAdminUserStatus({
          userOnline: data.userOnline,
          activeUserConnections: data.activeUserConnections,
          lastUserLoginAt: data.lastUserLoginAt,
          lastUserLoginDevice: data.lastUserLoginDevice,
          lastUserLogoutAt: data.lastUserLogoutAt ?? null,
          userLoginHistory: data.userLoginHistory,
        });
        setAdminUserStatusError(null);
      } catch (err) {
        if (!active) return;
        console.error('Failed to poll user online status:', err);
        setAdminUserStatusError(err instanceof Error ? err.message : 'Failed to load user status');
      }
    };
    void poll();
    const interval = window.setInterval(() => {
      if (document.visibilityState === 'visible') {
        void poll();
      }
    }, 15000);
    const handleVisibilityChange = () => {
      if (document.visibilityState === 'visible') {
        void poll();
      }
    };
    document.addEventListener('visibilitychange', handleVisibilityChange);
    return () => {
      active = false;
      window.clearInterval(interval);
      document.removeEventListener('visibilitychange', handleVisibilityChange);
    };
  }, [isUser, isStandaloneBooking, isStandaloneArrival]);

  useEffect(() => {
    if (!adminUserLogOpen) return;
    const handlePointerDown = (event: MouseEvent) => {
      if (adminUserLogRef.current && !adminUserLogRef.current.contains(event.target as Node)) {
        setAdminUserLogOpen(false);
      }
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setAdminUserLogOpen(false);
      }
    };
    document.addEventListener('mousedown', handlePointerDown);
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('mousedown', handlePointerDown);
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [adminUserLogOpen]);

  const formatHobartSessionTime = (iso: string): string => {
    const parsed = new Date(iso);
    if (Number.isNaN(parsed.getTime())) return iso;
    return parsed.toLocaleString('en-AU', {
      timeZone: 'Australia/Hobart',
      day: '2-digit',
      month: 'short',
      hour: 'numeric',
      minute: '2-digit',
      second: '2-digit',
      hour12: true,
    });
  };

  useEffect(() => {
    if (!isUser) return;
    const recentTimestamps: number[] = [];
    const MAX_REPORTS_PER_MINUTE = 5;
    const WINDOW_MS = 60_000;

    const canSendReport = (): boolean => {
      const now = Date.now();
      while (recentTimestamps.length > 0 && now - recentTimestamps[0] > WINDOW_MS) {
        recentTimestamps.shift();
      }
      if (recentTimestamps.length >= MAX_REPORTS_PER_MINUTE) {
        return false;
      }
      recentTimestamps.push(now);
      return true;
    };

    const handleWindowError = (event: ErrorEvent) => {
      if (!canSendReport()) return;
      const errObj = event.error instanceof Error ? event.error : null;
      const message = String(event.message || errObj?.message || 'Unhandled WebView script error').trim();
      const location = event.filename
        ? `${event.filename}:${event.lineno || 0}:${event.colno || 0}`
        : '';
      const detailParts = [
        message,
        location ? `at ${location}` : '',
        errObj?.stack ? String(errObj.stack) : '',
      ].filter(Boolean);
      void reportUserAppDiagnostic({
        eventType: 'webview_error',
        severity: 'error',
        reason: message.slice(0, 200) || 'unhandled_js_error',
        detail: detailParts.join('\n').slice(0, 4000),
        occurredAt: new Date().toISOString(),
      }).catch((reportErr) => {
        console.warn('Failed to submit webview_error diagnostic:', reportErr);
      });
    };

    const handleUnhandledRejection = (event: PromiseRejectionEvent) => {
      if (!canSendReport()) return;
      const rawReason = event.reason;
      const reasonText =
        rawReason instanceof Error
          ? rawReason.message || rawReason.name || 'Unhandled promise rejection'
          : typeof rawReason === 'string'
            ? rawReason
            : (() => {
                try {
                  return JSON.stringify(rawReason);
                } catch {
                  return String(rawReason || 'Unhandled promise rejection');
                }
              })();
      const detailText =
        rawReason instanceof Error && rawReason.stack
          ? `${reasonText}\n${rawReason.stack}`
          : reasonText;
      void reportUserAppDiagnostic({
        eventType: 'webview_unhandled_rejection',
        severity: 'error',
        reason: String(reasonText || 'unhandled_promise_rejection').slice(0, 200),
        detail: String(detailText || reasonText).slice(0, 4000),
        occurredAt: new Date().toISOString(),
      }).catch((reportErr) => {
        console.warn('Failed to submit webview_unhandled_rejection diagnostic:', reportErr);
      });
    };

    window.addEventListener('error', handleWindowError);
    window.addEventListener('unhandledrejection', handleUnhandledRejection);
    return () => {
      window.removeEventListener('error', handleWindowError);
      window.removeEventListener('unhandledrejection', handleUnhandledRejection);
    };
  }, [isUser]);

  const sessionEventPill = (eventType?: UserSessionEventType) => {
    if (eventType === 'crash') {
      return {
        label: 'App Crash',
        cls: 'bg-red-500/25 text-red-200 border-red-500/50',
      };
    }
    if (eventType === 'app_exit') {
      return {
        label: 'App Exit',
        cls: 'bg-orange-500/20 text-orange-300 border-orange-500/40',
      };
    }
    if (eventType === 'js_error') {
      return {
        label: 'JS Error',
        cls: 'bg-rose-500/25 text-rose-200 border-rose-500/50',
      };
    }
    if (eventType === 'logout') {
      return {
        label: 'Logged Out',
        cls: 'bg-rose-500/20 text-rose-300 border-rose-500/40',
      };
    }
    if (eventType === 'online') {
      return {
        label: 'Online',
        cls: 'bg-teal-500/20 text-teal-300 border-teal-500/40',
      };
    }
    if (eventType === 'offline') {
      return {
        label: 'Offline',
        cls: 'bg-amber-500/20 text-amber-300 border-amber-500/40',
      };
    }
    return {
      label: 'Logged In',
      cls: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40',
    };
  };

  const showUserAlarmFeedback = (tone: 'success' | 'error', message: string) => {
    if (userAlarmStatusTimerRef.current !== null) {
      window.clearTimeout(userAlarmStatusTimerRef.current);
      userAlarmStatusTimerRef.current = null;
    }
    setUserAlarmStatus({ tone, message });
    if (tone === 'success') {
      userAlarmStatusTimerRef.current = window.setTimeout(() => {
        setUserAlarmStatus(null);
        userAlarmStatusTimerRef.current = null;
      }, 5000);
    }
  };

  const openUserAlarmModal = () => {
    if (userAlarmBusy) return;
    setUserAlarmModalError(null);
    setUserAlarmModalOpen(true);
  };

  const closeUserAlarmModal = () => {
    if (userAlarmBusy === 'trigger') return;
    setUserAlarmModalOpen(false);
    setUserAlarmModalError(null);
  };

  const handleTriggerUserPhoneAlarm = async (customMessage?: string) => {
    if (userAlarmBusy) return;
    setUserAlarmBusy('trigger');
    setUserAlarmStatus(null);
    setUserAlarmModalError(null);
    try {
      const result = await triggerUserPhoneAlarm(customMessage);
      const offlineNote = result.activeUserConnections === 0 ? ' (phone offline)' : '';
      setUserAlarmModalOpen(false);
      setUserAlarmMessage('');
      showUserAlarmFeedback('success', `Alarm ON sent${offlineNote}`);
    } catch (err) {
      const errMsg = err instanceof Error ? err.message : 'Failed to turn on user phone alarm.';
      setUserAlarmModalError(errMsg);
      showUserAlarmFeedback('error', errMsg);
    } finally {
      setUserAlarmBusy(null);
    }
  };

  const handleSilenceUserPhoneAlarm = async () => {
    if (userAlarmBusy) return;
    setUserAlarmBusy('silence');
    setUserAlarmStatus(null);
    try {
      const result = await silenceUserPhoneAlarm();
      stopIncomingAlarm();
      stopBookingEndRingtone();
      const clearedNote = result.clearedSessions > 0 ? ` (${result.clearedSessions} cleared)` : '';
      showUserAlarmFeedback('success', `Alarm silenced${clearedNote}`);
    } catch (err) {
      showUserAlarmFeedback(
        'error',
        err instanceof Error ? err.message : 'Failed to silence user phone alarm.',
      );
    } finally {
      setUserAlarmBusy(null);
    }
  };

  const openVoiceAlertModal = () => {
    setVoiceAlertModalOpen(true);
    setVoiceAlertError('');
    setVoiceAlertSaved(false);
    setVoiceAlertLoading(true);
    void getVoiceTriggerSettings()
      .then((settings) => {
        setVoiceAlertForm(settings);
      })
      .catch((err) => {
        setVoiceAlertError(err instanceof Error ? err.message : 'Failed to load voice alert settings.');
      })
      .finally(() => {
        setVoiceAlertLoading(false);
      });
  };

  const handleSaveVoiceAlert = async (event: FormEvent) => {
    event.preventDefault();
    setVoiceAlertSaving(true);
    setVoiceAlertError('');
    setVoiceAlertSaved(false);
    try {
      const saved = await saveVoiceTriggerSettings({
        voiceTriggerEnabled: voiceAlertForm.voiceTriggerEnabled,
        voiceTriggerPhrase: voiceAlertForm.voiceTriggerPhrase.trim(),
        voiceTriggerMessage1: voiceAlertForm.voiceTriggerMessage1.trim(),
        voiceTriggerMessage2: voiceAlertForm.voiceTriggerMessage2.trim(),
      });
      setVoiceAlertForm(saved);
      setVoiceAlertSaved(true);
    } catch (err) {
      setVoiceAlertError(err instanceof Error ? err.message : 'Failed to save voice alert settings.');
    } finally {
      setVoiceAlertSaving(false);
    }
  };

  const [view, setView] = useState<PortalView>(() => resolveViewFromLocation(initialPath, isUser));

  // Redirect disallowed user routes (/ , /chat, /settings, etc.) straight to /bookings
  // and legacy /bookings?tab=availability -> /availability
  useEffect(() => {
    if (!isUser || isStandaloneArrival) return;
    const path = window.location.pathname;
    const params = new URLSearchParams(window.location.search);
    if (path === '/bookings' && params.get('tab') === 'availability') {
      window.history.replaceState(null, '', '/availability');
      setView('availability');
      return;
    }
    if (path !== '/bookings' && path !== '/availability' && path !== '/tally' && path !== '/arrivals' && path !== '/assistant') {
      window.history.replaceState(null, '', '/bookings');
      setView('bookings');
    }
  }, [isUser, isStandaloneArrival]);

  useEffect(() => {
    if (isUser) { setBookingAdminAuthenticated(true); return; }
    if (!isBookingRoute || isEmbeddedBooking) return;
    let active = true;
    void getAdminAuthStatus()
      .then(result => {
        if (active) setBookingAdminAuthenticated(result.authenticated);
      })
      .catch(() => {
        if (active) setBookingAdminAuthenticated(false);
      });
    return () => {
      active = false;
    };
  }, [isBookingRoute, isEmbeddedBooking, isUser]);

  // Listen to browser history navigation (back/forward buttons)
  useEffect(() => {
    const handlePopState = () => {
      const path = window.location.pathname;
      const params = new URLSearchParams(window.location.search);
      if (isUser && path === '/bookings' && params.get('tab') === 'availability') {
        window.history.replaceState(null, '', '/availability');
        setSelectedThreadId(null);
        setView('availability');
        return;
      }
      if (isUser && path !== '/arrival' && path !== '/call' && path !== '/bookings' && path !== '/availability' && path !== '/tally' && path !== '/arrivals' && path !== '/assistant') {
        window.history.replaceState(null, '', '/bookings');
        setSelectedThreadId(null);
        setView('bookings');
        return;
      }
      setSelectedThreadId(isUser ? null : params.get('thread'));
      setView(resolveViewFromLocation(path, isUser));
    };
    window.addEventListener('popstate', handlePopState);
    return () => window.removeEventListener('popstate', handlePopState);
  }, [isUser]);

  useEffect(() => {
    if (isStandaloneBooking || isStandaloneArrival) return;

    let active = true;
    const unlockAudio = () => {
      void unlockIncomingAlarmAudio().catch(() => {
        // Browsers can still decline audio until a later user interaction.
      });
    };
    window.addEventListener('pointerdown', unlockAudio, { once: true });
    window.addEventListener('keydown', unlockAudio, { once: true });

    const pollAssistantAlerts = async () => {
      try {
        const assistantThread = await getAppointmentAssistantThread(20);
        const activeAlerts = Array.isArray(assistantThread.activeAlerts) ? assistantThread.activeAlerts : [];
        setAppointmentAssistantAlerts(activeAlerts);
        const hasNewAlert = activeAlerts.some((item) => !seenAssistantAlertIdsRef.current.has(item.id));
        if (hasNewAlert) {
          activeAlerts.forEach((item) => seenAssistantAlertIdsRef.current.add(item.id));
          if (!getUserNativeBridge()) {
            void playQuestionAlertBeeps().catch((error) => {
              console.warn('Appointment assistant alert sound was blocked by the browser:', error);
            });
          }
        }
      } catch (error) {
        console.warn('Appointment assistant alert check failed:', error);
      }
    };

    const pollPendingTestNotifications = async () => {
      if (!isUser) return;
      try {
        const res = await getPendingUserTestNotifications();
        if (!active) return;
        const runs = Array.isArray(res.runs) ? res.runs : [];
        setPendingTestNotifications(runs);
        if (runs.length > 0) {
          setGuidedTestCompleteVisible(false);
        }
      } catch (error) {
        console.warn('Pending test notification check failed:', error);
      }
    };

    const pollOnce = async () => {
      try {
        if (isUser) {
          // Zero-403 User Gate: NEVER call listThreads() in user mode!
          const [arrivalSessions, bookings] = await Promise.all([
            listArrivalSessions(),
            listBookings(),
          ]);
          void pollAssistantAlerts();
          void pollPendingTestNotifications();
          const nowMs = Date.now();
          setArrivalNowMs(nowMs);
          const dueArrivals = processArrivalSessionSnapshot(arrivalSessions, nowMs);
          setCustomerArrivalAlerts(current => (
            mergeArrivalAlertQueue(current, arrivalSessions, dueArrivals, nowMs)
          ));
          setDeferredArrivalSessions(
            arrivalSessions.filter(
              s => s.status === 'active'
                && Boolean(s.activatedAt)
                && !s.acknowledgedAt
                && isSessionDeferredNow(s, nowMs),
            ),
          );
          setBookingEndWarnings(
            arrivalSessions.filter(s => Boolean(s.bookingEndAlarmActive) && !s.bookingEndAlarmAckedAt),
          );
          const hasNativeBridge = Boolean(getUserNativeBridge());
          const newBookings = processBookingSnapshot(bookings);
          if (!hasNativeBridge && newBookings.length > 0) {
            const newestBooking = [...newBookings].sort(
              (left, right) => new Date(right.startTime).getTime() - new Date(left.startTime).getTime(),
            )[0];
            setNewBookingAlert(newestBooking);
            void playBookingAlarm().catch((error) => {
              console.warn('New booking sound was blocked by the browser:', error);
            });
          }
          const rescheduledBookings = processBookingRescheduleSnapshot(bookings);
          if (!hasNativeBridge && rescheduledBookings.length > 0) {
            setRescheduledBookingAlert(rescheduledBookings[0]);
            void playBookingAlarm().catch((error) => {
              console.warn('Rescheduled booking sound was blocked by the browser:', error);
            });
          }
          return;
        }

        const [threads, arrivalSessions, bookings] = await Promise.all([
          listThreads(),
          listArrivalSessions(),
          listBookings(),
        ]);
        void pollAssistantAlerts();
        processArrivalThreadSnapshot(threads);
        const nowMs = Date.now();
        setArrivalNowMs(nowMs);
        const dueArrivals = processArrivalSessionSnapshot(arrivalSessions, nowMs);
        setCustomerArrivalAlerts(current => (
          mergeArrivalAlertQueue(current, arrivalSessions, dueArrivals, nowMs)
        ));
        setDeferredArrivalSessions(
          arrivalSessions.filter(
            s => s.status === 'active'
              && Boolean(s.activatedAt)
              && !s.acknowledgedAt
              && isSessionDeferredNow(s, nowMs),
          ),
        );
        setBookingEndWarnings(
          arrivalSessions.filter(s => Boolean(s.bookingEndAlarmActive) && !s.bookingEndAlarmAckedAt),
        );
        const hasNativeBridge = Boolean(getUserNativeBridge());
        const newBookings = processBookingSnapshot(bookings);
        if (!hasNativeBridge && newBookings.length > 0) {
          const newestBooking = [...newBookings].sort(
            (left, right) => new Date(right.startTime).getTime() - new Date(left.startTime).getTime(),
          )[0];
          setNewBookingAlert(newestBooking);
          void playBookingAlarm().catch((error) => {
            console.warn('New booking sound was blocked by the browser:', error);
          });
        }
        const rescheduledBookings = processBookingRescheduleSnapshot(bookings);
        if (!hasNativeBridge && rescheduledBookings.length > 0) {
          setRescheduledBookingAlert(rescheduledBookings[0]);
          void playBookingAlarm().catch((error) => {
            console.warn('Rescheduled booking sound was blocked by the browser:', error);
          });
        }
      } catch (error) {
        console.warn('Customer arrival alarm check failed:', error);
      }
    };

    const handleNativeSse = (event: Event) => {
      if (!active) return;
      const detail = (event as CustomEvent<{
        type?: string;
        message?: string;
        bodyLines?: string[];
        payload?: { message?: string; bodyLines?: string[] };
      } | undefined>)?.detail;
      if (detail?.type === 'admin_manual_alarm') {
        startManualWakeupAlarm();
        const alarmMsg =
          detail?.message ||
          detail?.bodyLines?.[0] ||
          detail?.payload?.message ||
          detail?.payload?.bodyLines?.[0] ||
          'Admin needs your attention right now.';
        setUserAdminAlarmMessage(alarmMsg);
        return;
      }
      if (detail?.type === 'alert_silenced') {
        stopIncomingAlarm();
        stopManualWakeupAlarm();
        stopBookingEndRingtone();
        setUserAdminAlarmMessage(null);
        setCustomerArrivalAlerts([]);
        setBookingEndWarnings([]);
        void pollOnce();
        return;
      }
      if (detail?.type === 'appointment_assistant_alert') {
        void pollAssistantAlerts();
        if (isUser) void pollPendingTestNotifications();
        return;
      }
      if (isUser) {
        void pollPendingTestNotifications();
      }
      void pollOnce();
    };
    window.addEventListener('user-native-sse', handleNativeSse);
    window.addEventListener('employee-native-sse', handleNativeSse);

    const pollForIncomingMessages = async () => {
      while (active) {
        const locks = navigator.locks;
        if (locks) {
          await locks.request(
            'assistant-ui-incoming-alarm-watcher',
            { mode: 'exclusive', ifAvailable: true },
            async lock => { if (lock) await pollOnce(); },
          );
        } else {
          await pollOnce();
        }
        await new Promise((resolve) => window.setTimeout(resolve, 6000));
      }
    };

    void pollForIncomingMessages();

    return () => {
      active = false;
      window.removeEventListener('pointerdown', unlockAudio);
      window.removeEventListener('keydown', unlockAudio);
      window.removeEventListener('user-native-sse', handleNativeSse);
      window.removeEventListener('employee-native-sse', handleNativeSse);
    };
  }, [isStandaloneBooking, isStandaloneArrival, isUser]);

  useEffect(() => {
    document.documentElement.classList.toggle('booking-embed', isEmbeddedBooking);
    return () => document.documentElement.classList.remove('booking-embed');
  }, [isEmbeddedBooking]);

  const navigateTo = (nextView: Exclude<PortalView, 'arrival' | 'call'>, urlPath: string) => {
    setSelectedThreadId(null);
    if (isUser) {
      if (nextView === 'availability' || urlPath.includes('tab=availability')) {
        setView('availability');
        window.history.pushState(null, '', '/availability');
        return;
      }
      if (nextView === 'tally') {
        setView('tally');
        window.history.pushState(null, '', urlPath);
        return;
      }
      if (nextView === 'arrivals') {
        setView('arrivals');
        window.history.pushState(null, '', urlPath);
        return;
      }
      if (nextView === 'assistant') {
        setView('assistant');
        window.history.pushState(null, '', urlPath);
        return;
      }
      setView('bookings');
      window.history.pushState(null, '', '/bookings');
      return;
    }
    setView(nextView);
    window.history.pushState(null, '', urlPath);
  };

  const openArrivalSessionById = (sessionId: string) => {
    setSelectedThreadId(null);
    setView('arrivals');
    window.history.pushState(null, '', `/arrivals?session=${encodeURIComponent(sessionId)}`);
    window.dispatchEvent(new PopStateEvent('popstate'));
  };

  const selectThread = (threadId: string | null) => {
    if (isUser) return;
    setSelectedThreadId(threadId);
    setView('chat');
    if (threadId) {
      window.history.pushState(null, '', `/chat?thread=${threadId}`);
    } else {
      window.history.pushState(null, '', '/chat');
    }
  };

  // Only the public booking widget page is strictly standalone (no portal headers/navigation)
  const isStandalone = isStandaloneBooking || isStandaloneArrival;

  const uiAgentRoutes: RouteInfo[] = isUser
    ? [
        { path: '/bookings', label: 'Bookings', description: 'Daily bookings schedule (Bookings | Arrivals | Tally hub)' },
        { path: '/arrivals', label: 'Arrivals', description: 'Active client check-ins, arrival chat, and voice calls' },
        { path: '/tally', label: 'Daily Tally', description: 'Daily earnings and completed bookings' },
        { path: '/availability', label: 'Availability', description: 'Working days, shift hours, and quiet hours schedule' },
        { path: '/assistant', label: 'Assistant', description: 'Appointment Assistant chat and Questions tab' },
      ]
    : [
        { path: '/inbox', label: 'Inbox / Messages', description: 'SMS Messages inbox and conversations' },
        { path: '/bookings', label: 'Bookings', description: 'Manage bookings and availability' },
        { path: '/tally', label: 'Daily Tally', description: 'Daily earnings and completed bookings' },
        { path: '/arrivals', label: 'Arrivals', description: 'Live arrival sessions and quick replies' },
        { path: '/assistant', label: 'Assistant', description: 'Appointment Assistant chat and Questions tab' },
        { path: '/settings', label: 'Settings', description: 'Portal settings, Guided Phone Notification Test, and Full Assistant Simulation' },
      ];

  const handleUiAgentNavigate = (rawPath: string) => {
    const cleanPath = (rawPath || '/').trim();
    const basePath = cleanPath.split('?')[0];
    if (isUser) {
      if (basePath === '/availability' || cleanPath.includes('tab=availability')) {
        navigateTo('availability', '/availability');
        return;
      }
      if (basePath === '/tally') {
        navigateTo('tally', '/tally');
        return;
      }
      if (basePath === '/arrivals') {
        navigateTo('arrivals', '/arrivals');
        return;
      }
      if (basePath === '/assistant') {
        navigateTo('assistant', '/assistant');
        return;
      }
      navigateTo('bookings', '/bookings');
      return;
    }
    if (basePath === '/inbox' || basePath === '/chat') {
      navigateTo('chat', '/chat');
      return;
    }
    if (basePath === '/bookings' || basePath === '/availability') {
      navigateTo('bookings', basePath);
      return;
    }
    if (basePath === '/tally') {
      navigateTo('tally', '/tally');
      return;
    }
    if (basePath === '/arrivals') {
      navigateTo('arrivals', '/arrivals');
      return;
    }
    if (basePath === '/assistant') {
      navigateTo('assistant', '/assistant');
      return;
    }
    if (basePath === '/settings') {
      navigateTo('settings', '/settings');
      return;
    }
    if (basePath === '/sim') {
      navigateTo('customer', '/sim');
      return;
    }
    if (basePath === '/bootcamp') {
      navigateTo('bootcamp', '/bootcamp');
      return;
    }
    if (basePath === '/agent-console') {
      navigateTo('runner', '/agent-console');
      return;
    }
    navigateTo('agent', '/');
  };

  const handleAckUserTestNotification = async (
    run: UserNotificationTestRunItem,
    ackMode: TestNotificationAckMode,
  ) => {
    if (acknowledgingTestNotif) return;
    setAcknowledgingTestNotif(true);
    setTestNotifModalError(null);
    try {
      const res = await acknowledgeUserTestNotification(run.id, ackMode);
      stopIncomingAlarm();
      stopBookingEndRingtone();
      if (res.nextStep) {
        setPendingTestNotifications((prev) => [
          res.nextStep!,
          ...prev.filter((item) => item.id !== run.id && item.id !== res.nextStep!.id),
        ]);
        setGuidedTestCompleteVisible(false);
      } else {
        setPendingTestNotifications((prev) => prev.filter((item) => item.id !== run.id));
        if (
          run.sequenceId &&
          ackMode !== 'declined' &&
          run.stepIndex != null &&
          run.stepTotal != null &&
          run.stepIndex >= run.stepTotal
        ) {
          setGuidedTestCompleteVisible(true);
        }
      }
    } catch (err) {
      setTestNotifModalError(
        err instanceof Error ? err.message : 'Failed to send test notification response.',
      );
    } finally {
      setAcknowledgingTestNotif(false);
    }
  };

  const currentPendingTestNotification =
    isUser && !isStandalone && pendingTestNotifications.length > 0
      ? pendingTestNotifications[0]
      : null;

  const getTestNotificationTitle = (eventType: string): string => {
    if (eventType === 'test_notification_invite') return 'Quick Notification Test';
    if (eventType === 'guided_voice_tour_invite') return "Rachel's Guided Voice Tour";
    if (eventType === 'new_booking') return 'New Booking Test';
    if (eventType === 'customer_arrival') return 'Client Arrival Test';
    if (eventType === 'booking_end_warning') return 'End of Booking Time Test';
    if (eventType === 'arrival_message') return 'Client Message Test';
    if (eventType === 'appointment_assistant_alert') return 'Appointment Assistant Test';
    return 'Notification Test';
  };

  const dismissBookingAlert = () => {
    stopIncomingAlarm();
    if (newBookingAlert) rememberDismissedBooking(newBookingAlert);
    setNewBookingAlert(null);
  };

  const openNewBooking = () => {
    dismissBookingAlert();
    navigateTo('bookings', '/bookings');
  };

  const dismissRescheduledBookingAlert = () => {
    stopIncomingAlarm();
    setRescheduledBookingAlert(null);
  };

  const openRescheduledBooking = () => {
    dismissRescheduledBookingAlert();
    navigateTo('bookings', '/bookings');
  };

  useEffect(() => {
    if (customerArrivalAlerts.length === 0 && deferredArrivalSessions.length === 0) return;
    const timer = window.setInterval(() => setArrivalNowMs(Date.now()), 15_000);
    return () => window.clearInterval(timer);
  }, [customerArrivalAlerts.length, deferredArrivalSessions.length]);

  useEffect(() => {
    const hasArrivalAlert = customerArrivalAlerts.length > 0;
    const hasFollowupAlert = customerArrivalAlerts.some(item => Boolean(item.followupAlertActive));
    if (hasFollowupAlert) {
      hadFollowupAlertRef.current = true;
      startContinuousArrivalSiren();
    } else if (hadFollowupAlertRef.current) {
      hadFollowupAlertRef.current = false;
      stopIncomingAlarm();
    }
    if (hasArrivalAlert) {
      hadArrivalAlertRef.current = true;
    } else if (hadArrivalAlertRef.current) {
      hadArrivalAlertRef.current = false;
      stopIncomingAlarm();
    }
  }, [customerArrivalAlerts]);

  useEffect(() => () => stopBookingEndRingtone(), []);

  useEffect(() => {
    if (isStandalone || bookingEndWarnings.length === 0) {
      stopBookingEndRingtone();
      return;
    }
    const cycleKeys = bookingEndWarnings.map(
      session => `${session.id}:${session.bookingEndAlarmCount ?? 0}`,
    );
    const hasNewCycle = cycleKeys.some(key => !triggeredBookingEndCyclesRef.current.has(key));
    if (hasNewCycle) {
      cycleKeys.forEach(key => triggeredBookingEndCyclesRef.current.add(key));
      startBookingEndRingtone(30_000);
    }
  }, [bookingEndWarnings, isStandalone]);

  const bookingEndWarning = bookingEndWarnings[0] || null;
  const showBookingEndWarningModal = Boolean(bookingEndWarning && !isStandalone);

  useEffect(() => {
    setBookingEndWarningError(null);
  }, [bookingEndWarning?.id]);

  const acknowledgeBookingEndWarningModal = async () => {
    const warning = bookingEndWarning;
    if (!warning || acknowledgingBookingEndWarning) return;
    setAcknowledgingBookingEndWarning(true);
    setBookingEndWarningError(null);
    try {
      await acknowledgeBookingEndWarning(warning.id);
      stopBookingEndRingtone();
      setBookingEndWarnings(current => current.filter(item => item.id !== warning.id));
      const refreshed = await listArrivalSessions();
      setBookingEndWarnings(
        refreshed.filter(s => Boolean(s.bookingEndAlarmActive) && !s.bookingEndAlarmAckedAt),
      );
    } catch (err) {
      setBookingEndWarningError(err instanceof Error ? err.message : 'Failed to acknowledge warning.');
    } finally {
      setAcknowledgingBookingEndWarning(false);
    }
  };

  const openBookingEndWarningThread = async () => {
    const warning = bookingEndWarning;
    if (!warning) return;
    stopBookingEndRingtone();
    setBookingEndWarningError(null);
    if (isUser || !warning.threadId) {
      const targetUrl = `/arrivals?session=${encodeURIComponent(warning.id)}`;
      setSelectedThreadId(null);
      setView('arrivals');
      window.history.pushState(null, '', targetUrl);
      window.dispatchEvent(new PopStateEvent('popstate'));
    } else {
      setSelectedThreadId(warning.threadId);
      setView('chat');
      window.history.pushState(
        null,
        '',
        `/chat?thread=${encodeURIComponent(warning.threadId)}&arrival=${encodeURIComponent(warning.id)}`,
      );
    }
    try {
      await acknowledgeBookingEndWarning(warning.id);
      setBookingEndWarningError(null);
      setBookingEndWarnings(current => current.filter(item => item.id !== warning.id));
    } catch (err) {
      setBookingEndWarningError(err instanceof Error ? err.message : 'Failed to acknowledge warning.');
    }
  };

  const appointmentAssistantAlert = appointmentAssistantAlerts[0] || null;
  const showAppointmentAssistantModal = Boolean(
    appointmentAssistantAlert && !isStandalone && view !== 'assistant',
  );

  useEffect(() => {
    setAssistantAlertError(null);
  }, [appointmentAssistantAlert?.id]);

  const dismissAppointmentAssistantAlert = async () => {
    const alert = appointmentAssistantAlert;
    if (!alert || acknowledgingAssistantAlert) return;
    setAcknowledgingAssistantAlert(true);
    setAssistantAlertError(null);
    try {
      await acknowledgeAppointmentAssistantAlerts({ alertId: alert.id });
      stopIncomingAlarm();
      setAppointmentAssistantAlerts(current => current.filter(item => item.id !== alert.id));
    } catch (err) {
      setAssistantAlertError(err instanceof Error ? err.message : 'Failed to dismiss alert.');
    } finally {
      setAcknowledgingAssistantAlert(false);
    }
  };

  const openAppointmentAssistantFromAlert = async () => {
    const alert = appointmentAssistantAlert;
    stopIncomingAlarm();
    setAssistantAlertError(null);
    navigateTo('assistant', '/assistant');
    if (!alert) return;
    try {
      await acknowledgeAppointmentAssistantAlerts({ alertId: alert.id });
      setAppointmentAssistantAlerts(current => current.filter(item => item.id !== alert.id));
    } catch (err) {
      setAssistantAlertError(err instanceof Error ? err.message : 'Failed to acknowledge alert.');
    }
  };

  const customerArrivalAlert = customerArrivalAlerts.find(item => !isSessionDeferredNow(item, arrivalNowMs)) || null;
  const customerArrivalWaitedMinutes = customerArrivalAlert?.activatedAt
    ? Math.floor((arrivalNowMs - Date.parse(customerArrivalAlert.activatedAt)) / 60_000)
    : 0;
  const visibleDeferredArrivals = deferredArrivalSessions.filter(
    session => isSessionDeferredNow(session, arrivalNowMs) && !dismissedDeferredIds.includes(session.id),
  );
  const showCustomerArrivalModal = Boolean(
    customerArrivalAlert
      && !isStandalone
      && view !== 'arrivals',
  );

  const openDeferredArrival = (sessionId: string) => {
    const targetUrl = `/arrivals?session=${encodeURIComponent(sessionId)}`;
    setSelectedThreadId(null);
    setView('arrivals');
    window.history.pushState(null, '', targetUrl);
    window.dispatchEvent(new PopStateEvent('popstate'));
  };

  const dismissDeferredArrivalBanner = (sessionId: string) => {
    setDismissedDeferredIds(current => (current.includes(sessionId) ? current : [...current, sessionId]));
  };

  const acknowledgeArrivalAlert = async () => {
    const arrival = customerArrivalAlert;
    if (!arrival || arrival.followupAlertActive || acknowledgingArrivalAlert) return;
    setAcknowledgingArrivalAlert(true);
    stopIncomingAlarm();
    try {
      await acknowledgeArrivalSession(arrival.id);
      markArrivalAlertHandled(arrival, Date.now());
      setCustomerArrivalAlerts(current => {
        const remaining = current.filter(item => item.id !== arrival.id);
        if (remaining.length === 0) stopIncomingAlarm();
        return remaining;
      });
      void dismissArrivalPushNotification(arrival.id);
    } catch (error) {
      console.error('Could not acknowledge arrival alert:', error);
    } finally {
      setAcknowledgingArrivalAlert(false);
    }
  };

  const openArrival = () => {
    const arrival = customerArrivalAlert;
    const isFollowup = Boolean(arrival?.followupAlertActive);
    stopIncomingAlarm();
    if (arrival) {
      markArrivalAlertHandled(arrival, Date.now());
      setCustomerArrivalAlerts(current => current.filter(item => item.id !== arrival.id));
      void dismissArrivalPushNotification(arrival.id);
      void acknowledgeArrivalSession(arrival.id).catch((error) => {
        console.error('Could not acknowledge arrival session when opening conversation:', error);
      });
    }
    if (isFollowup || isUser || !arrival?.threadId) {
      const targetUrl = arrival?.id
        ? `/arrivals?session=${encodeURIComponent(arrival.id)}`
        : '/arrivals';
      setSelectedThreadId(null);
      setView('arrivals');
      window.history.pushState(null, '', targetUrl);
      window.dispatchEvent(new PopStateEvent('popstate'));
      return;
    }
    setSelectedThreadId(arrival.threadId);
    setView('chat');
    window.history.pushState(
      null,
      '',
      `/chat?thread=${encodeURIComponent(arrival.threadId)}&arrival=${encodeURIComponent(arrival.id)}`,
    );
  };

  const isUserBookingsHub = isUser && (view === 'bookings' || view === 'arrivals' || view === 'tally');
  const isHubToday = hubDateStr === getTodayHobartISO();

  const portalShell = (
    <div className={`flex w-full flex-col bg-slate-900 ${isEmbeddedBooking ? 'min-h-0 overflow-visible' : 'h-[100dvh] overflow-hidden'}`}>

      {/* Top Portal Header (Desktop) */}
      {!isStandalone && (
        <header className="hidden sm:flex bg-slate-900 text-white px-4 py-2.5 justify-between items-center gap-3 shadow-md select-none z-30 shrink-0">
          {isUser && (
            <div className="flex items-center gap-2">
              <div className="bg-indigo-600 p-1.5 rounded-lg shrink-0">
                <Smartphone className="w-4 h-4" />
              </div>
              <span className="font-extrabold text-xs sm:text-sm tracking-wider uppercase whitespace-nowrap">
                User Workspace
              </span>
            </div>
          )}

          {isUser ? (
            <div className="flex bg-slate-800 p-1 rounded-lg border border-slate-700 overflow-x-auto max-w-full shrink-0">
              <button
                data-testid="user-header-bookings-tab"
                onClick={() => navigateTo('bookings', '/bookings')}
                className={`flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-semibold transition-all cursor-pointer border border-transparent whitespace-nowrap ${
                  isUserBookingsHub
                    ? 'bg-indigo-600 text-white shadow'
                    : 'text-slate-400 hover:text-white'
                }`}
              >
                <CalendarCheck className="w-3.5 h-3.5" />
                Bookings
              </button>
              <button
                data-testid="user-nav-availability-tab"
                onClick={() => navigateTo('availability', '/availability')}
                className={`flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-semibold transition-all cursor-pointer border border-transparent whitespace-nowrap ${
                  view === 'availability'
                    ? 'bg-rose-600 text-white shadow'
                    : 'text-slate-400 hover:text-white'
                }`}
              >
                <Clock className="w-3.5 h-3.5" />
                Availability
              </button>
              <button
                data-testid="nav-assistant-tab"
                onClick={() => navigateTo('assistant', '/assistant')}
                className={`flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-semibold transition-all cursor-pointer border border-transparent whitespace-nowrap ${
                  view === 'assistant'
                    ? 'bg-amber-500 text-slate-950 shadow font-bold'
                    : 'text-slate-400 hover:text-white'
                }`}
              >
                <Sparkles className="w-3.5 h-3.5" />
                Assistant
                {appointmentAssistantAlerts.length > 0 && (
                  <span
                    data-testid="nav-assistant-badge"
                    className="ml-0.5 inline-flex h-4 min-w-[16px] items-center justify-center rounded-full bg-rose-500 px-1 text-[10px] font-black text-white"
                  >
                    {appointmentAssistantAlerts.length}
                  </span>
                )}
              </button>
            </div>
          ) : (
            <div className="flex min-w-0 bg-slate-800 p-1 rounded-lg border border-slate-700 overflow-x-auto max-w-full">
              <button
                onClick={() => navigateTo('agent', '/')}
                className={`flex items-center gap-1.5 px-3 py-1.5 rounded-md text-[11px] sm:text-xs font-semibold transition-all cursor-pointer border border-transparent whitespace-nowrap ${
                  view === 'agent'
                    ? 'bg-indigo-600 text-white shadow'
                    : 'text-slate-400 hover:text-white'
                }`}
              >
                <UserCheck className="w-3.5 h-3.5" />
                Agent Console
              </button>
              <button
                onClick={() => navigateTo('runner', '/agent-console')}
                className={`flex items-center gap-1.5 px-3 py-1.5 rounded-md text-[11px] sm:text-xs font-semibold transition-all cursor-pointer border border-transparent whitespace-nowrap ${
                  view === 'runner'
                    ? 'bg-indigo-600 text-white shadow'
                    : 'text-slate-400 hover:text-white'
                }`}
              >
                <SquareTerminal className="w-3.5 h-3.5" />
                Coding Agent
              </button>
              <button
                onClick={() => navigateTo('chat', '/chat')}
                className={`flex items-center gap-1.5 px-3 py-1.5 rounded-md text-[11px] sm:text-xs font-semibold transition-all cursor-pointer border border-transparent whitespace-nowrap ${
                  view === 'chat'
                    ? 'bg-indigo-600 text-white shadow'
                    : 'text-slate-400 hover:text-white'
                }`}
              >
                <MessagesSquare className="w-3.5 h-3.5" />
                Messages
              </button>
              <button
                onClick={() => navigateTo('customer', '/sim')}
                className={`flex items-center gap-1.5 px-3 py-1.5 rounded-md text-[11px] sm:text-xs font-semibold transition-all cursor-pointer border border-transparent whitespace-nowrap ${
                  view === 'customer'
                    ? 'bg-indigo-600 text-white shadow'
                    : 'text-slate-400 hover:text-white'
                }`}
              >
                <Smartphone className="w-3.5 h-3.5" />
                SMS Sim
              </button>
              <button
                onClick={() => navigateTo('bootcamp', '/bootcamp')}
                className={`flex items-center gap-1.5 px-3 py-1.5 rounded-md text-[11px] sm:text-xs font-semibold transition-all cursor-pointer border border-transparent whitespace-nowrap ${
                  view === 'bootcamp'
                    ? 'bg-indigo-600 text-white shadow'
                    : 'text-slate-400 hover:text-white'
                }`}
              >
                <Bot className="w-3.5 h-3.5" />
                Boot Camp
              </button>
              <button
                data-testid="nav-arrivals-tab"
                onClick={() => navigateTo('arrivals', '/arrivals')}
                className={`flex items-center gap-1.5 px-3 py-1.5 rounded-md text-[11px] sm:text-xs font-semibold transition-all cursor-pointer border border-transparent whitespace-nowrap ${
                  view === 'arrivals' ? 'bg-emerald-600 text-white shadow' : 'text-slate-400 hover:text-white'
                }`}
              >
                <DoorOpen className="w-3.5 h-3.5" />
                Arrivals
              </button>
              <button
                data-testid="nav-assistant-tab"
                onClick={() => navigateTo('assistant', '/assistant')}
                className={`flex items-center gap-1.5 px-3 py-1.5 rounded-md text-[11px] sm:text-xs font-semibold transition-all cursor-pointer border border-transparent whitespace-nowrap ${
                  view === 'assistant' ? 'bg-amber-500 text-slate-950 shadow font-bold' : 'text-slate-400 hover:text-white'
                }`}
              >
                <Sparkles className="w-3.5 h-3.5" />
                Assistant
                {appointmentAssistantAlerts.length > 0 && (
                  <span
                    data-testid="nav-assistant-badge"
                    className="ml-0.5 inline-flex h-4 min-w-[16px] items-center justify-center rounded-full bg-rose-500 px-1 text-[10px] font-black text-white"
                  >
                    {appointmentAssistantAlerts.length}
                  </span>
                )}
              </button>
              <button
                onClick={() => navigateTo('bookings', '/bookings')}
                className={`flex items-center gap-1.5 px-3 py-1.5 rounded-md text-[11px] sm:text-xs font-semibold transition-all cursor-pointer border border-transparent whitespace-nowrap ${
                  view === 'bookings'
                    ? 'bg-indigo-600 text-white shadow'
                    : 'text-slate-400 hover:text-white'
                }`}
              >
                <CalendarCheck className="w-3.5 h-3.5" />
                Bookings
              </button>
              <button
                data-testid="nav-tally-tab"
                onClick={() => navigateTo('tally', '/tally')}
                className={`flex items-center gap-1.5 px-3 py-1.5 rounded-md text-[11px] sm:text-xs font-semibold transition-all cursor-pointer border border-transparent whitespace-nowrap ${
                  view === 'tally'
                    ? 'bg-emerald-600 text-white shadow'
                    : 'text-slate-400 hover:text-white'
                }`}
              >
                <ReceiptText className="w-3.5 h-3.5" />
                Daily Tally
              </button>
              <button
                onClick={() => navigateTo('booking', '/booking')}
                className={`flex items-center gap-1.5 px-3 py-1.5 rounded-md text-[11px] sm:text-xs font-semibold transition-all cursor-pointer border border-transparent whitespace-nowrap ${
                  view === 'booking'
                    ? 'bg-indigo-600 text-white shadow'
                    : 'text-slate-400 hover:text-white'
                }`}
              >
                <Calendar className="w-3.5 h-3.5" />
                Booking Form
              </button>
              <button
                onClick={() => navigateTo('settings', '/settings')}
                className={`flex items-center gap-1.5 px-3 py-1.5 rounded-md text-[11px] sm:text-xs font-semibold transition-all cursor-pointer border border-transparent whitespace-nowrap ${
                  view === 'settings'
                    ? 'bg-indigo-600 text-white shadow'
                    : 'text-slate-400 hover:text-white'
                }`}
              >
                <Settings className="w-3.5 h-3.5" />
                System Settings
              </button>
            </div>
          )}

          <div className="flex items-center gap-2 shrink-0">
            {!isUser && (
              <div className="flex items-center gap-1.5">
                <div className="relative" ref={adminUserLogRef}>
                  <button
                    type="button"
                    data-testid="admin-user-status-light"
                    aria-expanded={adminUserLogOpen}
                    aria-haspopup="dialog"
                    onClick={() => {
                      setAdminUserLogOpen((prev) => {
                        const next = !prev;
                        if (next) void refreshAdminUserStatus();
                        return next;
                      });
                    }}
                    className="flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900/90 px-2.5 py-2 text-[11px] font-bold text-slate-200 hover:bg-slate-800 hover:text-white cursor-pointer whitespace-nowrap"
                    title={
                      adminUserStatus?.userOnline
                        ? `User Online (${adminUserStatus.activeUserConnections} active) — click for login/logout log`
                        : 'User Offline — click for login/logout log'
                    }
                  >
                    <span
                      className={`h-2.5 w-2.5 rounded-full shrink-0 ${
                        adminUserStatus?.userOnline === true
                          ? 'bg-emerald-400 shadow-[0_0_8px_rgba(52,211,153,0.8)]'
                          : 'bg-rose-500 shadow-[0_0_8px_rgba(244,63,94,0.7)]'
                      }`}
                    />
                    <span>User</span>
                  </button>
                  {adminUserLogOpen && (
                    <div
                      role="dialog"
                      aria-label="User online status and session log"
                      data-testid="admin-user-session-log-popover"
                      className="absolute right-0 top-full mt-2 w-80 sm:w-96 rounded-xl border border-slate-700 bg-slate-900 text-slate-100 shadow-2xl z-50 overflow-hidden"
                    >
                      <div className="flex items-center justify-between gap-2 px-3.5 py-2.5 border-b border-slate-800 bg-slate-950/70">
                        <div className="flex items-center gap-2 min-w-0">
                          <span
                            className={`h-2.5 w-2.5 rounded-full shrink-0 ${
                              adminUserStatus?.userOnline === true
                                ? 'bg-emerald-400 shadow-[0_0_8px_rgba(52,211,153,0.8)]'
                                : 'bg-rose-500 shadow-[0_0_8px_rgba(244,63,94,0.7)]'
                            }`}
                          />
                          <span
                            className={`text-xs font-bold truncate ${
                              adminUserStatus?.userOnline === true ? 'text-emerald-300' : 'text-rose-300'
                            }`}
                          >
                            {adminUserStatus?.userOnline === true
                              ? `User Online (${adminUserStatus.activeUserConnections} active)`
                              : 'User Offline'}
                          </span>
                        </div>
                        <button
                          type="button"
                          onClick={() => void refreshAdminUserStatus()}
                          disabled={adminUserStatusRefreshing}
                          className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-800 px-2 py-1 text-[11px] font-semibold text-slate-200 hover:bg-slate-700 disabled:opacity-50 cursor-pointer shrink-0"
                        >
                          <RefreshCw className={`h-3 w-3 ${adminUserStatusRefreshing ? 'animate-spin' : ''}`} />
                          Refresh
                        </button>
                      </div>
                      {adminUserStatusError && (
                        <div className="px-3.5 py-2 text-[11px] text-rose-300 bg-rose-950/60 border-b border-rose-800/60">
                          {adminUserStatusError}
                        </div>
                      )}
                      <div className="px-3.5 py-2 border-b border-slate-800/80 text-[11px] text-slate-400 flex flex-col gap-0.5">
                        <div>
                          <span className="font-semibold text-slate-300">Last login:</span>{' '}
                          {adminUserStatus?.lastUserLoginAt
                            ? `${formatHobartSessionTime(adminUserStatus.lastUserLoginAt)}${adminUserStatus.lastUserLoginDevice ? ` · ${adminUserStatus.lastUserLoginDevice}` : ''}`
                            : 'Never'}
                        </div>
                        {adminUserStatus?.lastUserLogoutAt && (
                          <div>
                            <span className="font-semibold text-slate-300">Last logout:</span>{' '}
                            {formatHobartSessionTime(adminUserStatus.lastUserLogoutAt)}
                          </div>
                        )}
                      </div>
                      <div className="max-h-72 overflow-y-auto divide-y divide-slate-800/80">
                        {!adminUserStatus || adminUserStatus.userLoginHistory.length === 0 ? (
                          <div className="px-3.5 py-6 text-center text-xs text-slate-400">
                            No user login/logout activity recorded yet.
                          </div>
                        ) : (
                          adminUserStatus.userLoginHistory.map((entry, idx) => {
                            const pill = sessionEventPill(entry.event);
                            return (
                              <div key={`${entry.at}-${entry.event || 'login'}-${idx}`} className="px-3.5 py-2 flex flex-col gap-1">
                                <div className="flex items-center justify-between gap-2">
                                  <span className={`inline-flex items-center rounded border px-1.5 py-0.5 text-[10px] font-bold ${pill.cls}`}>
                                    {pill.label}
                                  </span>
                                  <span className="text-[11px] text-slate-300 font-medium tabular-nums">
                                    {formatHobartSessionTime(entry.at)}
                                  </span>
                                </div>
                                <div className="flex items-center justify-between gap-2 text-[11px] text-slate-400">
                                  <span className="font-mono text-slate-300 truncate">{entry.username || 'user'}</span>
                                  <span className="truncate">{entry.device || 'Unknown device'}</span>
                                </div>
                                {entry.detail && (
                                  <div className="text-[10px] text-rose-300/90 truncate" title={entry.detail}>
                                    {entry.detail}
                                  </div>
                                )}
                              </div>
                            );
                          })
                        )}
                      </div>
                    </div>
                  )}
                </div>
                {userAlarmStatus && (
                  <span
                    role={userAlarmStatus.tone === 'error' ? 'alert' : 'status'}
                    data-testid="admin-user-alarm-status"
                    className={`max-w-[200px] truncate rounded-md border px-2 py-1 text-[11px] font-semibold ${
                      userAlarmStatus.tone === 'error'
                        ? 'border-rose-600/80 bg-rose-950/90 text-rose-200'
                        : 'border-emerald-600/70 bg-emerald-950/80 text-emerald-200'
                    }`}
                    title={userAlarmStatus.message}
                  >
                    {userAlarmStatus.message}
                  </span>
                )}
                <button
                  type="button"
                  data-testid="admin-user-alarm-on-button"
                  disabled={userAlarmBusy !== null}
                  onClick={openUserAlarmModal}
                  className="flex items-center gap-1.5 rounded-lg border border-amber-500/80 bg-amber-950/70 px-2.5 py-2 text-[11px] font-bold text-amber-200 hover:bg-amber-900/90 hover:text-white disabled:opacity-50 cursor-pointer whitespace-nowrap"
                  title="Remotely sound continuous alarm on the User App phone"
                >
                  <BellRing className="h-3.5 w-3.5" />
                  {userAlarmBusy === 'trigger' ? 'Turning On…' : 'User Alarm On'}
                </button>
                <button
                  type="button"
                  data-testid="admin-user-alarm-off-button"
                  disabled={userAlarmBusy !== null}
                  onClick={() => void handleSilenceUserPhoneAlarm()}
                  className="flex items-center gap-1.5 rounded-lg border border-rose-500 bg-rose-600 px-2.5 py-2 text-[11px] font-bold text-white shadow-sm hover:bg-rose-500 disabled:opacity-50 cursor-pointer whitespace-nowrap"
                  title="Immediately silence all active alarms on the User App phone"
                >
                  <BellOff className="h-3.5 w-3.5" />
                  {userAlarmBusy === 'silence' ? 'Silencing…' : 'Silence Alarm'}
                </button>
              </div>
            )}
            {isUser && (
              <>
                <button
                  type="button"
                  data-testid="user-guide-button"
                  onClick={() => setUserGuideOpen(true)}
                  className="flex items-center gap-1.5 rounded-lg border border-indigo-700 bg-indigo-950/60 px-2.5 py-2 text-[11px] font-bold text-indigo-200 hover:bg-indigo-900 cursor-pointer"
                  title="Open User App Guide"
                >
                  <HelpCircle className="h-3.5 w-3.5" /> Guide
                </button>
                <button
                  type="button"
                  data-testid="user-voice-alert-button"
                  onClick={openVoiceAlertModal}
                  className="flex items-center gap-1.5 rounded-lg border border-rose-700 bg-rose-950/60 px-2.5 py-2 text-[11px] font-bold text-rose-200 hover:bg-rose-900 cursor-pointer"
                  title="Voice-Activated Alert Settings"
                >
                  <Mic className="h-3.5 w-3.5" /> Voice Alert
                </button>
              </>
            )}
            {nativeBridge && (
              <button
                onClick={() => nativeBridge.openDeviceReadiness?.()}
                className="flex items-center gap-1.5 rounded-lg border border-teal-700 bg-teal-950/60 px-2.5 py-2 text-[11px] font-bold text-teal-200 hover:bg-teal-900"
                title="Device Alerts & Permissions"
              >
                <ShieldAlert className="h-3.5 w-3.5" /> Device Alerts
              </button>
            )}
            {canLogout && (
              <button
                data-testid="header-logout-button"
                onClick={onLogout}
                className="flex items-center gap-1.5 rounded-lg border border-slate-700 px-2.5 py-2 text-[11px] font-bold text-slate-300 hover:bg-slate-800 hover:text-white cursor-pointer"
                title="Log out"
              >
                <LogOut className="h-3.5 w-3.5" /> Log out
              </button>
            )}
          </div>
        </header>
      )}

      {/* View content shares the viewport with the mobile nav, so no duplicate spacer is needed. */}
      <main className={`${isEmbeddedBooking ? 'flex flex-col overflow-visible' : isStandaloneArrival ? 'min-h-0 flex-1 flex flex-col overflow-y-auto' : 'min-h-0 flex-1 flex flex-col overflow-hidden'}`}>
        {!isUser && view === 'agent' && <SmsTriageDashboard />}
        {!isUser && view === 'runner' && (
          <Suspense fallback={<div className="flex flex-1 items-center justify-center bg-slate-950 text-sm font-bold text-slate-400">Loading Coding Agent…</div>}>
            <AgentConsole />
          </Suspense>
        )}
        {!isUser && view === 'customer' && <SmsClientView />}
        {!isUser && view === 'settings' && <SettingsView />}
        {!isUser && view === 'booking' && <CustomerBookingView />}
        {isUserBookingsHub && (
          <div data-testid="user-bookings-hub" className="flex h-full min-h-0 flex-1 flex-col overflow-hidden bg-slate-50">
            {/* Compact Tally-Style Unified Hub Header */}
            <div className="shrink-0 border-b border-slate-200 bg-white px-3 py-2 shadow-2xs sm:px-5">
              {/* Row 1: Bookings | Arrivals | Tally 1-row pill switcher */}
              <div
                role="tablist"
                aria-label="Bookings hub views"
                className="grid grid-cols-3 gap-1 rounded-xl border border-slate-200 bg-slate-100 p-0.5 sm:inline-flex sm:w-auto"
              >
                <button
                  type="button"
                  role="tab"
                  aria-selected={view === 'bookings'}
                  data-testid="user-nav-bookings-tab"
                  onClick={() => navigateTo('bookings', '/bookings')}
                  className={`flex items-center justify-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-bold transition-all cursor-pointer whitespace-nowrap ${
                    view === 'bookings'
                      ? 'bg-indigo-600 text-white shadow-xs'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  <CalendarCheck className="h-3.5 w-3.5 shrink-0" />
                  Bookings
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={view === 'arrivals'}
                  data-testid="user-nav-arrivals-tab"
                  onClick={() => navigateTo('arrivals', '/arrivals')}
                  className={`flex items-center justify-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-bold transition-all cursor-pointer whitespace-nowrap ${
                    view === 'arrivals'
                      ? 'bg-emerald-600 text-white shadow-xs'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  <DoorOpen className="h-3.5 w-3.5 shrink-0" />
                  Arrivals
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={view === 'tally'}
                  data-testid="user-nav-tally-tab"
                  onClick={() => navigateTo('tally', '/tally')}
                  className={`flex items-center justify-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-bold transition-all cursor-pointer whitespace-nowrap ${
                    view === 'tally'
                      ? 'bg-emerald-600 text-white shadow-xs'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  <ReceiptText className="h-3.5 w-3.5 shrink-0" />
                  Tally
                </button>
              </div>

              {/* Row 2: Shared Hobart Date Picker */}
              <div className="mt-1.5 flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center rounded-xl border border-slate-200 bg-slate-50 p-0.5">
                  <button
                    type="button"
                    aria-label="Previous day"
                    data-testid="hub-prev-day-btn"
                    onClick={() => setHubDateStr(prev => shiftHobartDateISO(prev, -1))}
                    className="flex h-7 w-7 items-center justify-center rounded-lg text-slate-600 transition-colors hover:bg-white hover:text-slate-900 cursor-pointer"
                    title="Previous day"
                  >
                    <ChevronLeft className="h-4 w-4" />
                  </button>
                  <label className="relative flex items-center px-1">
                    <CalendarDays className="pointer-events-none mr-1 h-3.5 w-3.5 text-slate-400" />
                    <input
                      type="date"
                      aria-label="Select Hobart date"
                      data-testid="hub-date-input"
                      value={hubDateStr}
                      onChange={(event) => {
                        if (event.target.value) {
                          setHubDateStr(event.target.value);
                        }
                      }}
                      className="bg-transparent py-0.5 text-xs font-bold text-slate-800 focus:outline-none cursor-pointer"
                    />
                  </label>
                  <button
                    type="button"
                    aria-label="Next day"
                    data-testid="hub-next-day-btn"
                    onClick={() => setHubDateStr(prev => shiftHobartDateISO(prev, 1))}
                    className="flex h-7 w-7 items-center justify-center rounded-lg text-slate-600 transition-colors hover:bg-white hover:text-slate-900 cursor-pointer"
                    title="Next day"
                  >
                    <ChevronRight className="h-4 w-4" />
                  </button>
                </div>

                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    data-testid="hub-today-btn"
                    onClick={() => setHubDateStr(getTodayHobartISO())}
                    disabled={isHubToday}
                    className={`rounded-xl border px-2.5 py-1 text-xs font-bold transition-colors ${
                      isHubToday
                        ? 'border-slate-200 bg-slate-100 text-slate-400 cursor-default'
                        : 'border-indigo-200 bg-indigo-50 text-indigo-700 hover:bg-indigo-100 cursor-pointer'
                    }`}
                  >
                    Today
                  </button>
                  <button
                    type="button"
                    data-testid="hub-refresh-btn"
                    onClick={() => setHubRefreshKey(k => k + 1)}
                    className="flex items-center gap-1 rounded-xl border border-slate-200 bg-white px-2.5 py-1 text-xs font-bold text-slate-700 transition-colors hover:bg-slate-50 cursor-pointer"
                    title="Refresh current view"
                  >
                    <RefreshCw className="h-3.5 w-3.5" />
                    <span className="hidden sm:inline">Refresh</span>
                  </button>
                </div>
              </div>
            </div>

            {/* Active Hub Child View */}
            <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
              {view === 'bookings' && (
                <BookingsView
                  onOpenThread={selectThread}
                  role="user"
                  selectedDateStr={hubDateStr}
                  embeddedInHub
                  refreshKey={hubRefreshKey}
                  onOpenArrivalSession={openArrivalSessionById}
                />
              )}
              {view === 'arrivals' && (
                <ArrivalProviderView
                  role="user"
                  selectedDateStr={hubDateStr}
                  hideHeader
                  refreshKey={hubRefreshKey}
                  onSyncDate={setHubDateStr}
                />
              )}
              {view === 'tally' && (
                <DailyTallyView
                  selectedDateStr={hubDateStr}
                  hideHeader
                  refreshKey={hubRefreshKey}
                />
              )}
            </div>
          </div>
        )}
        {isUser && view === 'availability' && (
          <div className="flex h-full min-h-0 flex-1 flex-col overflow-hidden bg-white">
            <AvailabilityScheduleView />
          </div>
        )}
        {!isUser && view === 'bookings' && (
          <BookingsView
            onOpenThread={selectThread}
            role="admin"
            onOpenArrivalSession={openArrivalSessionById}
          />
        )}
        {!isUser && view === 'tally' && (
          <div className="flex h-full min-h-0 flex-1 flex-col overflow-hidden">
            <DailyTallyView />
          </div>
        )}
        {!isUser && view === 'chat' && <MobileInboxView selectedId={selectedThreadId} setSelectedId={selectThread} />}
        {!isUser && view === 'bootcamp' && <BootcampErrorBoundary><BootcampView /></BootcampErrorBoundary>}
        {view === 'arrival' && <ArrivalClientView />}
        {view === 'call' && <ArrivalCallView />}
        {!isUser && view === 'arrivals' && <ArrivalProviderView role="admin" />}
        {view === 'assistant' && <AppointmentAssistantView role={isUser ? 'user' : 'admin'} />}
      </main>

      {/* Mobile Bottom Navigation Bar (the final row of the full-height app) */}
      {!isStandalone && (
        <nav data-testid="mobile-bottom-nav" className="flex h-16 w-full shrink-0 border-t border-slate-800 bg-slate-900 text-white shadow-lg sm:hidden z-40 select-none">
          <div className="flex w-full items-center justify-around px-1 overflow-x-auto">
            {(isUser
              ? [
                  {
                    id: 'user-bookings',
                    active: isUserBookingsHub,
                    label: 'Bookings',
                    icon: <CalendarCheck className="w-4.5 h-4.5" />,
                    action: () => navigateTo('bookings', '/bookings'),
                  },
                  {
                    id: 'user-availability',
                    active: view === 'availability',
                    label: 'Availability',
                    icon: <Clock className="w-4.5 h-4.5" />,
                    action: () => navigateTo('availability', '/availability'),
                  },
                  {
                    id: 'user-assistant',
                    active: view === 'assistant',
                    label: 'Assistant',
                    icon: <Sparkles className="w-4.5 h-4.5" />,
                    action: () => navigateTo('assistant', '/assistant'),
                    badge: appointmentAssistantAlerts.length,
                  },
                  {
                    id: 'user-guide',
                    active: userGuideOpen,
                    label: 'Guide',
                    icon: <HelpCircle className="w-4.5 h-4.5" />,
                    action: () => setUserGuideOpen(true),
                  },
                  ...(nativeBridge
                    ? [
                        {
                          id: 'device-alerts',
                          active: false,
                          label: 'Device Alerts',
                          icon: <ShieldAlert className="w-4.5 h-4.5" />,
                          action: () => nativeBridge.openDeviceReadiness?.(),
                        },
                      ]
                    : []),
                  ...(canLogout
                    ? [
                        {
                          id: 'user-logout',
                          active: false,
                          label: 'Log out',
                          icon: <LogOut className="w-4.5 h-4.5" />,
                          action: onLogout,
                        },
                      ]
                    : []),
                ]
              : [
                  { id: 'agent', active: view === 'agent', label: 'Console', icon: <UserCheck className="w-4.5 h-4.5" />, action: () => navigateTo('agent', '/') },
                  { id: 'runner', active: view === 'runner', label: 'Agent', icon: <SquareTerminal className="w-4.5 h-4.5" />, action: () => navigateTo('runner', '/agent-console') },
                  { id: 'chat', active: view === 'chat', label: 'Messages', icon: <MessagesSquare className="w-4.5 h-4.5" />, action: () => navigateTo('chat', '/chat') },
                  { id: 'customer', active: view === 'customer', label: 'SMS Sim', icon: <Smartphone className="w-4.5 h-4.5" />, action: () => navigateTo('customer', '/sim') },
                  { id: 'bootcamp', active: view === 'bootcamp', label: 'Camp', icon: <Bot className="w-4.5 h-4.5" />, action: () => navigateTo('bootcamp', '/bootcamp') },
                  { id: 'bookings', active: view === 'bookings', label: 'Bookings', icon: <CalendarCheck className="w-4.5 h-4.5" />, action: () => navigateTo('bookings', '/bookings') },
                  { id: 'tally', active: view === 'tally', label: 'Tally', icon: <ReceiptText className="w-4.5 h-4.5" />, action: () => navigateTo('tally', '/tally') },
                  { id: 'arrivals', active: view === 'arrivals', label: 'Arrivals', icon: <DoorOpen className="w-4.5 h-4.5" />, action: () => navigateTo('arrivals', '/arrivals'), badge: 0 },
                  { id: 'assistant', active: view === 'assistant', label: 'Assistant', icon: <Sparkles className="w-4.5 h-4.5" />, action: () => navigateTo('assistant', '/assistant'), badge: appointmentAssistantAlerts.length },
                  { id: 'booking', active: view === 'booking', label: 'Form', icon: <Calendar className="w-4.5 h-4.5" />, action: () => navigateTo('booking', '/booking') },
                  { id: 'settings', active: view === 'settings', label: 'Settings', icon: <Settings className="w-4.5 h-4.5" />, action: () => navigateTo('settings', '/settings') },
                  { id: 'logout', active: false, label: 'Log out', icon: <LogOut className="w-4.5 h-4.5" />, action: onLogout },
                ]
            ).map((tab) => (
              <button
                key={tab.id}
                onClick={tab.action}
                className={`relative flex flex-col items-center justify-center flex-1 min-w-[54px] py-1 transition-colors cursor-pointer bg-transparent border-none ${
                  tab.active ? 'text-indigo-400 font-bold' : 'text-slate-400'
                }`}
              >
                <div className="relative mb-0.5">
                  {tab.icon}
                  {'badge' in tab && typeof tab.badge === 'number' && tab.badge > 0 && (
                    <span className="absolute -right-2 -top-1.5 inline-flex h-4 min-w-[16px] items-center justify-center rounded-full bg-rose-500 px-1 text-[9px] font-black text-white">
                      {tab.badge}
                    </span>
                  )}
                </div>
                <span className="text-[9.5px] tracking-tight">{tab.label}</span>
              </button>
            ))}
          </div>
        </nav>
      )}

      {isUser && userGuideOpen && !isStandalone && (
        <UserGuideModal onClose={() => setUserGuideOpen(false)} />
      )}

      {isUser && voiceAlertModalOpen && !isStandalone && (
        <div
          data-testid="user-voice-alert-modal"
          className="fixed inset-0 z-[75] flex items-center justify-center bg-slate-950/75 p-4 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          aria-labelledby="user-voice-alert-title"
        >
          <form
            onSubmit={handleSaveVoiceAlert}
            className="w-full max-w-md overflow-hidden rounded-2xl border border-slate-200 bg-white text-slate-900 shadow-2xl"
          >
            <div className="flex items-center justify-between border-b border-slate-200 bg-slate-50 px-5 py-4">
              <div className="flex items-center gap-2">
                <Mic className="h-4 w-4 text-rose-600" />
                <h2 id="user-voice-alert-title" className="text-sm font-black text-slate-800">
                  Voice-Activated Alert Settings
                </h2>
              </div>
              <button
                type="button"
                onClick={() => setVoiceAlertModalOpen(false)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-200 hover:text-slate-700 cursor-pointer"
                aria-label="Close voice alert settings"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="space-y-4 p-5 text-xs">
              {voiceAlertLoading ? (
                <p className="py-4 text-center text-xs font-semibold text-slate-500">Loading voice alert settings…</p>
              ) : (
                <>
                  <div className="flex items-center justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50/50 p-3">
                    <div>
                      <p className="font-bold text-slate-800">Offline Voice Trigger</p>
                      <p className="text-[11px] text-slate-500">
                        Listen offline for the trigger phrase and speak deterrence messages aloud.
                      </p>
                    </div>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={voiceAlertForm.voiceTriggerEnabled}
                      aria-label="Enable Voice-Activated Alert"
                      data-testid="user-voice-alert-enabled"
                      onClick={() => {
                        setVoiceAlertSaved(false);
                        setVoiceAlertForm(prev => ({ ...prev, voiceTriggerEnabled: !prev.voiceTriggerEnabled }));
                      }}
                      className={`relative h-6 w-11 shrink-0 rounded-full border-none p-0 transition-colors cursor-pointer ${voiceAlertForm.voiceTriggerEnabled ? 'bg-rose-600' : 'bg-slate-300'}`}
                    >
                      <span className={`absolute left-0.5 top-0.5 h-5 w-5 rounded-full bg-white shadow-sm transition-transform ${voiceAlertForm.voiceTriggerEnabled ? 'translate-x-5' : 'translate-x-0'}`} />
                    </button>
                  </div>

                  <label className="block space-y-1">
                    <span className="text-[10px] font-bold uppercase tracking-wider text-slate-600">Trigger Phrase</span>
                    <input
                      type="text"
                      data-testid="user-voice-alert-phrase"
                      value={voiceAlertForm.voiceTriggerPhrase}
                      onChange={(e) => {
                        setVoiceAlertSaved(false);
                        setVoiceAlertForm(prev => ({ ...prev, voiceTriggerPhrase: e.target.value }));
                      }}
                      placeholder="emergency"
                      className="w-full rounded-lg border border-slate-300 bg-white p-2.5 text-xs focus:outline-none focus:ring-2 focus:ring-rose-500"
                    />
                  </label>

                  <label className="block space-y-1">
                    <span className="text-[10px] font-bold uppercase tracking-wider text-slate-600">Deterrence Message 1</span>
                    <textarea
                      rows={2}
                      data-testid="user-voice-alert-message-1"
                      value={voiceAlertForm.voiceTriggerMessage1}
                      onChange={(e) => {
                        setVoiceAlertSaved(false);
                        setVoiceAlertForm(prev => ({ ...prev, voiceTriggerMessage1: e.target.value }));
                      }}
                      placeholder={DEFAULT_VOICE_TRIGGER_MESSAGE_1}
                      className="w-full rounded-lg border border-slate-300 bg-white p-2.5 text-xs focus:outline-none focus:ring-2 focus:ring-rose-500"
                    />
                  </label>

                  <label className="block space-y-1">
                    <span className="text-[10px] font-bold uppercase tracking-wider text-slate-600">Deterrence Message 2</span>
                    <textarea
                      rows={2}
                      data-testid="user-voice-alert-message-2"
                      value={voiceAlertForm.voiceTriggerMessage2}
                      onChange={(e) => {
                        setVoiceAlertSaved(false);
                        setVoiceAlertForm(prev => ({ ...prev, voiceTriggerMessage2: e.target.value }));
                      }}
                      placeholder={DEFAULT_VOICE_TRIGGER_MESSAGE_2}
                      className="w-full rounded-lg border border-slate-300 bg-white p-2.5 text-xs focus:outline-none focus:ring-2 focus:ring-rose-500"
                    />
                  </label>
                </>
              )}

              {voiceAlertError && (
                <p className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-bold text-rose-700">
                  {voiceAlertError}
                </p>
              )}
              {voiceAlertSaved && (
                <p className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs font-bold text-emerald-700">
                  Voice alert settings saved.
                </p>
              )}
            </div>

            <div className="flex items-center justify-end gap-2 border-t border-slate-200 bg-slate-50 px-5 py-3">
              <button
                type="button"
                onClick={() => setVoiceAlertModalOpen(false)}
                className="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-bold text-slate-700 hover:bg-slate-100 cursor-pointer"
              >
                Close
              </button>
              <button
                type="submit"
                data-testid="user-voice-alert-save"
                disabled={voiceAlertLoading || voiceAlertSaving}
                className="rounded-lg bg-rose-600 px-4 py-2 text-xs font-bold text-white hover:bg-rose-700 disabled:opacity-50 cursor-pointer"
              >
                {voiceAlertSaving ? 'Saving...' : 'Save Settings'}
              </button>
            </div>
          </form>
        </div>
      )}

      {newBookingAlert && !isStandalone && !nativeBridge && (
        <div className="fixed inset-0 z-[80] flex items-center justify-center bg-slate-950/75 p-4 backdrop-blur-sm" role="dialog" aria-modal="true" aria-labelledby="new-booking-title">
          <div className="w-full max-w-sm overflow-hidden rounded-3xl border-4 border-amber-400 bg-white text-center shadow-2xl">
            <div className="bg-amber-400 px-5 py-5 text-slate-950">
              <BellRing className="mx-auto h-12 w-12 animate-bounce" />
              <h2 id="new-booking-title" className="mt-2 text-2xl font-black uppercase tracking-tight">New Booking</h2>
            </div>
            <div className="space-y-2 px-6 py-5 text-slate-800">
              <p className="text-lg font-black">
                {isUser ? redactPhoneText(newBookingAlert.summary || 'Appointment') : (newBookingAlert.summary || 'Appointment')}
              </p>
              <p className="text-sm font-bold">{new Date(newBookingAlert.startTime).toLocaleString([], { weekday: 'short', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' })}</p>
              {!isUser && newBookingAlert.customerPhone && <p className="text-sm text-slate-500">{newBookingAlert.customerPhone}</p>}
            </div>
            <div className="grid grid-cols-2 gap-3 px-5 pb-5">
              <button type="button" onClick={dismissBookingAlert} className="rounded-xl border border-slate-300 px-4 py-3 text-sm font-black text-slate-600">Dismiss</button>
              <button type="button" onClick={openNewBooking} className="rounded-xl bg-indigo-600 px-4 py-3 text-sm font-black text-white">View booking</button>
            </div>
          </div>
        </div>
      )}

      {rescheduledBookingAlert && !isStandalone && !nativeBridge && (
        <div className="fixed inset-0 z-[85] flex items-center justify-center bg-slate-950/75 p-4 backdrop-blur-sm" role="dialog" aria-modal="true" aria-labelledby="rescheduled-booking-title">
          <div className="w-full max-w-sm overflow-hidden rounded-3xl border-4 border-indigo-400 bg-white text-center shadow-2xl">
            <div className="bg-indigo-600 px-5 py-5 text-white">
              <BellRing className="mx-auto h-12 w-12 animate-bounce" />
              <h2 id="rescheduled-booking-title" className="mt-2 text-2xl font-black uppercase tracking-tight">Booking Rescheduled</h2>
            </div>
            <div className="space-y-2 px-6 py-5 text-slate-800">
              <p className="text-lg font-black">
                {isUser ? redactPhoneText(rescheduledBookingAlert.summary || 'Appointment') : (rescheduledBookingAlert.summary || 'Appointment')}
              </p>
              <p className="text-sm font-bold">{new Date(rescheduledBookingAlert.startTime).toLocaleString([], { weekday: 'short', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' })}</p>
              {!isUser && rescheduledBookingAlert.customerPhone && <p className="text-sm text-slate-500">{rescheduledBookingAlert.customerPhone}</p>}
            </div>
            <div className="grid grid-cols-2 gap-3 px-5 pb-5">
              <button type="button" onClick={dismissRescheduledBookingAlert} className="rounded-xl border border-slate-300 px-4 py-3 text-sm font-black text-slate-600">Dismiss</button>
              <button type="button" onClick={openRescheduledBooking} className="rounded-xl bg-indigo-600 px-4 py-3 text-sm font-black text-white">View booking</button>
            </div>
          </div>
        </div>
      )}

      {showAppointmentAssistantModal && appointmentAssistantAlert && (
        <div
          data-testid="appointment-assistant-alert-modal"
          className="fixed inset-0 z-[88] flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          aria-labelledby="appointment-assistant-alert-title"
        >
          <div className="w-full max-w-sm overflow-hidden rounded-3xl border-4 border-amber-400 bg-white text-center shadow-2xl">
            <div className="bg-amber-500 px-5 py-5 text-slate-950">
              <Sparkles className="mx-auto h-12 w-12 animate-pulse" />
              <h2 id="appointment-assistant-alert-title" className="mt-2 text-xl font-black uppercase tracking-tight">
                {isUser
                  ? redactPhoneText(appointmentAssistantAlert.title || 'Appointment Assistant')
                  : (appointmentAssistantAlert.title || 'Appointment Assistant')}
              </h2>
            </div>
            <div className="space-y-2 px-6 py-5 text-slate-800">
              <p className="text-sm font-bold leading-relaxed">
                {isUser
                  ? redactPhoneText(appointmentAssistantAlert.message || 'An appointment requires your attention.')
                  : (appointmentAssistantAlert.message || 'An appointment requires your attention.')}
              </p>
              {assistantAlertError && (
                <p
                  role="alert"
                  data-testid="appointment-assistant-alert-error"
                  className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-bold text-rose-700"
                >
                  {assistantAlertError}
                </p>
              )}
            </div>
            <div className="grid grid-cols-2 gap-3 px-5 pb-5">
              <button
                type="button"
                data-testid="appointment-assistant-alert-dismiss"
                onClick={() => void dismissAppointmentAssistantAlert()}
                disabled={acknowledgingAssistantAlert}
                className="rounded-xl border border-slate-300 px-4 py-3 text-sm font-black text-slate-600 hover:bg-slate-50 disabled:opacity-60 cursor-pointer"
              >
                {acknowledgingAssistantAlert ? 'Dismissing...' : 'Dismiss'}
              </button>
              <button
                type="button"
                data-testid="appointment-assistant-alert-open"
                onClick={() => void openAppointmentAssistantFromAlert()}
                className="rounded-xl bg-amber-500 px-4 py-3 text-sm font-black text-slate-950 hover:bg-amber-400 cursor-pointer"
              >
                Open Assistant
              </button>
            </div>
          </div>
        </div>
      )}

      {!isStandalone && visibleDeferredArrivals.length > 0 && (
        <div
          data-testid="deferred-arrival-banner"
          role="status"
          aria-live="polite"
          className="fixed top-3 left-1/2 z-[60] flex w-[calc(100%-1.5rem)] max-w-xl -translate-x-1/2 flex-col gap-2"
        >
          {visibleDeferredArrivals.map((session) => {
            const { clientName } = parseBookingSummaryParts(
              session.booking.summary,
              session.booking.clientName,
              session.booking.serviceName,
            );
            const waitedMinutes = session.activatedAt
              ? Math.floor((arrivalNowMs - Date.parse(session.activatedAt)) / 60_000)
              : 0;
            return (
              <div
                key={session.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-amber-300 bg-amber-50/95 px-4 py-2.5 text-amber-950 shadow-lg backdrop-blur-sm"
              >
                <div className="flex min-w-0 flex-1 items-center gap-2.5">
                  <DoorOpen className="h-4 w-4 shrink-0 text-amber-700" />
                  <div className="min-w-0">
                    <p className="truncate text-xs font-black sm:text-sm">
                      {clientName} arrived — waiting while current booking finishes
                    </p>
                    {Number.isFinite(waitedMinutes) && waitedMinutes >= 1 && (
                      <p className="text-[11px] font-bold text-amber-800">
                        Waiting {waitedMinutes} min
                      </p>
                    )}
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  <button
                    type="button"
                    onClick={() => openDeferredArrival(session.id)}
                    className="rounded-lg bg-amber-600 px-3 py-1.5 text-xs font-black text-white hover:bg-amber-700 cursor-pointer"
                  >
                    Open Arrivals
                  </button>
                  <button
                    type="button"
                    onClick={() => dismissDeferredArrivalBanner(session.id)}
                    className="rounded-lg border border-amber-300 bg-white px-2.5 py-1.5 text-xs font-bold text-amber-900 hover:bg-amber-100 cursor-pointer"
                  >
                    Dismiss
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {showCustomerArrivalModal && customerArrivalAlert && (
        <div className="fixed inset-0 z-[90] flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-sm" role="dialog" aria-modal="true" aria-labelledby="customer-arrival-title">
          <div className={`w-full max-w-sm overflow-hidden rounded-3xl border-4 bg-white text-center shadow-2xl ${customerArrivalAlert.followupAlertActive ? 'border-rose-500' : 'border-emerald-400'}`}>
            <div className={`px-5 py-5 text-white ${customerArrivalAlert.followupAlertActive ? 'bg-rose-600' : 'bg-emerald-500'}`}>
              <DoorOpen className="mx-auto h-12 w-12 animate-pulse" />
              <h2 id="customer-arrival-title" className="mt-2 text-2xl font-black uppercase tracking-tight">
                {customerArrivalAlert.followupAlertActive ? 'You must message the client' : 'Customer Arrived'}
              </h2>
            </div>
            <div className="space-y-2 px-6 py-5 text-slate-800">
              <p className="text-lg font-black">
                {isUser ? redactPhoneText(customerArrivalAlert.booking.summary || 'Customer booking') : (customerArrivalAlert.booking.summary || 'Customer booking')}
              </p>
              {!isUser && customerArrivalAlert.booking.customerPhone && <p className="text-sm text-slate-500">{customerArrivalAlert.booking.customerPhone}</p>}
              <p className="text-xs font-black uppercase tracking-wide text-indigo-600">Tori · SMS</p>
              {Number.isFinite(customerArrivalWaitedMinutes) && customerArrivalWaitedMinutes >= 1 && (
                <p
                  data-testid="customer-arrival-waited-badge"
                  className="inline-flex items-center rounded-full bg-amber-100 px-3 py-1 text-xs font-black text-amber-800"
                >
                  Waiting for {customerArrivalWaitedMinutes} min
                </p>
              )}
              <p className={`text-sm font-bold ${customerArrivalAlert.followupAlertActive ? 'text-rose-700' : 'text-emerald-700'}`}>
                {customerArrivalAlert.followupAlertActive
                  ? (customerArrivalAlert.followupReason || 'Please send a message to the waiting client.')
                  : 'The customer has activated their arrival link.'}
              </p>
            </div>
            {customerArrivalAlert.followupAlertActive ? (
              <div className="px-5 pb-5">
                <button type="button" onClick={openArrival} className="w-full rounded-xl bg-rose-600 px-4 py-3 text-sm font-black text-white">Open conversation</button>
              </div>
            ) : (
              <div className="grid grid-cols-2 gap-3 px-5 pb-5">
                <button type="button" onClick={() => void acknowledgeArrivalAlert()} disabled={acknowledgingArrivalAlert} className="rounded-xl border border-slate-300 px-4 py-3 text-sm font-black text-slate-600 disabled:opacity-60">
                  {acknowledgingArrivalAlert ? 'Acknowledging...' : 'Acknowledge'}
                </button>
                <button type="button" onClick={openArrival} className="rounded-xl bg-emerald-600 px-4 py-3 text-sm font-black text-white">Open conversation</button>
              </div>
            )}
          </div>
        </div>
      )}

      {showBookingEndWarningModal && bookingEndWarning && (
        <div className="fixed inset-0 z-[95] flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-sm" role="dialog" aria-modal="true" aria-labelledby="booking-end-warning-title">
          <div className="w-full max-w-sm overflow-hidden rounded-3xl border-4 border-rose-500 bg-white text-center shadow-2xl">
            <div className="bg-rose-600 px-5 py-5 text-white">
              <BellRing className="mx-auto h-12 w-12 animate-bounce" />
              <h2 id="booking-end-warning-title" className="mt-2 text-2xl font-black uppercase tracking-tight">
                Booking Ending Soon (5m)
              </h2>
            </div>
            <div className="space-y-2 px-6 py-5 text-slate-800">
              <p className="text-lg font-black">
                {isUser
                  ? redactPhoneText(bookingEndWarning.booking.summary || 'Appointment')
                  : (bookingEndWarning.booking.summary || 'Appointment')}
              </p>
              {(bookingEndWarning.booking.clientName || bookingEndWarning.booking.serviceName) && (
                <p className="text-sm font-bold text-slate-700">
                  {[
                    bookingEndWarning.booking.clientName
                      ? (isUser ? redactPhoneText(bookingEndWarning.booking.clientName) : bookingEndWarning.booking.clientName)
                      : null,
                    bookingEndWarning.booking.serviceName || null,
                  ].filter(Boolean).join(' · ')}
                </p>
              )}
              {bookingEndWarning.booking.endTime && (
                <p className="text-xs font-semibold text-slate-500">
                  Ends at {new Date(bookingEndWarning.booking.endTime).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}
                </p>
              )}
              <p className="text-sm font-bold text-rose-700">
                About 5 minutes remaining in this booking.
              </p>
              {bookingEndWarningError && (
                <p
                  role="alert"
                  data-testid="booking-end-warning-error"
                  className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-bold text-rose-700"
                >
                  {bookingEndWarningError}
                </p>
              )}
            </div>
            <div className="grid grid-cols-2 gap-3 px-5 pb-5">
              <button
                type="button"
                onClick={() => void openBookingEndWarningThread()}
                className="rounded-xl border border-slate-300 px-4 py-3 text-sm font-black text-slate-700 hover:bg-slate-50"
              >
                Open thread
              </button>
              <button
                type="button"
                onClick={() => void acknowledgeBookingEndWarningModal()}
                disabled={acknowledgingBookingEndWarning}
                className="rounded-xl bg-rose-600 px-4 py-3 text-sm font-black text-white hover:bg-rose-700 disabled:opacity-60"
              >
                {acknowledgingBookingEndWarning ? 'Saving...' : 'OK'}
              </button>
            </div>
          </div>
        </div>
      )}

      {!isUser && userAlarmModalOpen && (
        <div
          data-testid="admin-user-alarm-modal"
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/75 p-4 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          aria-labelledby="admin-user-alarm-modal-title"
          onClick={(e) => {
            if (e.target === e.currentTarget) closeUserAlarmModal();
          }}
        >
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void handleTriggerUserPhoneAlarm(userAlarmMessage);
            }}
            className="w-full max-w-md overflow-hidden rounded-2xl border border-rose-500/50 bg-slate-900 text-white shadow-2xl"
          >
            <div className="flex items-center justify-between border-b border-slate-800 bg-rose-950/70 px-5 py-4">
              <div className="flex items-center gap-2.5">
                <BellRing className="h-5 w-5 text-rose-400" />
                <h2 id="admin-user-alarm-modal-title" className="text-base font-black tracking-tight text-white">
                  Sound User Phone Alarm
                </h2>
              </div>
              <button
                type="button"
                onClick={closeUserAlarmModal}
                disabled={userAlarmBusy === 'trigger'}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-800 hover:text-white disabled:opacity-50 cursor-pointer"
                aria-label="Close"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="space-y-3 px-5 py-4">
              <label className="block space-y-1.5">
                <span className="text-xs font-bold text-slate-300">
                  Alert message shown on the phone pop-up (optional)
                </span>
                <input
                  type="text"
                  autoFocus
                  data-testid="admin-user-alarm-message-input"
                  value={userAlarmMessage}
                  onChange={(e) => setUserAlarmMessage(e.target.value)}
                  maxLength={240}
                  placeholder="Optional message (e.g., Check your phone — client is outside!)"
                  disabled={userAlarmBusy === 'trigger'}
                  className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3.5 py-2.5 text-sm text-white placeholder-slate-500 focus:border-rose-500 focus:outline-none focus:ring-2 focus:ring-rose-500/40 disabled:opacity-60"
                />
              </label>
              <div className="flex items-center justify-between text-[11px] text-slate-400">
                <span>Press Enter to sound alarm immediately.</span>
                <span>{userAlarmMessage.length}/240</span>
              </div>
              {userAlarmModalError && (
                <p
                  role="alert"
                  data-testid="admin-user-alarm-modal-error"
                  className="rounded-lg border border-rose-500/60 bg-rose-950/80 px-3 py-2 text-xs font-bold text-rose-200"
                >
                  {userAlarmModalError}
                </p>
              )}
            </div>

            <div className="flex items-center justify-end gap-2.5 border-t border-slate-800 bg-slate-950/60 px-5 py-3.5">
              <button
                type="button"
                onClick={closeUserAlarmModal}
                disabled={userAlarmBusy === 'trigger'}
                className="rounded-xl border border-slate-700 bg-slate-800 px-4 py-2.5 text-xs font-bold text-slate-200 hover:bg-slate-700 disabled:opacity-50 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                data-testid="admin-user-alarm-confirm-button"
                disabled={userAlarmBusy !== null}
                className="flex items-center gap-2 rounded-xl bg-rose-600 px-5 py-2.5 text-xs font-black uppercase tracking-wide text-white shadow-lg shadow-rose-950/60 hover:bg-rose-500 disabled:opacity-50 cursor-pointer"
              >
                <BellRing className="h-4 w-4" />
                {userAlarmBusy === 'trigger' ? 'Sounding Alarm…' : 'Sound Alarm Now'}
              </button>
            </div>
          </form>
        </div>
      )}

      {isUser &&
        !isStandalone &&
        ((currentPendingTestNotification &&
          currentPendingTestNotification.eventType !== 'guided_voice_tour_invite') ||
          guidedTestCompleteVisible) && (
        <div
          data-testid="user-test-notification-modal"
          className="fixed inset-0 z-[85] flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          aria-labelledby="user-test-notification-title"
        >
          {currentPendingTestNotification ? (
            currentPendingTestNotification.eventType === 'test_notification_invite' ? (
              <div className="w-full max-w-sm overflow-hidden rounded-3xl border-4 border-indigo-400 bg-white text-center shadow-2xl">
                <div className="bg-indigo-600 px-5 py-5 text-white">
                  <BellRing className="mx-auto h-11 w-11 animate-bounce" />
                  <span className="mt-2 inline-block rounded-full bg-white/20 px-3 py-0.5 text-[11px] font-black uppercase tracking-wider">
                    Guided Phone Test
                  </span>
                  <h2 id="user-test-notification-title" className="mt-2 text-2xl font-black tracking-tight">
                    Quick Notification Test
                  </h2>
                </div>
                <div className="space-y-2.5 px-6 py-5 text-slate-800">
                  <p className="text-base font-black text-slate-900">
                    Can we conduct a quick notification test?
                  </p>
                  <p className="text-xs font-medium text-slate-600">
                    This will test New Booking, Client Arrival, and End of Booking alerts one by one.
                  </p>
                  {testNotifModalError && (
                    <p
                      role="alert"
                      className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-bold text-rose-700"
                    >
                      {testNotifModalError}
                    </p>
                  )}
                </div>
                <div className="grid grid-cols-2 gap-3 px-5 pb-5">
                  <button
                    type="button"
                    data-testid="user-test-invite-decline"
                    disabled={acknowledgingTestNotif}
                    onClick={() => void handleAckUserTestNotification(currentPendingTestNotification, 'declined')}
                    className="rounded-2xl border-2 border-slate-300 bg-white px-4 py-3.5 text-sm font-black text-slate-700 hover:bg-slate-50 disabled:opacity-60 cursor-pointer"
                  >
                    {acknowledgingTestNotif ? 'Saving...' : 'Not Now'}
                  </button>
                  <button
                    type="button"
                    data-testid="user-test-invite-accept"
                    disabled={acknowledgingTestNotif}
                    onClick={() => void handleAckUserTestNotification(currentPendingTestNotification, 'accepted')}
                    className="rounded-2xl bg-indigo-600 px-4 py-3.5 text-sm font-black text-white shadow-md hover:bg-indigo-700 disabled:opacity-60 cursor-pointer"
                  >
                    {acknowledgingTestNotif ? 'Starting...' : 'Yes, Start Test'}
                  </button>
                </div>
              </div>
            ) : (
              <div className="w-full max-w-sm overflow-hidden rounded-3xl border-4 border-teal-400 bg-white text-center shadow-2xl">
                <div className="bg-teal-600 px-5 py-5 text-white">
                  <BellRing className="mx-auto h-11 w-11 animate-pulse" />
                  <span className="mt-2 inline-block rounded-full bg-white/20 px-3 py-0.5 text-[11px] font-black uppercase tracking-wider">
                    {currentPendingTestNotification.stepIndex != null &&
                    currentPendingTestNotification.stepTotal != null
                      ? `Step ${currentPendingTestNotification.stepIndex} of ${currentPendingTestNotification.stepTotal}`
                      : 'Test Notification'}
                  </span>
                  <h2 id="user-test-notification-title" className="mt-2 text-2xl font-black tracking-tight">
                    {getTestNotificationTitle(currentPendingTestNotification.eventType)}
                  </h2>
                </div>
                <div className="space-y-2.5 px-6 py-5 text-slate-800">
                  <p className="text-base font-black text-slate-900">
                    Did you receive the pop-up and hear the audio alarm?
                  </p>
                  <p className="text-xs font-medium text-slate-500">
                    Tap the option that matches what happened on your phone.
                  </p>
                  {testNotifModalError && (
                    <p
                      role="alert"
                      className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-bold text-rose-700"
                    >
                      {testNotifModalError}
                    </p>
                  )}
                </div>
                <div className="flex flex-col gap-2.5 px-5 pb-5">
                  <button
                    type="button"
                    data-testid="user-test-ack-popup-and-audio"
                    disabled={acknowledgingTestNotif}
                    onClick={() =>
                      void handleAckUserTestNotification(currentPendingTestNotification, 'popup_and_audio')
                    }
                    className="w-full rounded-2xl bg-emerald-600 px-4 py-4 text-base font-black text-white shadow-md hover:bg-emerald-700 disabled:opacity-60 cursor-pointer"
                  >
                    {acknowledgingTestNotif ? 'Saving...' : 'Pop-up & Audio Alarm'}
                  </button>
                  <button
                    type="button"
                    data-testid="user-test-ack-popup-only"
                    disabled={acknowledgingTestNotif}
                    onClick={() =>
                      void handleAckUserTestNotification(currentPendingTestNotification, 'popup_only')
                    }
                    className="w-full rounded-2xl border-2 border-amber-400 bg-amber-50 px-4 py-3.5 text-base font-black text-amber-900 hover:bg-amber-100 disabled:opacity-60 cursor-pointer"
                  >
                    {acknowledgingTestNotif ? 'Saving...' : 'Pop-up Only'}
                  </button>
                </div>
              </div>
            )
          ) : (
            <div className="w-full max-w-sm overflow-hidden rounded-3xl border-4 border-emerald-400 bg-white text-center shadow-2xl">
              <div className="bg-emerald-600 px-5 py-5 text-white">
                <Sparkles className="mx-auto h-11 w-11" />
                <h2 id="user-test-notification-title" className="mt-2 text-2xl font-black tracking-tight">
                  Notification Test Complete — Thank you!
                </h2>
              </div>
              <div className="px-6 py-5 text-slate-700">
                <p className="text-sm font-semibold">
                  All test results have been recorded for Admin Settings.
                </p>
              </div>
              <div className="px-5 pb-5">
                <button
                  type="button"
                  data-testid="user-test-complete-done"
                  onClick={() => setGuidedTestCompleteVisible(false)}
                  className="w-full rounded-2xl bg-emerald-600 px-4 py-3.5 text-sm font-black text-white hover:bg-emerald-700 cursor-pointer"
                >
                  Done
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {isUser && userAdminAlarmMessage !== null && (
        <div
          data-testid="user-admin-alarm-modal"
          className="fixed inset-0 z-[95] flex items-center justify-center bg-rose-950/90 p-5 backdrop-blur-sm"
          role="alertdialog"
          aria-modal="true"
          aria-labelledby="user-admin-alarm-title"
        >
          <div className="w-full max-w-md overflow-hidden rounded-3xl border-4 border-rose-400 bg-rose-900 text-center text-white shadow-2xl">
            <div className="bg-rose-600 px-6 py-7">
              <BellRing className="mx-auto h-14 w-14 animate-bounce text-white" />
              <h2 id="user-admin-alarm-title" className="mt-3 text-3xl font-black uppercase tracking-tight">
                Admin Alarm
              </h2>
            </div>
            <div className="px-6 py-7">
              <p className="text-xl font-black leading-snug text-white break-words">
                {userAdminAlarmMessage}
              </p>
            </div>
            <div className="px-6 pb-7">
              <button
                type="button"
                data-testid="user-admin-alarm-dismiss-button"
                onClick={() => {
                  stopManualWakeupAlarm();
                  setUserAdminAlarmMessage(null);
                }}
                className="w-full rounded-2xl bg-white px-6 py-4 text-base font-black uppercase tracking-wide text-rose-700 shadow-lg hover:bg-rose-50 cursor-pointer"
              >
                Silence / Dismiss
              </button>
            </div>
          </div>
        </div>
      )}

    </div>
  );

  if (isStandalone || (authRole !== 'user' && authRole !== 'admin')) {
    return portalShell;
  }

  return (
    <UiAgentProvider
      apiBase="/api/ui-agent"
      role={isUser ? 'user' : 'admin'}
      routes={uiAgentRoutes}
      onNavigate={handleUiAgentNavigate}
    >
      {portalShell}
      {isUser &&
        !isStandalone &&
        currentPendingTestNotification?.eventType === 'guided_voice_tour_invite' && (
          <GuidedTourInviteModal
            run={currentPendingTestNotification}
            busy={acknowledgingTestNotif}
            error={testNotifModalError}
            onRespond={handleAckUserTestNotification}
          />
        )}
      <GuidedTourBanner />
      <RachelDiagnosticsModal />
      <UiAgentWidget isAssistantPage={view === 'assistant'} />
      <GhostCursor />
    </UiAgentProvider>
  );
}

function GuidedTourInviteModal({
  run,
  busy,
  error,
  onRespond,
}: {
  run: UserNotificationTestRunItem;
  busy: boolean;
  error: string | null;
  onRespond: (run: UserNotificationTestRunItem, ackMode: TestNotificationAckMode) => Promise<void>;
}) {
  const voice = useVoice();

  const handleAccept = async () => {
    await onRespond(run, 'accepted');
    void voice.startGuidedTour();
  };

  return (
    <div
      data-testid="guided-tour-invite-modal"
      className="fixed inset-0 z-[86] flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      aria-labelledby="guided-tour-invite-title"
    >
      <div className="w-full max-w-sm overflow-hidden rounded-3xl border-4 border-amber-400 bg-white text-center shadow-2xl">
        <div className="bg-gradient-to-br from-indigo-600 to-cyan-600 px-5 py-5 text-white">
          <Sparkles className="mx-auto h-11 w-11 animate-pulse" />
          <span className="mt-2 inline-block rounded-full bg-white/20 px-3 py-0.5 text-[11px] font-black uppercase tracking-wider">
            Rachel — Voice Assistant
          </span>
          <h2 id="guided-tour-invite-title" className="mt-2 text-2xl font-black tracking-tight">
            Guided Voice Tour
          </h2>
        </div>
        <div className="space-y-2.5 px-6 py-5 text-slate-800">
          <p className="text-sm font-bold leading-relaxed text-slate-900">
            Rachel is ready to give you a guided voice tour of how your app, notifications, arrivals, and assistant
            work. Ready to start?
          </p>
          {error && (
            <p
              role="alert"
              className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-bold text-rose-700"
            >
              {error}
            </p>
          )}
        </div>
        <div className="grid grid-cols-2 gap-3 px-5 pb-5">
          <button
            type="button"
            data-testid="guided-tour-invite-decline"
            disabled={busy}
            onClick={() => void onRespond(run, 'declined')}
            className="rounded-2xl border-2 border-slate-300 bg-white px-4 py-3.5 text-sm font-black text-slate-700 hover:bg-slate-50 disabled:opacity-60 cursor-pointer"
          >
            {busy ? 'Saving...' : 'Not Now'}
          </button>
          <button
            type="button"
            data-testid="guided-tour-invite-accept"
            disabled={busy}
            onClick={() => void handleAccept()}
            className="rounded-2xl bg-indigo-600 px-4 py-3.5 text-sm font-black text-white shadow-md hover:bg-indigo-700 disabled:opacity-60 cursor-pointer"
          >
            {busy ? 'Starting...' : 'Yes, Start Voice Tour'}
          </button>
        </div>
      </div>
    </div>
  );
}

function AdminLogin({ onAuthenticated }: { onAuthenticated: (status: AuthStatusResponse) => void }) {
  const [username, setUsername] = useState('admin');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setSubmitting(true);
    setError('');
    try {
      const result = await loginAdmin(username, password);
      onAuthenticated(result);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Login failed.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="flex min-h-[100dvh] items-center justify-center bg-slate-950 p-5 text-slate-900">
      <form onSubmit={submit} className="w-full max-w-sm rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl">
        <div className="mb-5 flex items-center gap-3">
          <div className="rounded-xl bg-indigo-600 p-2.5 text-white"><LockKeyhole className="h-5 w-5" /></div>
          <div><h1 className="text-lg font-black">Portal Sign In</h1><p className="text-xs text-slate-500">Admin or user workspace login.</p></div>
        </div>
        <label className="mb-3 block text-xs font-bold text-slate-600">Username
          <input autoComplete="username" value={username} onChange={event => setUsername(event.target.value)} className="mt-1.5 w-full rounded-xl border border-slate-300 px-3 py-2.5 text-sm outline-none focus:border-indigo-500" />
        </label>
        <label className="block text-xs font-bold text-slate-600">Password
          <input type="password" autoComplete="current-password" value={password} onChange={event => setPassword(event.target.value)} className="mt-1.5 w-full rounded-xl border border-slate-300 px-3 py-2.5 text-sm outline-none focus:border-indigo-500" />
        </label>
        {error && <p className="mt-3 rounded-lg bg-rose-50 p-2.5 text-xs font-bold text-rose-700">{error}</p>}
        <button disabled={submitting || !username || !password} className="mt-5 w-full rounded-xl bg-indigo-600 px-4 py-3 text-sm font-black text-white disabled:opacity-50">
          {submitting ? 'Signing in…' : 'Sign in'}
        </button>
        <p className="mt-3 text-center text-[10px] leading-4 text-slate-400">Your password is verified by the server and is not saved in the app.</p>
      </form>
    </div>
  );
}

function App() {
  const isPublicView = window.location.pathname === '/booking'
    || window.location.pathname.startsWith('/v2')
    || window.location.pathname === '/arrival'
    || window.location.pathname === '/call';
  const [authenticated, setAuthenticated] = useState<boolean | null>(isPublicView ? true : null);
  const [authRole, setAuthRole] = useState<AuthRole>(isPublicView ? null : null);
  const [authUsername, setAuthUsername] = useState<string | null>(null);
  const [canLogout, setCanLogout] = useState<boolean>(false);
  const [authCheckError, setAuthCheckError] = useState<string | null>(null);
  const [authRetrying, setAuthRetrying] = useState(false);
  const [authRetryTrigger, setAuthRetryTrigger] = useState(0);

  useEffect(() => {
    if (isPublicView) return;
    let cancelled = false;
    let retryTimer: number | null = null;
    const backoffMs = [1500, 3000, 5000];

    const checkAuthWithRetry = async () => {
      setAuthCheckError(null);
      setAuthRetrying(false);

      for (let attempt = 0; attempt <= backoffMs.length; attempt += 1) {
        if (cancelled) return;
        try {
          const result = await getAdminAuthStatus();
          if (cancelled) return;
          setAuthCheckError(null);
          setAuthRetrying(false);
          setAuthenticated(result.authenticated);
          const resolvedRole = result.role ?? (result.authenticated ? 'admin' : null);
          setAuthRole(resolvedRole);
          setAuthUsername(result.username ?? null);
          setCanLogout(
            typeof result.canLogout === 'boolean'
              ? result.canLogout
              : (result.authenticated && resolvedRole !== 'user'),
          );
          return;
        } catch (err) {
          if (cancelled) return;
          if (attempt < backoffMs.length) {
            setAuthRetrying(true);
            await new Promise<void>(resolve => {
              retryTimer = window.setTimeout(resolve, backoffMs[attempt]);
            });
          } else {
            setAuthRetrying(false);
            setAuthCheckError(err instanceof Error ? err.message : 'Unable to reach server.');
          }
        }
      }
    };

    void checkAuthWithRetry();
    return () => {
      cancelled = true;
      if (retryTimer !== null) {
        window.clearTimeout(retryTimer);
      }
    };
  }, [isPublicView, authRetryTrigger]);

  useEffect(() => {
    if (isPublicView) return;
    const requireLogin = () => {
      setAuthenticated(false);
      setAuthRole(null);
      setAuthUsername(null);
      setCanLogout(false);
    };
    window.addEventListener('admin-auth-required', requireLogin);
    return () => window.removeEventListener('admin-auth-required', requireLogin);
  }, [isPublicView]);

  if (authenticated === null) {
    if (authCheckError) {
      return (
        <div className="flex min-h-[100dvh] items-center justify-center bg-slate-950 p-4 text-slate-200">
          <div className="w-full max-w-sm rounded-2xl border border-slate-800 bg-slate-900 p-6 text-center shadow-xl">
            <p className="text-base font-black text-white">Reconnecting to server…</p>
            <p className="mt-2 text-xs text-slate-400">
              Could not reach the server right now. Your session is preserved — tap Retry once your connection is back.
            </p>
            <p className="mt-2 text-[11px] text-slate-500">{authCheckError}</p>
            <button
              type="button"
              onClick={() => setAuthRetryTrigger(n => n + 1)}
              className="mt-5 w-full rounded-xl bg-indigo-600 px-4 py-3 text-sm font-black text-white hover:bg-indigo-500 cursor-pointer"
            >
              Retry
            </button>
          </div>
        </div>
      );
    }
    return (
      <div className="flex min-h-[100dvh] items-center justify-center bg-slate-950 text-sm font-bold text-slate-400">
        {authRetrying ? 'Reconnecting to server…' : 'Checking login…'}
      </div>
    );
  }
  if (!authenticated) {
    return (
      <AdminLogin
        onAuthenticated={status => {
          const resolvedRole = status.role ?? 'admin';
          setAuthRole(resolvedRole);
          setAuthUsername(status.username ?? null);
          setCanLogout(
            typeof status.canLogout === 'boolean' ? status.canLogout : resolvedRole !== 'user',
          );
          setAuthenticated(true);
        }}
      />
    );
  }

  const handleLogout = () => {
    if (!canLogout) return;
    try {
      getUserNativeBridge()?.onWebLogout?.();
    } catch {
      // Ignore outside native shell
    }
    void logoutAdmin().finally(() => {
      setAuthenticated(false);
      setAuthRole(null);
      setAuthUsername(null);
      setCanLogout(false);
    });
  };
  return <PortalApp authRole={authRole} canLogout={canLogout} authUsername={authUsername} onLogout={handleLogout} />;
}

export default App
