export interface ArrivalStatusBadge {
  label: string;
  className: string;
}

export interface ArrivalStatusBadgeResult {
  arrivedBadge: ArrivalStatusBadge | null;
  lifecycleBadge: ArrivalStatusBadge | null;
}

export interface ArrivalStatusBadgeInput {
  status: string;
  activatedAt?: string | null;
  confirmedArrived?: boolean;
  acknowledgedAt?: string | null;
  isDeferred?: boolean;
}

export function getArrivalStatusBadges(item: ArrivalStatusBadgeInput): ArrivalStatusBadgeResult {
  const hasArrived = item.confirmedArrived !== undefined
    ? Boolean(item.confirmedArrived)
    : Boolean(item.activatedAt);
  const arrivedBadge: ArrivalStatusBadge | null = hasArrived
    ? {
        label: 'ARRIVED',
        className: 'bg-emerald-100 text-emerald-700',
      }
    : null;

  let lifecycleBadge: ArrivalStatusBadge | null;
  if (item.isDeferred) {
    lifecycleBadge = {
      label: 'WAITING (IN-ROOM DEFERRED)',
      className: 'bg-amber-100 text-amber-800',
    };
  } else if (item.status === 'active') {
    if (item.acknowledgedAt) {
      lifecycleBadge = {
        label: 'ACKNOWLEDGED',
        className: 'bg-slate-100 text-slate-500',
      };
    } else if (!hasArrived) {
      lifecycleBadge = {
        label: 'ACTIVE',
        className: 'bg-sky-100 text-sky-700',
      };
    } else {
      lifecycleBadge = null;
    }
  } else {
    lifecycleBadge = {
      label: item.status.toUpperCase(),
      className: item.status === 'invited'
        ? 'bg-amber-100 text-amber-700'
        : 'bg-slate-100 text-slate-500',
    };
  }

  return { arrivedBadge, lifecycleBadge };
}
