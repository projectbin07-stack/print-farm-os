import { useCallback, useEffect, useRef, useState } from 'react';
import { api, errorMessage } from '../api/client';

export interface ApiState<T> {
  data: T | undefined;
  error: string | null;
  loading: boolean;
  /** Refetch; resolves when done. Keeps showing the old data meanwhile (no flashing). */
  reload: () => Promise<void>;
  setData: (fn: (prev: T | undefined) => T | undefined) => void;
}

/** GET a path; pass null to skip. Refetches when the path changes. */
export function useApi<T>(path: string | null): ApiState<T> {
  const [data, setDataState] = useState<T | undefined>(undefined);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState<boolean>(path != null);
  const seq = useRef(0);

  const load = useCallback(async () => {
    if (path == null) return;
    const mine = ++seq.current;
    setLoading(true);
    try {
      const d = await api.get<T>(path);
      if (mine === seq.current) {
        setDataState(d);
        setError(null);
      }
    } catch (e) {
      if (mine === seq.current) setError(errorMessage(e));
    } finally {
      if (mine === seq.current) setLoading(false);
    }
  }, [path]);

  useEffect(() => {
    void load();
  }, [load]);

  const setData = useCallback((fn: (prev: T | undefined) => T | undefined) => setDataState(fn), []);
  return { data, error, loading, reload: load, setData };
}

/** Module-level cache for data that does not change while the app runs (the registry). */
const cache = new Map<string, Promise<unknown>>();
export function useStatic<T>(path: string): T | undefined {
  const [data, setData] = useState<T | undefined>(undefined);
  useEffect(() => {
    let alive = true;
    let p = cache.get(path) as Promise<T> | undefined;
    if (!p) {
      p = api.get<T>(path);
      cache.set(path, p);
      p.catch(() => cache.delete(path));
    }
    p.then((d) => alive && setData(d)).catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [path]);
  return data;
}
