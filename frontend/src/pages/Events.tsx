import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { api, errorMessage } from '../api/client';
import type { EventsPage as Page, FarmEvent } from '../api/types';
import { Button } from '../components/Button';
import { Empty } from '../components/Empty';
import { EventList } from '../components/EventList';
import { SkeletonRows } from '../components/Skeleton';
import { useToast } from '../components/Toast';
import { liveStore, useLive } from '../live/store';
import { printerNameMap, usePrinters } from '../lib/usePrinters';

const PAGE = 50;

export function EventsPage() {
  const [params, setParams] = useSearchParams();
  const toast = useToast();
  const live = useLive();
  const { printers } = usePrinters();
  const names = printerNameMap(printers);
  const level = params.get('level') ?? '';
  const kind = params.get('kind') ?? '';
  const printer = params.get('printer') ?? '';
  const unack = params.get('unacknowledged') === '1';
  const [kindInput, setKindInput] = useState(kind);
  const [events, setEvents] = useState<FarmEvent[] | null>(null);
  const [more, setMore] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [acking, setAcking] = useState(false);
  const lastSeq = useRef(live.eventSeq);

  const query = useCallback(
    (before?: number) => {
      const q = new URLSearchParams({ limit: String(PAGE) });
      if (level) q.set('level', level);
      if (kind) q.set('kind', kind);
      if (printer) q.set('printer_id', printer);
      if (unack) q.set('unacknowledged', 'true');
      if (before) q.set('before_id', String(before));
      return `/events?${q}`;
    },
    [level, kind, printer, unack],
  );

  const load = useCallback(async () => {
    try {
      const page = await api.get<Page>(query());
      setEvents(page.events);
      setMore(page.events.length === PAGE);
      setError(null);
      liveStore.dispatch({ type: 'unacknowledged', count: page.unacknowledged });
    } catch (e) {
      setError(errorMessage(e));
    }
  }, [query]);

  useEffect(() => {
    setEvents(null);
    setSelected(new Set());
    void load();
  }, [load]);

  // New events arrive on the live stream: refetch the first page (respects filters).
  useEffect(() => {
    if (live.eventSeq === lastSeq.current) return;
    lastSeq.current = live.eventSeq;
    const t = setTimeout(async () => {
      try {
        const page = await api.get<Page>(query());
        setEvents((prev) => {
          if (!prev) return page.events;
          const ids = new Set(prev.map((e) => e.id));
          const fresh = page.events.filter((e) => !ids.has(e.id));
          return [...fresh, ...prev];
        });
      } catch {
        /* keep the list */
      }
    }, 300);
    return () => clearTimeout(t);
  }, [live.eventSeq, query]);

  async function loadMore() {
    if (!events?.length) return;
    setLoadingMore(true);
    try {
      const page = await api.get<Page>(query(events[events.length - 1].id));
      setEvents([...events, ...page.events]);
      setMore(page.events.length === PAGE);
    } catch (e) {
      toast.error(e);
    } finally {
      setLoadingMore(false);
    }
  }

  async function ack(ids: number[] | null) {
    setAcking(true);
    try {
      const r = await api.post<{ acknowledged: number }>('/events/acknowledge', { ids });
      toast.ok(`${r.acknowledged} event${r.acknowledged === 1 ? '' : 's'} acknowledged.`);
      setSelected(new Set());
      await load();
      await liveStore.refreshUnacknowledged();
    } catch (e) {
      toast.error(e);
    } finally {
      setAcking(false);
    }
  }

  function setParam(key: string, value: string) {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
  }

  const unackedVisible = useMemo(() => (events ?? []).filter((e) => !e.acknowledged), [events]);

  return (
    <div className="page">
      <div className="page-head">
        <h1>Events</h1>
        <span className="small muted tnum">{live.unacknowledged ?? '—'} unacknowledged</span>
        <Button onClick={() => ack([...selected])} disabled={selected.size === 0} busy={acking && selected.size > 0}>
          Acknowledge selected ({selected.size})
        </Button>
        <Button variant="primary" onClick={() => ack(null)} disabled={!live.unacknowledged} busy={acking && selected.size === 0}>
          Acknowledge all
        </Button>
      </div>
      <div className="card">
        <div className="card-body toolbar">
          <select className="select sm" aria-label="Level" value={level} onChange={(e) => setParam('level', e.target.value)}>
            <option value="">All levels</option>
            <option value="info">Info</option>
            <option value="warning">Warning</option>
            <option value="error">Error</option>
          </select>
          <form
            className="row tight"
            onSubmit={(e) => {
              e.preventDefault();
              setParam('kind', kindInput.trim());
            }}
          >
            <input className="input sm mono" aria-label="Kind prefix" placeholder="kind prefix, e.g. print." value={kindInput} onChange={(e) => setKindInput(e.target.value)} style={{ width: 200 }} />
            <Button size="sm" type="submit">Filter</Button>
          </form>
          <select className="select sm" aria-label="Printer" value={printer} onChange={(e) => setParam('printer', e.target.value)}>
            <option value="">All printers</option>
            {printers?.map((p) => (
              <option key={p.id} value={p.id}>{p.name}</option>
            ))}
          </select>
          <label className="check small">
            <input type="checkbox" checked={unack} onChange={(e) => setParam('unacknowledged', e.target.checked ? '1' : '')} /> Unacknowledged only
          </label>
          <span className="spacer" />
          {unackedVisible.length > 0 && (
            <Button size="sm" variant="ghost" onClick={() => setSelected(new Set(unackedVisible.map((e) => e.id)))}>
              Select all unacknowledged shown
            </Button>
          )}
        </div>
        {error && <div className="notice" data-tone="bad">{error}</div>}
        {events === null ? (
          <SkeletonRows rows={8} cols={1} />
        ) : events.length === 0 ? (
          <Empty compact title="No events match">{unack ? 'Everything is acknowledged.' : 'Try clearing the filters.'}</Empty>
        ) : (
          <>
            <EventList
              events={events}
              printerNames={names}
              selectable
              selected={selected}
              onToggle={(id) =>
                setSelected((s) => {
                  const n = new Set(s);
                  if (n.has(id)) n.delete(id);
                  else n.add(id);
                  return n;
                })
              }
            />
            <div className="row" style={{ justifyContent: 'center', padding: 12, borderTop: '1px solid var(--border)' }}>
              {more ? (
                <Button onClick={loadMore} busy={loadingMore}>Load more</Button>
              ) : (
                <span className="small faint">End of the event log</span>
              )}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
