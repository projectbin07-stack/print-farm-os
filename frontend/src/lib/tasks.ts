/** Pure helpers for the operator's work list (GET /tasks). The server sorts; nothing here reorders. */
import type { FarmTask, TaskBoard, TaskLoad, TaskSpoolSuggestion } from '../api/types';
import { parseSpool } from './color';
import { formatClock, formatGrams } from './format';
import type { Tone } from './status';

/** Kinds in the order the summary strip shows them. */
export const TASK_KINDS = ['attention', 'clear_plate', 'start_print', 'maintenance', 'unscheduled'] as const;

interface KindMeta {
  /** Singular label, e.g. for a tooltip on the task's icon. */
  label: string;
  /** Label of the filter tab. */
  tab: string;
  icon: string;
}

const KINDS: Record<string, KindMeta> = {
  attention: { label: 'Needs attention', tab: 'Attention', icon: 'alert' },
  clear_plate: { label: 'Clear plate', tab: 'Clear plate', icon: 'plate' },
  start_print: { label: 'Start print', tab: 'Start print', icon: 'play' },
  // Not in TASK_KINDS: its count appears in the strip only while an order is waiting to ship.
  ship_order: { label: 'Ship order', tab: 'Ship', icon: 'orders' },
  // Like ship_order, counted in the strip only while filament is short for the queue.
  material: { label: 'Filament short', tab: 'Filament', icon: 'inventory' },
  maintenance: { label: 'Maintenance', tab: 'Maintenance', icon: 'maintenance' },
  unscheduled: { label: 'Cannot be scheduled', tab: 'Unscheduled', icon: 'queue' },
};

/** Label and icon of a task kind, with a readable fallback for kinds a newer server adds. */
export function kindMeta(kind: string): KindMeta {
  const known = KINDS[kind];
  if (known) return known;
  const words = kind.replace(/[_.]/g, ' ').trim() || 'task';
  const label = words[0].toUpperCase() + words.slice(1);
  return { label, tab: label, icon: 'info' };
}

export function severityTone(severity: string): Tone {
  switch (severity) {
    case 'error':
      return 'bad';
    case 'warning':
      return 'warn';
    case 'action':
      return 'info';
    default:
      return 'neutral';
  }
}

/** Spoken/visible word for a severity. "action" is a normal to-do, so it reads as "To do". */
export function severityLabel(severity: string): string {
  switch (severity) {
    case 'error':
      return 'Error';
    case 'warning':
      return 'Warning';
    case 'action':
      return 'To do';
    case 'info':
      return 'Info';
    default:
      return severity;
  }
}

/**
 * The icon says what kind of work it is; the badge's tone carries the severity. A kind this
 * version does not know shows an alert when it is a warning or an error.
 */
export function taskIcon(task: Pick<FarmTask, 'kind' | 'severity'>): string {
  const known = KINDS[task.kind];
  if (known) return known.icon;
  return task.severity === 'error' || task.severity === 'warning' ? 'alert' : 'info';
}

/** Tasks someone has to act on: everything except purely informational entries. */
export function openTaskCount(tasks: readonly FarmTask[]): number {
  return tasks.filter((t) => t.severity !== 'info').length;
}

/** The most urgent tone in the list, for the navigation badge. */
export function worstTone(tasks: readonly FarmTask[]): Tone {
  if (tasks.some((t) => t.severity === 'error')) return 'bad';
  if (tasks.some((t) => t.severity === 'warning')) return 'warn';
  return 'info';
}

export interface KindCount {
  kind: string;
  label: string;
  count: number;
}

/**
 * Counts per kind for the summary strip: the known kinds first, in a fixed order (zeros
 * included, so the strip does not jump), then any other kind that has tasks. Counted from
 * the tasks themselves, so the strip always agrees with the list below it.
 */
export function kindCounts(tasks: readonly FarmTask[]): KindCount[] {
  const counts = new Map<string, number>();
  for (const t of tasks) counts.set(t.kind, (counts.get(t.kind) ?? 0) + 1);
  const out: KindCount[] = TASK_KINDS.map((kind) => ({
    kind,
    label: kindMeta(kind).tab,
    count: counts.get(kind) ?? 0,
  }));
  for (const [kind, count] of counts) {
    if (!(TASK_KINDS as readonly string[]).includes(kind)) out.push({ kind, label: kindMeta(kind).tab, count });
  }
  return out;
}

/** Tasks of one kind, in the server's order. */
export function filterTasks(tasks: readonly FarmTask[], kind: string): FarmTask[] {
  return kind === 'all' ? [...tasks] : tasks.filter((t) => t.kind === kind);
}

/** Title of the task that has to be done first, or null when there is none in the list. */
export function blockerTitle(task: Pick<FarmTask, 'blocked_by'>, tasks: readonly FarmTask[]): string | null {
  if (!task.blocked_by) return null;
  return tasks.find((t) => t.id === task.blocked_by)?.title ?? null;
}

