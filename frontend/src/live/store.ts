/** The live WebSocket connection as an external store, read with useSyncExternalStore. */
import { useSyncExternalStore } from 'react';
import { api } from '../api/client';
import type { EventsPage, PrinterStatus } from '../api/types';
import {
  backoffMs,
  initialLiveState,
  liveReducer,
  parseMessage,
  type LiveAction,
  type LiveState,
} from './reducer';

class LiveStore {
  private state: LiveState = initialLiveState;
  private listeners = new Set<() => void>();
  private ws: WebSocket | null = null;
  private attempt = 0;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private started = false;

  getState = (): LiveState => this.state;

  subscribe = (fn: () => void): (() => void) => {
    this.listeners.add(fn);
    this.start();
    return () => this.listeners.delete(fn);
  };

  dispatch(action: LiveAction): void {
    const next = liveReducer(this.state, action);
    if (next !== this.state) {
      this.state = next;
      for (const fn of this.listeners) fn();
    }
  }

  /** Re-read the unacknowledged count (after acknowledging, or on (re)connect). */
  refreshUnacknowledged = async (): Promise<void> => {
    try {
      const page = await api.get<EventsPage>('/events?limit=1');
      this.dispatch({ type: 'unacknowledged', count: page.unacknowledged });
    } catch {
      /* the bell keeps its last value */
    }
  };

  private start(): void {
    if (this.started || typeof window === 'undefined') return;
    this.started = true;
    this.connect();
  }

  private connect(): void {
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    let ws: WebSocket;
    try {
      ws = new WebSocket(`${proto}//${window.location.host}/api/v1/ws`);
    } catch {
      this.scheduleReconnect();
      return;
    }
    this.ws = ws;
    ws.onopen = () => {
      this.attempt = 0;
      this.dispatch({ type: 'open' });
      void this.refreshUnacknowledged();
    };
    ws.onmessage = (e) => {
      if (typeof e.data !== 'string') return;
      const msg = parseMessage(e.data);
      if (msg) this.dispatch({ type: 'message', message: msg });
    };
    ws.onclose = () => {
      if (this.ws !== ws) return;
      this.ws = null;
      this.dispatch({ type: 'closed' });
      this.scheduleReconnect();
    };
    ws.onerror = () => {
      // onclose follows; nothing else to do
    };
  }

  private scheduleReconnect(): void {
    if (this.timer) clearTimeout(this.timer);
    const delay = backoffMs(this.attempt++);
    this.timer = setTimeout(() => {
      this.timer = null;
      this.connect();
    }, delay);
  }
}

export const liveStore = new LiveStore();

export function useLive(): LiveState {
  return useSyncExternalStore(liveStore.subscribe, liveStore.getState, liveStore.getState);
}

export function useLiveSelector<T>(select: (s: LiveState) => T): T {
  return useSyncExternalStore(
    liveStore.subscribe,
    () => select(liveStore.getState()),
    () => select(liveStore.getState()),
  );
}

/** The freshest status: the stream's when it has one, else the REST snapshot. */
export function pickStatus(
  live: Record<number, PrinterStatus>,
  id: number,
  fallback: PrinterStatus | null,
): PrinterStatus | null {
  return live[id] ?? fallback;
}
