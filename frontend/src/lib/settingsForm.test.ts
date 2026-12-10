import { describe, expect, it } from 'vitest';
import type { FarmSettings } from '../api/types';
import {
  customKinds,
  describeTestResult,
  isDirty,
  parseDecimal,
  testBlocker,
  toForm,
  toggleKind,
  toValues,
} from './settingsForm';

function settings(over: Partial<FarmSettings> = {}): FarmSettings {
  return {
    currency: 'EUR',
    electricity_per_kwh: 0.3,
    printer_watts: 0,
    machine_cost_per_hour: 0,
    labour_cost_per_hour: 0,
    default_cost_per_kg: 20,
    operator_hours: '24/7',
    plate_change_min: 5,
    material_change_min: 3,
    webhook_url: '',
    webhook_format: 'json',
    notify_min_level: 'warning',
    notify_kinds: [],
    failure_allowance_pct: 0,
    margin_pct: 40,
    tax_pct: 0,
    tax_label: 'Tax',
    business_name: '',
    business_details: '',
    quote_valid_days: 14,
    quote_footer: '',
    ...over,
  };
}

describe('toForm', () => {
  it('turns settings into form text', () => {
    const f = toForm(settings({ margin_pct: 35.5, operator_hours: { 'mon-fri': '08:00-18:00' } }));
    expect(f.margin_pct).toBe('35.5');
    expect(f.quote_valid_days).toBe('14');
    expect(JSON.parse(f.operator_hours)).toEqual({ 'mon-fri': '08:00-18:00' });
  });
  it('fills documented defaults for keys an older server does not send', () => {
    const old = { currency: 'EUR', electricity_per_kwh: 0.3, operator_hours: '24/7', webhook_url: '' } as unknown as FarmSettings;
    const f = toForm(old);
    expect(f.webhook_format).toBe('json');
    expect(f.notify_min_level).toBe('warning');
    expect(f.notify_kinds).toEqual([]);
    expect(f.margin_pct).toBe('40');
    expect(f.tax_label).toBe('Tax');
    expect(f.quote_valid_days).toBe('14');
  });
});

describe('parseDecimal', () => {
  it('reads dots and decimal commas', () => {
    expect(parseDecimal(' 12.5 ')).toBe(12.5);
    expect(parseDecimal('0,30')).toBe(0.3);
    expect(parseDecimal('7')).toBe(7);
    expect(parseDecimal('.5')).toBe(0.5);
  });
  it('rejects what is not a plain number', () => {
    expect(parseDecimal('')).toBeNull();
    expect(parseDecimal('1,000.5')).toBeNull();
    expect(parseDecimal('12abc')).toBeNull();
    expect(parseDecimal('1e3')).toBeNull();
    expect(parseDecimal('Infinity')).toBeNull();
  });
});

describe('toValues', () => {
  it('builds the request body with numbers as numbers', () => {
    const f = toForm(settings({ webhook_url: 'https://example.test/hook', webhook_format: 'discord', notify_kinds: ['print.finished'] }));
    const out = toValues({ ...f, margin_pct: '37,5', tax_pct: '18', tax_label: ' GST ', business_details: 'Line 1\nLine 2\n' });
    expect(out.ok).toBe(true);
    if (!out.ok) return;
    expect(out.values.margin_pct).toBe(37.5);
    expect(out.values.tax_pct).toBe(18);
    expect(out.values.tax_label).toBe('GST');
    expect(out.values.quote_valid_days).toBe(14);
    expect(out.values.webhook_format).toBe('discord');
    expect(out.values.notify_kinds).toEqual(['print.finished']);
    expect(out.values.business_details).toBe('Line 1\nLine 2');
    expect(out.values.operator_hours).toBe('24/7');
  });
  it('covers every setting the server stores', () => {
    const out = toValues(toForm(settings()));
    expect(out.ok && Object.keys(out.values).sort()).toEqual(Object.keys(settings()).sort());
  });
  it('names the field that is wrong', () => {
    const f = toForm(settings());
    expect(toValues({ ...f, margin_pct: '96' })).toEqual({ ok: false, error: 'Target margin must be between 0 and 95.' });
    expect(toValues({ ...f, tax_pct: '-1' })).toEqual({ ok: false, error: 'Tax rate must be between 0 and 100.' });
    expect(toValues({ ...f, quote_valid_days: '2.5' })).toEqual({ ok: false, error: 'Quote validity must be a whole number.' });
    expect(toValues({ ...f, quote_valid_days: '0' })).toEqual({ ok: false, error: 'Quote validity must be between 1 and 365.' });
    expect(toValues({ ...f, printer_watts: 'lots' })).toEqual({ ok: false, error: 'Measured printer draw must be a number.' });
    expect(toValues({ ...f, labour_cost_per_hour: '-3' })).toEqual({ ok: false, error: 'Labour cost must be 0 or more.' });
    expect(toValues({ ...f, currency: '  ' })).toEqual({ ok: false, error: 'Currency cannot be empty.' });
    expect(toValues({ ...f, webhook_url: 'discord.com/api/webhooks/1' })).toEqual({
      ok: false,
      error: 'Webhook URL must start with http:// or https://.',
    });
    expect(toValues({ ...f, operator_hours: '{"mon-fri": ' }).ok).toBe(false);
  });
  it('parses an operator-hours mapping', () => {
    const out = toValues({ ...toForm(settings()), operator_hours: '{"mon-fri": "08:00-18:00"}' });
    expect(out.ok && out.values.operator_hours).toEqual({ 'mon-fri': '08:00-18:00' });
  });
  it('falls back to "Tax" for an empty tax label', () => {
    const out = toValues({ ...toForm(settings()), tax_label: '' });
    expect(out.ok && out.values.tax_label).toBe('Tax');
  });
});

