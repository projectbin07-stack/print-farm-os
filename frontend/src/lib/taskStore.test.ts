import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { FarmTask, TaskBoard } from '../api/types';
import { TaskStore, type ChangeSignal } from './taskStore';

function task(id: string, over: Partial<FarmTask> = {}): FarmTask {
  return {
    id,
    kind: id.split(':')[0],
    severity: 'action',
    printer_id: 1,
    printer: 'P1S-1',
    title: id,
    detail: '',
    since: null,
    job_id: null,
    job: null,
    file_id: null,
    has_thumbnail: false,
    copy: null,
    copies: null,
    start: null,
    end: null,
    spools: [],
    load: [],
    blocked_by: null,
    action: null,
    ...over,
  };
}

function board(...tasks: FarmTask[]): TaskBoard {
  return { generated_at: '2026-12-10T09:00:00+00:00', tasks, summary: {}, notes: [] };
}

/** A fetcher whose answers the test releases by hand, in any order. */
function manualFetcher() {
  const pending: { resolve: (b: TaskBoard) => void; reject: (e: unknown) => void }[] = [];
  const fetchBoard = vi.fn(
    () =>
      new Promise<TaskBoard>((resolve, reject) => {
        pending.push({ resolve, reject });
      }),
  );
  return { fetchBoard, pending };
}

const flush = async () => {
  for (let i = 0; i < 5; i++) await Promise.resolve();
};
const ids = (store: TaskStore) => store.getState().board?.tasks.map((t) => t.id);

describe('TaskStore', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it('fetches on the first subscriber and reports loading, data and errors', async () => {
    const { fetchBoard, pending } = manualFetcher();
    const store = new TaskStore({ fetchBoard });
    const seen = vi.fn();
    const off = store.subscribe(seen);
    expect(fetchBoard).toHaveBeenCalledTimes(1);
    expect(store.getState()).toEqual({ board: undefined, error: null, loading: true });

    pending[0].resolve(board(task('clear_plate:1')));
    await flush();
    expect(ids(store)).toEqual(['clear_plate:1']);
    expect(store.getState().loading).toBe(false);
    expect(seen).toHaveBeenCalled();

    void store.refresh();
    pending[1].reject(new Error('Cannot reach the Print Farm OS server.'));
    await flush();
    // the last good list stays on screen next to the error
    expect(store.getState().error).toBe('Cannot reach the Print Farm OS server.');
    expect(ids(store)).toEqual(['clear_plate:1']);
    off();
  });

  it('never lets an older answer replace a newer one', async () => {
    const { fetchBoard, pending } = manualFetcher();
    const store = new TaskStore({ fetchBoard });
    const off = store.subscribe(() => undefined);
    void store.refresh();
    pending[1].resolve(board(task('start_print:1')));
    await flush();
    pending[0].resolve(board(task('clear_plate:1')));
    await flush();
    expect(ids(store)).toEqual(['start_print:1']);
    expect(store.getState().loading).toBe(false);
    off();
  });

  it('hides a task while its action is sent and believes the server again afterwards', async () => {
    const { fetchBoard, pending } = manualFetcher();
    const store = new TaskStore({ fetchBoard });
    const off = store.subscribe(() => undefined);
    const before = board(task('clear_plate:1'), task('start_print:1', { blocked_by: 'clear_plate:1' }));
    pending[0].resolve(before);
    await flush();

    store.hide('clear_plate:1');
    expect(ids(store)).toEqual(['start_print:1']);
    expect(store.getState().board?.tasks[0].blocked_by).toBeNull();

    // a request that started before the action reached the server still lists the task: keep hiding it
    void store.refresh();
    store.settle('clear_plate:1');
    pending[1].resolve(before);
    await flush();
    expect(ids(store)).toEqual(['start_print:1']);

    // the request made after the action is believed, whatever it says
    pending[2].resolve(board(task('start_print:1')));
    await flush();
    expect(ids(store)).toEqual(['start_print:1']);
    void store.refresh();
    pending[3].resolve(board(task('clear_plate:1'), task('start_print:1', { blocked_by: 'clear_plate:1' })));
    await flush();
    expect(ids(store)).toEqual(['clear_plate:1', 'start_print:1']);
    off();
  });

  it('shows the task again when its action fails', async () => {
    const { fetchBoard, pending } = manualFetcher();
    const store = new TaskStore({ fetchBoard });
    const off = store.subscribe(() => undefined);
    pending[0].resolve(board(task('clear_plate:1')));
    await flush();
    store.hide('clear_plate:1');
    expect(ids(store)).toEqual([]);
    store.reveal('clear_plate:1');
    expect(ids(store)).toEqual(['clear_plate:1']);
    off();
  });

  it('refetches once for a burst of changes, and polls', async () => {
    const { fetchBoard, pending } = manualFetcher();
    let counters = [0, 0, 0];
    let notify: () => void = () => undefined;
    const signal: ChangeSignal = {
      subscribe: (fn) => {
        notify = fn;
        return () => {
          notify = () => undefined;
        };
      },
      read: () => counters,
    };
    const store = new TaskStore({ fetchBoard, debounceMs: 500, maxWaitMs: 2500, pollMs: 30_000 });
    store.attach(signal);
    const off = store.subscribe(() => undefined);
    pending[0].resolve(board());
    await flush();
    expect(fetchBoard).toHaveBeenCalledTimes(1);

    // a notification without a counter change (a temperature update) does nothing
    notify();
    vi.advanceTimersByTime(600);
    expect(fetchBoard).toHaveBeenCalledTimes(1);

    counters = [1, 0, 0];
    notify();
    vi.advanceTimersByTime(300);
    counters = [1, 1, 0];
    notify();
    vi.advanceTimersByTime(300);
    expect(fetchBoard).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(200);
    expect(fetchBoard).toHaveBeenCalledTimes(2);

    vi.advanceTimersByTime(30_000);
    expect(fetchBoard).toHaveBeenCalledTimes(3);

    off();
    vi.advanceTimersByTime(120_000);
    expect(fetchBoard).toHaveBeenCalledTimes(3);
  });

  it('does not put a refetch off for ever while changes keep arriving', async () => {
    const { fetchBoard, pending } = manualFetcher();
    let n = 0;
    let notify: () => void = () => undefined;
    const store = new TaskStore({ fetchBoard, debounceMs: 500, maxWaitMs: 2500, pollMs: 600_000 });
    store.attach({
      subscribe: (fn) => {
        notify = fn;
        return () => undefined;
      },
      read: () => [n],
    });
    const off = store.subscribe(() => undefined);
    pending[0].resolve(board());
    await flush();
    for (let i = 0; i < 12; i++) {
      n++;
      notify();
      vi.advanceTimersByTime(300);
    }
    // 3.6 s of changes every 300 ms: the 2.5 s cap forced at least one request
    expect(fetchBoard.mock.calls.length).toBeGreaterThanOrEqual(2);
    off();
  });
});
