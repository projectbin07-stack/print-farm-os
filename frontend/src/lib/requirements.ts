/** Pure helpers for the filament requirements table (GET /inventory/requirements). */
import type { FilamentNeed } from '../api/types';
import { formatGrams } from './format';
import type { Tone } from './status';

/** What to call a spool kind: "PLA black", "PETG #0A6CFF", or "PLA, any colour". */
export function needLabel(n: Pick<FilamentNeed, 'material' | 'color_hex' | 'color_name'>): string {
  if (n.color_hex == null) return `${n.material}, any colour`;
  return `${n.material} ${n.color_name || n.color_hex}`;
}

export interface NeedState {
  tone: Tone;
  /** Short verdict for the row's tag. */
  text: string;
  /** One sentence saying what the verdict rests on. */
  detail: string;
}

/**
 * Whether the stock covers a need. Short for the queue is the urgent case: a print already
 * queued will run out. Short only once the accepted orders are released is a warning ahead.
 */
export function needState(n: Pick<FilamentNeed, 'queue_shortfall_g' | 'shortfall_g' | 'needed_g' | 'stock_g' | 'unreleased_g'>): NeedState {
  if (n.queue_shortfall_g > 0) {
    return {
      tone: 'bad',
      text: `${formatGrams(n.queue_shortfall_g)} short`,
      detail: `The queue needs more than is in stock. Buy at least ${formatGrams(n.shortfall_g)} to cover everything accepted.`,
    };
  }
  if (n.shortfall_g > 0) {
    return {
      tone: 'warn',
      text: `${formatGrams(n.shortfall_g)} short once released`,
      detail: 'Enough for the queue, but not for the order lines that are not released yet.',
    };
  }
  return {
    tone: 'ok',
    text: 'covered',
    detail: `${formatGrams(Math.max(0, n.stock_g - n.needed_g))} left after everything accepted is printed.`,
  };
}

/** How much of the need the stock covers, 0 to 1, for the bar. */
export function coverage(n: Pick<FilamentNeed, 'needed_g' | 'stock_g'>): number {
  if (n.needed_g <= 0) return 1;
  return Math.max(0, Math.min(1, n.stock_g / n.needed_g));
}

/** "bracket, lid and 2 more": who needs the filament, jobs first, then unreleased orders. */
export function needFor(n: Pick<FilamentNeed, 'jobs' | 'orders'>, max = 2): string {
  const names = [...n.jobs.map((j) => (j.order_reference ? `${j.name} (${j.order_reference})` : j.name)), ...n.orders.map((o) => `${o.reference}, not released`)];
  if (names.length <= max) return names.join(', ');
  return `${names.slice(0, max).join(', ')} and ${names.length - max} more`;
}
