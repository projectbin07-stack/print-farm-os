/** Status -> label + tone. Tones map to CSS classes; the label always carries the meaning. */
import type {
  Activity,
  JobStatus,
  Link,
  MaintenanceState,
  OrderStatus,
  PrinterStatus,
  RunOutcome,
} from '../api/types';

export type Tone = 'neutral' | 'info' | 'ok' | 'warn' | 'bad';

export interface StatusLabel {
  label: string;
  tone: Tone;
}

export const LINK_LABELS: Record<Link, StatusLabel> = {
  online: { label: 'Online', tone: 'ok' },
  connecting: { label: 'Connecting', tone: 'neutral' },
  offline: { label: 'Offline', tone: 'bad' },
  auth_failed: { label: 'Access code rejected', tone: 'bad' },
  untrusted: { label: 'Certificate changed', tone: 'bad' },
  disabled: { label: 'Disabled', tone: 'neutral' },
};

export const ACTIVITY_LABELS: Record<Activity, StatusLabel> = {
  unknown: { label: 'Unknown state', tone: 'neutral' },
  idle: { label: 'Idle', tone: 'neutral' },
  preparing: { label: 'Preparing', tone: 'info' },
  printing: { label: 'Printing', tone: 'info' },
  paused: { label: 'Paused', tone: 'warn' },
  finished: { label: 'Finished · plate on bed', tone: 'ok' },
  failed: { label: 'Failed', tone: 'bad' },
};

/**
 * What a printer card shows as its headline state. The link wins when the printer is not
 * online: an offline printer's last activity is stale.
 */
export function printerState(status: PrinterStatus | null | undefined): StatusLabel {
  if (!status) return { label: 'No status', tone: 'neutral' };
  if (status.link !== 'online') return LINK_LABELS[status.link] ?? { label: status.link, tone: 'neutral' };
  return ACTIVITY_LABELS[status.activity] ?? { label: status.activity, tone: 'neutral' };
}

export function isPrinting(status: PrinterStatus | null | undefined): boolean {
  return (
    !!status &&
    status.link === 'online' &&
    (status.activity === 'printing' || status.activity === 'preparing')
  );
}

export function isIdle(status: PrinterStatus | null | undefined): boolean {
  return !!status && status.link === 'online' && status.activity === 'idle';
}

/** Needs an operator: connection problem, paused, failed, plate to clear, or a reported error. */
export function needsAttention(status: PrinterStatus | null | undefined): boolean {
  if (!status) return false;
  if (status.link === 'disabled' || status.link === 'connecting') return false;
  if (status.link !== 'online') return true;
  if (status.errors.length > 0) return true;
  return status.activity === 'paused' || status.activity === 'failed' || status.activity === 'finished';
}

export const JOB_LABELS: Record<JobStatus, StatusLabel> = {
  queued: { label: 'Queued', tone: 'neutral' },
  printing: { label: 'Printing', tone: 'info' },
  done: { label: 'Done', tone: 'ok' },
  cancelled: { label: 'Cancelled', tone: 'bad' },
};

export const ORDER_LABELS: Record<OrderStatus, StatusLabel> = {
  open: { label: 'Open', tone: 'neutral' },
  in_production: { label: 'In production', tone: 'info' },
  ready: { label: 'Ready', tone: 'ok' },
  shipped: { label: 'Shipped', tone: 'ok' },
  cancelled: { label: 'Cancelled', tone: 'bad' },
};

export const RUN_LABELS: Record<RunOutcome, StatusLabel> = {
  running: { label: 'Running', tone: 'info' },
  success: { label: 'Success', tone: 'ok' },
  failed: { label: 'Failed', tone: 'bad' },
  cancelled: { label: 'Cancelled', tone: 'warn' },
  unknown: { label: 'Unknown', tone: 'neutral' },
};

export const MAINTENANCE_LABELS: Record<MaintenanceState, StatusLabel> = {
  ok: { label: 'OK', tone: 'ok' },
  due_soon: { label: 'Due soon', tone: 'warn' },
  overdue: { label: 'Overdue', tone: 'bad' },
};

export function levelLabel(level: string): StatusLabel {
  switch (level) {
    case 'error':
    case 'critical':
      return { label: level === 'critical' ? 'Critical' : 'Error', tone: 'bad' };
    case 'warning':
      return { label: 'Warning', tone: 'warn' };
    case 'info':
      return { label: 'Info', tone: 'neutral' };
    default:
      return { label: level, tone: 'neutral' };
  }
}

/** Look up a label map with a safe fallback for values the backend may add later. */
export function labelOf<K extends string>(map: Record<K, StatusLabel>, key: string): StatusLabel {
  return (map as Record<string, StatusLabel>)[key] ?? { label: key.replace(/_/g, ' '), tone: 'neutral' };
}
