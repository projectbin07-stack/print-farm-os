import { describe, expect, it } from 'vitest';
import type { FarmTask, TaskBoard } from '../api/types';
import {
  blockerTitle,
  filterTasks,
  formatWindow,
  isAppHref,
  kindCounts,
  kindMeta,
  openLabel,
  openTaskCount,
  queueHref,
  severityLabel,
  severityTone,
  spoolNeeds,
  spoolsToLoad,
  spoolText,
  suggestionText,
  taskHref,
  taskIcon,
  withoutTasks,
  worstTone,
} from './tasks';

function task(over: Partial<FarmTask> = {}): FarmTask {
  return {
    id: 'start_print:1',
    kind: 'start_print',
    severity: 'action',
    printer_id: 1,
    printer: 'P1S-1',
    title: 'Start cable-clip-x24 on P1S-1',
    detail: 'copy 2 of 6 · 1 h 35 min',
    since: null,
    job_id: 5,
    job: 'cable-clip-x24',
    file_id: 2,
    has_thumbnail: true,
    copy: 2,
    copies: 6,
    start: '2026-12-10T09:05:00+00:00',
    end: '2026-12-10T10:40:00+00:00',
    spools: ['PLA:#161616'],
    load: [],
    blocked_by: null,
    action: { type: 'open', href: '/queue' },
    ...over,
  };
}

const clear = task({
  id: 'clear_plate:1',
  kind: 'clear_plate',
  title: 'Clear the plate on P1S-1',
  detail: 'hinge-pair finished 12 min ago',
  job_id: null,
  job: null,
  file_id: null,
  has_thumbnail: false,
  copy: null,
  copies: null,
  start: null,
  end: null,
  spools: [],
  action: { type: 'bed_clear', printer_id: 1 },
});

function board(tasks: FarmTask[]): TaskBoard {
  const summary: Record<string, number> = { attention: 0, clear_plate: 0, start_print: 0, maintenance: 0, unscheduled: 0 };
  for (const t of tasks) summary[t.kind] = (summary[t.kind] ?? 0) + 1;
  return { generated_at: '2026-12-10T09:00:00+00:00', tasks, summary, notes: ['P1S-2: not connected, planned as offline'] };
}

describe('kind and severity', () => {
  it('labels the known kinds and falls back readably for new ones', () => {
    expect(kindMeta('clear_plate')).toEqual({ label: 'Clear plate', tab: 'Clear plate', icon: 'plate' });
    expect(kindMeta('swap_nozzle')).toEqual({ label: 'Swap nozzle', tab: 'Swap nozzle', icon: 'info' });
    expect(kindMeta('').label).toBe('Task');
  });
  it('maps severity to a tone and a word', () => {
    expect(severityTone('error')).toBe('bad');
    expect(severityTone('warning')).toBe('warn');
    expect(severityTone('action')).toBe('info');
    expect(severityTone('info')).toBe('neutral');
    expect(severityTone('something_new')).toBe('neutral');
    expect(severityLabel('action')).toBe('To do');
    expect(severityLabel('something_new')).toBe('something_new');
  });
  it('shows the kind of work; an unknown kind shows an alert when it is a warning or an error', () => {
    expect(taskIcon({ kind: 'attention', severity: 'error' })).toBe('alert');
    expect(taskIcon({ kind: 'attention', severity: 'warning' })).toBe('alert');
    expect(taskIcon({ kind: 'unscheduled', severity: 'warning' })).toBe('queue');
    expect(taskIcon({ kind: 'maintenance', severity: 'warning' })).toBe('maintenance');
    expect(taskIcon({ kind: 'clear_plate', severity: 'action' })).toBe('plate');
    expect(taskIcon({ kind: 'start_print', severity: 'action' })).toBe('play');
    expect(taskIcon({ kind: 'something_new', severity: 'error' })).toBe('alert');
    expect(taskIcon({ kind: 'something_new', severity: 'info' })).toBe('info');
  });
});

