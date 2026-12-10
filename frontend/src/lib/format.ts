/** Pure formatting helpers. They never invent a value: null in, null out. */

export const DASH = '—';

/** Minutes as "42 min", "1 h 05 min", "2 d 3 h". */
export function formatDuration(minutes: number | null | undefined): string | null {
  if (minutes == null || !Number.isFinite(minutes)) return null;
  if (minutes < 0) minutes = 0;
  if (minutes < 1) return minutes === 0 ? '0 min' : '<1 min';
  const total = Math.round(minutes);
  const d = Math.floor(total / 1440);
  const h = Math.floor((total % 1440) / 60);
  const m = total % 60;
  if (d > 0) return h > 0 ? `${d} d ${h} h` : `${d} d`;
  if (h > 0) return `${h} h ${String(m).padStart(2, '0')} min`;
  return `${m} min`;
}

/** Hours as a compact figure: "3.4 h". */
export function formatHours(hours: number | null | undefined, digits = 1): string | null {
  if (hours == null || !Number.isFinite(hours)) return null;
  return `${hours.toFixed(digits)} h`;
}

/** One temperature: "219°C" (rounded). */
export function formatTemp(c: number | null | undefined): string | null {
  if (c == null || !Number.isFinite(c)) return null;
  return `${Math.round(c)}°C`;
}

/**
 * Current / target: "219 / 220°C". Null when the current reading is missing; a missing
 * target shows only the current value. A target of 0 means "heater off" on Bambu printers.
 */
export function formatTempPair(
  current: number | null | undefined,
  target: number | null | undefined,
): string | null {
  if (current == null || !Number.isFinite(current)) return null;
  const cur = Math.round(current);
  if (target == null || !Number.isFinite(target)) return `${cur}°C`;
  if (target === 0) return `${cur}°C · off`;
  return `${cur} / ${Math.round(target)}°C`;
}

export function formatPct(fraction: number | null | undefined, digits = 0): string | null {
  if (fraction == null || !Number.isFinite(fraction)) return null;
  return `${(fraction * 100).toFixed(digits)}%`;
}

export function formatBytes(bytes: number | null | undefined): string | null {
  if (bytes == null || !Number.isFinite(bytes)) return null;
  if (bytes < 1024) return `${bytes} B`;
  const units = ['KB', 'MB', 'GB'];
  let v = bytes / 1024;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${v.toFixed(v >= 100 ? 0 : 1)} ${units[i]}`;
}

export function formatGrams(g: number | null | undefined): string | null {
  if (g == null || !Number.isFinite(g)) return null;
  if (Math.abs(g) >= 1000) return `${(g / 1000).toFixed(2)} kg`;
  return `${Math.round(g)} g`;
}

export function formatMoney(v: number | null | undefined, currency: string): string | null {
  if (v == null || !Number.isFinite(v)) return null;
  return `${v.toFixed(2)} ${currency}`;
}

function toDate(iso: string | Date | null | undefined): Date | null {
  if (iso == null) return null;
  const d = iso instanceof Date ? iso : new Date(iso);
  return Number.isNaN(d.getTime()) ? null : d;
}

/** Local clock time "14:05". */
export function formatClock(iso: string | Date | null | undefined): string | null {
  const d = toDate(iso);
  if (!d) return null;
  return d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', hour12: false });
}

/** Local date and time "9 Dec, 14:05" (with year if not this year). */
export function formatDateTime(iso: string | Date | null | undefined, now = new Date()): string | null {
  const d = toDate(iso);
  if (!d) return null;
  const sameYear = d.getFullYear() === now.getFullYear();
  const date = d.toLocaleDateString(undefined, {
    day: 'numeric',
    month: 'short',
    year: sameYear ? undefined : 'numeric',
  });
  return `${date}, ${formatClock(d)}`;
}

export function formatDate(iso: string | Date | null | undefined): string | null {
  const d = toDate(iso);
  if (!d) return null;
  return d.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
}

/** ETA as clock time, with the day when it is not today: "16:40" or "Wed 03:10". */
export function formatEta(remainingMin: number | null | undefined, now = new Date()): string | null {
  if (remainingMin == null || !Number.isFinite(remainingMin)) return null;
  const eta = new Date(now.getTime() + remainingMin * 60_000);
  const clock = formatClock(eta)!;
  const sameDay = eta.toDateString() === now.toDateString();
  if (sameDay) return clock;
  return `${eta.toLocaleDateString(undefined, { weekday: 'short' })} ${clock}`;
}

/** "3 min ago", "2 h ago", or the date. */
export function formatRelative(iso: string | null | undefined, now = new Date()): string | null {
  const d = toDate(iso);
  if (!d) return null;
  const s = Math.round((now.getTime() - d.getTime()) / 1000);
  if (s < 0) return formatDateTime(d, now);
  if (s < 45) return 'just now';
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return formatDateTime(d, now);
}

/** ISO string -> value for <input type="datetime-local"> in local time. */
export function isoToLocalInput(iso: string | null | undefined): string {
  const d = toDate(iso);
  if (!d) return '';
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(
    d.getMinutes(),
  )}`;
}

/** <input type="datetime-local"> value -> ISO string with timezone (UTC), or null. */
export function localInputToIso(value: string): string | null {
  if (!value) return null;
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? null : d.toISOString();
}

/**
 * A name made safe as part of a download's file name on Windows and elsewhere: characters a
 * file system rejects become "-", and an empty result falls back to `fallback`.
 */
export function safeFilename(name: string, fallback = 'printer'): string {
  const cleaned = name
    .normalize('NFKC')
    // eslint-disable-next-line no-control-regex
    .replace(/[\u0000-\u001f<>:"/\\|?*]+/g, '-')
    .replace(/\s+/g, ' ')
    .trim()
    .replace(/^[.\- ]+|[.\- ]+$/g, '')
    .slice(0, 80);
  return cleaned || fallback;
}

/** Parse an optional number input; empty -> null. */
export function parseOptionalNumber(value: string): number | null {
  const t = value.trim();
  if (t === '') return null;
  const n = Number(t);
  return Number.isFinite(n) ? n : null;
}
