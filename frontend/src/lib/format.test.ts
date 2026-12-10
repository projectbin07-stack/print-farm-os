import { describe, expect, it } from 'vitest';
import {
  formatBytes,
  formatDuration,
  formatEta,
  formatPct,
  formatTemp,
  formatTempPair,
  isoToLocalInput,
  localInputToIso,
  parseOptionalNumber,
  safeFilename,
} from './format';

describe('formatDuration', () => {
  it('keeps null as null instead of inventing 0', () => {
    expect(formatDuration(null)).toBeNull();
    expect(formatDuration(undefined)).toBeNull();
    expect(formatDuration(Number.NaN)).toBeNull();
  });
  it('formats minutes, hours and days', () => {
    expect(formatDuration(0)).toBe('0 min');
    expect(formatDuration(0.4)).toBe('<1 min');
    expect(formatDuration(42)).toBe('42 min');
    expect(formatDuration(65)).toBe('1 h 05 min');
    expect(formatDuration(120)).toBe('2 h 00 min');
    expect(formatDuration(1440 + 180)).toBe('1 d 3 h');
    expect(formatDuration(2880)).toBe('2 d');
  });
  it('rounds to whole minutes', () => {
    expect(formatDuration(59.6)).toBe('1 h 00 min');
  });
});

describe('temperatures', () => {
  it('formats a single reading', () => {
    expect(formatTemp(219.6)).toBe('220°C');
    expect(formatTemp(null)).toBeNull();
  });
  it('formats current / target', () => {
    expect(formatTempPair(219.4, 220)).toBe('219 / 220°C');
    expect(formatTempPair(25, 0)).toBe('25°C · off');
    expect(formatTempPair(60, null)).toBe('60°C');
  });
  it('a missing current reading is not reported, even with a target', () => {
    expect(formatTempPair(null, 220)).toBeNull();
  });
});

describe('misc', () => {
  it('percent and bytes', () => {
    expect(formatPct(0.756)).toBe('76%');
    expect(formatPct(0.756, 1)).toBe('75.6%');
    expect(formatPct(null)).toBeNull();
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(1536)).toBe('1.5 KB');
    expect(formatBytes(5 * 1024 * 1024)).toBe('5.0 MB');
  });
  it('eta is a clock time today, with weekday otherwise', () => {
    const now = new Date(2026, 11, 9, 10, 0, 0);
    expect(formatEta(42, now)).toBe(new Date(2026, 11, 9, 10, 42).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', hour12: false }));
    expect(formatEta(24 * 60, now)).toMatch(/\S+ \d{2}:\d{2}/);
    expect(formatEta(null, now)).toBeNull();
  });
  it('datetime-local round trip keeps the instant', () => {
    const iso = new Date(2026, 11, 10, 17, 30).toISOString();
    expect(localInputToIso(isoToLocalInput(iso))).toBe(iso);
    expect(localInputToIso('')).toBeNull();
  });
  it('optional numbers', () => {
    expect(parseOptionalNumber('')).toBeNull();
    expect(parseOptionalNumber(' 12.5 ')).toBe(12.5);
    expect(parseOptionalNumber('abc')).toBeNull();
  });
  it('makes a printer name safe inside a file name', () => {
    expect(safeFilename('P1S-1')).toBe('P1S-1');
    expect(safeFilename('  Rack 2 / "left"  ')).toBe('Rack 2 - -left');
    expect(safeFilename('a:b*c?d<e>f|g\\h')).toBe('a-b-c-d-e-f-g-h');
    expect(safeFilename('..')).toBe('printer');
    expect(safeFilename('', 'unnamed')).toBe('unnamed');
    expect(safeFilename('x'.repeat(200))).toHaveLength(80);
    expect(safeFilename('tab\tand\nnewline')).toBe('tab-and-newline');
  });
});
