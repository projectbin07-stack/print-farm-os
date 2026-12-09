import { createContext, useCallback, useContext, useMemo, useRef, useState, type ReactNode } from 'react';
import { errorMessage } from '../api/client';
import { Icon } from './Icon';

interface ToastItem {
  id: number;
  tone: 'ok' | 'bad' | 'neutral';
  message: string;
}

interface ToastApi {
  ok(message: string): void;
  error(err: unknown): void;
  info(message: string): void;
}

const ToastContext = createContext<ToastApi | null>(null);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const next = useRef(1);

  const dismiss = useCallback((id: number) => setItems((xs) => xs.filter((t) => t.id !== id)), []);
  const push = useCallback(
    (tone: ToastItem['tone'], message: string) => {
      const id = next.current++;
      setItems((xs) => [...xs.slice(-4), { id, tone, message }]);
      setTimeout(() => dismiss(id), tone === 'bad' ? 9000 : 4000);
    },
    [dismiss],
  );

  const api = useMemo<ToastApi>(
    () => ({
      ok: (m) => push('ok', m),
      info: (m) => push('neutral', m),
      error: (e) => push('bad', errorMessage(e)),
    }),
    [push],
  );

  return (
    <ToastContext.Provider value={api}>
      {children}
      <div className="toasts" role="region" aria-label="Notifications">
        {items.map((t) => (
          <div key={t.id} className="toast" data-tone={t.tone} role={t.tone === 'bad' ? 'alert' : 'status'}>
            <span className="toast-msg">{t.message}</span>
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
