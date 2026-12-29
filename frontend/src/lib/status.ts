/** Status -> label + tone. Tones map to CSS classes; the label always carries the meaning. */
import type {
  Activity,
  JobStatus,
  Link,
  MaintenanceState,
  OrderStatus,
  Printer,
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
  // Whether the finished plate is still on the bed is the printer row's bed_clear flag: see bedState.
  finished: { label: 'Finished', tone: 'ok' },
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

/**
 * Needs an operator, judged from the status alone: connection problem, paused, failed,
 * finished (a plate to clear) or a reported error. Prefer printerNeedsAttention, which
 * knows whether the plate was already cleared.
 */
export function needsAttention(status: PrinterStatus | null | undefined): boolean {
  if (!status) return false;
  if (status.link === 'disabled' || status.link === 'connecting') return false;
  if (status.link !== 'online') return true;
  if (status.errors.length > 0) return true;
  return status.activity === 'paused' || status.activity === 'failed' || status.activity === 'finished';
}

/**
 * What is on the bed, as far as Print Farm OS knows:
 * - `in_use`: a print is being prepared, printing or paused;
 * - `occupied`: a print ended and nobody has confirmed the plate was removed;
 * - `clear`: an operator confirmed the plate was removed;
 * - `unknown`: the server did not say (or the printer is disabled).
 * A printer cannot sense its bed: it reports "finished" until the next print starts.
 */
export type BedState = 'in_use' | 'occupied' | 'clear' | 'unknown';

type BedPrinter = Pick<Printer, 'status'> & { bed_clear?: boolean | null; enabled?: boolean };

export function bedState(printer: BedPrinter): BedState {
  if (typeof printer.bed_clear !== 'boolean' || printer.enabled === false) return 'unknown';
  const activity = printer.status?.activity;
  if (activity === 'preparing' || activity === 'printing' || activity === 'paused') return 'in_use';
  return printer.bed_clear ? 'clear' : 'occupied';
}

/** Needs an operator: connection problem, paused, a reported error, or a plate to clear. */
export function printerNeedsAttention(printer: BedPrinter): boolean {
  const bed = bedState(printer);
  if (bed === 'unknown') return needsAttention(printer.status);
  if (bed === 'occupied') return true;
  const s = printer.status;
  if (!s || s.link === 'disabled' || s.link === 'connecting') return false;
  if (s.link !== 'online') return true;
  return s.errors.length > 0 || s.activity === 'paused';
}

/** Free for the next plate: online, no print running, nothing on the bed, nothing to look at. */
export function isReady(printer: BedPrinter): boolean {
  const s = printer.status;
  if (!s || s.link !== 'online') return false;
  const bed = bedState(printer);
  if (bed === 'unknown') return s.activity === 'idle';
  return bed === 'clear' && s.errors.length === 0;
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
