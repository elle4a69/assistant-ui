import AvailabilityScheduleView from './AvailabilityScheduleView';
import { Fragment, useState, useEffect, useCallback, useMemo, useRef } from 'react';
import {
  listBookings,
  updateBooking,
  deleteBooking,
  listThreads,
  getWorkingHours,
  getServiceAddons,
  createArrivalInvite,
  ensureBookingArrivalSession,
  getUserAppConfig,
  computeArrivalWindow,
  parseBookingSummaryParts,
  CalendarBooking,
  ServiceAddon,
  WorkingHourEntry
} from './api';
import {
  calculateBookingAmounts,
  calculateCompletedBookingTotals,
  formatAudAmount,
} from './bookingTotals';
import {
  Calendar,
  Trash2,
  RefreshCw,
  Phone,
  Clock,
  ChevronLeft,
  ChevronRight,
  CalendarDays,
  Edit3,
  CheckCircle2,
  UserX,
  List,
  Grid,
  FileText,
  X,
  AlertCircle,
  GripHorizontal,
  ChevronDown,
  ChevronUp,
  Lock,
  Link2,
  Copy,
  DoorOpen,
  PhoneCall
} from 'lucide-react';

interface BookingsViewProps {
  onOpenThread: (threadId: string) => void;
  role?: 'admin' | 'user';
  controlledTab?: 'bookings' | 'availability';
  onControlledTabChange?: (tab: 'bookings' | 'availability') => void;
  onOpenArrivalSession?: (sessionId: string) => void;
  selectedDateStr?: string;
  embeddedInHub?: boolean;
  refreshKey?: number;
}

const DAY_NAMES = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];

const HOUR_HEIGHT_PX = 80;
const PX_PER_MIN = HOUR_HEIGHT_PX / 60;
const TIMELINE_START_H = 7;
const TIMELINE_END_H = 21;
const TOTAL_HOURS = TIMELINE_END_H - TIMELINE_START_H;
const SNAP_MINUTES = 15;
const BUSINESS_TIME_ZONE = 'Australia/Hobart';

function canonicalPhone(phone: string) {
  let digits = phone.replace(/\D/g, '');
  if (digits.startsWith('00')) digits = digits.slice(2);
  if (digits.startsWith('610')) {
    digits = `61${digits.slice(3)}`;
  } else if (digits.startsWith('0') && digits.length === 10) {
    digits = `61${digits.slice(1)}`;
  } else if (digits.length === 9 && digits.startsWith('4')) {
    digits = `61${digits}`;
  }
  return digits;
}

function selectSmsAccount(): 'primary' {
  return 'primary';
}

function formatLocalDateISO(date: Date): string {
  const yyyy = date.getFullYear();
  const mm = String(date.getMonth() + 1).padStart(2, '0');
  const dd = String(date.getDate()).padStart(2, '0');
  return `${yyyy}-${mm}-${dd}`;
}

function parseIsoDateToLocalMidday(iso: string): Date | null {
  const [y, m, d] = iso.split('-').map(Number);
  if (!Number.isFinite(y) || !Number.isFinite(m) || !Number.isFinite(d)) return null;
  return new Date(y, m - 1, d, 12, 0, 0);
}

function getBusinessDateParts(date: Date) {
  const parts = new Intl.DateTimeFormat('en-AU', {
    timeZone: BUSINESS_TIME_ZONE,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  }).formatToParts(date);
  const value = (type: Intl.DateTimeFormatPartTypes) => (
    parts.find(part => part.type === type)?.value || ''
  );
  return {
    date: `${value('year')}-${value('month')}-${value('day')}`,
    hour: Number(value('hour')),
    minute: Number(value('minute')),
  };
}

function businessLocalTimestamp(dateStr: string, totalMinutes: number): string {
  const hours = String(Math.floor(totalMinutes / 60)).padStart(2, '0');
  const minutes = String(totalMinutes % 60).padStart(2, '0');
  // A timezone-naive business timestamp is intentional. The server owns the
  // Australia/Hobart conversion and adds the correct seasonal UTC offset.
  return `${dateStr}T${hours}:${minutes}:00`;
}

function minsFromTimelineStart(date: Date): number {
  const parts = getBusinessDateParts(date);
  return parts.hour * 60 + parts.minute - TIMELINE_START_H * 60;
}

function snapToGrid(mins: number): number {
  return Math.round(mins / SNAP_MINUTES) * SNAP_MINUTES;
}

function minutesToPx(mins: number): number {
  return mins * PX_PER_MIN;
}

function pxToMins(px: number): number {
  return px / PX_PER_MIN;
}

function formatTime(date: Date): string {
  return date.toLocaleTimeString('en-AU', {
    timeZone: BUSINESS_TIME_ZONE,
    hour: 'numeric',
    minute: '2-digit',
    hour12: true,
  });
}

type StatusType = 'scheduled' | 'arrived' | 'not_arrived' | 'completed' | 'no_show' | 'cancelled';

const ADMIN_BOOKING_STATUS_OPTIONS: Array<{ value: StatusType; label: string }> = [
  { value: 'scheduled', label: 'Scheduled' },
  { value: 'arrived', label: 'Arrived' },
  { value: 'not_arrived', label: 'Not Arrived' },
  { value: 'no_show', label: 'No-Show' },
  { value: 'cancelled', label: 'Cancelled' },
];

const BOOKING_STATUS_LABELS: Record<StatusType, string> = {
  scheduled: 'Scheduled',
  arrived: 'Arrived',
  not_arrived: 'Not Arrived',
  completed: 'Completed',
  no_show: 'No-Show',
  cancelled: 'Cancelled',
};

function getEffectiveBookingStatus(booking: Pick<CalendarBooking, 'status' | 'arrived'>): StatusType {
  const st = (booking.status || 'scheduled') as StatusType;
  if (st === 'scheduled' && booking.arrived) {
    return 'arrived';
  }
  return st;
}

function StatusBadge({
  status,
  arrived,
  arrivedTestId,
}: {
  status?: string;
  arrived?: boolean;
  arrivedTestId?: string;
}) {
  const st = status || 'scheduled';
  if (st === 'arrived' || (arrived && st !== 'not_arrived' && st !== 'no_show' && st !== 'cancelled')) {
    return (
      <span
        data-testid={arrivedTestId}
        className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full text-[9px] font-bold bg-teal-50 text-teal-700 border border-teal-200 whitespace-nowrap"
      >
        <CheckCircle2 className="w-2.5 h-2.5" /> Arrived
      </span>
    );
  }
  switch (st) {
    case 'not_arrived':
      return (
        <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full text-[9px] font-bold bg-amber-50 text-amber-700 border border-amber-200 whitespace-nowrap">
          <AlertCircle className="w-2.5 h-2.5" /> Not Arrived
        </span>
      );
    case 'no_show':
      return (
        <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full text-[9px] font-bold bg-rose-50 text-rose-700 border border-rose-200 whitespace-nowrap">
          <UserX className="w-2.5 h-2.5" /> No-Show
        </span>
      );
    case 'cancelled':
      return (
        <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full text-[9px] font-bold bg-slate-100 text-slate-600 border border-slate-200 whitespace-nowrap">
          <X className="w-2.5 h-2.5" /> Cancelled
        </span>
      );
    case 'completed':
      return (
        <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full text-[9px] font-bold bg-emerald-50 text-emerald-700 border border-emerald-200 whitespace-nowrap">
          <CheckCircle2 className="w-2.5 h-2.5" /> Completed
        </span>
      );
    default:
      return (
        <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full text-[9px] font-bold bg-indigo-50 text-indigo-700 border border-indigo-200 whitespace-nowrap">
          <Clock className="w-2.5 h-2.5" /> Scheduled
        </span>
      );
  }
}

interface BookingCardProps {
  booking: CalendarBooking;
  isUser: boolean;
  isInArrivalWindow: boolean;
  openingArrivalId: string | null;
  topPx: number;
  heightPx: number;
  isExpanded: boolean;
  isDragging: boolean;
  onToggleExpand: () => void;
  onDragStart: (e: React.MouseEvent, bookingId: string) => void;
  onResizeStart: (e: React.MouseEvent, bookingId: string) => void;
  onEdit: (booking: CalendarBooking) => void;
  onDelete: (id: string) => void;
  onStatusChange: (bookingId: string, status: StatusType) => void;
  updatingStatusId: string | null;
  onOpenThread: (booking: CalendarBooking) => void;
  onCreateArrivalLink: (booking: CalendarBooking) => void;
  onOpenArrivalShortcut: (booking: CalendarBooking) => void;
  openingBookingId: string | null;
}

