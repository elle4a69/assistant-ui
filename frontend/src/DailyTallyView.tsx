import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertCircle,
  CalendarDays,
  ChevronLeft,
  ChevronRight,
  Clock,
  ReceiptText,
  RefreshCw,
} from 'lucide-react';
import {
  getServiceAddons,
  listBookings,
  parseBookingSummaryParts,
  type CalendarBooking,
  type ServiceAddon,
} from './api';
import {
  calculateBookingAmounts,
  calculateCompletedBookingTotals,
  formatAudAmount,
  isBookingQualifiedForTotals,
} from './bookingTotals';

const BUSINESS_TIME_ZONE = 'Australia/Hobart';

function getBusinessDateISO(date: Date): string {
  const parts = new Intl.DateTimeFormat('en-AU', {
    timeZone: BUSINESS_TIME_ZONE,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(date);
  const value = (type: Intl.DateTimeFormatPartTypes) => (
    parts.find(part => part.type === type)?.value || ''
  );
  return `${value('year')}-${value('month')}-${value('day')}`;
}

function shiftDateISO(dateStr: string, deltaDays: number): string {
  const [y, m, d] = dateStr.split('-').map(Number);
  if (!Number.isFinite(y) || !Number.isFinite(m) || !Number.isFinite(d)) {
    return getBusinessDateISO(new Date());
  }
  const shifted = new Date(Date.UTC(y, m - 1, d + deltaDays, 12, 0, 0));
  const yyyy = shifted.getUTCFullYear();
  const mm = String(shifted.getUTCMonth() + 1).padStart(2, '0');
  const dd = String(shifted.getUTCDate()).padStart(2, '0');
  return `${yyyy}-${mm}-${dd}`;
}

function formatSelectedDateHeading(dateStr: string): string {
  const [y, m, d] = dateStr.split('-').map(Number);
  if (!Number.isFinite(y) || !Number.isFinite(m) || !Number.isFinite(d)) {
    return dateStr;
  }
  const utcMidday = new Date(Date.UTC(y, m - 1, d, 12, 0, 0));
  return utcMidday.toLocaleDateString('en-AU', {
    timeZone: 'UTC',
    weekday: 'short',
    day: 'numeric',
    month: 'short',
    year: 'numeric',
  });
}

function formatBusinessTime(isoString: string): string {
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleTimeString('en-AU', {
    timeZone: BUSINESS_TIME_ZONE,
    hour: 'numeric',
    minute: '2-digit',
    hour12: true,
  });
}

const GRID_COLUMNS_CLASS =
  'grid grid-cols-[minmax(0,1fr)_4.75rem_4.25rem_4.25rem_4.5rem_5rem] sm:grid-cols-[minmax(0,1fr)_6.5rem_6rem_6rem_6.25rem_7rem] items-center gap-1.5 sm:gap-4';

export interface DailyTallyViewProps {
  selectedDateStr?: string;
  hideHeader?: boolean;
  refreshKey?: number;
}

export default function DailyTallyView({
  selectedDateStr: propSelectedDateStr,
  hideHeader = false,
  refreshKey,
}: DailyTallyViewProps = {}) {
  const [selectedDateStr, setSelectedDateStr] = useState<string>(
    () => propSelectedDateStr || getBusinessDateISO(new Date()),
  );
  const [bookings, setBookings] = useState<CalendarBooking[]>([]);
  const [serviceAddons, setServiceAddons] = useState<ServiceAddon[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [addonsWarning, setAddonsWarning] = useState<string | null>(null);

  const fetchSeqRef = useRef(0);
  const fetchAbortRef = useRef<AbortController | null>(null);
  const prevRefreshKeyRef = useRef<number | undefined>(refreshKey);

  useEffect(() => {
    if (propSelectedDateStr) {
      setSelectedDateStr(propSelectedDateStr);
    }
  }, [propSelectedDateStr]);

  const fetchTallyData = useCallback(async () => {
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
      const addonsPromise = getServiceAddons()
        .then(addons => ({ ok: true as const, addons }))
        .catch(err => ({ ok: false as const, err }));

      const [bookingsData, addonsResult] = await Promise.all([
        listBookings({ includePast: true, signal: controller.signal }),
        addonsPromise,
      ]);

      if (seq !== fetchSeqRef.current) return;

      setBookings(bookingsData);

      if (addonsResult.ok) {
        setServiceAddons(addonsResult.addons);
        setAddonsWarning(null);
      } else {
        console.error('DailyTallyView: failed to load service add-ons:', addonsResult.err);
        setServiceAddons([]);
        setAddonsWarning('Could not load service add-ons — extras deductions may be incomplete.');
      }
    } catch (err) {
      if (seq !== fetchSeqRef.current) return;
      console.error('DailyTallyView: failed to load bookings:', err);
      setError(
        timedOut || (err instanceof Error && err.message.includes('timed out'))
          ? 'Request timed out loading daily tally bookings. Please check backend connection.'
          : 'Failed to load daily tally bookings. Please check backend connection.',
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
  }, []);

  useEffect(() => {
    void fetchTallyData();
    return () => {
      fetchAbortRef.current?.abort();
    };
  }, [fetchTallyData]);

  useEffect(() => {
    if (refreshKey !== undefined && refreshKey !== prevRefreshKeyRef.current) {
      prevRefreshKeyRef.current = refreshKey;
      void fetchTallyData();
    }
  }, [refreshKey, fetchTallyData]);

  useEffect(() => {
    const onNativeSse = () => {
      void fetchTallyData();
    };
    window.addEventListener('user-native-sse', onNativeSse);
    window.addEventListener('employee-native-sse', onNativeSse);
    return () => {
      window.removeEventListener('user-native-sse', onNativeSse);
      window.removeEventListener('employee-native-sse', onNativeSse);
    };
  }, [fetchTallyData]);

  const todayISO = getBusinessDateISO(new Date());
  const isToday = selectedDateStr === todayISO;

  const arrivedBookings = useMemo(() => {
    return bookings
      .filter(booking => {
        const startDate = new Date(booking.startTime);
        if (Number.isNaN(startDate.getTime())) return false;
        if (getBusinessDateISO(startDate) !== selectedDateStr) return false;
        return isBookingQualifiedForTotals(booking);
      })
      .sort((a, b) => new Date(a.startTime).getTime() - new Date(b.startTime).getTime());
  }, [bookings, selectedDateStr]);

  const rows = useMemo(
    () =>
      arrivedBookings.map(booking => ({
        booking,
        parts: parseBookingSummaryParts(booking.summary, booking.clientName, booking.serviceName),
        amounts: calculateBookingAmounts(booking, serviceAddons),
      })),
    [arrivedBookings, serviceAddons],
  );

  const totals = useMemo(
    () => calculateCompletedBookingTotals(arrivedBookings, serviceAddons),
    [arrivedBookings, serviceAddons],
  );

  return (
    <div
      data-testid="daily-tally-view"
      className="flex h-full min-h-0 flex-col overflow-hidden bg-slate-50 text-slate-900"
    >
      {/* Fixed Top Bar */}
      <div className="shrink-0 border-b border-slate-200 bg-white shadow-2xs">
        {!hideHeader && (
        <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <div className="flex min-w-0 items-center gap-2.5">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-emerald-600 text-white shadow-xs">
              <ReceiptText className="h-5 w-5" />
            </div>
            <div className="min-w-0">
              <h1 className="truncate text-base font-black tracking-tight text-slate-900 sm:text-lg">
                Daily Tally
              </h1>
              <p className="truncate text-xs font-medium text-slate-500">
                Arrived bookings for {formatSelectedDateHeading(selectedDateStr)}
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="flex items-center rounded-xl border border-slate-200 bg-slate-50 p-0.5">
              <button
                type="button"
                aria-label="Previous day"
                data-testid="daily-tally-prev-day"
                onClick={() => setSelectedDateStr(prev => shiftDateISO(prev, -1))}
                className="flex h-8 w-8 items-center justify-center rounded-lg text-slate-600 transition-colors hover:bg-white hover:text-slate-900 cursor-pointer"
                title="Previous day"
              >
                <ChevronLeft className="h-4 w-4" />
              </button>
              <label className="relative flex items-center px-1">
                <CalendarDays className="pointer-events-none mr-1.5 h-3.5 w-3.5 text-slate-400" />
                <input
                  type="date"
                  aria-label="Select tally date"
                  data-testid="daily-tally-date-input"
                  value={selectedDateStr}
                  onChange={event => {
                    if (event.target.value) {
                      setSelectedDateStr(event.target.value);
                    }
                  }}
                  className="bg-transparent py-1 text-xs font-bold text-slate-800 focus:outline-none cursor-pointer"
                />
              </label>
              <button
                type="button"
                aria-label="Next day"
                data-testid="daily-tally-next-day"
                onClick={() => setSelectedDateStr(prev => shiftDateISO(prev, 1))}
                className="flex h-8 w-8 items-center justify-center rounded-lg text-slate-600 transition-colors hover:bg-white hover:text-slate-900 cursor-pointer"
                title="Next day"
              >
                <ChevronRight className="h-4 w-4" />
              </button>
            </div>

            <button
              type="button"
              data-testid="daily-tally-today-btn"
              onClick={() => setSelectedDateStr(getBusinessDateISO(new Date()))}
              disabled={isToday}
              className={`rounded-xl border px-3 py-1.5 text-xs font-bold transition-colors cursor-pointer ${
                isToday
                  ? 'border-slate-200 bg-slate-100 text-slate-400 cursor-default'
                  : 'border-indigo-200 bg-indigo-50 text-indigo-700 hover:bg-indigo-100'
              }`}
            >
              Today
            </button>

            <button
              type="button"
              data-testid="daily-tally-refresh-btn"
              onClick={() => void fetchTallyData()}
              disabled={loading}
              className="flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-xs font-bold text-slate-700 transition-colors hover:bg-slate-50 disabled:opacity-60 cursor-pointer"
              title="Refresh daily tally"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
              <span className="hidden sm:inline">Refresh</span>
            </button>
          </div>
        </div>
        )}

        {error && (
          <div
            role="alert"
            data-testid="daily-tally-error"
            className={`mx-4 flex items-center gap-2 rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs font-bold text-rose-700 sm:mx-6 ${hideHeader ? 'my-2' : 'mb-3'}`}
          >
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {addonsWarning && (
          <div
            role="alert"
            data-testid="daily-tally-addons-warning"
            className={`mx-4 flex items-center gap-2 rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-xs font-bold text-amber-800 sm:mx-6 ${hideHeader ? 'my-2' : 'mb-3'}`}
          >
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{addonsWarning}</span>
          </div>
        )}

        {/* Column Header Strip */}
        <div
          className={`${GRID_COLUMNS_CLASS} ${hideHeader ? '' : 'border-t border-slate-200'} bg-slate-100/90 px-4 py-2.5 text-[11px] font-extrabold uppercase tracking-wider text-slate-500 sm:px-6`}
        >
          <div className="truncate">Client / Service</div>
          <div className="text-right">Arrived</div>
          <div className="text-right">Net</div>
          <div className="text-right">Extras</div>
          <div className="text-right">Gross</div>
          <div className="text-right text-emerald-700">40% Net</div>
        </div>
      </div>

      {/* Scrollable Arrivals List */}
      <div
        data-testid="daily-tally-list"
        className="flex-1 min-h-0 overflow-y-auto"
      >
        {loading && bookings.length === 0 ? (
          <div className="flex h-full flex-col items-center justify-center gap-3 px-4 py-16 text-center text-xs font-bold text-slate-400">
            <div className="h-8 w-8 animate-spin rounded-full border-2 border-emerald-200 border-t-emerald-600" />
            <span>Loading daily tally…</span>
          </div>
        ) : rows.length === 0 ? (
          <div
            data-testid="daily-tally-empty"
            className="flex h-full flex-col items-center justify-center gap-2 px-6 py-16 text-center"
          >
            <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-slate-100 text-slate-400">
              <ReceiptText className="h-6 w-6" />
            </div>
            <p className="text-sm font-bold text-slate-700">No arrived bookings for this day</p>
            <p className="max-w-sm text-xs text-slate-500">
              Bookings marked as arrived on {formatSelectedDateHeading(selectedDateStr)} will appear here with their arrival time, net, extras, gross, and 40% net breakdown.
            </p>
          </div>
        ) : (
          <ul className="divide-y divide-slate-200 bg-white">
            {rows.map(({ booking, parts, amounts }) => {
              const timeLabel = formatBusinessTime(booking.startTime);
              const arrivedTimeLabel = booking.arrivedAt ? formatBusinessTime(booking.arrivedAt) : '';
              return (
                <li
                  key={booking.id}
                  data-testid="daily-tally-row"
                  className={`${GRID_COLUMNS_CLASS} px-4 py-3.5 transition-colors hover:bg-slate-50/90 sm:px-6`}
                >
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                      <span className="truncate text-sm font-bold text-slate-900">
                        {parts.clientName}
                      </span>
                    </div>
                    <p className="mt-0.5 truncate text-xs font-medium text-slate-600">
                      {parts.serviceName}
                    </p>
                    <div className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-slate-400">
                      {timeLabel && (
                        <span className="inline-flex items-center gap-1 font-semibold text-slate-500">
                          <Clock className="h-3 w-3" />
                          {timeLabel}
                        </span>
                      )}
                      {booking.providerName && (
                        <span className="font-medium text-slate-500">
                          · {booking.providerName}
                        </span>
                      )}
                      {amounts.matchedNaturalAddons.length > 0 && (
                        <span className="rounded bg-amber-50 px-1.5 py-0.5 text-[10px] font-semibold text-amber-700 border border-amber-200">
                          {amounts.matchedNaturalAddons.map(a => a.name).join(', ')}
                        </span>
                      )}
                    </div>
                  </div>

                  <div
                    data-testid={`daily-tally-row-arrived-${booking.id}`}
                    className={`text-right text-xs font-semibold tabular-nums whitespace-nowrap sm:text-sm ${
                      arrivedTimeLabel ? 'text-sky-700' : 'text-slate-400'
                    }`}
                  >
                    {arrivedTimeLabel || '—'}
                  </div>

                  <div className="text-right text-sm font-semibold tabular-nums text-slate-800">
                    {amounts.net !== null ? formatAudAmount(amounts.net) : '—'}
                  </div>

                  <div
                    className={`text-right text-sm font-semibold tabular-nums ${
                      amounts.naturalDeduction > 0 ? 'text-amber-700' : 'text-slate-400'
                    }`}
                  >
                    {formatAudAmount(amounts.naturalDeduction)}
                  </div>

                  <div className="text-right text-sm font-bold tabular-nums text-slate-900">
                    {amounts.total !== null ? formatAudAmount(amounts.total) : '—'}
                  </div>

                  <div className="text-right text-sm font-extrabold tabular-nums text-emerald-700">
                    {amounts.netShare40 !== null ? formatAudAmount(amounts.netShare40) : '—'}
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      {/* Fixed Bottom Totals Footer */}
      <footer
        data-testid="daily-tally-footer"
        className="shrink-0 border-t-2 border-slate-300 bg-white shadow-[0_-4px_12px_rgba(15,23,42,0.06)]"
      >
        <div className={`${GRID_COLUMNS_CLASS} px-4 py-3.5 sm:px-6`}>
          <div className="min-w-0">
            <div className="text-xs font-black uppercase tracking-wider text-slate-500">
              Totals
            </div>
            <div
              data-testid="daily-tally-count"
              className="mt-0.5 text-sm font-extrabold text-slate-800"
            >
              {arrivedBookings.length} arrived
            </div>
          </div>

          <div aria-hidden="true" />

          <div className="text-right">
            <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
              Net
            </div>
            <div
              data-testid="daily-tally-total-net"
              className="text-sm font-extrabold tabular-nums text-slate-900 sm:text-base"
            >
              {formatAudAmount(totals.grandNet)}
            </div>
          </div>

          <div className="text-right">
            <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
              Extras
            </div>
            <div
              data-testid="daily-tally-total-extras"
              className="text-sm font-extrabold tabular-nums text-amber-700 sm:text-base"
            >
              {formatAudAmount(totals.totalNaturalDeduction)}
            </div>
          </div>

          <div className="text-right">
            <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
              Gross
            </div>
            <div
              data-testid="daily-tally-total-gross"
              className="text-sm font-extrabold tabular-nums text-slate-900 sm:text-base"
            >
              {formatAudAmount(totals.grandTotal)}
            </div>
          </div>

          <div className="text-right">
            <div className="text-[10px] font-bold uppercase tracking-wider text-emerald-600">
              40% Net
            </div>
            <div
              data-testid="daily-tally-total-net-40"
              className="text-base font-black tabular-nums text-emerald-700 sm:text-lg"
            >
              {formatAudAmount(totals.grandNetShare40)}
            </div>
          </div>
        </div>
      </footer>
    </div>
  );
}
