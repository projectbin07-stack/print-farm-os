/** Pure logic behind the Settings form: text fields in, validated values out (unit tested). */
import type { FarmSettings, NotificationTestResult, NotifyLevel, WebhookFormat } from '../api/types';

/** Every setting as the form holds it: text for inputs, typed values for selects and checkboxes. */
export interface SettingsForm {
  currency: string;
  electricity_per_kwh: string;
  printer_watts: string;
  machine_cost_per_hour: string;
  labour_cost_per_hour: string;
  default_cost_per_kg: string;
  failure_allowance_pct: string;
  margin_pct: string;
  tax_pct: string;
  tax_label: string;
  operator_hours: string;
  plate_change_min: string;
  material_change_min: string;
  webhook_url: string;
  webhook_format: WebhookFormat;
  notify_min_level: NotifyLevel;
  notify_kinds: string[];
  business_name: string;
  business_details: string;
  quote_valid_days: string;
  quote_footer: string;
}

export const WEBHOOK_FORMATS: { value: WebhookFormat; label: string; hint: string }[] = [
  { value: 'json', label: 'JSON', hint: 'The event as a JSON object, for your own scripts and automation tools.' },
  {
    value: 'discord',
    label: 'Discord',
    hint: 'A Discord webhook URL (channel settings › Integrations › Webhooks). Each event arrives as a message with one embed.',
  },
  {
    value: 'slack',
    label: 'Slack',
    hint: 'A Slack incoming-webhook URL. Mattermost and other Slack-compatible webhooks accept it too.',
  },
  {
    value: 'ntfy',
    label: 'ntfy',
    hint: 'An ntfy topic URL such as https://ntfy.sh/your-topic. Sent as plain text with a title and a priority.',
  },
];

export const NOTIFY_LEVELS: { value: NotifyLevel; label: string }[] = [
  { value: 'info', label: 'Everything (info and above)' },
  { value: 'warning', label: 'Warnings and errors' },
  { value: 'error', label: 'Errors only' },
];

/** Event kinds offered as "also send" checkboxes. A kind matches by prefix on the server. */
export const NOTIFY_KIND_OPTIONS: { kind: string; label: string }[] = [
  { kind: 'print.finished', label: 'A print finishes' },
  { kind: 'job.done', label: 'All copies of a job are done' },
  { kind: 'order.status', label: 'An order changes status' },
  { kind: 'printer.online', label: 'A printer connects' },
];

interface NumberRule {
  key: keyof SettingsForm & keyof FarmSettings;
  label: string;
  min: number;
  max: number;
  integer?: boolean;
}

/** Ranges mirror the server's, so a mistake is reported next to the form with the field's name. */
const NUMBERS: NumberRule[] = [
  { key: 'default_cost_per_kg', label: 'Default filament cost', min: 0, max: 1e6 },
  { key: 'electricity_per_kwh', label: 'Electricity price', min: 0, max: 1e6 },
  { key: 'printer_watts', label: 'Measured printer draw', min: 0, max: 1e5 },
  { key: 'machine_cost_per_hour', label: 'Machine cost', min: 0, max: 1e6 },
  { key: 'labour_cost_per_hour', label: 'Labour cost', min: 0, max: 1e6 },
  { key: 'failure_allowance_pct', label: 'Failure allowance', min: 0, max: 100 },
  { key: 'margin_pct', label: 'Target margin', min: 0, max: 95 },
  { key: 'tax_pct', label: 'Tax rate', min: 0, max: 100 },
  { key: 'plate_change_min', label: 'Plate change', min: 0, max: 600 },
  { key: 'material_change_min', label: 'Material change', min: 0, max: 600 },
  { key: 'quote_valid_days', label: 'Quote validity', min: 1, max: 365, integer: true },
];

const num = (v: number | null | undefined, fallback: number): string => String(v ?? fallback);

/** Settings as form state. Keys an older server does not send get the documented defaults. */
export function toForm(s: FarmSettings): SettingsForm {
  const formats = WEBHOOK_FORMATS.map((f) => f.value);
  const levels = NOTIFY_LEVELS.map((l) => l.value);
  return {
    currency: s.currency ?? '',
    electricity_per_kwh: num(s.electricity_per_kwh, 0),
    printer_watts: num(s.printer_watts, 0),
    machine_cost_per_hour: num(s.machine_cost_per_hour, 0),
    labour_cost_per_hour: num(s.labour_cost_per_hour, 0),
    default_cost_per_kg: num(s.default_cost_per_kg, 0),
    failure_allowance_pct: num(s.failure_allowance_pct, 0),
    margin_pct: num(s.margin_pct, 40),
    tax_pct: num(s.tax_pct, 0),
    tax_label: s.tax_label ?? 'Tax',
    operator_hours:
      typeof s.operator_hours === 'string' ? s.operator_hours : JSON.stringify(s.operator_hours ?? '24/7', null, 2),
    plate_change_min: num(s.plate_change_min, 0),
    material_change_min: num(s.material_change_min, 0),
    webhook_url: s.webhook_url ?? '',
    webhook_format: formats.includes(s.webhook_format) ? s.webhook_format : 'json',
    notify_min_level: levels.includes(s.notify_min_level) ? s.notify_min_level : 'warning',
    notify_kinds: Array.isArray(s.notify_kinds) ? [...s.notify_kinds] : [],
    business_name: s.business_name ?? '',
    business_details: s.business_details ?? '',
    quote_valid_days: num(s.quote_valid_days, 14),
    quote_footer: s.quote_footer ?? '',
  };
}