function BookingCard({
  booking, isUser, isInArrivalWindow, openingArrivalId,
  topPx, heightPx, isExpanded, isDragging,
  onToggleExpand, onDragStart, onResizeStart,
  onEdit, onDelete, onStatusChange, updatingStatusId, onOpenThread, onCreateArrivalLink, onOpenArrivalShortcut
}: BookingCardProps) {
  const sDate = new Date(booking.startTime);
  const eDate = new Date(booking.endTime);
  const durationMins = Math.round((eDate.getTime() - sDate.getTime()) / 60000);
  const isVeryShort = heightPx < 32;
  const isShort = heightPx < 56;
  const parsedParts = parseBookingSummaryParts(booking.summary, booking.clientName, booking.serviceName);
  const displayTitle = isUser
    ? `${parsedParts.clientName} · ${parsedParts.serviceName}`
    : booking.summary;
  const priceLabel = typeof booking.amount === 'number' ? `$${booking.amount.toLocaleString('en-AU')}` : '';

  const statusColor: Record<string, string> = {
    arrived: 'border-l-teal-500 bg-teal-50/80',
    completed: 'border-l-emerald-500 bg-emerald-50/90',
    not_arrived: 'border-l-amber-400 bg-amber-50/90',
    no_show: 'border-l-rose-400 bg-rose-50/90',
    cancelled: 'border-l-slate-400 bg-slate-100/90',
    scheduled: 'border-l-indigo-500 bg-white',
  };
  const colorClass =
    booking.status === 'arrived' ||
    (booking.arrived &&
      booking.status !== 'not_arrived' &&
      booking.status !== 'no_show' &&
      booking.status !== 'cancelled')
      ? statusColor.arrived
      : statusColor[booking.status || 'scheduled'] || statusColor.scheduled;
  const effectiveStatus = getEffectiveBookingStatus(booking);

  return (
    <div
      style={{ top: topPx, height: Math.max(heightPx, 18), left: 4, right: 4 }}
      className={`absolute z-10 rounded-lg border border-slate-200 border-l-[3px] shadow-sm select-none overflow-hidden ${colorClass} ${isDragging ? 'opacity-40 ring-2 ring-rose-400 z-30' : 'hover:shadow-md hover:z-20'}`}
    >
      {/* Draggable overlay — admin only */}
      {!isUser && (
        <div
          className="absolute inset-x-0 top-0 cursor-grab active:cursor-grabbing z-10"
          style={{ height: isVeryShort ? '100%' : 'calc(100% - 12px)' }}
          onMouseDown={e => onDragStart(e, booking.id)}
        />
      )}

      {/* Content */}
      <div
        className={`relative z-10 h-full flex flex-col px-1.5 pointer-events-none ${isUser ? 'justify-center py-0.5' : 'pt-1 pb-3'}`}
        style={{ gap: isVeryShort ? 0 : 1 }}
      >
        {isUser ? (
          <div className="flex items-center gap-1.5 min-w-0">
            <span className={`font-bold text-slate-800 truncate leading-tight ${isVeryShort ? 'text-[9px]' : 'text-[10px]'}`}>
              {displayTitle}
            </span>
            {priceLabel && (
              <span className="shrink-0 rounded bg-emerald-50 px-1 py-0.5 text-[8px] font-black text-emerald-700 border border-emerald-200 leading-none">
                {priceLabel}
              </span>
            )}
            <span className="shrink-0 text-[9px] text-slate-500 font-semibold leading-none whitespace-nowrap">
              {durationMins}m · {formatTime(sDate)}–{formatTime(eDate)}
            </span>
          </div>
        ) : (
          <>
            {/* Title row — always shown */}
            <div className="flex items-center gap-1 min-w-0 pr-4">
              <span className={`font-bold text-slate-800 truncate leading-tight ${isVeryShort ? 'text-[9px]' : 'text-[10px]'}`}>
                {displayTitle}
              </span>
              {!isVeryShort && <StatusBadge status={booking.status} arrived={booking.arrived} />}
            </div>

            {/* Time — shown when not tiny */}
            {!isVeryShort && (
              <span className="text-[9px] text-slate-500 font-semibold leading-none truncate">
                {formatTime(sDate)}–{formatTime(eDate)} · {durationMins}m
              </span>
            )}
          </>
        )}

        {/* In-window arrival/call shortcut for user & admin */}
        {isInArrivalWindow && !isVeryShort && (
          <div className="mt-0.5 pointer-events-auto">
            <button
              type="button"
              disabled={openingArrivalId === booking.id}
              onMouseDown={e => e.stopPropagation()}
              onClick={e => { e.stopPropagation(); onOpenArrivalShortcut(booking); }}
              className="inline-flex items-center gap-1 rounded bg-emerald-600 px-1.5 py-0.5 text-[8px] font-black text-white hover:bg-emerald-700 cursor-pointer disabled:opacity-50"
            >
              <PhoneCall className="w-2.5 h-2.5" />
              {openingArrivalId === booking.id ? 'Opening…' : 'Open Arrival / Call'}
            </button>
          </div>
        )}

        {/* Expanded section — admin only */}
        {!isUser && isExpanded && !isShort && (
          <div className="flex flex-col gap-0.5 mt-0.5 pointer-events-auto">
            {booking.customerPhone && (
              <div className="flex items-center gap-1">
                <button
                  onMouseDown={e => e.stopPropagation()}
                  onClick={e => { e.stopPropagation(); onCreateArrivalLink(booking); }}
                  className="px-1.5 py-0.5 text-[8px] font-bold rounded bg-indigo-50 text-indigo-700 border border-indigo-200 cursor-pointer"
                >Arrival link</button>
                <button
                  onMouseDown={e => e.stopPropagation()}
                  onClick={e => { e.stopPropagation(); onOpenThread(booking); }}
                  className="flex items-center gap-1 text-[9px] text-indigo-600 font-bold hover:underline cursor-pointer w-fit"
                >
                  <Phone className="w-2.5 h-2.5" /> {booking.customerPhone}
                </button>
              </div>
            )}
            {booking.notes && (
              <p className="text-[9px] text-slate-400 italic leading-tight line-clamp-2">{booking.notes}</p>
            )}
            <div className="flex items-center gap-1 mt-0.5 flex-wrap">
              <select
                data-testid={`booking-status-select-${booking.id}`}
                aria-label="Booking status"
                value={effectiveStatus}
                disabled={updatingStatusId === booking.id}
                onMouseDown={e => e.stopPropagation()}
                onClick={e => e.stopPropagation()}
                onChange={e => {
                  e.stopPropagation();
                  onStatusChange(booking.id, e.target.value as StatusType);
                }}
                className="px-1.5 py-0.5 text-[8px] font-bold rounded bg-white text-slate-700 border border-slate-200 cursor-pointer focus:outline-none focus:ring-1 focus:ring-rose-500 disabled:opacity-50"
              >
                {ADMIN_BOOKING_STATUS_OPTIONS.map(opt => (
                  <option key={opt.value} value={opt.value}>{opt.label}</option>
                ))}
                {effectiveStatus === 'completed' && (
                  <option value="completed">Completed</option>
                )}
              </select>
              <button
                onMouseDown={e => e.stopPropagation()}
                onClick={e => { e.stopPropagation(); onEdit(booking); }}
                className="px-1.5 py-0.5 text-[8px] font-bold rounded bg-slate-100 text-slate-700 border border-slate-200 cursor-pointer"
              >Edit</button>
              <button
                onMouseDown={e => e.stopPropagation()}
                onClick={e => { e.stopPropagation(); onDelete(booking.id); }}
                className="px-1.5 py-0.5 text-[8px] font-bold rounded bg-rose-50 text-rose-700 border border-rose-200 cursor-pointer"
              >Delete</button>
            </div>
          </div>
        )}
      </div>

      {/* Expand/collapse button — admin only */}
      {!isUser && !isVeryShort && (
        <button
          onMouseDown={e => e.stopPropagation()}
          onClick={e => { e.stopPropagation(); onToggleExpand(); }}
          className="absolute top-0.5 right-0.5 z-20 p-0.5 rounded text-slate-400 hover:text-slate-700 hover:bg-slate-100/80 cursor-pointer pointer-events-auto"
          title={isExpanded ? 'Collapse' : 'See details'}
        >
          {isExpanded ? <ChevronUp className="w-2.5 h-2.5" /> : <ChevronDown className="w-2.5 h-2.5" />}
        </button>
      )}

      {/* Resize handle — admin only */}
      {!isUser && (
        <div
          className="absolute inset-x-0 bottom-0 h-3 flex items-center justify-center cursor-ns-resize z-20 pointer-events-auto group"
          onMouseDown={e => { e.stopPropagation(); onResizeStart(e, booking.id); }}
          title="Drag to change duration"
        >
          <GripHorizontal className="w-3 h-3 text-slate-300 group-hover:text-slate-500 transition-colors" />
        </div>
      )}
    </div>
  );
}

