import { useEffect, useMemo, useRef, useState } from 'react';
import type { Plan, PlanAssignment } from '../api/types';
import { barColor, parseSpool, textOn } from '../lib/color';
import { formatClock, formatDateTime, formatDuration } from '../lib/format';
import { planDomain, timeScale } from '../lib/gantt';
import { Swatch } from './Swatch';

const LABEL_W = 132;
const AXIS_H = 30;
const ROW_H = 38;
const BAR_H = 22;

interface Row {
  id: number;
  name: string;
  note?: string;
}

interface Hover {
  a: PlanAssignment;
  x: number;
  y: number;
}

function truncate(text: string, px: number): string | null {
  const max = Math.floor((px - 10) / 6.4);
  if (max < 3) return null;
  return text.length <= max ? text : `${text.slice(0, max - 1)}…`;
}

export function Gantt({ plan, rows, now }: { plan: Plan; rows: Row[]; now: number }) {
  const wrap = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(960);
  const [hover, setHover] = useState<Hover | null>(null);

  useEffect(() => {
    const el = wrap.current;
    if (!el) return;
    const ro = new ResizeObserver((entries) => {
      const w = entries[0]?.contentRect.width;
      if (w) setWidth(Math.max(720, Math.floor(w)));
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const ends = useMemo(
    () => [
      ...plan.assignments.map((a) => Date.parse(a.end)),
      ...Object.values(plan.busy_until).map((t) => Date.parse(t)),
    ],
    [plan],
  );
  const [t0, t1] = planDomain(now, ends);
  const scale = timeScale(t0, t1, LABEL_W, width - 8);
  const ticks = scale.ticks(Math.max(3, Math.floor((width - LABEL_W) / 90)));
  const step = scale.step(Math.max(3, Math.floor((width - LABEL_W) / 90)));
  const height = AXIS_H + rows.length * ROW_H + 4;
  const rowIndex = new Map(rows.map((r, i) => [r.id, i]));

  function tickLabel(t: number, i: number): string {
    const d = new Date(t);
    const prev = i > 0 ? new Date(ticks[i - 1]) : null;
    const newDay = !prev || prev.toDateString() !== d.toDateString();
    if (step >= 24 * 3600_000) return d.toLocaleDateString(undefined, { weekday: 'short', day: 'numeric' });
    const clock = formatClock(d) ?? '';
    return newDay && i > 0 ? `${d.toLocaleDateString(undefined, { weekday: 'short' })} ${clock}` : clock;
  }

  return (
    <div className="chart" ref={wrap} onMouseLeave={() => setHover(null)}>
      <div className="gantt-scroll">
        <svg width={width} height={height} role="img" aria-label="Plan Gantt chart: one row per printer, time from left to right">
          <defs>
            <pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
              <rect width="6" height="6" fill="var(--surface-3)" />
              <line x1="0" y1="0" x2="0" y2="6" stroke="var(--border-strong)" strokeWidth="2" />
            </pattern>
          </defs>

          {/* row bands */}
          {rows.map((r, i) => (
            <g key={r.id}>
              <rect x={0} y={AXIS_H + i * ROW_H} width={width} height={ROW_H} fill={i % 2 ? 'var(--surface-2)' : 'transparent'} />
              <text x={8} y={AXIS_H + i * ROW_H + ROW_H / 2 + 4} className="gantt-row-label">
                {r.name.length > 16 ? `${r.name.slice(0, 15)}…` : r.name}
              </text>
              {r.note && (
                <text x={8} y={AXIS_H + i * ROW_H + ROW_H - 4} style={{ fontSize: 10 }}>
                  {r.note}
                </text>
              )}
            </g>
          ))}

          {/* grid + axis */}
          <g className="grid">
            {ticks.map((t) => (
              <line key={t} x1={scale.x(t)} x2={scale.x(t)} y1={AXIS_H - 4} y2={height} />
            ))}
          </g>
          <g className="axis">
            <line x1={LABEL_W} x2={width} y1={AXIS_H} y2={AXIS_H} />
            {ticks.map((t, i) =>
              scale.x(t) > width - 44 ? null : (
                <text key={t} x={scale.x(t) + 3} y={AXIS_H - 10} className="tnum">
                  {tickLabel(t, i)}
                </text>
              ),
            )}
          </g>

          {/* busy until (current print) */}
          {Object.entries(plan.busy_until).map(([pid, iso]) => {
            const i = rowIndex.get(Number(pid));
            if (i == null) return null;
            const x0 = scale.x(now);
            const x1 = scale.x(Date.parse(iso));
            const y = AXIS_H + i * ROW_H + (ROW_H - BAR_H) / 2;
            const label = truncate(`printing until ${formatClock(iso)}`, x1 - x0);
            return (
              <g key={`busy-${pid}`}>
                <title>{`Current print, busy until ${formatDateTime(iso)}`}</title>
                <rect x={x0} y={y} width={Math.max(2, x1 - x0)} height={BAR_H} rx={3} fill="url(#hatch)" stroke="var(--border-strong)" />
                {label && (
                  <text x={x0 + 6} y={y + BAR_H / 2 + 4} style={{ fill: 'var(--text-2)' }}>
                    {label}
                  </text>
                )}
              </g>
            );
          })}

          {/* plates */}
          {plan.assignments.map((a, k) => {
            const i = rowIndex.get(a.printer_id);
            if (i == null) return null;
            const xs = scale.x(Date.parse(a.setup_start));
            const x0 = scale.x(Date.parse(a.start));
            const x1 = scale.x(Date.parse(a.end));
            const y = AXIS_H + i * ROW_H + (ROW_H - BAR_H) / 2;
            const fill = barColor(a.spools);
            const label = truncate(`${a.job} #${a.copy}`, x1 - x0);
            const show = (e: { clientX: number; clientY: number } | null) => {
              const box = wrap.current?.getBoundingClientRect();
              if (!box) return;
              const px = e ? e.clientX - box.left : x0;
              const py = e ? e.clientY - box.top : y + BAR_H;
              setHover({ a, x: px, y: py });
            };
            return (
              <g
                key={k}
                className="gantt-bar"
                tabIndex={0}
                role="button"
                aria-label={`${a.printer}: ${a.job} copy ${a.copy}, ${formatDateTime(a.start)} to ${formatClock(a.end)}${a.material_change ? ', material change' : ''}`}
                onMouseMove={(e) => show(e)}
                onFocus={() => show(null)}
                onBlur={() => setHover(null)}
              >
                {x0 - xs > 0.5 && (
                  <rect x={xs} y={y + 4} width={x0 - xs} height={BAR_H - 8} fill={a.material_change ? 'var(--warn-strong)' : 'var(--border-strong)'} opacity={0.75} rx={2} />
                )}
                <rect className="gantt-print" x={x0 + 1} y={y} width={Math.max(2, x1 - x0 - 2)} height={BAR_H} rx={4} fill={fill} stroke="rgba(0,0,0,0.25)" strokeWidth={0.75} />
                {label && (
                  <text x={x0 + 6} y={y + BAR_H / 2 + 4} style={{ fill: textOn(fill), fontWeight: 500 }}>
                    {label}
                  </text>
                )}
              </g>
            );
          })}

          {/* now */}
          <line x1={scale.x(now)} x2={scale.x(now)} y1={AXIS_H - 6} y2={height} stroke="var(--accent)" strokeWidth={1.5} />
          <text x={scale.x(now) - 12} y={12} style={{ fill: 'var(--accent)', fontWeight: 600 }}>
            now
          </text>
        </svg>
      </div>
      {hover && (
        <div
          className="tooltip"
          style={{
            left: Math.min(hover.x + 14, width - 300),
            top: hover.y + 14,
          }}
          role="tooltip"
        >
          <strong>
            {hover.a.job} · copy {hover.a.copy}
          </strong>
          <dl>
            <dt>Printer</dt>
            <dd>{hover.a.printer}</dd>
            <dt>Setup</dt>
            <dd>{formatClock(hover.a.setup_start)}</dd>
            <dt>Start</dt>
            <dd>{formatDateTime(hover.a.start)}</dd>
            <dt>End</dt>
            <dd>{formatDateTime(hover.a.end)}</dd>
            <dt>Print time</dt>
            <dd>{formatDuration((Date.parse(hover.a.end) - Date.parse(hover.a.start)) / 60000)}</dd>
            <dt>Material</dt>
            <dd>
              {hover.a.spools.map((s) => (
                <span key={s} className="row tight">
                  <Swatch color={parseSpool(s).color} label={s} /> {s}
                </span>
              ))}
            </dd>
            <dt>Material change</dt>
            <dd>{hover.a.material_change ? 'yes, before this plate' : 'no'}</dd>
          </dl>
        </div>
      )}
    </div>
  );
}
