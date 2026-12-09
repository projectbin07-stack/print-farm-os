/** Linear time scale for the plan Gantt chart, with tick steps aligned to local clock time. */

export interface TimeScale {
  readonly t0: number;
  readonly t1: number;
  readonly x0: number;
  readonly x1: number;
  /** Time (ms since epoch) -> x pixel. */
  x(t: number): number;
  /** x pixel -> time (ms). */
  invert(px: number): number;
  /** Tick times (ms) inside [t0, t1], at a "nice" step for about `target` ticks. */
  ticks(target?: number): number[];
  /** The step chosen for `ticks(target)`, in ms. */
  step(target?: number): number;
}

const MIN = 60_000;
const HOUR = 60 * MIN;
export const TICK_STEPS = [
  15 * MIN,
  30 * MIN,
  HOUR,
  2 * HOUR,
  3 * HOUR,
  6 * HOUR,
  12 * HOUR,
  24 * HOUR,
  2 * 24 * HOUR,
  7 * 24 * HOUR,
];

/**
 * Pick the smallest step that gives at most `target` ticks over the span. Spans longer than
 * the largest step's budget use the largest step.
 */
export function pickStep(spanMs: number, target: number): number {
  const t = Math.max(1, target);
  for (const s of TICK_STEPS) {
    if (spanMs / s <= t) return s;
  }
  return TICK_STEPS[TICK_STEPS.length - 1];
}

/**
 * First tick at or after `t`, aligned to a multiple of `step` in local time.
 * `offsetMin` is the local UTC offset in minutes (east positive), injectable for tests.
 */
export function alignUp(t: number, step: number, offsetMin: number): number {
  const off = offsetMin * MIN;
  return Math.ceil((t + off) / step) * step - off;
}

export function localOffsetMin(t: number): number {
  return -new Date(t).getTimezoneOffset();
}

export function timeScale(
  t0: number,
  t1: number,
  x0: number,
  x1: number,
  offsetMin: (t: number) => number = localOffsetMin,
): TimeScale {
  const span = Math.max(1, t1 - t0);
  const width = x1 - x0;
  return {
    t0,
    t1,
    x0,
    x1,
    x: (t) => x0 + ((t - t0) / span) * width,
    invert: (px) => t0 + ((px - x0) / (width || 1)) * span,
    step: (target = 8) => pickStep(span, target),
    ticks(target = 8) {
      const step = pickStep(span, target);
      const out: number[] = [];
      let t = alignUp(t0, step, offsetMin(t0));
      // guard against runaway loops on absurd input
      for (let i = 0; t <= t1 && i < 1000; i++) {
        out.push(t);
        t += step;
      }
      return out;
    },
  };
}

/** Domain for the chart: from `now` to the latest end, padded, at least `minSpanMs`. */
export function planDomain(
  now: number,
  ends: number[],
  minSpanMs = 6 * HOUR,
  padFraction = 0.04,
): [number, number] {
  const last = ends.length ? Math.max(now, ...ends) : now;
  const span = Math.max(minSpanMs, last - now);
  return [now - span * padFraction * 0.5, now + span * (1 + padFraction)];
}

/** Rows: printers in a stable order, one band each. */
export function rowY(index: number, rowHeight: number, top: number): number {
  return top + index * rowHeight;
}