export default function BookingsView({
  onOpenThread,
  role = 'admin',
  controlledTab,
  onControlledTabChange,
  onOpenArrivalSession,
  selectedDateStr,
  embeddedInHub = false,
  refreshKey,
}: BookingsViewProps) {
  const isUser = role === 'user';
  const [bookings, setBookings] = useState<CalendarBooking[]>([]);
  const [workingHours, setWorkingHours] = useState<WorkingHourEntry[]>([]);
  const [serviceAddons, setServiceAddons] = useState<ServiceAddon[]>([]);
  const [serviceAddonsError, setServiceAddonsError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);
  const [viewMode, setViewMode] = useState<'day' | 'list' | 'availability'>(() => (
    !embeddedInHub && controlledTab === 'availability' ? 'availability' : (isUser ? 'list' : 'day')
  ));
  const [selectedDate, setSelectedDate] = useState<Date>(() => (
    (selectedDateStr && parseIsoDateToLocalMidday(selectedDateStr)) || new Date()
  ));
  const [dateInputVal, setDateInputVal] = useState<string>(
    selectedDateStr || formatLocalDateISO(new Date()),
  );
  const [now, setNow] = useState<Date>(new Date());
  const [editingBooking, setEditingBooking] = useState<CalendarBooking | null>(null);
  const [deleteConfirmBookingId, setDeleteConfirmBookingId] = useState<string | null>(null);
  const [openingBookingId, setOpeningBookingId] = useState<string | null>(null);
  const [openingArrivalId, setOpeningArrivalId] = useState<string | null>(null);
  const [arrivalBeforeMins, setArrivalBeforeMins] = useState(30);
  const [arrivalAfterMins, setArrivalAfterMins] = useState(30);
  const [expandedIds, setExpandedIds] = useState<Set<string>>(new Set());
  const [arrivalLink, setArrivalLink] = useState<{ booking: CalendarBooking; link: string } | null>(null);
  const [generatingArrivalId, setGeneratingArrivalId] = useState<string | null>(null);
  const [updatingStatusId, setUpdatingStatusId] = useState<string | null>(null);

  useEffect(() => {
    if (embeddedInHub) {
      setViewMode(current => (current === 'availability' ? (isUser ? 'list' : 'day') : current));
      return;
    }
    if (controlledTab === 'availability') {
      setViewMode('availability');
    } else if (controlledTab === 'bookings') {
      setViewMode(current => (current === 'availability' ? (isUser ? 'list' : 'day') : current));
    }
  }, [controlledTab, embeddedInHub, isUser]);

  useEffect(() => {
    if (!selectedDateStr) return;
    const parsed = parseIsoDateToLocalMidday(selectedDateStr);
    if (parsed) {
      setSelectedDate(parsed);
      setDateInputVal(selectedDateStr);
    }
  }, [selectedDateStr]);

  const switchViewMode = useCallback((next: 'day' | 'list' | 'availability') => {
    setViewMode(next);
    if (next === 'availability') {
      onControlledTabChange?.('availability');
    } else {
      onControlledTabChange?.('bookings');
    }
  }, [onControlledTabChange]);

  const [editForm, setEditForm] = useState({
    summary: '',
    customerPhone: '',
    dateStr: '',
    startTimeStr: '09:00',
    endTimeStr: '09:30',
    status: 'scheduled' as StatusType,
    notes: '',
    amount: ''
  });

  const dragRef = useRef<{
    type: 'move' | 'resize';
    bookingId: string;
    startMouseY: number;
    origStartMins: number;
    origEndMins: number;
  } | null>(null);
  const [draggingId, setDraggingId] = useState<string | null>(null);
  const [dragPreview, setDragPreview] = useState<{ startMins: number; endMins: number } | null>(null);

  useEffect(() => {
    const timer = setInterval(() => setNow(new Date()), 30000);
    return () => clearInterval(timer);
  }, []);

  const fetchSeqRef = useRef(0);
  const fetchAbortRef = useRef<AbortController | null>(null);

  const fetchAllData = useCallback(async () => {
    const seq = ++fetchSeqRef.current;
    fetchAbortRef.current?.abort();
    const controller = new AbortController();
    fetchAbortRef.current = controller;

    setLoading(true);
    setError(null);
    let timedOut = false;
    const timeoutId = window.setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, 12_000);
    try {
      const addonsPromise: Promise<{ ok: true; addons: ServiceAddon[] } | { ok: false; err: unknown } | null> = !isUser
        ? getServiceAddons()
            .then(addons => ({ ok: true as const, addons }))
            .catch(err => ({ ok: false as const, err }))
        : Promise.resolve(null);
      const [bookingsData, whData, addonsResult] = await Promise.all([
        listBookings({ includePast: true, signal: controller.signal }),
        getWorkingHours({ signal: controller.signal }).catch(() => []),
        addonsPromise,
      ]);
      if (seq !== fetchSeqRef.current) return;
      bookingsData.sort((a, b) => new Date(a.startTime).getTime() - new Date(b.startTime).getTime());
      setBookings(bookingsData);
      if (whData && whData.length > 0) setWorkingHours(whData);
      if (addonsResult) {
        if (addonsResult.ok) {
          setServiceAddons(addonsResult.addons);
          setServiceAddonsError(null);
        } else {
          console.error('Failed to load service add-ons for natural service deductions:', addonsResult.err);
          setServiceAddons([]);
          setServiceAddonsError('Could not load service add-ons — natural service deductions are unavailable.');
        }
      }
    } catch (err) {
      if (seq !== fetchSeqRef.current) return;
      setError(
        timedOut || (err instanceof Error && err.message.includes('timed out'))
          ? 'Request timed out loading appointments. Please check backend connection.'
          : 'Failed to load appointments. Please check backend connection.',
      );
    } finally {
      window.clearTimeout(timeoutId);
      if (fetchAbortRef.current === controller) {
        fetchAbortRef.current = null;
      }
      if (seq === fetchSeqRef.current) {
        setLoading(false);
      }
    }
  }, [isUser]);

  useEffect(() => {
    fetchAllData();
    void getUserAppConfig()
      .then(cfg => {
        setArrivalBeforeMins(Number(cfg.arrivalWindowBeforeMinutes ?? 30));
        setArrivalAfterMins(Number(cfg.arrivalWindowAfterMinutes ?? 30));
      })
      .catch(() => {
        // Default +/-30m window remains active if runtime config is unreachable.
      });
    return () => {
      fetchAbortRef.current?.abort();
    };
  }, [fetchAllData]);

  useEffect(() => {
    const onNativeSse = () => { void fetchAllData(); };
    window.addEventListener('user-native-sse', onNativeSse);
    window.addEventListener('employee-native-sse', onNativeSse);
    return () => {
      window.removeEventListener('user-native-sse', onNativeSse);
      window.removeEventListener('employee-native-sse', onNativeSse);
    };
  }, [fetchAllData]);

  const prevRefreshKeyRef = useRef(refreshKey);
  useEffect(() => {
    if (refreshKey !== undefined && refreshKey !== prevRefreshKeyRef.current) {
      prevRefreshKeyRef.current = refreshKey;
      void fetchAllData();
    }
  }, [refreshKey, fetchAllData]);

  const isBookingInArrivalWindow = useCallback((booking: CalendarBooking): boolean => {
    if (booking.status === 'cancelled') return false;
    const win = computeArrivalWindow({
      startTime: booking.startTime,
      beforeMinutes: arrivalBeforeMins,
      afterMinutes: arrivalAfterMins,
      nowMs: now.getTime(),
      bookingStatus: booking.status,
    });
    return win.windowState === 'open';
  }, [arrivalAfterMins, arrivalBeforeMins, now]);

  const openBookingArrivalShortcut = useCallback(async (booking: CalendarBooking) => {
    if (openingArrivalId) return;
    setOpeningArrivalId(booking.id);
    setError(null);
    try {
      const result = await ensureBookingArrivalSession(booking.id);
      if (onOpenArrivalSession) {
        onOpenArrivalSession(result.session.id);
      } else {
        window.history.pushState(null, '', `/arrivals?session=${encodeURIComponent(result.session.id)}`);
        window.dispatchEvent(new PopStateEvent('popstate'));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not open arrival session.');
    } finally {
      setOpeningArrivalId(null);
    }
  }, [onOpenArrivalSession, openingArrivalId]);

  useEffect(() => { setDateInputVal(formatLocalDateISO(selectedDate)); }, [selectedDate]);

  useEffect(() => {
    if (successMsg) {
      const t = setTimeout(() => setSuccessMsg(null), 4000);
      return () => clearTimeout(t);
    }
    return undefined;
  }, [successMsg]);

  const handlePrevDay = () => setSelectedDate(prev => {
    const d = new Date(prev); d.setDate(d.getDate() - 1); return d;
  });
  const handleNextDay = () => setSelectedDate(prev => {
    const d = new Date(prev); d.setDate(d.getDate() + 1); return d;
  });
  const handleToday = () => setSelectedDate(new Date());

  const handleDateInputChange = (val: string) => {
    setDateInputVal(val);
    if (val && !isNaN(Date.parse(val))) {
      const [y, m, d] = val.split('-').map(Number);
      if (!isNaN(y) && !isNaN(m) && !isNaN(d)) setSelectedDate(new Date(y, m - 1, d));
    }
  };

  const currentDayWorkingHours = useMemo(() => {
    const dayName = DAY_NAMES[selectedDate.getDay()];
    const entry = workingHours.find(wh => wh.day.toLowerCase() === dayName.toLowerCase());
    if (!entry) {
      const isWeekend = selectedDate.getDay() === 0 || selectedDate.getDay() === 6;
      return { enabled: !isWeekend, open: '09:00', close: '17:00', openMins: 9 * 60, closeMins: 17 * 60 };
    }
    const [openH, openM] = entry.open.split(':').map(Number);
    const [closeH, closeM] = entry.close.split(':').map(Number);
    return {
      enabled: entry.enabled,
      open: entry.open,
      close: entry.close,
      openMins: (openH || 0) * 60 + (openM || 0),
      closeMins: (closeH || 0) * 60 + (closeM || 0)
    };
  }, [selectedDate, workingHours]);

  const handleStatusChange = async (bookingId: string, nextStatus: StatusType) => {
    if (isUser) return;
    setUpdatingStatusId(bookingId);
    setError(null);
    try {
      const updated = await updateBooking(bookingId, { status: nextStatus });
      setBookings(prev =>
        prev.map(b => {
          if (b.id !== bookingId) return b;
          const nextArrived =
            typeof updated.arrived === 'boolean'
              ? updated.arrived
              : nextStatus === 'arrived'
                ? true
                : nextStatus === 'not_arrived' || nextStatus === 'no_show' || nextStatus === 'cancelled'
                  ? false
                  : b.arrived;
          return { ...b, ...updated, status: updated.status || nextStatus, arrived: nextArrived };
        }),
      );
      setSuccessMsg(`Status updated to ${BOOKING_STATUS_LABELS[nextStatus]}.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to update booking status.');
    } finally {
      setUpdatingStatusId(null);
    }
  };

  const confirmDelete = async (id: string) => {
    if (isUser) return;
    try {
      await deleteBooking(id);
      setBookings(prev => prev.filter(b => b.id !== id));
      setSuccessMsg('Booking cancelled.');
    } catch {
      setError('Failed to delete booking.');
    }
  };

  const startEditing = (booking: CalendarBooking) => {
    if (isUser) return;
    const sDate = new Date(booking.startTime);
    const eDate = new Date(booking.endTime);
    const startParts = getBusinessDateParts(sDate);
    const endParts = getBusinessDateParts(eDate);
    setEditForm({
      summary: booking.summary || '',
      customerPhone: booking.customerPhone || '',
      dateStr: startParts.date,
      startTimeStr: `${String(startParts.hour).padStart(2, '0')}:${String(startParts.minute).padStart(2, '0')}`,
      endTimeStr: `${String(endParts.hour).padStart(2, '0')}:${String(endParts.minute).padStart(2, '0')}`,
      status: getEffectiveBookingStatus(booking),
      notes: booking.notes || '',
      amount: typeof booking.amount === 'number' && Number.isFinite(booking.amount) ? String(booking.amount) : ''
    });
    setEditingBooking(booking);
  };

  const handleSaveEdit = async () => {
    if (!editingBooking) return;
    try {
      const [startH, startM] = editForm.startTimeStr.split(':').map(Number);
      const [endH, endM] = editForm.endTimeStr.split(':').map(Number);
      const trimmedAmount = editForm.amount.trim();
      let parsedAmount: number | null = null;
      if (trimmedAmount !== '') {
        const numericAmount = Number(trimmedAmount);
        if (!Number.isFinite(numericAmount) || !Number.isInteger(numericAmount) || numericAmount < 0) {
          setError('Amount must be a whole dollar number (0 or greater).');
          return;
        }
        parsedAmount = numericAmount;
      }
      const payload = {
        summary: editForm.summary,
        customerPhone: editForm.customerPhone,
        startTime: businessLocalTimestamp(editForm.dateStr, startH * 60 + startM),
        endTime: businessLocalTimestamp(editForm.dateStr, endH * 60 + endM),
        status: editForm.status,
        notes: editForm.notes,
        amount: parsedAmount
      };
      const updated = await updateBooking(editingBooking.id, payload);
      setBookings(prev =>
        prev.map(b => {
          if (b.id !== editingBooking.id) return b;
          const nextStatus = (updated.status || payload.status) as StatusType;
          const nextArrived =
            typeof updated.arrived === 'boolean'
              ? updated.arrived
              : nextStatus === 'arrived'
                ? true
                : nextStatus === 'not_arrived' || nextStatus === 'no_show' || nextStatus === 'cancelled'
                  ? false
                  : b.arrived;
          return { ...b, ...payload, ...updated, status: nextStatus, arrived: nextArrived };
        }),
      );
      setEditingBooking(null);
      setSuccessMsg('Appointment updated.');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save changes.');
    }
  };

  const openCustomerThread = async (booking: CalendarBooking) => {
    if (isUser || !booking.customerPhone || openingBookingId) return;
    setOpeningBookingId(booking.id);
    try {
      const targetPhone = canonicalPhone(booking.customerPhone);
      const threads = await listThreads();
      const phoneMatches = threads.filter(t => canonicalPhone(t.customerPhone) === targetPhone);
      const storedThread = phoneMatches.find(thread => (
        thread.id === booking.threadId
        && (!booking.smsAccountKey || thread.smsAccountKey === booking.smsAccountKey)
      ));
      if (storedThread) {
        onOpenThread(storedThread.id);
        return;
      }
      const account = selectSmsAccount();
      if (!account) {
        setError('No SMS conversation is linked to this booking.');
        return;
      }
      const match = phoneMatches.find(thread => thread.smsAccountKey === account);
      if (!match) {
        setError(`No SMS conversation for ${booking.customerPhone}.`);
        return;
      }
      onOpenThread(match.id);
    } catch {
      setError('Could not open conversation.');
    } finally {
      setOpeningBookingId(null);
    }
  };

  const generateArrivalLink = async (booking: CalendarBooking) => {
    if (isUser || generatingArrivalId) return;
    setGeneratingArrivalId(booking.id);
    setError(null);
    try {
      const targetPhone = canonicalPhone(booking.customerPhone || '');
      const threads = await listThreads();
      const phoneMatches = threads.filter(thread => canonicalPhone(thread.customerPhone) === targetPhone);
      const storedThread = phoneMatches.find(thread => (
        thread.id === booking.threadId
        && (!booking.smsAccountKey || thread.smsAccountKey === booking.smsAccountKey)
      ));
      const account = storedThread?.smsAccountKey || selectSmsAccount();
      if (!account) throw new Error('No SMS account is available for this booking.');
      const thread = storedThread || phoneMatches.find(item => item.smsAccountKey === account);
      const result = await createArrivalInvite(booking, account, thread?.id);
      const boundBooking = {
        ...booking,
        smsAccountKey: result.session.smsAccountKey,
        threadId: result.session.threadId,
      };
      setBookings(current => current.map(item => item.id === booking.id ? boundBooking : item));
      setArrivalLink({ booking: boundBooking, link: result.link });
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not create the arrival link.');
    } finally {
      setGeneratingArrivalId(null);
    }
  };

  const copyArrivalLink = async () => {
    if (!arrivalLink) return;
    await navigator.clipboard.writeText(arrivalLink.link);
    setSuccessMsg('Arrival link copied. The previous link for this booking is now disabled.');
  };

  const dayFilteredBookings = useMemo(() => {
    const targetDateStr =
      selectedDateStr ||
      `${selectedDate.getFullYear()}-${String(selectedDate.getMonth() + 1).padStart(2, '0')}-${String(selectedDate.getDate()).padStart(2, '0')}`;
    return bookings.filter(b => {
      const d = new Date(b.startTime);
      return getBusinessDateParts(d).date === targetDateStr;
    });
  }, [bookings, selectedDate, selectedDateStr]);

  const completedTotals = useMemo(
    () => calculateCompletedBookingTotals(dayFilteredBookings, serviceAddons),
    [dayFilteredBookings, serviceAddons],
  );

  const isSelectedDateToday = useMemo(() => (
    selectedDateStr
      ? selectedDateStr === getBusinessDateParts(now).date
      : formatLocalDateISO(selectedDate) === formatLocalDateISO(now)
  ), [selectedDate, selectedDateStr, now]);

  const nowTopPx = useMemo(() => {
    if (!isSelectedDateToday) return null;
    const nowParts = getBusinessDateParts(now);
    const totalMins = nowParts.hour * 60 + nowParts.minute;
    const start = TIMELINE_START_H * 60;
    const end = TIMELINE_END_H * 60;
    if (totalMins < start || totalMins > end) return null;
    return minutesToPx(totalMins - start);
  }, [now, isSelectedDateToday]);

  // ── Mouse drag for move ──────────────────────────────────────────────────
  const handleDragStart = (e: React.MouseEvent, bookingId: string) => {
    if (isUser) return;
    e.preventDefault();
    const booking = bookings.find(b => b.id === bookingId);
    if (!booking) return;
    const s = new Date(booking.startTime);
    const en = new Date(booking.endTime);
    dragRef.current = {
      type: 'move',
      bookingId,
      startMouseY: e.clientY,
      origStartMins: getBusinessDateParts(s).hour * 60 + getBusinessDateParts(s).minute,
      origEndMins: getBusinessDateParts(en).hour * 60 + getBusinessDateParts(en).minute
    };
    setDraggingId(bookingId);
    setDragPreview({ startMins: minsFromTimelineStart(s) + TIMELINE_START_H * 60, endMins: minsFromTimelineStart(en) + TIMELINE_START_H * 60 });
  };

  // ── Mouse drag for resize ─────────────────────────────────────────────────
  const handleResizeStart = (e: React.MouseEvent, bookingId: string) => {
    if (isUser) return;
    e.preventDefault();
    e.stopPropagation();
    const booking = bookings.find(b => b.id === bookingId);
    if (!booking) return;
    const s = new Date(booking.startTime);
    const en = new Date(booking.endTime);
    dragRef.current = {
      type: 'resize',
      bookingId,
      startMouseY: e.clientY,
      origStartMins: getBusinessDateParts(s).hour * 60 + getBusinessDateParts(s).minute,
      origEndMins: getBusinessDateParts(en).hour * 60 + getBusinessDateParts(en).minute
    };
    setDraggingId(bookingId);
    setDragPreview({ startMins: minsFromTimelineStart(s) + TIMELINE_START_H * 60, endMins: minsFromTimelineStart(en) + TIMELINE_START_H * 60 });
  };

  useEffect(() => {
    const onMouseMove = (e: MouseEvent) => {
      if (!dragRef.current) return;
      const { type, startMouseY, origStartMins, origEndMins } = dragRef.current;
      const deltaMins = pxToMins(e.clientY - startMouseY);
      const duration = origEndMins - origStartMins;

      if (type === 'move') {
        let newStart = snapToGrid(origStartMins + deltaMins);
        newStart = Math.max(TIMELINE_START_H * 60, Math.min(TIMELINE_END_H * 60 - 15, newStart));
        setDragPreview({ startMins: newStart, endMins: newStart + duration });
      } else {
        let newEnd = snapToGrid(origEndMins + deltaMins);
        newEnd = Math.max(origStartMins + 15, Math.min(TIMELINE_END_H * 60, newEnd));
        setDragPreview({ startMins: origStartMins, endMins: newEnd });
      }
    };

    const onMouseUp = async () => {
      if (!dragRef.current || !dragPreview) {
        dragRef.current = null;
        setDraggingId(null);
        setDragPreview(null);
        return;
      }
      const { bookingId } = dragRef.current;
      const booking = bookings.find(b => b.id === bookingId);
      if (booking) {
        const selectedDateStr = formatLocalDateISO(selectedDate);
        const payload = {
          startTime: businessLocalTimestamp(selectedDateStr, dragPreview.startMins),
          endTime: businessLocalTimestamp(selectedDateStr, dragPreview.endMins),
        };
        try {
          const updated = await updateBooking(bookingId, payload);
          setBookings(prev => prev.map(b => b.id === bookingId ? { ...b, ...payload, ...updated } : b));
          setSuccessMsg(`Updated "${booking.summary}" ${formatTime(new Date(updated.startTime))}–${formatTime(new Date(updated.endTime))}`);
        } catch {
          setError('Failed to reschedule.');
        }
      }
      dragRef.current = null;
      setDraggingId(null);
      setDragPreview(null);
    };

    window.addEventListener('mousemove', onMouseMove);
    window.addEventListener('mouseup', onMouseUp);
    return () => {
      window.removeEventListener('mousemove', onMouseMove);
      window.removeEventListener('mouseup', onMouseUp);
    };
  }, [bookings, dragPreview, selectedDate]);

  const toggleExpand = (id: string) => {
    setExpandedIds(prev => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id); else next.add(id);
      return next;
    });
  };

  const timelineHours = useMemo(() => {
    const h: number[] = [];
    for (let i = TIMELINE_START_H; i <= TIMELINE_END_H; i++) h.push(i);
    return h;
  }, []);

  const totalGridHeight = TOTAL_HOURS * HOUR_HEIGHT_PX;

  return (
    <div className={`flex-1 bg-[#faf9f6] flex flex-col h-full overflow-hidden font-sans text-slate-800 ${embeddedInHub ? 'px-2 pt-1.5 pb-2 sm:px-5 sm:pt-2 sm:pb-4' : 'px-2 pt-0 pb-2 sm:p-5'}`}>

      {/* ── Header ── */}
      {embeddedInHub ? (
        <div className="mb-1.5 flex items-center justify-between gap-2 shrink-0 px-0.5">
          <p className="text-[11px] font-semibold text-slate-500 truncate">
            <span className="text-rose-600 font-bold">{DAY_NAMES[selectedDate.getDay()]}</span>
            {' · '}
            {currentDayWorkingHours.enabled
              ? `${currentDayWorkingHours.open}–${currentDayWorkingHours.close}`
              : 'Closed'}
          </p>
          <div className="inline-flex items-center bg-slate-100 p-0.5 rounded-lg border border-slate-200 shrink-0">
            <button
              type="button"
              data-testid="bookings-view-day-btn"
              onClick={() => switchViewMode('day')}
              className={`flex items-center gap-1 px-2.5 py-1 text-[11px] font-bold rounded-md transition-all cursor-pointer ${viewMode === 'day' ? 'bg-white text-rose-600 shadow-2xs border border-slate-200' : 'text-slate-500 hover:text-slate-800'}`}
            >
              <Grid className="w-3 h-3" /> Day
            </button>
            <button
              type="button"
              data-testid="bookings-view-list-btn"
              onClick={() => switchViewMode('list')}
              className={`flex items-center gap-1 px-2.5 py-1 text-[11px] font-bold rounded-md transition-all cursor-pointer ${viewMode === 'list' ? 'bg-white text-rose-600 shadow-2xs border border-slate-200' : 'text-slate-500 hover:text-slate-800'}`}
            >
              <List className="w-3 h-3" /> List
            </button>
          </div>
        </div>
      ) : (
      <div className="bg-white rounded-2xl border border-slate-150 px-3 pt-1 pb-2 sm:p-5 shadow-xs mb-2 sm:mb-4 shrink-0 flex flex-col lg:flex-row justify-between items-stretch lg:items-center gap-2 sm:gap-4">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-rose-50 border border-rose-100 hidden sm:flex items-center justify-center text-rose-600 shadow-2xs shrink-0">
            <CalendarDays className="w-5 h-5" />
          </div>
          <div>
            <h1 className="text-base sm:text-lg font-bold text-slate-800 flex items-center gap-2">
              <span className="sm:hidden">Bookings</span><span className="hidden sm:inline">Appointments &amp; Bookings</span>
              <span className="hidden sm:inline text-[11px] px-2 py-0.5 rounded-full bg-slate-100 font-bold text-slate-600 border border-slate-200">
                {bookings.length} Total
              </span>
            </h1>
            <p className="text-[11px] text-slate-500 font-semibold mt-0.5">
              <span className="text-rose-600 font-bold">{DAY_NAMES[selectedDate.getDay()]}</span>
              {' · '}
              {selectedDate.toLocaleDateString('en-AU', { day: 'numeric', month: 'long', year: 'numeric' })}
            </p>
          </div>
        </div>

        {/* Day navigation */}
        <div className="flex items-center gap-2 bg-slate-50 p-1.5 rounded-xl border border-slate-200 shadow-2xs justify-center flex-wrap sm:flex-nowrap">
          <button
            onClick={handlePrevDay}
            className="p-1.5 hover:bg-white rounded-lg border border-transparent hover:border-slate-200 transition-all text-slate-600 cursor-pointer"
            title="Previous Day"
          >
            <ChevronLeft className="w-4 h-4" />
          </button>
          <button
            onClick={handleToday}
            className="px-2.5 py-1 text-xs font-bold bg-white border border-slate-200 rounded-lg text-slate-700 hover:bg-slate-100 transition-all cursor-pointer shadow-2xs"
          >
            Today
          </button>
          <button
            onClick={handleNextDay}
            className="p-1.5 hover:bg-white rounded-lg border border-transparent hover:border-slate-200 transition-all text-slate-600 cursor-pointer"
            title="Next Day"
          >
            <ChevronRight className="w-4 h-4" />
          </button>
          <div className="h-4 w-px bg-slate-200 mx-1 hidden sm:block" />
          <div className="hidden sm:flex items-center gap-1 bg-white px-2.5 py-1 rounded-lg border border-slate-200">
            <Calendar className="w-3.5 h-3.5 text-rose-500 shrink-0" />
            <input
              type="date"
              value={dateInputVal}
              onChange={e => handleDateInputChange(e.target.value)}
              className="text-xs font-bold text-slate-700 focus:outline-none bg-transparent cursor-pointer"
            />
          </div>
        </div>

        {/* Right controls */}
        <div className="flex items-center justify-between sm:justify-end gap-2.5 flex-wrap">
          {/* Working Hours Badge */}
          {currentDayWorkingHours.enabled ? (
            <span className="hidden sm:inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-700 font-extrabold text-[11px] shrink-0">
              <span className="w-2 h-2 rounded-full bg-emerald-500 animate-pulse" />
              {currentDayWorkingHours.open} – {currentDayWorkingHours.close}
            </span>
          ) : (
            <span className="hidden sm:inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-slate-100 border border-slate-200 text-slate-600 font-bold text-[11px] shrink-0">
              <Lock className="w-3 h-3 text-slate-400" /> Closed
            </span>
          )}
          {/* Quick Action: Edit Availability */}
          <button
            onClick={() => switchViewMode(viewMode === 'availability' ? (isUser ? 'list' : 'day') : 'availability')}
            className={`hidden sm:flex items-center gap-1.5 px-3 py-1.5 text-xs font-bold rounded-xl border transition-all cursor-pointer shadow-2xs ${
              viewMode === 'availability'
                ? 'bg-rose-50 border-rose-200 text-rose-700'
                : 'bg-white hover:bg-slate-50 border-slate-200 text-slate-700'
            }`}
            title="Edit Availability Schedule"
          >
            <Clock className="w-3.5 h-3.5 text-rose-600" />
            <span className="hidden sm:inline">Edit Availability</span>
          </button>
          <div className="flex w-full sm:w-auto items-center bg-slate-100 p-1 rounded-xl border border-slate-200">
            <button
              onClick={() => switchViewMode('day')}
              className={`flex flex-1 sm:flex-initial justify-center items-center gap-1.5 px-3 py-1.5 text-xs font-bold rounded-lg transition-all cursor-pointer ${viewMode === 'day' ? 'bg-white text-rose-600 shadow-2xs border border-slate-200' : 'text-slate-500 hover:text-slate-800'}`}
            >
              <Grid className="w-3.5 h-3.5" /> Day
            </button>
            <button
              onClick={() => switchViewMode('list')}
              className={`flex flex-1 sm:flex-initial justify-center items-center gap-1.5 px-3 py-1.5 text-xs font-bold rounded-lg transition-all cursor-pointer ${viewMode === 'list' ? 'bg-white text-rose-600 shadow-2xs border border-slate-200' : 'text-slate-500 hover:text-slate-800'}`}
            >
              <List className="w-3.5 h-3.5" /> List
            </button>
            <button
              onClick={() => switchViewMode('availability')}
              className={`flex flex-1 sm:flex-initial justify-center items-center gap-1.5 px-3 py-1.5 text-xs font-bold rounded-lg transition-all cursor-pointer ${viewMode === 'availability' ? 'bg-white text-rose-600 shadow-2xs border border-slate-200' : 'text-slate-500 hover:text-slate-800'}`}
            >
              <Clock className="w-3.5 h-3.5" /> Availability
            </button>
          </div>
          <button
            onClick={fetchAllData}
            disabled={loading}
            className="hidden sm:flex items-center gap-1.5 px-3 py-2 text-xs font-bold bg-white hover:bg-slate-50 border border-slate-200 rounded-xl transition-all cursor-pointer text-slate-700 shadow-2xs"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            <span className="hidden sm:inline">Refresh</span>
          </button>
        </div>
      </div>
      )}

      {/* ── Alerts ── */}
      {error && (
        <div className="mb-4 p-3 bg-rose-50 border border-rose-200 text-rose-700 text-xs rounded-xl font-bold flex items-center justify-between shadow-2xs shrink-0">
          <div className="flex items-center gap-2"><AlertCircle className="w-4 h-4 shrink-0" /><span>{error}</span></div>
          <button onClick={() => setError(null)} className="text-rose-400 hover:text-rose-600 cursor-pointer"><X className="w-4 h-4" /></button>
        </div>
      )}
      {successMsg && (
        <div className="mb-4 p-3 bg-emerald-50 border border-emerald-200 text-emerald-800 text-xs rounded-xl font-bold flex items-center justify-between shadow-2xs shrink-0">
          <div className="flex items-center gap-2"><CheckCircle2 className="w-4 h-4 shrink-0" /><span>{successMsg}</span></div>
          <button onClick={() => setSuccessMsg(null)} className="text-emerald-400 hover:text-emerald-600 cursor-pointer"><X className="w-4 h-4" /></button>
        </div>
      )}



      {/* ── Main View Area ── */}
      {viewMode === 'availability' ? (
        <div className="flex-1 bg-white rounded-2xl border border-slate-150 shadow-xs overflow-hidden flex flex-col min-h-0">
          <AvailabilityScheduleView onBackToBookings={() => switchViewMode(isUser ? 'list' : 'day')} />
        </div>
      ) : (
      <div className="flex-1 bg-white rounded-2xl border border-slate-150 shadow-xs overflow-hidden flex flex-col min-h-0">

        {loading && bookings.length === 0 ? (
          <div className="py-24 text-center text-xs text-slate-400 font-bold">
            <div className="w-8 h-8 border-2 border-rose-200 border-t-rose-600 rounded-full animate-spin mx-auto mb-3" />
            Loading schedule...
          </div>

        ) : viewMode === 'day' ? (

          /* ──────────────────────────────────────────────────────────────────
             DAY VIEW — Absolute-positioned timeline. Cards take up exactly
             the height matching their duration. The container scrolls.
          ─────────────────────────────────────────────────────────────────── */
          <div className="flex-1 overflow-y-auto">
            {/* Single-column grid — time labels are overlaid on the hour lines */}
            <div className="relative" style={{ height: totalGridHeight }}>

              {/* Hour rows with inline time label + 15-min dotted sub-lines */}
              {timelineHours.slice(0, -1).map(h => {
                const topPx = (h - TIMELINE_START_H) * HOUR_HEIGHT_PX;
                const hMins = h * 60;
                const inWork = currentDayWorkingHours.enabled
                  && hMins >= currentDayWorkingHours.openMins
                  && hMins < currentDayWorkingHours.closeMins;
                const label = h < 12 ? `${h}am` : h === 12 ? '12pm' : `${h - 12}pm`;
                return (
                  <div
                    key={h}
                    className={`absolute inset-x-0 border-t border-slate-200 ${inWork ? 'bg-white' : 'bg-slate-50/50'}`}
                    style={{ top: topPx, height: HOUR_HEIGHT_PX }}
                  >
                    {/* Time label sits on the separator line */}
                    <span className="absolute left-1.5 -top-[9px] text-[9px] font-bold text-slate-400 bg-inherit leading-none px-0.5 z-10 pointer-events-none">
                      {label}
                    </span>
                    {[15, 30, 45].map(m => (
                      <div
                        key={m}
                        className="absolute inset-x-0 border-t border-dashed border-slate-200/60"
                        style={{ top: minutesToPx(m) }}
                      />
                    ))}
                  </div>
                );
              })}

              {/* Final border */}
              <div className="absolute inset-x-0 border-t border-slate-200" style={{ top: totalGridHeight }} />

              {/* NOW red indicator line */}
              {nowTopPx !== null && (
                <div
                  className="absolute inset-x-0 z-30 flex items-center pointer-events-none"
                  style={{ top: nowTopPx }}
                >
                  <div className="w-2.5 h-2.5 rounded-full bg-rose-500 border-2 border-white shadow-sm ml-1 shrink-0" />
                  <div className="flex-1 h-[2px] bg-rose-500 shadow-sm" />
                  <span className="px-1.5 py-0.5 text-[8px] font-extrabold bg-rose-600 text-white rounded-full mr-1 animate-pulse shrink-0">
                    {formatTime(now)}
                  </span>
                </div>
              )}

              {/* Booking cards */}
              {dayFilteredBookings.map(booking => {
                const sDate = new Date(booking.startTime);
                const eDate = new Date(booking.endTime);

                let startMins = minsFromTimelineStart(sDate);
                let endMins = minsFromTimelineStart(eDate);

                if (draggingId === booking.id && dragPreview) {
                  startMins = dragPreview.startMins - TIMELINE_START_H * 60;
                  endMins = dragPreview.endMins - TIMELINE_START_H * 60;
                }

                const topPx = Math.max(0, minutesToPx(startMins));
                const heightPx = Math.max(minutesToPx(Math.max(endMins - startMins, 0)), 18);
                const bufferMins = booking.bufferMinutes ?? 0;
                const bufferStartPx = Math.max(0, minutesToPx(endMins));
                const bufferEndPx = Math.min(totalGridHeight, minutesToPx(endMins + bufferMins));
                const bufferHeightPx = bufferEndPx - bufferStartPx;

                return (
                  <Fragment key={booking.id}>
                  <BookingCard
                    booking={booking}
                    isUser={isUser}
                    isInArrivalWindow={isBookingInArrivalWindow(booking)}
                    openingArrivalId={openingArrivalId}
                    topPx={topPx}
                    heightPx={heightPx}
                    isExpanded={expandedIds.has(booking.id)}
                    isDragging={draggingId === booking.id}
                    onToggleExpand={() => toggleExpand(booking.id)}
                    onDragStart={handleDragStart}
                    onResizeStart={handleResizeStart}
                    onEdit={startEditing}
                    onDelete={id => setDeleteConfirmBookingId(id)}
                    onStatusChange={(bookingId, nextStatus) => void handleStatusChange(bookingId, nextStatus)}
                    updatingStatusId={updatingStatusId}
                    onOpenThread={openCustomerThread}
                    onCreateArrivalLink={generateArrivalLink}
                    onOpenArrivalShortcut={openBookingArrivalShortcut}
                    openingBookingId={openingBookingId}
                  />
                  {booking.status !== 'cancelled' && bufferMins > 0 && bufferHeightPx > 0 && (
                    <div
                      data-testid={`booking-buffer-block-${booking.id}`}
                      className="pointer-events-none absolute left-1 right-1 z-[5] flex items-center justify-center overflow-hidden rounded-b-lg border border-dashed border-slate-300 bg-slate-200/80 px-2 text-[10px] font-bold text-slate-600"
                      style={{ top: bufferStartPx, height: bufferHeightPx }}
                    >
                      {bufferHeightPx >= 16 ? `Buffer (${bufferMins}m)` : null}
                    </div>
                  )}
                  </Fragment>
                );
              })}

              {/* Empty state */}
              {dayFilteredBookings.length === 0 && !loading && (
                <div className="absolute inset-0 flex flex-col items-center justify-center text-xs text-slate-400 font-bold gap-2 pointer-events-none">
                  <CalendarDays className="w-10 h-10 text-slate-200 stroke-[1.5]" />
                  <span>No bookings for {DAY_NAMES[selectedDate.getDay()]}</span>
                </div>
              )}
            </div>
          </div>

        ) : (

          /* ── LIST VIEW ── */
          <div className="flex-1 overflow-y-auto p-4 flex flex-col gap-3">
            {dayFilteredBookings.length === 0 ? (
              <div className="py-24 text-center text-xs text-slate-400 font-bold flex flex-col items-center gap-2">
                <Calendar className="w-12 h-12 text-slate-200 stroke-[1.5]" />
                <span>No bookings for {DAY_NAMES[selectedDate.getDay()]}</span>
              </div>
            ) : (
              <>
              {dayFilteredBookings.map((booking: CalendarBooking) => {
                const dateObj = new Date(booking.startTime);
                const endObj = new Date(booking.endTime);
                const durationMins = Math.round((endObj.getTime() - dateObj.getTime()) / 60000);
                const inWindow = isBookingInArrivalWindow(booking);
                if (isUser) {
                  const parsed = parseBookingSummaryParts(booking.summary, booking.clientName, booking.serviceName);
                  return (
                    <div
                      key={booking.id}
                      className="bg-white rounded-xl border border-slate-150 p-4 shadow-2xs flex flex-col sm:flex-row sm:items-center justify-between gap-3"
                    >
                      <div className="flex flex-col gap-1.5">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-sm font-black text-slate-900">{parsed.clientName}</span>
                          <span className="text-xs font-bold text-indigo-700 bg-indigo-50 border border-indigo-100 px-2 py-0.5 rounded-lg">
                            {parsed.serviceName}
                          </span>
                        </div>
                        <div className="flex flex-wrap items-center gap-3 text-xs text-slate-600 font-semibold">
                          <span className="flex items-center gap-1.5">
                            <Clock className="w-3.5 h-3.5 text-slate-400" />
                            {formatTime(dateObj)}–{formatTime(endObj)} · {durationMins}m
                          </span>
                          {booking.status !== 'cancelled' && (booking.bufferMinutes ?? 0) > 0 && (
                            <span
                              data-testid={`booking-buffer-badge-${booking.id}`}
                              className="rounded-lg border border-slate-200 bg-slate-100 px-2 py-0.5 text-[11px] font-bold text-slate-600"
                            >
                              +{booking.bufferMinutes}m buffer
                            </span>
                          )}
                          {typeof booking.amount === 'number' && (
                            <span className="rounded-lg border border-emerald-200 bg-emerald-50 px-2 py-0.5 font-black text-emerald-700">
                              ${booking.amount.toLocaleString('en-AU')}
                            </span>
                          )}
                        </div>
                      </div>
                      {inWindow && (
                        <button
                          type="button"
                          disabled={openingArrivalId === booking.id}
                          onClick={() => void openBookingArrivalShortcut(booking)}
                          className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-emerald-600 px-3.5 py-2 text-xs font-black text-white hover:bg-emerald-700 cursor-pointer disabled:opacity-50 shrink-0"
                        >
                          <DoorOpen className="w-4 h-4" />
                          {openingArrivalId === booking.id ? 'Opening…' : 'Open Arrival / Call'}
                        </button>
                      )}
                    </div>
                  );
                }

                const bookingAmounts = calculateBookingAmounts(booking, serviceAddons);

                return (
                  <div
                    key={booking.id}
                    className="bg-white rounded-xl border border-slate-150 p-4 shadow-2xs hover:shadow-xs transition-all flex flex-col sm:flex-row sm:items-center justify-between gap-4"
                  >
                    <div className="flex flex-col gap-1.5">
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={() => void openCustomerThread(booking)}
                          disabled={!booking.customerPhone || openingBookingId !== null}
                          className="text-left text-sm font-bold text-indigo-600 hover:underline disabled:text-slate-800 cursor-pointer"
                        >
                          {booking.summary}
                        </button>
                        <StatusBadge
                          status={booking.status}
                          arrived={booking.arrived}
                          arrivedTestId={`booking-arrived-badge-${booking.id}`}
                        />
                      </div>
                      <div className="flex flex-wrap items-center gap-y-1.5 gap-x-4 text-xs text-slate-500 font-semibold">
                        <span className="flex items-center gap-1.5">
                          <Phone className="w-3.5 h-3.5 text-slate-400" />
                          {booking.customerPhone || 'No Phone'}
                        </span>
                        <span className="flex items-center gap-1.5">
                          <Clock className="w-3.5 h-3.5 text-slate-400" />
                          {dateObj.toLocaleDateString('en-AU', { timeZone: BUSINESS_TIME_ZONE, weekday: 'short', day: 'numeric', month: 'short' })} · {formatTime(dateObj)}–{formatTime(endObj)}
                        </span>
                        {booking.status !== 'cancelled' && (booking.bufferMinutes ?? 0) > 0 && (
                          <span
                            data-testid={`booking-buffer-badge-${booking.id}`}
                            className="rounded-lg border border-slate-200 bg-slate-100 px-2 py-0.5 text-[11px] font-bold text-slate-600"
                          >
                            +{booking.bufferMinutes}m buffer
                          </span>
                        )}
                        <span className="inline-flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => startEditing(booking)}
                            title="Click to edit amount"
                            data-testid={`booking-amount-pill-${booking.id}`}
                            className="rounded-lg border border-emerald-100 bg-emerald-50 px-2 py-1 font-black text-emerald-700 hover:bg-emerald-100 hover:border-emerald-200 transition-colors cursor-pointer"
                          >
                            {bookingAmounts.total !== null ? formatAudAmount(bookingAmounts.total) : 'Amount unavailable'}
                          </button>
                          {bookingAmounts.total !== null && bookingAmounts.naturalDeduction > 0 && bookingAmounts.net !== null && (
                            <span
                              data-testid={`booking-net-amount-${booking.id}`}
                              className="rounded-lg border border-sky-100 bg-sky-50 px-2 py-1 font-black text-sky-700"
                            >
                              Net {formatAudAmount(bookingAmounts.net)}
                            </span>
                          )}
                        </span>
                        {booking.notes && (
                          <span className="flex items-center gap-1 text-slate-400">
                            <FileText className="w-3.5 h-3.5" />{booking.notes}
                          </span>
                        )}
                      </div>
                    </div>
                    <div className="flex items-center gap-2 shrink-0 justify-between sm:justify-end border-t sm:border-t-0 pt-2 sm:pt-0 border-slate-100">
                      <div className="flex items-center gap-1.5 flex-wrap">
                        {inWindow && (
                          <button
                            type="button"
                            disabled={openingArrivalId === booking.id}
                            onClick={() => void openBookingArrivalShortcut(booking)}
                            className="flex items-center gap-1.5 px-2.5 py-1 text-xs font-bold rounded-xl cursor-pointer bg-emerald-600 text-white hover:bg-emerald-700 disabled:opacity-50"
                          >
                            <DoorOpen className="w-3.5 h-3.5" />
                            {openingArrivalId === booking.id ? 'Opening…' : 'Open Arrival / Call'}
                          </button>
                        )}
                        <button
                          onClick={() => void generateArrivalLink(booking)}
                          disabled={generatingArrivalId !== null || booking.status === 'cancelled'}
                          className="flex items-center gap-1.5 px-2.5 py-1 text-xs font-bold rounded-xl cursor-pointer bg-indigo-50 text-indigo-700 border border-indigo-200 disabled:opacity-50"
                        ><Link2 className="w-3.5 h-3.5" />{generatingArrivalId === booking.id ? 'Creating…' : 'Arrival link'}</button>
                        <select
                          data-testid={`booking-status-select-${booking.id}`}
                          aria-label="Booking status"
                          value={getEffectiveBookingStatus(booking)}
                          disabled={updatingStatusId === booking.id}
                          onChange={e => void handleStatusChange(booking.id, e.target.value as StatusType)}
                          className="px-2.5 py-1 text-xs font-bold rounded-xl bg-slate-50 text-slate-700 border border-slate-200 hover:border-slate-300 focus:outline-none focus:ring-1 focus:ring-rose-500 cursor-pointer disabled:opacity-50"
                        >
                          {ADMIN_BOOKING_STATUS_OPTIONS.map(opt => (
                            <option key={opt.value} value={opt.value}>{opt.label}</option>
                          ))}
                          {getEffectiveBookingStatus(booking) === 'completed' && (
                            <option value="completed">Completed</option>
                          )}
                        </select>
                      </div>
                      <div className="flex items-center gap-1">
                        <button
                          onClick={() => startEditing(booking)}
                          className="px-3 py-1.5 text-xs font-bold text-slate-700 bg-slate-100 hover:bg-slate-200 rounded-xl cursor-pointer"
                        >Edit</button>
                        <button
                          onClick={() => setDeleteConfirmBookingId(booking.id)}
                          className="p-1.5 text-rose-600 hover:bg-rose-50 rounded-xl border border-rose-100 cursor-pointer"
                        ><Trash2 className="w-4 h-4" /></button>
                      </div>
                    </div>
                  </div>
                );
              })}
              {!isUser && (
                <div className="mt-2 w-full max-w-md self-end rounded-2xl border border-slate-200 bg-slate-50 p-4 shadow-2xs">
                  <p className="mb-3 text-[10px] font-black uppercase tracking-wider text-slate-400">Arrived &amp; completed bookings</p>
                  {completedTotals.rows.length > 0 ? completedTotals.rows.map(([provider, amount]) => (
                    <div key={provider} className="flex items-center justify-between py-1.5 text-sm font-bold text-slate-600">
                      <span>{provider} total</span>
                      <span>{formatAudAmount(amount)}</span>
                    </div>
                  )) : (
                    <p className="py-1 text-xs font-semibold text-slate-400">No arrived or completed bookings for this day.</p>
                  )}
                  <div className="mt-2 grid grid-cols-3 gap-2 border-t border-slate-200 pt-3">
                    <div className="flex flex-col">
                      <span className="text-[10px] font-black uppercase tracking-wider text-slate-400">Total</span>
                      <span data-testid="bookings-totals-total" className="text-base font-black text-slate-900">
                        {formatAudAmount(completedTotals.grandTotal)}
                      </span>
                    </div>
                    <div className="flex flex-col">
                      <span className="text-[10px] font-black uppercase tracking-wider text-slate-400">Net (less Natural)</span>
                      <span data-testid="bookings-totals-net" className="text-base font-black text-sky-700">
                        {formatAudAmount(completedTotals.grandNet)}
                      </span>
                    </div>
                    <div className="flex flex-col">
                      <span className="text-[10px] font-black uppercase tracking-wider text-slate-400">40% of Net</span>
                      <span data-testid="bookings-totals-net-40" className="text-base font-black text-emerald-700">
                        {formatAudAmount(completedTotals.grandNetShare40)}
                      </span>
                    </div>
                  </div>
                  {serviceAddonsError && (
                    <p
                      data-testid="bookings-totals-addons-warning"
                      className="mt-2 flex items-center gap-1.5 text-[11px] font-semibold text-amber-700"
                    >
                      <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                      {serviceAddonsError}
                    </p>
                  )}
                </div>
              )}
              </>
            )}
          </div>
        )}
      </div>
      )}

      {/* ── Edit Modal ── */}
      {!isUser && arrivalLink && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/60 p-4 backdrop-blur-xs">
          <div className="w-full max-w-lg rounded-2xl bg-white p-6 shadow-2xl">
            <div className="flex items-start justify-between gap-4">
                <div><h3 className="text-base font-black text-slate-900">Customer arrival link</h3><p className="mt-1 text-xs text-slate-500">{arrivalLink.booking.summary}</p></div>
              <button onClick={() => setArrivalLink(null)} className="rounded-lg p-1 text-slate-400 hover:bg-slate-100"><X className="h-5 w-5" /></button>
            </div>
              <p className="mt-4 text-sm leading-6 text-slate-600">Send this link to the customer. They can reopen it safely; only the first press of “I’ve arrived” creates the staff alert.</p>
            <div className="mt-4 break-all rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs text-slate-600">{arrivalLink.link}</div>
            <button onClick={() => void copyArrivalLink()} className="mt-4 flex w-full items-center justify-center gap-2 rounded-xl bg-indigo-600 px-4 py-3 text-sm font-black text-white"><Copy className="h-4 w-4" /> Copy link</button>
            <p className="mt-3 text-center text-[11px] text-slate-400">Creating another link for this booking immediately disables this one.</p>
          </div>
        </div>
      )}

      {!isUser && editingBooking && (
        <div className="fixed inset-0 bg-slate-950/60 backdrop-blur-xs flex items-center justify-center p-4 z-50">
          <div className="bg-white rounded-2xl border border-slate-150 p-6 shadow-2xl max-w-md w-full flex flex-col gap-4">
            <div className="flex items-center justify-between border-b border-slate-100 pb-3">
              <h3 className="text-base font-bold text-slate-800 flex items-center gap-2">
                <Edit3 className="w-4 h-4 text-rose-500" /> Edit Appointment
              </h3>
              <button onClick={() => setEditingBooking(null)} className="text-slate-400 hover:text-slate-600 p-1 rounded-lg hover:bg-slate-100 cursor-pointer">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="flex flex-col gap-3 text-xs font-semibold text-slate-700">
              <div>
                <label className="block mb-1 text-slate-500 font-bold">Service / Title</label>
                <input type="text" value={editForm.summary} onChange={e => setEditForm(p => ({ ...p, summary: e.target.value }))} className="w-full px-3 py-2 bg-slate-50 border border-slate-200 rounded-xl focus:outline-none focus:ring-1 focus:ring-rose-500 text-slate-800 font-bold" />
              </div>
              <div>
                <label className="block mb-1 text-slate-500 font-bold">Customer Phone</label>
                <input type="text" value={editForm.customerPhone} onChange={e => setEditForm(p => ({ ...p, customerPhone: e.target.value }))} className="w-full px-3 py-2 bg-slate-50 border border-slate-200 rounded-xl focus:outline-none focus:ring-1 focus:ring-rose-500 text-slate-800 font-bold" />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block mb-1 text-slate-500 font-bold">Date</label>
                  <input type="date" value={editForm.dateStr} onChange={e => setEditForm(p => ({ ...p, dateStr: e.target.value }))} className="w-full px-3 py-2 bg-slate-50 border border-slate-200 rounded-xl focus:outline-none focus:ring-1 focus:ring-rose-500 text-slate-800 font-bold" />
                </div>
                <div>
                  <label className="block mb-1 text-slate-500 font-bold">Status</label>
                  <select
                    data-testid="edit-booking-status-select"
                    value={editForm.status}
                    onChange={e => setEditForm(p => ({ ...p, status: e.target.value as StatusType }))}
                    className="w-full px-3 py-2 bg-slate-50 border border-slate-200 rounded-xl focus:outline-none focus:ring-1 focus:ring-rose-500 text-slate-800 font-bold"
                  >
                    {ADMIN_BOOKING_STATUS_OPTIONS.map(opt => (
                      <option key={opt.value} value={opt.value}>{opt.label}</option>
                    ))}
                    {editForm.status === 'completed' && (
                      <option value="completed">Completed</option>
                    )}
                  </select>
                </div>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block mb-1 text-slate-500 font-bold">Start Time</label>
                  <input type="time" step="900" value={editForm.startTimeStr} onChange={e => setEditForm(p => ({ ...p, startTimeStr: e.target.value }))} className="w-full px-3 py-2 bg-slate-50 border border-slate-200 rounded-xl focus:outline-none focus:ring-1 focus:ring-rose-500 text-slate-800 font-bold" />
                </div>
                <div>
                  <label className="block mb-1 text-slate-500 font-bold">End Time</label>
                  <input type="time" step="900" value={editForm.endTimeStr} onChange={e => setEditForm(p => ({ ...p, endTimeStr: e.target.value }))} className="w-full px-3 py-2 bg-slate-50 border border-slate-200 rounded-xl focus:outline-none focus:ring-1 focus:ring-rose-500 text-slate-800 font-bold" />
                </div>
              </div>
              <div>
                <label className="block mb-1 text-slate-500 font-bold">Amount ($)</label>
                <input
                  type="number"
                  min="0"
                  step="1"
                  data-testid="edit-booking-amount-input"
                  value={editForm.amount}
                  onChange={e => setEditForm(p => ({ ...p, amount: e.target.value }))}
                  placeholder="Leave blank for service default"
                  className="w-full px-3 py-2 bg-slate-50 border border-slate-200 rounded-xl focus:outline-none focus:ring-1 focus:ring-rose-500 text-slate-800 font-bold"
                />
              </div>
              <div>
                <label className="block mb-1 text-slate-500 font-bold">Notes</label>
                <textarea rows={3} value={editForm.notes} onChange={e => setEditForm(p => ({ ...p, notes: e.target.value }))} placeholder="Internal notes..." className="w-full px-3 py-2 bg-slate-50 border border-slate-200 rounded-xl focus:outline-none focus:ring-1 focus:ring-rose-500 text-slate-800 font-medium" />
              </div>
            </div>
            <div className="flex justify-end gap-2.5 mt-2 border-t border-slate-100 pt-3">
              <button type="button" onClick={() => setEditingBooking(null)} className="px-4 py-2 rounded-xl border border-slate-200 text-xs font-bold text-slate-600 hover:bg-slate-50 cursor-pointer">Cancel</button>
              <button type="button" onClick={handleSaveEdit} className="px-4 py-2 rounded-xl bg-rose-600 hover:bg-rose-700 text-white text-xs font-bold cursor-pointer shadow-2xs">Save Changes</button>
            </div>
          </div>
        </div>
      )}

      {/* ── Delete Confirm ── */}
      {!isUser && deleteConfirmBookingId !== null && (
        <div className="fixed inset-0 bg-slate-950/60 backdrop-blur-xs flex items-center justify-center p-4 z-50">
          <div className="bg-white rounded-2xl border border-slate-150 p-6 shadow-2xl max-w-sm w-full flex flex-col gap-4">
            <div className="flex items-center gap-3">
              <div className="w-10 h-10 rounded-full bg-rose-50 flex items-center justify-center text-rose-600 shrink-0">
                <Trash2 className="w-5 h-5" />
              </div>
              <h3 className="text-base font-bold text-slate-800">Cancel Appointment?</h3>
            </div>
            <p className="text-xs text-slate-500 font-semibold leading-relaxed">
              Are you sure you want to cancel and remove this booking? This action is permanent.
            </p>
            <div className="flex justify-end gap-2.5 mt-2">
              <button
                type="button"
                onClick={() => setDeleteConfirmBookingId(null)}
                className="px-4 py-2 rounded-xl border border-slate-200 text-xs font-bold text-slate-600 hover:bg-slate-50 cursor-pointer bg-white"
              >Keep</button>
              <button
                type="button"
                onClick={() => {
                  const id = deleteConfirmBookingId;
                  setDeleteConfirmBookingId(null);
                  void confirmDelete(id);
                }}
                className="px-4 py-2 rounded-xl bg-[#7a0b2e] hover:bg-[#5c0822] text-white text-xs font-bold cursor-pointer"
              >Yes, Cancel</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
