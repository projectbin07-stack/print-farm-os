import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { errorMessage } from '../api/client';
import { Icon } from './Icon';

/** One follow-up a toast offers, such as Undo. Using it dismisses the toast. */
export interface ToastAction {
  label: string;
  onClick: () => void;
}

interface ToastItem {
  id: number;
  tone: 'ok' | 'bad' | 'neutral';
  message: string;
  action?: ToastAction;
}

interface ToastApi {
  ok(message: string, action?: ToastAction): void;
  error(err: unknown): void;
  info(message: string, action?: ToastAction): void;
}

const ToastContext = createContext<ToastApi | null>(null);

/** How long a toast stays: errors and toasts with an action get time to be read and used. */
function lifetimeMs(t: Pick<ToastItem, 'tone' | 'action'>): number {
  if (t.tone === 'bad') return 9000;
  return t.action ? 8000 : 4000;
}

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const next = useRef(1);
  const timers = useRef(new Map<number, ReturnType<typeof setTimeout>>());

  const dismiss = useCallback((id: number) => {
    const timer = timers.current.get(id);
    if (timer) clearTimeout(timer);
    timers.current.delete(id);
    setItems((xs) => xs.filter((t) => t.id !== id));
  }, []);

  const arm = useCallback(
    (t: ToastItem) => {
      const old = timers.current.get(t.id);
      if (old) clearTimeout(old);
      timers.current.set(
        t.id,
        setTimeout(() => dismiss(t.id), lifetimeMs(t)),
      );
    },
    [dismiss],
  );
  /** Keep a toast while the pointer or keyboard focus is on it. */
  const hold = useCallback((id: number) => {
    const timer = timers.current.get(id);
    if (timer) clearTimeout(timer);
    timers.current.delete(id);
  }, []);

  const push = useCallback(
    (tone: ToastItem['tone'], message: string, action?: ToastAction) => {
      const item: ToastItem = { id: next.current++, tone, message, action };
      setItems((xs) => [...xs.slice(-4), item]);
      arm(item);
    },
    [arm],
  );

  useEffect(() => {
    const all = timers.current;
    return () => {
      for (const timer of all.values()) clearTimeout(timer);
      all.clear();
    };
  }, []);

  const api = useMemo<ToastApi>(
    () => ({
      ok: (m, action) => push('ok', m, action),
      info: (m, action) => push('neutral', m, action),
      error: (e) => push('bad', errorMessage(e)),
    }),
    [push],
  );

  return (
    <ToastContext.Provider value={api}>
      {children}
      <div className="toasts" role="region" aria-label="Notifications">
        {items.map((t) => (
          <div
            key={t.id}
            className="toast"
            data-tone={t.tone}
            role={t.tone === 'bad' ? 'alert' : 'status'}
            onMouseEnter={() => hold(t.id)}
            onMouseLeave={() => arm(t)}
            onFocus={() => hold(t.id)}
            onBlur={() => arm(t)}
          >
            <span className="toast-msg">{t.message}</span>
            {t.action && (
              <button
                type="button"
                className="btn sm"
                onClick={() => {
                  const run = t.action?.onClick;
                  dismiss(t.id);
                  run?.();
                }}
              >
                {t.action.label}
              </button>
            )}
            <button type="button" className="btn ghost sm icon" onClick={() => dismiss(t.id)} aria-label="Dismiss">
              <Icon name="x" size={14} />
            </button>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

export function useToast(): ToastApi {
  const t = useContext(ToastContext);
  if (!t) throw new Error('useToast outside ToastProvider');
  return t;
}
