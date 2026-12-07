export interface DeliveryStatusBadge {
  label: string;
  className: string;
}

const DELIVERY_STATUS_BADGES: Record<string, DeliveryStatusBadge> = {
  pending: {
    label: 'Pending on phone…',
    className: 'border border-amber-300/80 bg-amber-100 text-amber-900',
  },
  stalled: {
    label: 'Stalled on gateway',
    className: 'border border-rose-300/80 bg-amber-100 text-rose-800',
  },
  failed: {
    label: 'Gateway failed',
    className: 'border border-rose-300/80 bg-rose-100 text-rose-900',
  },
  cancelled: {
    label: 'Gateway failed',
    className: 'border border-rose-300/80 bg-rose-100 text-rose-900',
  },
};

/** Maps an outgoing SMS gateway delivery status to a compact badge descriptor. */
export function getDeliveryStatusBadge(deliveryStatus?: string | null): DeliveryStatusBadge | null {
  if (!deliveryStatus) return null;
  return DELIVERY_STATUS_BADGES[deliveryStatus] ?? null;
}
