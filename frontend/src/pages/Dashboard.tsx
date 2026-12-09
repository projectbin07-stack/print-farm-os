import { useEffect, useMemo } from 'react';
import { Link } from 'react-router-dom';
import type { Analytics, EventsPage, FarmEvent, Job } from '../api/types';
import { Empty } from '../components/Empty';
import { EventList } from '../components/EventList';
import { Icon } from '../components/Icon';
import { Na } from '../components/Na';
import { PrinterCard } from '../components/PrinterCard';
import { Skeleton, SkeletonCards } from '../components/Skeleton';
import { useLive } from '../live/store';
import { useApi } from '../lib/useApi';
import { printerNameMap, usePrinters } from '../lib/usePrinters';
import { isIdle, isPrinting, needsAttention } from '../lib/status';

function Kpi({ label, value, sub, tone }: { label: string; value: React.ReactNode; sub?: React.ReactNode; tone?: string }) {
  return (
    <div className="kpi" data-tone={tone}>
      <span className="kpi-label">
        {tone && <span className="kpi-dot" data-tone={tone} aria-hidden="true" />}
        {label}
      </span>
      <span className="kpi-value">{value}</span>
      {sub && <span className="kpi-sub">{sub}</span>}
    </div>
  );
}

export function DashboardPage() {
  const live = useLive();
  const { printers, error, reload } = usePrinters();
  const jobs = useApi<Job[]>('/jobs');
  const day = useApi<Analytics>('/analytics?days=1');
  const recent = useApi<EventsPage>('/events?limit=25');

  // Refresh counts when something happens (a print finishes, a job is created...).
  const { reload: reloadJobs } = jobs;
  const { reload: reloadDay } = day;
  useEffect(() => {
    if (live.eventSeq === 0) return;
    const t = setTimeout(() => {
      void reloadJobs();
      void reloadDay();
    }, 500);
    return () => clearTimeout(t);
  }, [live.eventSeq, reloadJobs, reloadDay]);

  const events = useMemo(() => {
    const seen = new Set<number>();
    const out: FarmEvent[] = [];
    for (const e of [...live.events, ...(recent.data?.events ?? [])]) {
      if (seen.has(e.id)) continue;
      seen.add(e.id);
      out.push(e);
    }
    return out.sort((a, b) => b.id - a.id).slice(0, 25);
  }, [live.events, recent.data]);

  const counts = useMemo(() => {
    const list = printers ?? [];
    return {
      printing: list.filter((p) => isPrinting(p.status)).length,
      idle: list.filter((p) => isIdle(p.status)).length,
      attention: list.filter((p) => needsAttention(p.status)).length,
    };
  }, [printers]);

  const plates = jobs.data
    ?.filter((j) => j.status === 'queued' || j.status === 'printing')
    .reduce((n, j) => n + Math.max(0, j.copies - j.copies_done), 0);

  const names = printerNameMap(printers);
  const loading = printers === undefined && !error;

  return (
    <div className="page">
      <h1 className="sr-only">Dashboard</h1>
      <section className="kpis" aria-label="Farm summary">
        <Kpi label="Printing" tone="info" value={loading ? <Skeleton width={30} height={22} /> : counts.printing} />
        <Kpi label="Idle" tone="neutral" value={loading ? <Skeleton width={30} height={22} /> : counts.idle} />
        <Kpi
          label="Needs attention"
          tone={counts.attention > 0 ? 'warn' : 'neutral'}
          value={loading ? <Skeleton width={30} height={22} /> : counts.attention}
          sub="offline, paused, failed, plate on bed or error"
        />
        <Kpi label="Plates to print" value={plates ?? <Skeleton width={30} height={22} />} sub={<Link to="/queue">open queue</Link>} />
        <Kpi
          label="Finished (24 h)"
          tone="ok"
          value={day.data ? day.data.totals.success : day.error ? <Na reason={day.error} /> : <Skeleton width={30} height={22} />}
        />
        <Kpi
          label="Failed (24 h)"
          tone={day.data && day.data.totals.failed > 0 ? 'bad' : 'neutral'}
          value={day.data ? day.data.totals.failed : day.error ? <Na reason={day.error} /> : <Skeleton width={30} height={22} />}
        />
      </section>

      <div className="layout-side">
        <section aria-label="Printers">
          {error && <div className="notice" data-tone="bad">Could not load printers: {error}</div>}
          {loading ? (
            <SkeletonCards />
          ) : printers && printers.length === 0 ? (
            <div className="card">
              <Empty
                icon={<Icon name="printer" size={28} />}
                title="No printers yet"
                action={
                  <Link className="btn primary" to="/printers?add=1">
                    <Icon name="plus" size={14} /> Add a printer
                  </Link>
                }
              >
                Add one or discover printers on your network from the Printers page.
              </Empty>
            </div>
          ) : (
            <div className="printer-grid">
              {printers?.map((p) => <PrinterCard key={p.id} printer={p} onChanged={reload} />)}
            </div>
          )}
        </section>

        <aside className="card" aria-label="Recent events">
          <div className="card-head">
            <h3>Recent events</h3>
            <Link to="/events" className="small">
              All events
            </Link>
          </div>
          <div className="card-body flush" style={{ maxHeight: 640, overflowY: 'auto' }}>
            {recent.data === undefined && !recent.error ? (
              <div className="stack" style={{ padding: 16 }}>
                {Array.from({ length: 6 }, (_, i) => (
                  <Skeleton key={i} height={28} />
                ))}
              </div>
            ) : events.length === 0 ? (
              <Empty compact title="No events yet">Printer activity, finished prints and alerts appear here.</Empty>
            ) : (
              <EventList events={events} printerNames={names} />
            )}
          </div>
        </aside>
      </div>
    </div>
  );
}
