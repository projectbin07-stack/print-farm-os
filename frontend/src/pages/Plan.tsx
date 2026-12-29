import { useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../api/client';
import type { Plan } from '../api/types';
import { Button } from '../components/Button';
import { Empty } from '../components/Empty';
import { Field } from '../components/Field';
import { Gantt } from '../components/Gantt';
import { Icon } from '../components/Icon';
import { Skeleton } from '../components/Skeleton';
import { Table } from '../components/Table';
import { useToast } from '../components/Toast';
import { deliverySummary, deliveryVerdict, deliveryWork } from '../lib/deliveries';
import { formatDateTime, formatDuration, formatPct } from '../lib/format';
import { usePrinters } from '../lib/usePrinters';
import { SEND_FROM_STUDIO } from './Queue';

function Metric({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="kpi">
      <span className="kpi-label">{label}</span>
      <span className="kpi-value">{value}</span>
      {sub && <span className="kpi-sub">{sub}</span>}
    </div>
  );
}

export function PlanPage() {
  const toast = useToast();
  const { printers } = usePrinters();
  const [strategy, setStrategy] = useState<'fill' | 'edd'>('fill');
  const [iterations, setIterations] = useState('300');
  const [plan, setPlan] = useState<Plan | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function run() {
    setBusy(true);
    setError(null);
    try {
      const p = await api.post<Plan>('/plan', { strategy, iterations: Math.max(0, Math.min(20000, Number(iterations) || 0)) });
      setPlan(p);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      toast.error(e);
    } finally {
      setBusy(false);
    }
  }

  const now = plan ? Date.parse(plan.generated_at) : Date.now();
  const deliveries = plan?.deliveries ?? [];
  const rows =
    printers?.map((p) => ({
      id: p.id,
      name: p.name,
      note: !p.enabled ? 'disabled' : p.status && p.status.link !== 'online' && p.connection_kind !== 'manual' ? p.status.link.replace('_', ' ') : undefined,
    })) ?? [];
  // Include any printer in the plan the list does not know yet.
  for (const a of plan?.assignments ?? []) {
    if (!rows.some((r) => r.id === a.printer_id)) rows.push({ id: a.printer_id, name: a.printer, note: undefined });
  }

  return (
    <div className="page">
      <div className="page-head">
        <h1>Plan</h1>
        <span className="sub">
          Schedules queued plates across the fleet with printfarm-planner, from live printer state and loaded AMS spools.
        </span>
      </div>
      <div className="card">
        <div className="card-body">
          <div className="toolbar" style={{ alignItems: 'flex-end' }}>
            <Field label="Strategy">
              {(p) => (
                <select {...p} className="select" value={strategy} onChange={(e) => setStrategy(e.target.value as 'fill' | 'edd')} style={{ width: 230 }}>
                  <option value="fill">Fill: keep printers busy</option>
                  <option value="edd">EDD: earliest due date first</option>
                </select>
              )}
            </Field>
            <Field label="Search iterations">
              {(p) => <input {...p} className="input tnum" type="number" min={0} max={20000} value={iterations} onChange={(e) => setIterations(e.target.value)} style={{ width: 120 }} />}
            </Field>
            <Button variant="primary" onClick={run} busy={busy}>
              <Icon name="plan" size={14} /> Plan now
            </Button>
            <span className="spacer" />
            {plan && (
              <span className="small faint">
                {plan.planner} · {plan.strategy} · generated {formatDateTime(plan.generated_at)}
              </span>
            )}
          </div>
        </div>
      </div>
      <div className="notice" data-tone="info">
        <Icon name="info" size={14} />
        <span>
          The plan is a recommendation. {SEND_FROM_STUDIO}
        </span>
      </div>
      {error && <div className="notice" data-tone="bad">{error}</div>}

      {!plan && !busy && (
        <div className="card">
          <Empty icon={<Icon name="plan" size={28} />} title="No plan yet" action={<Button variant="primary" onClick={run}>Plan now</Button>}>
            Plan the <Link to="/queue">queued jobs</Link> onto your printers. Plans are computed on demand and not stored.
          </Empty>
        </div>
      )}
      {busy && !plan && (
        <div className="card card-body stack">
          <Skeleton height={20} width="30%" />
          {Array.from({ length: 4 }, (_, i) => (
            <Skeleton key={i} height={26} />
          ))}
        </div>
      )}

      {plan && (
        <>
          <section className="kpis" aria-label="Plan metrics">
            <Metric label="Makespan" value={formatDuration(plan.metrics.makespan_min) ?? '—'} sub="until the last plate ends" />
            <Metric label="Plates" value={String(plan.metrics.plates)} />
            <Metric label="Print time" value={formatDuration(plan.metrics.print_min) ?? '—'} />
            <Metric label="Fleet utilisation" value={formatPct(plan.metrics.fleet_utilisation) ?? '—'} sub="over the makespan" />
            <Metric label="Material changes" value={String(plan.metrics.material_changes)} />
            <Metric label="Operator tasks" value={String(plan.metrics.operator_tasks)} />
            <Metric label="Waiting off-hours" value={formatDuration(plan.metrics.wait_off_hours_min) ?? '—'} sub="plates waiting for an operator" />
          </section>

          <section className="card" aria-label="Schedule">
            <div className="card-head">
              <h3>Schedule</h3>
              <div className="legend">
                <span className="legend-item">
                  <span className="legend-key" style={{ backgroundImage: 'repeating-linear-gradient(45deg, var(--surface-3) 0 3px, var(--border-strong) 3px 5px)' }} />
                  Current print
                </span>
                <span className="legend-item">
                  <span className="legend-key" style={{ background: 'var(--border-strong)', height: 6 }} />
                  Plate change
                </span>
                <span className="legend-item">
                  <span className="legend-key" style={{ background: 'var(--warn-strong)', height: 6 }} />
                  Material change
                </span>
                <span className="legend-item">Bars use the job’s filament colour</span>
              </div>
            </div>
            <div className="card-body">
              {plan.assignments.length === 0 && Object.keys(plan.busy_until).length === 0 ? (
                <Empty compact title="Nothing scheduled">No queued plate could be placed. See the reasons below.</Empty>
              ) : (
                <Gantt plan={plan} rows={rows} now={now} />
              )}
            </div>
          </section>

          {deliveries.length > 0 && (
            <section className="card" aria-label="Deliveries">
              <div className="card-head">
                <h3>Deliveries</h3>
                <span className="small faint">{deliverySummary(deliveries)}</span>
              </div>
              <Table label="Deliveries" minWidth={760}>
                <thead>
                  <tr>
                    <th>Order or job</th>
                    <th>Due</th>
                    <th>Last plate ends</th>
                    <th>Against the due date</th>
                  </tr>
                </thead>
                <tbody>
                  {deliveries.map((d) => {
                    const verdict = deliveryVerdict(d);
                    return (
                      <tr key={`${d.kind}-${d.id}`}>
                        <td>
                          <div className="cell-title">{d.kind === 'order' ? <Link to={`/orders/${d.id}`}>{d.name}</Link> : d.name}</div>
                          <div className="cell-sub">{[d.customer, deliveryWork(d)].filter(Boolean).join(' · ') || (d.kind === 'job' ? 'job' : '')}</div>
                        </td>
                        <td className="small nowrap">{formatDateTime(d.due_at) ?? <span className="faint">none</span>}</td>
                        <td className="small nowrap">{formatDateTime(d.finish) ?? <span className="faint">not known</span>}</td>
                        <td>
                          <span className="tag" data-tone={verdict.tone}>{verdict.text}</span>
                          {d.problems.map((p) => (
                            <div key={p} className="cell-sub">{p}</div>
                          ))}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </Table>
              <div className="card-body xs faint">
                From this plan: when the last plate of each accepted order ends, not when it is packed or shipped. A forecast is given only when every plate still to print is planned or printing.
              </div>
            </section>
          )}

          <div className="grid-2">
            <section className="card" aria-label="Unscheduled jobs">
              <div className="card-head">
                <h3>Unscheduled</h3>
                <span className="small faint">{plan.unscheduled.length + plan.skipped.length}</span>
              </div>
              <div className="card-body stack">
                {plan.unscheduled.length === 0 && plan.skipped.length === 0 && <div className="faint small">Every queued plate was scheduled.</div>}
                {plan.unscheduled.map((u, i) => (
                  <div key={`u-${i}`}>
                    <div className="cell-title">{u.job}</div>
                    <ul className="small muted" style={{ margin: '4px 0 0', paddingLeft: 18 }}>
                      {Object.entries(u.reasons).map(([printer, reasons]) => (
                        <li key={printer}>
                          <strong>{printer}</strong>: {reasons.join('; ')}
                        </li>
                      ))}
                    </ul>
                  </div>
                ))}
                {plan.skipped.map((s) => (
                  <div key={`s-${s.job_id}`}>
                    <div className="row tight">
                      <span className="cell-title">{s.name}</span>
                      <span className="tag" data-tone="warn">skipped</span>
                    </div>
                    <div className="small muted">{s.reason}</div>
                  </div>
                ))}
              </div>
            </section>
            <section className="card" aria-label="Planner notes">
              <div className="card-head">
                <h3>Notes</h3>
              </div>
              <div className="card-body">
                {plan.notes.length === 0 ? (
                  <div className="faint small">No assumptions were needed.</div>
                ) : (
                  <ul className="small" style={{ margin: 0, paddingLeft: 18 }}>
                    {plan.notes.map((n, i) => (
                      <li key={i}>{n}</li>
                    ))}
                  </ul>
                )}
                <div className="small faint" style={{ marginTop: 12 }}>
                  Objective {plan.objective.before_search.toFixed(1)} → {plan.objective.total.toFixed(1)} after search (lower is better).
                  {plan.search?.stopped_by === 'time' && (
                    <>
                      {' '}
                      The search stopped at its time limit after {plan.search.iterations} of {plan.search.requested} iterations; this is the best plan it had found.
                    </>
                  )}
                </div>
              </div>
            </section>
          </div>
        </>
      )}
    </div>
  );
}