describe('unsaved changes and the test button', () => {
  const saved = settings({ webhook_url: 'https://example.test/hook', notify_kinds: ['job.done', 'print.finished'] });
  it('detects edits, ignoring the order of the extra kinds', () => {
    const f = toForm(saved);
    expect(isDirty(f, saved)).toBe(false);
    expect(isDirty({ ...f, notify_kinds: ['print.finished', 'job.done'] }, saved)).toBe(false);
    expect(isDirty({ ...f, webhook_format: 'slack' }, saved)).toBe(true);
    expect(isDirty({ ...f, notify_kinds: ['job.done'] }, saved)).toBe(true);
  });
  it('allows a test only with a saved webhook and no unsaved changes', () => {
    const f = toForm(saved);
    expect(testBlocker(f, saved)).toBeNull();
    expect(testBlocker({ ...f, webhook_format: 'discord' }, saved)).toMatch(/Save the settings first/);
    expect(testBlocker({ ...f, webhook_url: '' }, saved)).toMatch(/Enter a webhook URL/);
    expect(testBlocker(toForm(settings()), settings())).toMatch(/Enter a webhook URL/);
    const typed = { ...toForm(settings()), webhook_url: 'https://example.test/hook' };
    expect(testBlocker(typed, settings())).toMatch(/Save the settings first/);
  });
});

describe('extra kinds', () => {
  it('toggles a kind without duplicates', () => {
    expect(toggleKind([], 'print.finished', true)).toEqual(['print.finished']);
    expect(toggleKind(['print.finished'], 'print.finished', true)).toEqual(['print.finished']);
    expect(toggleKind(['print.finished', 'job.done'], 'print.finished', false)).toEqual(['job.done']);
  });
  it('keeps kinds that have no checkbox', () => {
    expect(customKinds(['print.finished', 'spool.low', 'maintenance.'])).toEqual(['spool.low', 'maintenance.']);
    expect(customKinds(['job.done'])).toEqual([]);
  });
});

describe('describeTestResult', () => {
  it('reports success with what the webhook answered', () => {
    expect(describeTestResult({ ok: true, status: 204, error: null, format: 'discord' })).toEqual({
      ok: true,
      text: 'Test notification accepted by the webhook (HTTP 204, Discord format). Look for a message marked as a test.',
    });
    expect(describeTestResult({ ok: true, status: null, error: null }).text).toBe(
      'Test notification accepted by the webhook. Look for a message marked as a test.',
    );
  });
  it('reports the failure reason', () => {
    expect(describeTestResult({ ok: false, status: 404, error: 'HTTP 404 Not Found', format: 'slack' })).toEqual({
      ok: false,
      text: 'The test notification was not delivered: HTTP 404 Not Found',
    });
    expect(describeTestResult({ ok: false, status: 500, error: null }).text).toMatch(/HTTP 500$/);
    expect(describeTestResult({ ok: false, status: null, error: '' }).text).toMatch(/no response$/);
  });
});
