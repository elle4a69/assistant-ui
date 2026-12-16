export interface BookingAmountInput {
  amount?: number | null;
  serviceName?: string;
  summary?: string;
  status?: string;
  providerName?: string | null;
  arrived?: boolean;
}

export type BookingTotalsInput = BookingAmountInput;

export interface ServiceAddonInput {
  id?: string;
  name: string;
  price: number;
}

export interface BookingAmountBreakdown {
  total: number | null;
  naturalDeduction: number;
  net: number | null;
  netShare40: number | null;
  matchedNaturalAddons: ServiceAddonInput[];
}

export interface CompletedBookingTotals {
  rows: Array<[string, number]>;
  grandTotal: number;
  totalNaturalDeduction: number;
  grandNet: number;
  grandNetShare40: number;
}

function roundCurrency(value: number): number {
  return Math.round(value * 100) / 100;
}

function normalizeText(value: string): string {
  return value.trim().toLowerCase().replace(/\s+/g, ' ');
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function matchesAddonPhrase(text: string, normalizedAddonName: string): boolean {
  const normalizedText = normalizeText(text);
  if (!normalizedText || !normalizedAddonName) return false;
  const pattern = new RegExp(`(?:^|[^a-z0-9])${escapeRegExp(normalizedAddonName)}(?:$|[^a-z0-9])`, 'i');
  return pattern.test(normalizedText);
}

export function getNaturalAddons(serviceAddons: ServiceAddonInput[]): ServiceAddonInput[] {
  const seen = new Set<string>();
  const result: ServiceAddonInput[] = [];
  for (const addon of serviceAddons) {
    if (!addon || typeof addon.name !== 'string') continue;
    const normalized = normalizeText(addon.name);
    if (!normalized || !normalized.includes('natural')) continue;
    if (typeof addon.price !== 'number' || !Number.isFinite(addon.price) || addon.price <= 0) continue;
    if (seen.has(normalized)) continue;
    seen.add(normalized);
    result.push(addon);
  }
  return result;
}

export function calculateBookingAmounts(
  booking: BookingAmountInput,
  serviceAddons: ServiceAddonInput[],
): BookingAmountBreakdown {
  if (typeof booking.amount !== 'number' || !Number.isFinite(booking.amount)) {
    return {
      total: null,
      naturalDeduction: 0,
      net: null,
      netShare40: null,
      matchedNaturalAddons: [],
    };
  }

  const textSources = [booking.serviceName, booking.summary].filter(
    (value): value is string => typeof value === 'string' && value.trim().length > 0,
  );
  const naturalAddons = getNaturalAddons(serviceAddons);
  const matchedNaturalAddons = naturalAddons.filter(addon => {
    const normalizedName = normalizeText(addon.name);
    return textSources.some(text => matchesAddonPhrase(text, normalizedName));
  });

  const naturalDeduction = roundCurrency(
    matchedNaturalAddons.reduce((sum, addon) => sum + addon.price, 0),
  );
  const total = roundCurrency(booking.amount);
  const net = roundCurrency(Math.max(0, total - naturalDeduction));
  const netShare40 = roundCurrency(net * 0.4);

  return {
    total,
    naturalDeduction,
    net,
    netShare40,
    matchedNaturalAddons,
  };
}

export function isBookingQualifiedForTotals(booking: BookingTotalsInput): boolean {
  if (typeof booking.amount !== 'number' || !Number.isFinite(booking.amount)) {
    return false;
  }
  if (booking.status === 'cancelled' || booking.status === 'no_show' || booking.status === 'not_arrived') {
    return false;
  }
  return booking.status === 'arrived' || booking.status === 'completed' || booking.arrived === true;
}

export function calculateCompletedBookingTotals(
  bookings: BookingTotalsInput[],
  serviceAddons: ServiceAddonInput[],
): CompletedBookingTotals {
  const providerTotals = new Map<string, number>();
  let grandTotal = 0;
  let totalNaturalDeduction = 0;
  let grandNet = 0;

  for (const booking of bookings) {
    if (!isBookingQualifiedForTotals(booking)) continue;
    const breakdown = calculateBookingAmounts(booking, serviceAddons);
    if (breakdown.total === null || breakdown.net === null) continue;

    const provider = booking.providerName || 'Tori';
    providerTotals.set(provider, roundCurrency((providerTotals.get(provider) || 0) + breakdown.total));
    grandTotal = roundCurrency(grandTotal + breakdown.total);
    totalNaturalDeduction = roundCurrency(totalNaturalDeduction + breakdown.naturalDeduction);
    grandNet = roundCurrency(grandNet + breakdown.net);
  }

  const rows = [...providerTotals.entries()].sort(([left], [right]) => left.localeCompare(right));
  const grandNetShare40 = roundCurrency(grandNet * 0.4);

  return {
    rows,
    grandTotal,
    totalNaturalDeduction,
    grandNet,
    grandNetShare40,
  };
}

export function formatAudAmount(amount: number): string {
  const rounded = roundCurrency(amount);
  const isWholeDollar = Number.isInteger(rounded);
  return `$${rounded.toLocaleString('en-AU', {
    minimumFractionDigits: isWholeDollar ? 0 : 2,
    maximumFractionDigits: isWholeDollar ? 0 : 2,
  })}`;
}