describe('counting', () => {
  const tasks = [
    task({ id: 'attention:2:link', kind: 'attention', severity: 'warning' }),
    clear,
    task(),
    task({ id: 'note:1', kind: 'note', severity: 'info' }),
  ];
  it('counts what someone has to act on', () => {
    expect(openTaskCount(tasks)).toBe(3);
    expect(openTaskCount([])).toBe(0);
  });
  it('takes the badge tone from the most urgent task', () => {
    expect(worstTone(tasks)).toBe('warn');
    expect(worstTone([clear])).toBe('info');
    expect(worstTone([...tasks, task({ severity: 'error' })])).toBe('bad');
  });
  it('lists the known kinds in a fixed order with zeros, then any new kind', () => {
    expect(kindCounts(tasks).map((k) => [k.kind, k.count])).toEqual([
      ['attention', 1],
      ['clear_plate', 1],
      ['start_print', 1],
      ['maintenance', 0],
      ['unscheduled', 0],
      ['note', 1],
    ]);
    expect(kindCounts([]).every((k) => k.count === 0)).toBe(true);
  });
  it('filters by kind without reordering', () => {
    const two = [task({ id: 'start_print:2' }), clear, task({ id: 'start_print:1' })];
    expect(filterTasks(two, 'start_print').map((t) => t.id)).toEqual(['start_print:2', 'start_print:1']);
    expect(filterTasks(two, 'all')).toEqual(two);
    expect(filterTasks(two, 'maintenance')).toEqual([]);
  });
});

describe('blockers and optimistic removal', () => {
  const blocked = task({ blocked_by: 'clear_plate:1' });
  it('names the task that has to be done first', () => {
    expect(blockerTitle(blocked, [clear, blocked])).toBe('Clear the plate on P1S-1');
    expect(blockerTitle(blocked, [blocked])).toBeNull();
    expect(blockerTitle(task(), [clear])).toBeNull();
  });
  it('removes a task, unblocks what waited on it and recounts', () => {
    const b = board([clear, blocked]);
    const after = withoutTasks(b, new Set(['clear_plate:1']));
    expect(after.tasks.map((t) => t.id)).toEqual(['start_print:1']);
    expect(after.tasks[0].blocked_by).toBeNull();
    expect(after.summary).toEqual({ attention: 0, clear_plate: 0, start_print: 1, maintenance: 0, unscheduled: 0 });
    expect(after.notes).toEqual(b.notes);
    // the original is untouched
    expect(b.tasks).toHaveLength(2);
    expect(b.tasks[1].blocked_by).toBe('clear_plate:1');
  });
  it('returns the same board when nothing is hidden', () => {
    const b = board([clear]);
    expect(withoutTasks(b, new Set())).toBe(b);
    expect(withoutTasks(b, new Set(['clear_plate:9']))).toBe(b);
  });
});

describe('spools', () => {
  const t = task({
    spools: ['PLA:#161616', 'PETG:#0A6CFF'],
    load: [
      { spool: 'PLA:#161616', loaded: true, suggestions: [] },
      {
        spool: 'petg:#0a6cff',
        loaded: false,
        suggestions: [{ spool_id: 3, label: 'PETG Blue · Demo', remaining_g: 910, location: 'Shelf A' }],
      },
    ],
  });
  it('joins what the plate needs with what is loaded', () => {
    const needs = spoolNeeds(t);
    expect(needs.map((n) => [n.material, n.color, n.loaded])).toEqual([
      ['PLA', '#161616', true],
      ['PETG', '#0A6CFF', false],
    ]);
    expect(needs[1].suggestions).toHaveLength(1);
    expect(spoolsToLoad(t).map((n) => n.spool)).toEqual(['PETG:#0A6CFF']);
  });
  it('does not assume a spool is loaded when the server did not say', () => {
    const needs = spoolNeeds(task({ spools: ['ABS'], load: [] }));
    expect(needs).toEqual([{ spool: 'ABS', material: 'ABS', color: null, loaded: null, suggestions: [] }]);
    expect(spoolsToLoad(task({ spools: ['ABS'], load: [] }))).toEqual([]);
  });
  it('keeps a spool named only in load', () => {
    const needs = spoolNeeds(task({ spools: [], load: [{ spool: 'TPU:#FFFFFF', loaded: false, suggestions: [] }] }));
    expect(needs.map((n) => n.spool)).toEqual(['TPU:#FFFFFF']);
  });
  it('writes spools and suggestions as text', () => {
    expect(spoolText('petg:#0a6cff')).toBe('PETG #0A6CFF');
    expect(spoolText('PLA')).toBe('PLA');
    expect(suggestionText({ spool_id: 3, label: 'PETG Blue · Demo', remaining_g: 910, location: 'Shelf A' })).toBe(
      'PETG Blue · Demo · 910 g · Shelf A',
    );
    expect(suggestionText({ spool_id: 4, label: 'PLA Black', remaining_g: null, location: '' })).toBe('PLA Black');
    expect(suggestionText({ spool_id: 4, label: 'PLA Black', remaining_g: 1250, location: null })).toBe('PLA Black · 1.25 kg');
  });
});

