import { describe, expect, it } from 'vitest';
import { alignUp, pickStep, planDomain, timeScale } from './gantt';

const MIN = 60_000;
const HOUR = 60 * MIN;
const utc = () => 0;

describe('timeScale', () => {
  const t0 = Date.UTC(2026, 11, 9, 4, 0);
  const t1 = t0 + 10 * HOUR;
  const s = timeScale(t0, t1, 100, 1100, utc);

  it('maps the domain onto the range linearly', () => {
    expect(s.x(t0)).toBe(100);
    expect(s.x(t1)).toBe(1100);
    expect(s.x(t0 + 5 * HOUR)).toBe(600);
  });
  it('inverts', () => {
    expect(s.invert(600)).toBe(t0 + 5 * HOUR);
    expect(s.invert(s.x(t0 + 123_456))).toBeCloseTo(t0 + 123_456, 3);
  });
  it('picks hourly ticks on whole hours for a 10 h span', () => {
    const ticks = s.ticks(12);
    expect(s.step(12)).toBe(HOUR);
    expect(ticks[0]).toBe(t0);
    expect(ticks).toHaveLength(11);
    for (const t of ticks) expect(t % HOUR).toBe(0);
  });
  it('uses coarser steps when fewer ticks fit', () => {
    expect(s.step(4)).toBe(3 * HOUR);
    expect(s.ticks(4).every((t) => t >= t0 && t <= t1)).toBe(true);
  });
});

describe('pickStep and alignUp', () => {
  it('picks the smallest step within budget', () => {
    expect(pickStep(2 * HOUR, 8)).toBe(15 * MIN);
    expect(pickStep(30 * HOUR, 8)).toBe(6 * HOUR);
    expect(pickStep(400 * 24 * HOUR, 8)).toBe(7 * 24 * HOUR);
  });
  it('aligns to local clock multiples using the offset', () => {
    const t = Date.UTC(2026, 11, 9, 4, 10); // 09:40 at UTC+05:30
    const aligned = alignUp(t, HOUR, 330);
    // next local whole hour is 10:00 local = 04:30 UTC
    expect(aligned).toBe(Date.UTC(2026, 11, 9, 4, 30));
    expect(alignUp(Date.UTC(2026, 11, 9, 4, 0), HOUR, 0)).toBe(Date.UTC(2026, 11, 9, 4, 0));
  });
});

describe('planDomain', () => {
  it('starts slightly before now and covers the last end', () => {
    const now = 1_000_000_000_000;
    const [a, b] = planDomain(now, [now + 10 * HOUR]);
    expect(a).toBeLessThan(now);
    expect(b).toBeGreaterThan(now + 10 * HOUR);
  });
  it('has a minimum span when nothing is planned', () => {
    const now = 1_000_000_000_000;
    const [a, b] = planDomain(now, [], 6 * HOUR);
    expect(b - a).toBeGreaterThanOrEqual(6 * HOUR);
  });
});