/**
 * The board without the given tasks, as it will look once the server has caught up: used
 * to hide a task the moment its action is sent. Tasks they blocked become unblocked and
 * the per-kind summary is recounted.
 */
export function withoutTasks(board: TaskBoard, ids: ReadonlySet<string>): TaskBoard {
  if (ids.size === 0 || !board.tasks.some((t) => ids.has(t.id))) return board;
  const tasks = board.tasks
    .filter((t) => !ids.has(t.id))
    .map((t) => (t.blocked_by && ids.has(t.blocked_by) ? { ...t, blocked_by: null } : t));
  const summary: Record<string, number> = {};
  for (const kind of Object.keys(board.summary)) summary[kind] = 0;
  for (const t of tasks) summary[t.kind] = (summary[t.kind] ?? 0) + 1;
  return { ...board, tasks, summary };
}

export interface SpoolNeed {
  /** The spool as the server wrote it, MATERIAL:#RRGGBB. */
  spool: string;
  material: string;
  color: string | null;
  /** true/false when the server said whether the printer has it loaded; null when it did not say. */
  loaded: boolean | null;
  suggestions: TaskSpoolSuggestion[];
}

/**
 * What a plate needs, one entry per spool. `load` carries the loaded state; spools named
 * only in `spools` are listed with an unknown state rather than assumed loaded.
 */
export function spoolNeeds(task: Pick<FarmTask, 'spools' | 'load'>): SpoolNeed[] {
  const byName = new Map<string, TaskLoad>();
  for (const l of task.load) byName.set(l.spool.toUpperCase(), l);
  const names = [...task.spools];
  for (const l of task.load) {
    if (!names.some((n) => n.toUpperCase() === l.spool.toUpperCase())) names.push(l.spool);
  }
  return names.map((name) => {
    const l = byName.get(name.toUpperCase());
    const { material, color } = parseSpool(name);
    return { spool: name, material, color, loaded: l ? l.loaded : null, suggestions: l?.suggestions ?? [] };
  });
}

/** Spools the operator has to put in before the plate can start. */
export function spoolsToLoad(task: Pick<FarmTask, 'spools' | 'load'>): SpoolNeed[] {
  return spoolNeeds(task).filter((n) => n.loaded === false);
}

/** "PETG #0A6CFF" or "PETG": a spool for running text (the swatch shows the colour itself). */
export function spoolText(spool: string): string {
  const { material, color } = parseSpool(spool);
  return color ? `${material} ${color}` : material;
}

/** "PETG Blue · Demo · 910 g · Shelf A": an inventory spool the operator could load. */
export function suggestionText(s: TaskSpoolSuggestion): string {
  return [s.label, formatGrams(s.remaining_g), (s.location ?? '').trim() || null].filter(Boolean).join(' · ');
}

/**
 * Planned window as local clock times, "09:05 – 10:40", with the weekday on a side that is
 * not today: "Thu 23:10 – Fri 02:40". Null when there is no start.
 */
export function formatWindow(
  start: string | null | undefined,
  end: string | null | undefined,
  now: Date = new Date(),
): string | null {
  const side = (iso: string | null | undefined): string | null => {
    if (!iso) return null;
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return null;
    const clock = formatClock(d)!;
    if (d.toDateString() === now.toDateString()) return clock;
    return `${d.toLocaleDateString(undefined, { weekday: 'short' })} ${clock}`;
  };
  const a = side(start);
  if (!a) return null;
  const b = side(end);
  return b ? `${a} – ${b}` : a;
}

/** Where a task's "show in queue" link goes: the queue with the job highlighted. */
export function queueHref(task: Pick<FarmTask, 'job_id'>): string {
  return task.job_id != null ? `/queue?job=${task.job_id}` : '/queue';
}

/** Button text for an "open" action, from the page it leads to. */
export function openLabel(href: string): string {
  const path = href.split(/[?#]/)[0];
  if (/^\/printers\/\d+/.test(path)) return 'Open printer';
  if (/^\/orders\/\d+/.test(path)) return 'Open order';
  const page: Record<string, string> = {
    '/printers': 'Open printers',
    '/queue': 'Open queue',
    '/plan': 'Open plan',
    '/maintenance': 'Open maintenance',
    '/inventory': 'Open inventory',
    '/orders': 'Open orders',
    '/files': 'Open files',
    '/events': 'Open events',
    '/settings': 'Open settings',
  };
  return page[path] ?? 'Open';
}

/** Only links inside the app are followed: an action href is a path, never another site. */
export function isAppHref(href: string): boolean {
  return /^\/(?!\/)/.test(href);
}

/**
 * Where a task's title leads from a compact list: the page that deals with it. A print to
 * start leads to the full task (what to load, the file to send); a plate to clear leads to
 * its printer.
 */
export function taskHref(task: Pick<FarmTask, 'kind' | 'action' | 'printer_id'>): string {
  if (task.kind === 'start_print') return '/tasks';
  if (task.action?.type === 'open' && isAppHref(task.action.href)) return task.action.href;
  if (task.printer_id != null) return `/printers/${task.printer_id}`;
  return '/tasks';
}
