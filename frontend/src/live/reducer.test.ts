import { describe, expect, it } from 'vitest';
import type { PrinterStatus } from '../api/types';
import { backoffMs, changesPrinterRow, initialLiveState, liveReducer, MAX_EVENTS, parseMessage } from './reducer';

const st = (id: number, over: Partial<PrinterStatus> = {}): PrinterStatus => ({
  printer_id: id, link: 'online', activity: 'idle', raw_state: null, task_name: null,
  progress_pct: null, remaining_min: null, layer: null, total_layers: null, nozzle_c: null,
  nozzle_target_c: null, bed_c: null, bed_target_c: null, chamber_c: null, speed_level: null,
  wifi_dbm: null, active_tray: null, ams: [], external_spool: null, errors: [], firmware: null,
  updated_at: null, link_detail: null, simulated: true, ...over,
});

describe('liveReducer', () => {
  it('tracks the connection', () => {
    let s = liveReducer(initialLiveState, { type: 'open' });
    expect(s.connection).toBe('live');
    s = liveReducer(s, { type: 'closed' });
    expect(s.connection).toBe('reconnecting');
  });

  it('replaces statuses on snapshot and marks synced', () => {
    const s = liveReducer(initialLiveState, { type: 'message', message: { type: 'snapshot', statuses: [st(1), st(2)] } });
    expect(s.synced).toBe(true);
    expect(Object.keys(s.statuses)).toEqual(['1', '2']);
    expect(s.printersSeq).toBe(1);
    const again = liveReducer(s, { type: 'message', message: { type: 'snapshot', statuses: [st(1), st(2)] } });
    expect(again.printersSeq).toBe(1);
  });

  it('updates one status and bumps printersSeq for a new printer only', () => {
    let s = liveReducer(initialLiveState, { type: 'message', message: { type: 'snapshot', statuses: [st(1)] } });
    s = liveReducer(s, { type: 'message', message: { type: 'status', status: st(1, { activity: 'printing' }) } });
    expect(s.statuses[1].activity).toBe('printing');
    expect(s.printersSeq).toBe(1);
    s = liveReducer(s, { type: 'message', message: { type: 'status', status: st(7) } });
    expect(s.printersSeq).toBe(2);
  });

  it('counts activity and link changes, not telemetry noise', () => {
    let s = liveReducer(initialLiveState, { type: 'message', message: { type: 'snapshot', statuses: [st(1)] } });
    const base = s.activitySeq;
    s = liveReducer(s, { type: 'message', message: { type: 'status', status: st(1, { nozzle_c: 215, progress_pct: 12 }) } });
    expect(s.activitySeq).toBe(base);
    s = liveReducer(s, { type: 'message', message: { type: 'status', status: st(1, { activity: 'finished' }) } });
    expect(s.activitySeq).toBe(base + 1);
    s = liveReducer(s, { type: 'message', message: { type: 'status', status: st(1, { activity: 'finished', link: 'offline' }) } });
    expect(s.activitySeq).toBe(base + 2);
    // A reconnect snapshot that shows the same picture changes nothing; a different one counts once.
    const same = liveReducer(s, { type: 'message', message: { type: 'snapshot', statuses: [st(1, { activity: 'finished', link: 'offline' })] } });
    expect(same.activitySeq).toBe(base + 2);
    const diff = liveReducer(s, { type: 'message', message: { type: 'snapshot', statuses: [st(1, { activity: 'idle' })] } });
    expect(diff.activitySeq).toBe(base + 3);
  });

  it('asks for a printer refetch when a printer row changed', () => {
    let s = liveReducer(initialLiveState, { type: 'message', message: { type: 'snapshot', statuses: [st(1)] } });
    const before = s.printersSeq;
    s = liveReducer(s, { type: 'message', message: { type: 'printer.changed', printer_id: 1 } });
    expect(s.printersSeq).toBe(before + 1);
    expect(s.statuses[1]).toBeDefined();
  });

  it('asks for a printer refetch after events that change a printer row', () => {
    expect(changesPrinterRow('printer.added')).toBe(true);
    expect(changesPrinterRow('print.started')).toBe(true);
    expect(changesPrinterRow('print.finished')).toBe(true);
    expect(changesPrinterRow('printer.bed_cleared')).toBe(true);
    expect(changesPrinterRow('printer.bed_occupied')).toBe(true);
    expect(changesPrinterRow('printer.online')).toBe(false);
    expect(changesPrinterRow('job.created')).toBe(false);
    expect(changesPrinterRow('printing.note')).toBe(false);

    const ev = (id: number, kind: string) => ({
      type: 'message' as const,
      message: { type: 'event' as const, event: { id, ts: null, level: 'info', kind, printer_id: 1, message: kind } },
    });
    let s = liveReducer(initialLiveState, ev(1, 'job.created'));
    expect(s.printersSeq).toBe(0);
    // the server marks the bed as occupied when a print starts: the row is stale until refetched
    s = liveReducer(s, ev(2, 'print.started'));
    expect(s.printersSeq).toBe(1);
    s = liveReducer(s, ev(3, 'print.finished'));
    expect(s.printersSeq).toBe(2);
  });

  it('removes printers', () => {
    let s = liveReducer(initialLiveState, { type: 'message', message: { type: 'snapshot', statuses: [st(1), st(2)] } });
    s = liveReducer(s, { type: 'message', message: { type: 'printer.removed', printer_id: 2 } });
    expect(Object.keys(s.statuses)).toEqual(['1']);
  });

  it('prepends events, dedupes, caps, and counts unacknowledged once known', () => {
    const ev = (id: number) => ({ type: 'event' as const, event: { id, ts: null, level: 'info', kind: 'print.started', printer_id: 1, message: `e${id}` } });
    let s = liveReducer(initialLiveState, { type: 'message', message: ev(1) });
    expect(s.unacknowledged).toBeNull();
    s = liveReducer(s, { type: 'unacknowledged', count: 3 });
    s = liveReducer(s, { type: 'message', message: ev(2) });
    expect(s.events.map((e) => e.id)).toEqual([2, 1]);
    expect(s.unacknowledged).toBe(4);
    const same = liveReducer(s, { type: 'message', message: ev(2) });
    expect(same).toBe(s);
    for (let i = 3; i < 100; i++) s = liveReducer(s, { type: 'message', message: ev(i) });
    expect(s.events).toHaveLength(MAX_EVENTS);
    expect(s.events[0].id).toBe(99);
  });
});

describe('parseMessage', () => {
  it('accepts known shapes and drops the rest', () => {
    expect(parseMessage('{"type":"printer.removed","printer_id":3}')).toEqual({ type: 'printer.removed', printer_id: 3 });
    expect(parseMessage('{"type":"printer.changed","printer_id":4}')).toEqual({ type: 'printer.changed', printer_id: 4 });
    expect(parseMessage('{"type":"printer.changed"}')).toBeNull();
    expect(parseMessage('not json')).toBeNull();
    expect(parseMessage('{"type":"status"}')).toBeNull();
    expect(parseMessage('{"type":"other"}')).toBeNull();
  });
});

describe('backoffMs', () => {
  it('grows exponentially and caps at 30 s', () => {
    expect(backoffMs(0, () => 1)).toBe(1000);
    expect(backoffMs(3, () => 1)).toBe(8000);
    expect(backoffMs(20, () => 1)).toBe(30000);
    expect(backoffMs(0, () => 0)).toBe(800);
  });
});
