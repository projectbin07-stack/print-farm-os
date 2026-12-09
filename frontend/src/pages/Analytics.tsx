import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { API } from '../api/client';
import type { Analytics } from '../api/types';
import { Empty } from '../components/Empty';
import { Icon } from '../components/Icon';
import { Na } from '../components/Na';
import { ProgressBar } from '../components/ProgressBar';
import { Skeleton, SkeletonRows } from '../components/Skeleton';
import { Table } from '../components/Table';
import { formatDate, formatGrams, formatMoney, formatPct } from '../lib/format';
import { useApi } from '../lib/useApi';

const PERIODS = [7, 30, 90] as const;

function Tile({ label, value, sub }: { label: string; value: ReactNode; sub?: ReactNode }) {
  return (
    <div className="kpi">
      <span className="kpi-label">{label}</span>
      <span className="kpi-value">{value}</span>
      {sub && <span className="kpi-sub">{sub}</span>}
    </div>
  );
}

function useWidth(min = 320) {
  const ref = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(640);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver((e) => {
      const width = e[0]?.contentRect.width;
      if (width) setW(Math.max(min, Math.floor(width)));
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [min]);
  return [ref, w] as const;
}

/** Round an axis maximum up to 1, 2 or 5 × 10^n. */
function niceMax(v: number): number {
  if (v <= 0) return 1;
  const p = 10 ** Math.floor(Math.log10(v));
  for (const m of [1, 2, 5, 10]) if (v <= m * p) return m * p;
  return 10 * p;
}

type Day = Analytics['daily'][number];

function shortDate(iso: string) {
  const d = new Date(`${iso}T00:00:00`);
  return d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
}

/** Stacked daily bars: successful (bottom) and failed (top) prints. One y-axis: prints. */
function OutcomeChart({ daily }: { daily: Day[] }) {
  const [ref, width] = useWidth();
  const [hover, setHover] = useState<number | null>(null);
  const H = 180;
  const M = { l: 32, r: 8, t: 8, b: 22 };
  const plotW = width - M.l - M.r;
  const plotH = H - M.t - M.b;
  const max = niceMax(Math.max(1, ...daily.map((d) => d.success + d.failed)));
  const band = plotW / Math.max(1, daily.length);
  const barW = Math.max(2, Math.min(28, band - 2));
  const y = (v: number) => M.t + plotH - (v / max) * plotH;
  const ticks = [0, max / 2, max];
  const labelEvery = Math.ceil(daily.length / Math.max(2, Math.floor(plotW / 64)));

  return (
    <div className="chart" ref={ref} onMouseLeave={() => setHover(null)}>
      <svg width={width} height={H} role="img" aria-label="Finished prints per day, successful and failed">
        <g className="grid">
          {ticks.map((t) => (
            <line key={t} x1={M.l} x2={width - M.r} y1={y(t)} y2={y(t)} />
          ))}
        </g>
        {ticks.map((t) => (
          <text key={t} x={M.l - 6} y={y(t) + 4} textAnchor="end" className="tnum">
            {Number.isInteger(t) ? t : t.toFixed(1)}
          </text>
        ))}
        {daily.map((d, i) => {
          const x = M.l + i * band + (band - barW) / 2;
          const ys = y(d.success);
          const yf = y(d.success + d.failed);
          const gap = d.success > 0 && d.failed > 0 ? 2 : 0;
          return (
            <g key={d.date} onMouseEnter={() => setHover(i)}>
              <rect x={M.l + i * band} y={M.t} width={band} height={plotH} fill={hover === i ? 'var(--surface-3)' : 'transparent'} />
              {d.success > 0 && <rect x={x} y={ys} width={barW} height={M.t + plotH - ys} rx={Math.min(3, barW / 3)} fill="var(--chart-success)" />}
              {d.failed > 0 && <rect x={x} y={yf} width={barW} height={Math.max(1, ys - yf - gap)} rx={Math.min(3, barW / 3)} fill="var(--chart-failed)" />}
              {i % labelEvery === 0 && (
                <text x={M.l + i * band + band / 2} y={H - 6} textAnchor="middle">
                  {shortDate(d.date)}
                </text>
              )}
            </g>
          );
        })}
        <line x1={M.l} x2={width - M.r} y1={M.t + plotH} y2={M.t + plotH} stroke="var(--border-strong)" />
      </svg>
      {hover != null && daily[hover] && (
        <div className="tooltip" style={{ left: Math.min(M.l + hover * band + band, width - 200), top: 10 }} role="tooltip">
          <strong>{formatDate(`${daily[hover].date}T00:00:00`)}</strong>
          <dl>
            <dt>Successful</dt>
            <dd>{daily[hover].success}</dd>
            <dt>Failed</dt>
            <dd>{daily[hover].failed}</dd>
            <dt>Print hours</dt>
            <dd>{daily[hover].hours.toFixed(1)} h</dd>
          </dl>
        </div>
      )}
    </div>
  );
}

/** Print hours per day as a line; its own chart (no second y-axis on the bars). */
function HoursChart({ daily }: { daily: Day[] }) {
  const [ref, width] = useWidth();
  const [hover, setHover] = useState<number | null>(null);
  const H = 150;
  const M = { l: 32, r: 8, t: 8, b: 22 };
  const plotW = width - M.l - M.r;
  const plotH = H - M.t - M.b;
  const max = niceMax(Math.max(1, ...daily.map((d) => d.hours)));
  const step = daily.length > 1 ? plotW / (daily.length - 1) : 0;
  const x = (i: number) => M.l + (daily.length > 1 ? i * step : plotW / 2);
  const y = (v: number) => M.t + plotH - (v / max) * plotH;
  const path = daily.map((d, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(d.hours).toFixed(1)}`).join(' ');
  const labelEvery = Math.ceil(daily.length / Math.max(2, Math.floor(plotW / 64)));

  function onMove(e: React.MouseEvent<SVGSVGElement>) {
    const box = e.currentTarget.getBoundingClientRect();
    const px = e.clientX - box.left;
    const i = daily.length > 1 ? Math.round((px - M.l) / step) : 0;
    setHover(Math.max(0, Math.min(daily.length - 1, i)));
  }

  return (
    <div className="chart" ref={ref}>
      <svg width={width} height={H} role="img" aria-label="Print hours per day" onMouseMove={onMove} onMouseLeave={() => setHover(null)}>
        <g className="grid">
          {[0, max / 2, max].map((t) => (
            <line key={t} x1={M.l} x2={width - M.r} y1={y(t)} y2={y(t)} />
          ))}
        </g>
        {[0, max / 2, max].map((t) => (
          <text key={t} x={M.l - 6} y={y(t) + 4} textAnchor="end" className="tnum">
            {Number.isInteger(t) ? t : t.toFixed(1)}
          </text>
        ))}
        <path d={path} fill="none" stroke="var(--chart-line)" strokeWidth={2} strokeLinejoin="round" />
        {daily.map((d, i) =>
          i % labelEvery === 0 ? (
            <text key={d.date} x={x(i)} y={H - 6} textAnchor="middle">
              {shortDate(d.date)}
            </text>
          ) : null,
        )}
        {hover != null && daily[hover] && (
          <g>
            <line x1={x(hover)} x2={x(hover)} y1={M.t} y2={M.t + plotH} stroke="var(--border-strong)" />
            <circle cx={x(hover)} cy={y(daily[hover].hours)} r={4} fill="var(--chart-line)" stroke="var(--surface)" strokeWidth={2} />
          </g>
        )}
        <line x1={M.l} x2={width - M.r} y1={M.t + plotH} y2={M.t + plotH} stroke="var(--border-strong)" />
      </svg>
      {hover != null && daily[hover] && (
        <div className="tooltip" style={{ left: Math.min(x(hover) + 12, width - 200), top: 10, minWidth: 140 }} role="tooltip">
          <strong>{formatDate(`${daily[hover].date}T00:00:00`)}</strong>
          <dl>
            <dt>Print hours</dt>
            <dd>{daily[hover].hours.toFixed(2)} h</dd>
          </dl>
        </div>
      )}
    </div>
  );
}

export function AnalyticsPage() {
  const [days, setDays] = useState<number>(30);
  const q = useApi<Analytics>(`/analytics?days=${days}`);
  const a = q.data;
  const t = a?.totals;
  const matMax = Math.max(1, ...(a?.material_g ?? []).map((m) => m.grams));
  const reasonMax = Math.max(1, ...(a?.failure_reasons ?? []).map((r) => r.count));

  return (
    <div className="page">
      <div className="page-head">
        <h1>Analytics</h1>
        <div className="segmented" role="group" aria-label="Period">
          {PERIODS.map((p) => (
            <button key={p} type="button" aria-pressed={days === p} onClick={() => setDays(p)}>
              {p} days
            </button>
          ))}
        </div>
        <a className="btn" href={`${API}/reports/runs.csv?days=${days}`} download>
          <Icon name="download" size={14} /> Runs CSV
        </a>
        <a className="btn" href={`${API}/reports/summary.html?days=${days}`} target="_blank" rel="noreferrer">
          <Icon name="external" size={14} /> Summary report
        </a>
        {a && <span className="sub small">{formatDate(a.from)} to {formatDate(a.to)} · figures come from recorded print runs</span>}
      </div>

      {q.error && <div className="notice" data-tone="bad">{q.error}</div>}
      {t && t.simulated_runs > 0 && (
        <div className="notice" data-tone="warn">
          <Icon name="alert" size={14} />
          <span>
            {t.simulated_runs} of the runs in this period came from the development simulator, not from real printers.
          </span>
        </div>
      )}

      <section className="kpis" aria-label="Totals">
        {!a ? (
          Array.from({ length: 6 }, (_, i) => (
            <div className="kpi" key={i}>
              <Skeleton width="60%" />
              <Skeleton width="40%" height={22} />
            </div>
          ))
        ) : (
          <>
            <Tile label="Print hours" value={t!.print_hours.toFixed(1)} sub={`${t!.runs_finished} finished prints`} />
            <Tile label="Success rate" value={t!.success_rate != null ? formatPct(t!.success_rate, 1) : <Na reason="no finished prints in this period" />} sub={`${t!.success} ok · ${t!.failed} failed`} />
            <Tile label="Fleet utilisation" value={t!.fleet_utilisation != null ? formatPct(t!.fleet_utilisation, 1) : <Na reason="no enabled printers" />} sub="printing time / available time" />
            <Tile label="Filament" value={`${(t!.filament_g / 1000).toFixed(2)} kg`} sub={
              t!.runs_without_filament > 0
                ? `${t!.runs_without_filament} finished run${t!.runs_without_filament === 1 ? "" : "s"} without a recorded weight not included`
                : "all finished runs have a recorded weight"
            } />
            <Tile label="Jobs done" value={t!.jobs_done} sub="all time" />
            <Tile
              label="Cost"
              value={formatMoney(a.cost.total, a.currency)}
              sub={
                a.electricity_costed ? (
                  `material ${a.cost.material.toFixed(2)} · power ${a.cost.electricity.toFixed(2)} · machine ${a.cost.machine.toFixed(2)}`
                ) : (
                  <>
                    Electricity not costed: <Link to="/settings">set measured watts</Link>
                  </>
                )
              }
            />
          </>
        )}
      </section>

      <div className="grid-2">
        <section className="card" aria-label="Prints per day">
          <div className="card-head">
            <h3>Finished prints per day</h3>
            <div className="legend">
              <span className="legend-item"><span className="legend-key" style={{ background: 'var(--chart-success)' }} />Successful</span>
              <span className="legend-item"><span className="legend-key" style={{ background: 'var(--chart-failed)' }} />Failed</span>
            </div>
          </div>
          <div className="card-body">{a ? <OutcomeChart daily={a.daily} /> : <Skeleton height={180} />}</div>
        </section>
        <section className="card" aria-label="Print hours per day">
          <div className="card-head">
            <h3>Print hours per day</h3>
            <span className="small faint">all printers</span>
          </div>
          <div className="card-body">{a ? <HoursChart daily={a.daily} /> : <Skeleton height={150} />}</div>
        </section>
      </div>

      <section className="card" aria-label="Per printer">
        <div className="card-head">
          <h3>Per printer</h3>
        </div>
        {!a ? (
          <SkeletonRows rows={4} cols={7} />
        ) : a.per_printer.length === 0 ? (
          <Empty compact title="No printers">Add printers to see their figures.</Empty>
        ) : (
          <Table label="Per printer" minWidth={760}>
            <thead>
              <tr>
                <th>Printer</th>
                <th className="num">Hours</th>
                <th style={{ width: 200 }}>Utilisation</th>
                <th className="num">Prints</th>
                <th className="num">OK</th>
                <th className="num">Failed</th>
                <th className="num">Cancelled</th>
                <th className="num">Success rate</th>
                <th className="num">Filament</th>
              </tr>
            </thead>
            <tbody>
              {a.per_printer.map((p) => (
                <tr key={p.printer_id}>
                  <td className="cell-title"><Link to={`/printers/${p.printer_id}`}>{p.name}</Link></td>
                  <td className="num">{p.hours.toFixed(1)}</td>
                  <td>
                    <div className="progress-row">
                      <ProgressBar value={p.utilisation} tone="info" label={`${p.name} utilisation`} />
                      <span className="tnum small" style={{ minWidth: 44, textAlign: 'right' }}>{formatPct(p.utilisation, 1)}</span>
                    </div>
                  </td>
                  <td className="num">{p.runs}</td>
                  <td className="num">{p.success}</td>
                  <td className="num">{p.failed}</td>
                  <td className="num">{p.cancelled}</td>
                  <td className="num">{p.success_rate != null ? formatPct(p.success_rate, 1) : <Na reason="no finished prints" />}</td>
                  <td className="num">{formatGrams(p.filament_g)}</td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </section>

      <div className="grid-2">
        <section className="card" aria-label="Failure reasons">
          <div className="card-head">
            <h3>Failure reasons</h3>
            <Link to="/maintenance" className="small">Edit in failure log</Link>
          </div>
          <div className="card-body">
            {!a ? (
              <Skeleton height={80} />
            ) : a.failure_reasons.length === 0 ? (
              <div className="small faint">No failed prints in this period.</div>
            ) : (
              a.failure_reasons.map((r) => (
                <div key={r.reason} className="hbar" style={{ gridTemplateColumns: 'minmax(0,1.2fr) minmax(0,1fr) 40px' }}>
                  <span className="ellipsis" title={r.reason}>{r.reason}</span>
                  <ProgressBar value={r.count / reasonMax} tone="bad" label={`${r.reason}: ${r.count}`} />
                  <span className="num tnum">{r.count}</span>
                </div>
              ))
            )}
          </div>
        </section>
        <section className="card" aria-label="Material use">
          <div className="card-head">
            <h3>Material use</h3>
          </div>
          <div className="card-body">
            {!a ? (
              <Skeleton height={80} />
            ) : a.material_g.length === 0 ? (
              <div className="small faint">No filament recorded in this period. Filament comes from the job’s sliced file or a manual entry.</div>
            ) : (
              a.material_g.map((m) => (
                <div key={m.material} className="hbar">
                  <span>{m.material}</span>
                  <ProgressBar value={m.grams / matMax} tone="neutral" label={`${m.material}: ${m.grams} g`} />
                  <span className="num tnum">{formatGrams(m.grams)}</span>
                </div>
              ))
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
