/**
 * The operator's work list as one shared store, so the navigation badge, the dashboard panel
 * and the To do page show the same list from one request.
 *
 * It refetches when the farm changes (see `attach`), and it can hide a task the moment its
 * action is sent, before the server has caught up.
 */
import type { TaskBoard } from '../api/types';
import { withoutTasks } from './tasks';

export interface TasksState {
  /** The list with tasks being acted on hidden; undefined until the first answer arrives. */
  board: TaskBoard | undefined;
  /** Why the newest request failed, or null. An older list may still be shown. */
  error: string | null;
  loading: boolean;
}

/** Counters that change when the farm does: any difference triggers a refetch. */
export interface ChangeSignal {
  subscribe(onChange: () => void): () => void;
  read(): readonly number[];
}

export interface TaskStoreOptions {
  fetchBoard: () => Promise<TaskBoard>;
  describeError?: (err: unknown) => string;
  /** Quiet time after a change before refetching. */
  debounceMs?: number;
  /** The longest a refetch is put off while changes keep arriving. */
  maxWaitMs?: number;
  /** Refetch this often even when nothing announced a change. */
  pollMs?: number;
}

export class TaskStore {
  private raw: TaskBoard | undefined;
  private state: TasksState = { board: undefined, error: null, loading: false };
  private listeners = new Set<() => void>();
  /** Hidden task id -> the request number from which the server's answer is believed again. */
  private hidden = new Map<string, number>();
  private requested = 0;
  private applied = 0;
  private debounce: ReturnType<typeof setTimeout> | null = null;
  private waitingSince: number | null = null;
  private poll: ReturnType<typeof setInterval> | null = null;
  private detach: (() => void) | null = null;
  private signal: ChangeSignal | null = null;
  private seen: readonly number[] = [];

  private readonly fetchBoard: () => Promise<TaskBoard>;
  private readonly describeError: (err: unknown) => string;
  private readonly debounceMs: number;
  private readonly maxWaitMs: number;
  private readonly pollMs: number;

  constructor(options: TaskStoreOptions) {
    this.fetchBoard = options.fetchBoard;
    this.describeError = options.describeError ?? ((e) => (e instanceof Error ? e.message : String(e)));
    this.debounceMs = options.debounceMs ?? 500;
    this.maxWaitMs = options.maxWaitMs ?? 2500;
    this.pollMs = options.pollMs ?? 30_000;
  }

  getState = (): TasksState => this.state;

  /** The first subscriber starts fetching, polling and listening; the last one leaving stops it. */
  subscribe = (fn: () => void): (() => void) => {
    this.listeners.add(fn);
    if (this.listeners.size === 1) this.start();
    return () => {
      this.listeners.delete(fn);
      if (this.listeners.size === 0) this.stop();
    };
  };

  /** Refetch when any of the signal's counters changes. Call once, before the first subscriber. */
  attach(signal: ChangeSignal): void {
    this.signal = signal;
  }

  /** Fetch now. Answers that arrive out of order never replace a newer one. */
  refresh = async (): Promise<void> => {
    const mine = ++this.requested;
    this.set({ loading: true });
    try {
      const board = await this.fetchBoard();
      if (mine > this.applied) {
        this.applied = mine;
        this.raw = board;
        for (const [id, from] of this.hidden) if (from <= mine) this.hidden.delete(id);
        this.publish({ error: null });
      }
    } catch (e) {
      if (mine > this.applied) {
        this.applied = mine;
        this.publish({ error: this.describeError(e) });
      }
    } finally {
      if (mine === this.requested) this.set({ loading: false });
    }
  };

  /** Refetch soon: changes that arrive together cause one request. */
  schedule = (): void => {
    const now = Date.now();
    if (this.waitingSince == null) this.waitingSince = now;
    if (this.debounce) clearTimeout(this.debounce);
    const wait = Math.max(0, Math.min(this.debounceMs, this.waitingSince + this.maxWaitMs - now));
    this.debounce = setTimeout(() => {
      this.debounce = null;
      this.waitingSince = null;
      void this.refresh();
    }, wait);
  };

  /** Hide a task at once, while its action is on its way to the server. */
  hide(id: string): void {
    this.hidden.set(id, Number.POSITIVE_INFINITY);
    this.publish({});
  }

  /** The action reached the server: believe the server's list again from the next request on. */
  settle(id: string): void {
    if (this.hidden.has(id)) this.hidden.set(id, this.requested + 1);
    void this.refresh();
  }

  /** The action failed: show the task again. */
  reveal(id: string): void {
    if (this.hidden.delete(id)) this.publish({});
  }

  private start(): void {
    void this.refresh();
    this.poll = setInterval(() => void this.refresh(), this.pollMs);
    if (this.signal) {
      this.seen = this.signal.read();
      this.detach = this.signal.subscribe(this.onSignal);
    }
  }

  private stop(): void {
    if (this.poll) clearInterval(this.poll);
    if (this.debounce) clearTimeout(this.debounce);
    this.poll = null;
    this.debounce = null;
    this.waitingSince = null;
    this.detach?.();
    this.detach = null;
  }

  private onSignal = (): void => {
    const now = this.signal?.read() ?? [];
    if (now.length === this.seen.length && now.every((v, i) => v === this.seen[i])) return;
    this.seen = now;
    this.schedule();
  };

  private publish(change: Partial<TasksState>): void {
    const board = this.raw ? withoutTasks(this.raw, new Set(this.hidden.keys())) : undefined;
    this.set({ ...change, board });
  }

  private set(change: Partial<TasksState>): void {
    const next = { ...this.state, ...change };
    if (next.board === this.state.board && next.error === this.state.error && next.loading === this.state.loading) return;
    this.state = next;
    for (const fn of this.listeners) fn();
  }
}