describe('formatWindow', () => {
  const now = new Date(2026, 11, 10, 8, 0);
  const at = (d: number, h: number, m: number) => new Date(2026, 11, d, h, m).toISOString();
  it('shows clock times for today', () => {
    expect(formatWindow(at(10, 9, 5), at(10, 10, 40), now)).toBe('09:05 – 10:40');
    expect(formatWindow(at(10, 9, 5), null, now)).toBe('09:05');
  });
  it('adds the weekday on a side that is another day', () => {
    const w = formatWindow(at(10, 23, 10), at(11, 2, 40), now)!;
    expect(w.startsWith('23:10 – ')).toBe(true);
    expect(w.endsWith(' 02:40')).toBe(true);
    expect(w.length).toBeGreaterThan('23:10 – 02:40'.length);
  });
  it('is null without a usable start', () => {
    expect(formatWindow(null, at(10, 10, 40), now)).toBeNull();
    expect(formatWindow('not a date', null, now)).toBeNull();
  });
});

describe('links', () => {
  it('points at the job in the queue', () => {
    expect(queueHref({ job_id: 5 })).toBe('/queue?job=5');
    expect(queueHref({ job_id: null })).toBe('/queue');
  });
  it('labels an open action by where it leads', () => {
    expect(openLabel('/printers/3')).toBe('Open printer');
    expect(openLabel('/queue')).toBe('Open queue');
    expect(openLabel('/maintenance?printer=2')).toBe('Open maintenance');
    expect(openLabel('/somewhere/new')).toBe('Open');
  });
  it('leads from a compact line to the page that deals with the task', () => {
    expect(taskHref(task())).toBe('/tasks');
    expect(taskHref(clear)).toBe('/printers/1');
    expect(taskHref(task({ kind: 'attention', action: { type: 'open', href: '/printers/4' } }))).toBe('/printers/4');
    expect(taskHref(task({ kind: 'maintenance', action: { type: 'open', href: '/maintenance' } }))).toBe('/maintenance');
    // An order that is ready to ship leads to that order.
    const ship = task({ kind: 'ship_order', printer_id: null, action: { type: 'open', href: '/orders/7' } });
    expect(taskHref(ship)).toBe('/orders/7');
    expect(openLabel('/orders/7')).toBe('Open order');
    expect(kindMeta('ship_order')).toEqual({ label: 'Ship order', tab: 'Ship', icon: 'orders' });
    expect(kindCounts([ship]).at(-1)).toEqual({ kind: 'ship_order', label: 'Ship', count: 1 });
    expect(taskHref(task({ kind: 'unscheduled', printer_id: null, action: null }))).toBe('/tasks');
    expect(taskHref(task({ kind: 'attention', printer_id: null, action: { type: 'open', href: 'https://example.com' } }))).toBe('/tasks');
  });
  it('follows only in-app paths', () => {
    expect(isAppHref('/queue')).toBe(true);
    expect(isAppHref('//evil.example/x')).toBe(false);
    expect(isAppHref('https://example.com')).toBe(false);
    expect(isAppHref('javascript:alert(1)')).toBe(false);
  });
});
