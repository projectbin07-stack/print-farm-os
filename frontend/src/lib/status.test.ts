import { describe, expect, it } from 'vitest';
import type { PrinterStatus } from '../api/types';
import { JOB_LABELS, labelOf, levelLabel, needsAttention, printerState } from './status';
import { barColor, parseSpool, textOn } from './color';

function status(over: Partial<PrinterStatus>): PrinterStatus {
  return {
    printer_id: 1, link: 'online', activity: 'idle', raw_state: null, task_name: null,
    progress_pct: null, remaining_min: null, layer: null, total_layers: null, nozzle_c: null,
    nozzle_target_c: null, bed_c: null, bed_target_c: null, chamber_c: null, speed_level: null,
    wifi_dbm: null, active_tray: null, ams: [], external_spool: null, errors: [], firmware: null,
    updated_at: null, link_detail: null, simulated: false, ...over,
  };
}

describe('printerState', () => {
  it('shows the activity when online', () => {
    expect(printerState(status({ activity: 'printing' }))).toEqual({ label: 'Printing', tone: 'info' });
    expect(printerState(status({ activity: 'paused' })).tone).toBe('warn');
    expect(printerState(status({ activity: 'finished' })).tone).toBe('ok');
    expect(printerState(status({ activity: 'failed' })).tone).toBe('bad');
  });
  it('the link wins when not online (activity is stale)', () => {
    expect(printerState(status({ link: 'offline', activity: 'printing' }))).toEqual({ label: 'Offline', tone: 'bad' });
    expect(printerState(status({ link: 'untrusted' })).label).toBe('Certificate changed');
    expect(printerState(null).label).toBe('No status');
  });
});

describe('needsAttention', () => {
  it('flags connection problems, pauses, failures, plates and errors', () => {
    expect(needsAttention(status({ link: 'auth_failed' }))).toBe(true);
    expect(needsAttention(status({ activity: 'paused' }))).toBe(true);
    expect(needsAttention(status({ activity: 'finished' }))).toBe(true);
    expect(needsAttention(status({ errors: [{ code: '1', message: 'x', severity: 'error' }] }))).toBe(true);
  });
  it('does not flag healthy, disabled or connecting printers', () => {
    expect(needsAttention(status({ activity: 'printing' }))).toBe(false);
    expect(needsAttention(status({ link: 'disabled' }))).toBe(false);
    expect(needsAttention(status({ link: 'connecting' }))).toBe(false);
  });
});

describe('labels', () => {
  it('falls back for unknown values', () => {
    expect(labelOf(JOB_LABELS, 'done').label).toBe('Done');
    expect(labelOf(JOB_LABELS, 'some_new_state')).toEqual({ label: 'some new state', tone: 'neutral' });
    expect(levelLabel('warning').tone).toBe('warn');
  });
});

describe('colour helpers', () => {
  it('parses job materials', () => {
    expect(parseSpool('pla:#161616')).toEqual({ material: 'PLA', color: '#161616' });
    expect(parseSpool('PETG')).toEqual({ material: 'PETG', color: null });
  });
  it('picks readable text', () => {
    expect(textOn('#161616')).toBe('#FFFFFF');
    expect(textOn('#FFFFFF')).toBe('#111111');
  });
  it('uses the spool colour for bars, a neutral when none is given', () => {
    expect(barColor(['PLA:#0A6CFF'])).toBe('#0A6CFF');
    expect(barColor(['PLA'])).toMatch(/^#[0-9A-F]{6}$/);
  });
});