/** A typed number: "12.5", or "12,5" as many keyboards write it. Null when it is not one. */
export function parseDecimal(text: string): number | null {
  let t = text.trim();
  if (t === '') return null;
  if (/^-?\d+,\d+$/.test(t)) t = t.replace(',', '.');
  if (!/^-?(\d+\.?\d*|\.\d+)$/.test(t)) return null;
  const n = Number(t);
  return Number.isFinite(n) ? n : null;
}

export type SettingsValues = { ok: true; values: Record<string, unknown> } | { ok: false; error: string };

/** Validate the form and build the body of PUT /settings. The first problem found is reported. */
export function toValues(f: SettingsForm): SettingsValues {
  const values: Record<string, unknown> = {};
  const currency = f.currency.trim();
  if (!currency) return { ok: false, error: 'Currency cannot be empty.' };
  values.currency = currency;

  for (const rule of NUMBERS) {
    const n = parseDecimal(f[rule.key] as string);
    if (n == null) return { ok: false, error: `${rule.label} must be a number.` };
    if (rule.integer && !Number.isInteger(n)) return { ok: false, error: `${rule.label} must be a whole number.` };
    if (n < rule.min || n > rule.max) {
      const range = rule.max >= 1e5 ? `${rule.min} or more` : `between ${rule.min} and ${rule.max}`;
      return { ok: false, error: `${rule.label} must be ${range}.` };
    }
    values[rule.key] = n;
  }

  const oh = f.operator_hours.trim();
  if (!oh) return { ok: false, error: 'Operator hours cannot be empty: use 24/7 if someone is always there.' };
  if (oh.startsWith('{')) {
    try {
      values.operator_hours = JSON.parse(oh);
    } catch {
      return { ok: false, error: 'Operator hours: the JSON mapping is not valid JSON.' };
    }
  } else {
    values.operator_hours = oh;
  }

  const url = f.webhook_url.trim();
  if (url && !/^https?:\/\//i.test(url)) return { ok: false, error: 'Webhook URL must start with http:// or https://.' };
  values.webhook_url = url;
  values.webhook_format = f.webhook_format;
  values.notify_min_level = f.notify_min_level;
  values.notify_kinds = [...new Set(f.notify_kinds)];

  values.tax_label = f.tax_label.trim() || 'Tax';
  values.business_name = f.business_name.trim();
  values.business_details = f.business_details.trim();
  values.quote_footer = f.quote_footer.trim();
  return { ok: true, values };
}

/** Has the form been edited since it was loaded or saved? */
export function isDirty(f: SettingsForm, saved: FarmSettings): boolean {
  const base = toForm(saved);
  const norm = (x: SettingsForm) => JSON.stringify({ ...x, notify_kinds: [...x.notify_kinds].sort() });
  return norm(f) !== norm(base);
}

/** Why a test notification cannot be sent right now, or null when it can. */
export function testBlocker(f: SettingsForm, saved: FarmSettings): string | null {
  if (!f.webhook_url.trim()) return 'Enter a webhook URL and save the settings to send a test.';
  if (isDirty(f, saved)) return 'Save the settings first: the test uses the saved webhook and format.';
  if (!(saved.webhook_url ?? '').trim()) return 'Enter a webhook URL and save the settings to send a test.';
  return null;
}

export function toggleKind(kinds: readonly string[], kind: string, on: boolean): string[] {
  const rest = kinds.filter((k) => k !== kind);
  return on ? [...rest, kind] : rest;
}

/** Saved kinds that have no checkbox of their own (set through the API): kept, shown and removable. */
export function customKinds(kinds: readonly string[]): string[] {
  const offered = new Set(NOTIFY_KIND_OPTIONS.map((o) => o.kind));
  return kinds.filter((k) => !offered.has(k));
}

/** The outcome of POST /notifications/test in words. */
export function describeTestResult(r: NotificationTestResult): { ok: boolean; text: string } {
  const format = WEBHOOK_FORMATS.find((f) => f.value === r.format)?.label;
  if (r.ok) {
    const how = [r.status != null ? `HTTP ${r.status}` : null, format ? `${format} format` : null].filter(Boolean).join(', ');
    return { ok: true, text: `Test notification accepted by the webhook${how ? ` (${how})` : ''}. Look for a message marked as a test.` };
  }
  const why = r.error?.trim() || (r.status != null ? `HTTP ${r.status}` : 'no response');
  return { ok: false, text: `The test notification was not delivered: ${why}` };
}
