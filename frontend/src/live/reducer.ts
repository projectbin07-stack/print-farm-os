/** Pure state transitions for the live WebSocket stream (unit tested). */
import type { FarmEvent, LiveMessage, PrinterStatus } from '../api/types';

export type Connection = 'connecting' | 'live' | 'reconnecting';

export interface LiveState {
  connection: Connection;
  /** Has a snapshot arrived since the page loaded? Before that, statuses are unknown. */
  synced: boolean;
  statuses: Record<number, PrinterStatus>;
  /** Most recent events from the stream, newest first, capped. */
  events: FarmEvent[];
  /** Increments on every event, so views can refetch when something happened. */
  eventSeq: number;
  /**
   * Increments when printer rows may have changed (added, removed, renamed, bed state), so
   * views refetch /printers.
   */
  printersSeq: number;
  /**
   * Increments when a printer's activity or link changes: the work waiting for an operator
   * may have changed. Temperature and progress updates do not count.
   */
  activitySeq: number;
  /** Unacknowledged event count; null until fetched from REST. */
  unacknowledged: number | null;
}

export const MAX_EVENTS = 50;

export const initialLiveState: LiveState = {
  connection: 'connecting',
  synced: false,
  statuses: {},
  events: [],
  eventSeq: 0,
  printersSeq: 0,
  activitySeq: 0,
  unacknowledged: null,
};

export type LiveAction =
  | { type: 'open' }
  | { type: 'closed' }
  | { type: 'message'; message: LiveMessage }
  | { type: 'unacknowledged'; count: number };

/** Event kinds that mean the printer list itself changed. */
const PRINTER_SET_KINDS = new Set(['printer.added', 'printer.removed', 'printer.updated']);

/**
 * Does this event mean a printer row is now different? The list changing does, and so does a
 * print starting or ending: the server marks the bed as occupied when a print starts and
 * adds the print's hours when it ends, without a separate "printer.changed" message.
 */
export function changesPrinterRow(kind: string): boolean {
  return PRINTER_SET_KINDS.has(kind) || kind.startsWith('print.') || kind.startsWith('printer.bed_');
}

export function liveReducer(state: LiveState, action: LiveAction): LiveState {
  switch (action.type) {
    case 'open':
      return { ...state, connection: 'live' };
    case 'closed':
      return { ...state, connection: 'reconnecting' };
    case 'unacknowledged':
      return { ...state, unacknowledged: Math.max(0, action.count) };
    case 'message':
      return applyMessage(state, action.message);
  }
}

/** Did what the printer is doing, or its connection, change? */
function moved(before: PrinterStatus | undefined, after: PrinterStatus): boolean {
  return !before || before.activity !== after.activity || before.link !== after.link;
}

function applyMessage(state: LiveState, msg: LiveMessage): LiveState {
  switch (msg.type) {
    case 'snapshot': {
      const statuses: Record<number, PrinterStatus> = {};
      for (const s of msg.statuses) statuses[s.printer_id] = s;
      const changedSet =
        Object.keys(statuses).sort().join(',') !== Object.keys(state.statuses).sort().join(',');
      const anyMoved = changedSet || msg.statuses.some((s) => moved(state.statuses[s.printer_id], s));
      return {
        ...state,
        synced: true,
        statuses,
        printersSeq: changedSet ? state.printersSeq + 1 : state.printersSeq,
        activitySeq: anyMoved ? state.activitySeq + 1 : state.activitySeq,
      };
    }
    case 'status': {
      const before = state.statuses[msg.status.printer_id];
      return {
        ...state,
        statuses: { ...state.statuses, [msg.status.printer_id]: msg.status },
        printersSeq: before ? state.printersSeq : state.printersSeq + 1,
        activitySeq: moved(before, msg.status) ? state.activitySeq + 1 : state.activitySeq,
      };
    }
    case 'printer.removed': {
      if (!(msg.printer_id in state.statuses)) {
        return { ...state, printersSeq: state.printersSeq + 1 };
      }
      const statuses = { ...state.statuses };
      delete statuses[msg.printer_id];
      return { ...state, statuses, printersSeq: state.printersSeq + 1 };
    }
    case 'printer.changed':
      return { ...state, printersSeq: state.printersSeq + 1 };
    case 'event': {
      if (state.events.some((e) => e.id === msg.event.id)) return state;
      const events = [{ ...msg.event, acknowledged: false }, ...state.events].slice(0, MAX_EVENTS);
      return {
        ...state,
        events,
        eventSeq: state.eventSeq + 1,
        printersSeq: changesPrinterRow(msg.event.kind) ? state.printersSeq + 1 : state.printersSeq,
        unacknowledged: state.unacknowledged == null ? null : state.unacknowledged + 1,
      };
    }
    default:
      return state;
  }
}

/** Reconnect delay: exponential from 1 s, capped at 30 s, with up to 20% jitter. */
export function backoffMs(attempt: number, random: () => number = Math.random): number {
  const base = Math.min(30_000, 1000 * 2 ** Math.max(0, attempt));
  return Math.round(base * (0.8 + 0.2 * random()));
}

/** Parse a raw frame at the JSON boundary; unknown shapes are dropped. */
export function parseMessage(raw: string): LiveMessage | null {
  let data: unknown;
  try {
    data = JSON.parse(raw);
  } catch {
    return null;
  }
  if (!data || typeof data !== 'object' || !('type' in data)) return null;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const d = data as any;
  switch (d.type) {
    case 'snapshot':
      return Array.isArray(d.statuses) ? (d as LiveMessage) : null;
    case 'status':
      return d.status && typeof d.status.printer_id === 'number' ? (d as LiveMessage) : null;
    case 'event':
      return d.event && typeof d.event.id === 'number' ? (d as LiveMessage) : null;
    case 'printer.removed':
    case 'printer.changed':
      return typeof d.printer_id === 'number' ? (d as LiveMessage) : null;
    default:
      return null;
  }
}
