/** Pure helpers for the plan's delivery forecast (POST /plan, `deliveries`). */
import type { OrderForecast, PlanDelivery } from '../api/types';
import { formatDuration } from './format';
import type { Tone } from './status';

export interface DeliveryVerdict {
  tone: Tone;
  /** Short verdict for the row's tag, e.g. "late by 5 h 00 min". */
  text: string;
}

/**
 * Whether a delivery will be on time according to the plan. A forecast that could not be
 * made (something is not in the plan) is a warning, never "on time".
 */
export function deliveryVerdict(d: Pick<PlanDelivery, 'state' | 'late_min'>): DeliveryVerdict {
  switch (d.state) {
    case 'late':
      return { tone: 'bad', text: `late by ${formatDuration(d.late_min ?? 0)}` };
    case 'on_time': {
      const spare = -(d.late_min ?? 0);
      return { tone: 'ok', text: spare < 1 ? 'just in time' : `${formatDuration(spare)} to spare` };
    }
    case 'no_due_date':
      return { tone: 'neutral', text: 'no due date' };
    default:
      return { tone: 'warn', text: 'not fully planned' };
  }
}

/** "2 late, 1 not fully planned, 3 on time": the card's summary; empty when there is nothing. */
export function deliverySummary(list: readonly Pick<PlanDelivery, 'state'>[]): string {
  const count = (state: string) => list.filter((d) => d.state === state).length;
  const parts = [
    [count('late'), 'late'],
    [count('unknown'), 'not fully planned'],
    [count('on_time'), 'on time'],
  ] as const;
  return parts
    .filter(([n]) => n > 0)
    .map(([n, label]) => `${n} ${label}`)
    .join(', ');
}

/** What the plan covers for a delivery: "3 plates planned, 1 printing now". */
export function deliveryWork(d: Pick<PlanDelivery, 'plates_planned' | 'plates_printing'>): string {
  const parts: string[] = [];
  if (d.plates_planned > 0) parts.push(`${d.plates_planned} plate${d.plates_planned === 1 ? '' : 's'} planned`);
  if (d.plates_printing > 0) parts.push(`${d.plates_printing} printing now`);
  return parts.join(', ');
}

/** What an order's forecast covers: "4 plates not released yet, 2 in the queue, 1 printing now". */
export function forecastWork(f: Pick<OrderForecast, 'plates_queued' | 'plates_printing' | 'plates_to_release'>): string {
  const plates = (n: number) => `${n} plate${n === 1 ? '' : 's'}`;
  const parts: string[] = [];
  if (f.plates_to_release > 0) parts.push(`${plates(f.plates_to_release)} not released yet`);
  if (f.plates_queued > 0) parts.push(`${f.plates_to_release > 0 ? f.plates_queued : plates(f.plates_queued)} in the queue`);
  if (f.plates_printing > 0) parts.push(`${f.plates_printing} printing now`);
  return parts.join(', ');
}
