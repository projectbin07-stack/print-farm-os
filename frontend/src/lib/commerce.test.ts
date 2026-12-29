import { describe, expect, it } from 'vitest';
import type { PartCost, Product, SalesOrder, SalesOrderLine } from '../api/commerce';
import {
  classifyMargin,
  costDecimals,
  costFigures,
  costRows,
  draftBody,
  draftEstimate,
  draftLineCost,
  draftProblems,
  draftTotals,
  effectiveUnitPrice,
  figuresChanged,
  formatAmount,
  formatCurrency,
  formatPercent,
  formatUnitCost,
  isExpired,
  isoToLocalDate,
  isOverdue,
  lineAmount,
  lineHasJobs,
  localDateToIso,
  looseJobCount,
  marginPct,
  missingList,
  missingReason,
  moneyText,
  nextReference,
  orderActions,
  orderProgress,
  orderStatusLabel,
  parseCount,
  parseMaterials,
  parseMoney,
  platesNeeded,
  plateSourceLabel,
  productFormResult,
  productToForm,
  round2,
  sameDraft,
  spareParts,
  statusCounts,
  toDraft,
} from './commerce';
import { isoToLocalInput } from './format';

function cost(over: Partial<PartCost> = {}): PartCost {
  return {
    material: 2.0833,
    electricity: 0.0833,
    machine: 1.6667,
    labour: 0.4167,
    failure_allowance: 0.425,
    total: 4.675,
    per_plate: 112.2,
    complete: true,
    missing: [],
    ...over,
  };
}

function product(over: Partial<Product> = {}): Product {
  return {
    id: 1,
    sku: 'CLIP',
    name: 'Cable clip',
    description: '',
    file_id: 7,
    file_name: 'clip-plate.gcode.3mf',
    has_thumbnail: false,
    parts_per_plate: 24,
    print_time_min: null,
    filament_g: null,
    materials: [],
    printer_models: [],
    unit_price: 12,
    active: true,
    notes: '',
    created_at: '2026-12-01T08:00:00+00:00',
    plate: { minutes: 120, grams: 50, materials: ['PLA:#161616'], source: 'file' },
    cost: cost(),
    suggested_price: 9.35,
    margin_pct: 61,
    ...over,
  };
}

function line(over: Partial<SalesOrderLine> = {}): SalesOrderLine {
  return {
    id: 11,
    product_id: 1,
    product_name: 'Cable clip',
    sku: 'CLIP',
    description: 'Cable clip',
    quantity: 100,
    unit_price: 12,
    amount: 1200,
    parts_per_plate: 24,
    plates: 5,
    plates_done: 0,
    parts_done: 0,
    job_ids: [],
    released: false,
    unit_cost: 5.61,
    cost: 561,
    ...over,
  };
}

const CHARGE = line({
  id: 12,
  product_id: null,
  product_name: null,
  sku: null,
  description: 'Express delivery',
  quantity: 1,
  unit_price: 150,
  amount: 150,
  parts_per_plate: null,
  plates: null,
  unit_cost: null,
  cost: null,
});

function order(over: Partial<SalesOrder> = {}): SalesOrder {
  return {
    id: 3,
    reference: 'Q-204',
    customer_name: 'Acme',
    customer_email: 'buyer@acme.test',
    status: 'quote',
    due_at: null,
    price: null,
    tax_pct: 18,
    valid_until: '2026-12-24T10:15:42.123456+00:00',
    notes: 'internal',
    created_at: '2026-12-10T10:15:42+00:00',
    lines: [line(), CHARGE],
    totals: { lines_net: 1350, adjustment: 0, net: 1350, tax_pct: 18, tax_label: 'GST', tax: 243, gross: 1593, priced: true },
    costing: { estimated_cost: 561, estimated_margin_pct: 58.4, complete: true, actual_cost: 0, actual_runs: 0 },
    progress: { jobs: 0, copies: 0, copies_done: 0, parts: 100, parts_done: 0 },
    job_ids: [],
    releasable: false,
    ...over,
  };
}

describe('order statuses', () => {
  it('counts orders per status and in total', () => {
    expect(statusCounts([{ status: 'quote' }, { status: 'open' }, { status: 'quote' }])).toEqual({ all: 3, quote: 2, open: 1 });
    expect(statusCounts([])).toEqual({ all: 0 });
  });

  it('labels every status and falls back readably for an unknown one', () => {
    expect(orderStatusLabel('quote').label).toBe('Quote');
    expect(orderStatusLabel('in_production')).toEqual({ label: 'In production', tone: 'info' });
    expect(orderStatusLabel('on_hold')).toEqual({ label: 'on hold', tone: 'neutral' });
  });

  it('offers the actions that fit the status', () => {
    expect(orderActions({ status: 'quote', releasable: false })).toEqual({ primary: 'accept', secondary: ['cancel', 'delete'] });
    expect(orderActions({ status: 'open', releasable: true }).primary).toBe('release');
    // Nothing left to release: no main step, the order waits for its plates.
    expect(orderActions({ status: 'open', releasable: false }).primary).toBeNull();
    expect(orderActions({ status: 'in_production', releasable: true })).toEqual({ primary: 'release', secondary: ['mark_ready', 'cancel'] });
    expect(orderActions({ status: 'in_production', releasable: false }).secondary).not.toContain('delete');
    expect(orderActions({ status: 'ready', releasable: false })).toEqual({ primary: 'mark_shipped', secondary: ['cancel'] });
    expect(orderActions({ status: 'ready', releasable: true }).secondary).toEqual(['release', 'cancel']);
    expect(orderActions({ status: 'shipped', releasable: false })).toEqual({ primary: null, secondary: ['delete'] });
    expect(orderActions({ status: 'cancelled', releasable: false })).toEqual({ primary: null, secondary: ['reopen', 'delete'] });
  });

  it('calls an order overdue only while there is something left to make', () => {
    const now = new Date('2026-12-10T12:00:00Z');
    const past = '2026-12-09T12:00:00Z';
    expect(isOverdue({ status: 'open', due_at: past }, now)).toBe(true);
    expect(isOverdue({ status: 'in_production', due_at: past }, now)).toBe(true);
    for (const status of ['quote', 'ready', 'shipped', 'cancelled'] as const) {
      expect(isOverdue({ status, due_at: past }, now)).toBe(false);
    }
    expect(isOverdue({ status: 'open', due_at: '2026-12-11T12:00:00Z' }, now)).toBe(false);
    expect(isOverdue({ status: 'open', due_at: null }, now)).toBe(false);
    expect(isOverdue({ status: 'open', due_at: 'not a date' }, now)).toBe(false);
  });

  it('calls a quote expired after its validity date, and nothing else', () => {
    const now = new Date('2026-12-10T12:00:00Z');
    expect(isExpired({ status: 'quote', valid_until: '2026-12-09T00:00:00Z' }, now)).toBe(true);
    expect(isExpired({ status: 'quote', valid_until: '2026-12-11T00:00:00Z' }, now)).toBe(false);
    expect(isExpired({ status: 'quote', valid_until: null }, now)).toBe(false);
    expect(isExpired({ status: 'open', valid_until: '2026-12-09T00:00:00Z' }, now)).toBe(false);
  });

  it('shows progress in parts, in plates for orders without lines, or not at all', () => {
    expect(orderProgress({ jobs: 1, copies: 5, copies_done: 2, parts: 100, parts_done: 48 })).toEqual({ done: 48, total: 100, unit: 'parts' });
    expect(orderProgress({ jobs: 2, copies: 6, copies_done: 1, parts: 0, parts_done: 0 })).toEqual({ done: 1, total: 6, unit: 'plates' });
    expect(orderProgress({ jobs: 0, copies: 0, copies_done: 0, parts: 0, parts_done: 0 })).toBeNull();
  });
});

describe('nextReference', () => {
  it('continues the newest numbered reference and keeps its zero padding', () => {
    expect(nextReference(['Q-0041', 'Q-0040'])).toBe('Q-0042');
    expect(nextReference(['SO-9'])).toBe('SO-10');
    expect(nextReference(['2026-0099'])).toBe('2026-0100');
    expect(nextReference(['Q-099'])).toBe('Q-100');
  });

  it('skips references already in use, whatever their case', () => {
    expect(nextReference(['Q-7'], ['Q-7', 'q-8', 'Q-9'])).toBe('Q-10');
  });

  it('uses the newest reference that ends in a number and invents nothing otherwise', () => {
    expect(nextReference(['Acme rush', 'Q-12'])).toBe('Q-13');
    expect(nextReference(['Acme rush', 'Spring batch'])).toBeNull();
    expect(nextReference([])).toBeNull();
  });
});

describe('numbers', () => {
  it('rounds money to cents without binary surprises', () => {
    expect(round2(1.005)).toBe(1.01);
    expect(round2(112.2 * 5)).toBe(561);
    expect(round2(-150.004)).toBe(-150);
  });

  it('formats amounts like the printed quote', () => {
    expect(formatAmount(1593)).toBe('1,593.00');
    expect(formatAmount(1234567.891)).toBe('1,234,567.89');
    expect(formatAmount(999.999)).toBe('1,000.00');
    // Half a cent rounds up, also where binary floats sit just below it.
    expect(formatAmount(4.675)).toBe('4.68');
    expect(formatAmount(0)).toBe('0.00');
    expect(formatAmount(-150)).toBe('-150.00');
    expect(formatAmount(-0.001)).toBe('0.00');
    expect(formatAmount(null)).toBeNull();
    expect(formatAmount(Number.NaN)).toBeNull();
    expect(formatCurrency(1593, 'INR')).toBe('1,593.00 INR');
    expect(formatCurrency(null, 'INR')).toBeNull();
    expect(formatPercent(58.4)).toBe('58.4%');
    expect(formatPercent(-12)).toBe('-12.0%');
    expect(formatPercent(null)).toBeNull();
  });

  it('shows a per-part cost in cents unless cents would hide one of its figures', () => {
    // A plate of 24 clips: the electricity of one clip is a fifth of a cent.
    const clip = cost({ material: 0.0348, electricity: 0.0022, machine: 0.033, labour: 0.0375, failure_allowance: 0.0054, total: 0.1129 });
    expect(costDecimals(costFigures(clip))).toBe(4);
    expect(formatUnitCost(clip.total, 4)).toBe('0.1129');
    expect(formatUnitCost(clip.electricity, 4)).toBe('0.0022');
    expect(formatUnitCost(clip.machine, 4)).toBe('0.0330');
    // An ordinary part: every figure shows in cents.
    expect(costDecimals(costFigures(cost()))).toBe(2);
    expect(formatUnitCost(4.675, 2)).toBe('4.68');
    expect(formatUnitCost(0.0833, 2)).toBe('0.08');
    expect(formatUnitCost(1234.5, 2)).toBe('1,234.50');
    // A figure the server could not work out is 0 and decides nothing.
    const unknown = cost({ material: 0, electricity: 0, machine: 0, labour: 0.9, failure_allowance: 0, total: null, per_plate: null, complete: false, missing: ['print time', 'filament weight'] });
    expect(costDecimals(costFigures(unknown))).toBe(2);
    expect(formatUnitCost(unknown.labour, 2)).toBe('0.90');
    expect(costDecimals([])).toBe(2);
    expect(costDecimals([null, undefined, 0, Number.NaN])).toBe(2);
    expect(costDecimals([0.005])).toBe(2);
    expect(costDecimals([-0.004])).toBe(4);
    expect(formatUnitCost(null, 2)).toBeNull();
    expect(formatUnitCost(Number.NaN, 4)).toBeNull();
  });

  it('writes a stored amount into its input with two decimals, or more where it has them', () => {
    expect(moneyText(3)).toBe('3.00');
    expect(moneyText(0.25)).toBe('0.25');
    expect(moneyText(4.5)).toBe('4.50');
    expect(moneyText(1200)).toBe('1200.00');
    expect(moneyText(0.125)).toBe('0.125');
    expect(moneyText(4.35)).toBe('4.35');
    expect(moneyText(0)).toBe('0.00');
    expect(moneyText(null)).toBe('');
    expect(moneyText(undefined)).toBe('');
    // What it writes is what the field reads back.
    for (const v of [3, 0.25, 0.125, 4.35, 1200, 0.07]) expect(parseMoney(moneyText(v))).toEqual({ ok: true, value: v });
  });

  it('reads money fields strictly: empty is not set, anything unclear is refused', () => {
    expect(parseMoney('')).toEqual({ ok: true, value: null });
    expect(parseMoney('  12.50 ')).toEqual({ ok: true, value: 12.5 });
    expect(parseMoney('0')).toEqual({ ok: true, value: 0 });
    expect(parseMoney('.5')).toEqual({ ok: true, value: 0.5 });
    expect(parseMoney('12.')).toEqual({ ok: true, value: 12 });
    // A thousands separator or a decimal comma could mean two different amounts: refuse both.
    for (const bad of ['1,200', '12,50', '-5', '1e3', 'abc', '12 EUR', '1.2.3', '.']) {
      expect(parseMoney(bad)).toEqual({ ok: false });
    }
  });

  it('reads counts as whole numbers from 1', () => {
    expect(parseCount('24')).toBe(24);
    expect(parseCount(' 1 ')).toBe(1);
    expect(parseCount('1000000')).toBe(1_000_000);
    for (const bad of ['', '0', '-3', '2.5', '1e3', 'ten', '1000001']) expect(parseCount(bad)).toBeNull();
    expect(parseCount('100001', 100_000)).toBeNull();
  });
});

describe('plates and amounts', () => {
  it('needs whole plates for a quantity', () => {
    expect(platesNeeded(100, 24)).toBe(5);
    expect(platesNeeded(24, 24)).toBe(1);
    expect(platesNeeded(25, 24)).toBe(2);
    expect(platesNeeded(1, 24)).toBe(1);
    expect(platesNeeded(7, 1)).toBe(7);
    // A broken parts-per-plate of 0 is treated like the server does: one part per plate.
    expect(platesNeeded(3, 0)).toBe(3);
  });

  it('gives no plate count without both figures', () => {
    expect(platesNeeded(null, 24)).toBeNull();
    expect(platesNeeded(0, 24)).toBeNull();
    expect(platesNeeded(10, null)).toBeNull();
    expect(platesNeeded(10, undefined)).toBeNull();
    expect(platesNeeded(Number.NaN, 24)).toBeNull();
  });

  it('knows how many parts the whole plates leave over', () => {
    expect(spareParts(100, 24)).toBe(20);
    expect(spareParts(48, 24)).toBe(0);
    expect(spareParts(null, 24)).toBeNull();
    expect(spareParts(10, null)).toBeNull();
  });

  it('multiplies a line out only when it has a price', () => {
    expect(lineAmount(100, 12)).toBe(1200);
    expect(lineAmount(3, 0.1)).toBe(0.3);
    expect(lineAmount(3, 0)).toBe(0);
    expect(lineAmount(3, null)).toBeNull();
    expect(lineAmount(null, 5)).toBeNull();
  });

  it('falls back to the catalogue price for a product line left without a price', () => {
    expect(effectiveUnitPrice(9, { unit_price: 12 })).toBe(9);
    expect(effectiveUnitPrice(0, { unit_price: 12 })).toBe(0);
    expect(effectiveUnitPrice(null, { unit_price: 12 })).toBe(12);
    expect(effectiveUnitPrice(null, { unit_price: null })).toBeNull();
    expect(effectiveUnitPrice(null, null)).toBeNull();
  });
});

describe('draftTotals', () => {
  const lines = [
    { quantity: 100, unit_price: 12 },
    { quantity: 1, unit_price: 150 },
  ];

  it('adds lines, tax and gross like the server', () => {
    expect(draftTotals(lines, null, 18, 'GST')).toEqual({
      lines_net: 1350,
      adjustment: 0,
      net: 1350,
      tax_pct: 18,
      tax_label: 'GST',
      tax: 243,
      gross: 1593,
      priced: true,
    });
  });

  it('rounds halves up and keeps net + tax = gross, like the server', () => {
    const a = draftTotals([{ quantity: 1, unit_price: 2.5 }], null, 19, 'VAT');
    expect([a.net, a.tax, a.gross]).toEqual([2.5, 0.48, 2.98]);
    const b = draftTotals([{ quantity: 1, unit_price: 1.5 }], null, 21, 'VAT');
    expect([b.net, b.tax, b.gross]).toEqual([1.5, 0.32, 1.82]);
    // Lines are rounded one by one, so what is shown adds up.
    const c = draftTotals(
      [
        { quantity: 3, unit_price: 0.125 },
        { quantity: 3, unit_price: 0.125 },
      ],
      null,
      0,
      'Tax',
    );
    expect([c.lines_net, c.net]).toEqual([0.76, 0.76]);
  });

  it('shows an agreed total as a discount or surcharge against the lines', () => {
    const t = draftTotals(lines, 1200, 18, 'GST');
    expect([t.lines_net, t.adjustment, t.net, t.tax, t.gross]).toEqual([1350, -150, 1200, 216, 1416]);
    expect(draftTotals(lines, 1400, 0, 'Tax').adjustment).toBe(50);
  });

  it('is incomplete while a line has no price, unless a total was agreed', () => {
    const open = draftTotals(
      [
        { quantity: 10, unit_price: null },
        { quantity: 1, unit_price: 20 },
      ],
      null,
      0,
      'Tax',
    );
    expect(open.priced).toBe(false);
    expect(open.net).toBe(20);
    expect(draftTotals([{ quantity: 10, unit_price: null }], 500, 0, 'Tax')).toMatchObject({ priced: true, net: 500, adjustment: 500 });
  });

  it('treats an order without lines as unpriced, or as its agreed total with no adjustment', () => {
    expect(draftTotals([], null, 18, 'GST')).toMatchObject({ priced: false, net: 0, gross: 0 });
    expect(draftTotals([], 120, 0, 'Tax')).toMatchObject({ priced: true, net: 120, adjustment: 0, gross: 120 });
  });

  it('rounds tax to cents', () => {
    const t = draftTotals([{ quantity: 3, unit_price: 0.35 }], null, 7.5, 'VAT');
    expect([t.net, t.tax, t.gross]).toEqual([1.05, 0.08, 1.13]);
  });
});

describe('margins', () => {
  it('is a share of the price, with one decimal', () => {
    expect(marginPct(12, 4.675)).toBe(61);
    expect(marginPct(1350, 561)).toBe(58.4);
    expect(marginPct(5, 10)).toBe(-100);
    expect(marginPct(10, 10)).toBe(0);
  });

  it('is unknown without a price above zero or without a cost', () => {
    expect(marginPct(null, 5)).toBeNull();
    expect(marginPct(0, 5)).toBeNull();
    expect(marginPct(12, null)).toBeNull();
    expect(marginPct(undefined, undefined)).toBeNull();
  });

  it('names the margin against the farm target so colour is never the only signal', () => {
    expect(classifyMargin(61, 40)).toEqual({ kind: 'on_target', label: 'On target', tone: 'ok' });
    expect(classifyMargin(40, 40).kind).toBe('on_target');
    expect(classifyMargin(39.9, 40)).toEqual({ kind: 'below_target', label: 'Below target', tone: 'warn' });
    expect(classifyMargin(0, 40).kind).toBe('below_target');
    expect(classifyMargin(-0.1, 40)).toEqual({ kind: 'loss', label: 'Loss', tone: 'bad' });
    expect(classifyMargin(-5, 0).kind).toBe('loss');
    expect(classifyMargin(null, 40)).toEqual({ kind: 'unknown', label: 'Unknown', tone: 'neutral' });
    expect(classifyMargin(0, 0).kind).toBe('on_target');
  });
});

describe('costs', () => {
  it('lists what is missing in plain words', () => {
    expect(missingList(['print time'])).toBe('print time');
    expect(missingList(['print time', 'filament weight'])).toBe('print time and filament weight');
    expect(missingList(['a', 'b', 'c'])).toBe('a, b and c');
    expect(missingReason(['print time'])).toBe('print time is unknown');
    expect(missingReason(['print time', 'filament weight'])).toBe('print time and filament weight are unknown');
    expect(missingReason([])).toBe('a figure is unknown');
  });

  it('breaks a complete cost into its parts', () => {
    const rows = costRows(cost(), { electricityCosted: true, failureAllowancePct: 10 });
    expect(rows.map((r) => [r.key, r.value, r.state])).toEqual([
      ['material', 2.0833, 'known'],
      ['electricity', 0.0833, 'known'],
      ['machine', 1.6667, 'known'],
      ['labour', 0.4167, 'known'],
      ['failure_allowance', 0.425, 'known'],
    ]);
    expect(rows[4].label).toBe('Failure allowance (10%)');
  });

  it('never shows the zero the server holds for a part it could not work out', () => {
    const noTime = cost({ electricity: 0, machine: 0, total: null, per_plate: null, complete: false, missing: ['print time'] });
    const rows = costRows(noTime, { electricityCosted: true, failureAllowancePct: 10 });
    const by = Object.fromEntries(rows.map((r) => [r.key, r]));
    expect(by.material).toMatchObject({ state: 'known', value: 2.0833 });
    expect(by.electricity).toMatchObject({ state: 'unknown', value: null, note: 'print time is unknown' });
    expect(by.machine).toMatchObject({ state: 'unknown', value: null });
    expect(by.labour).toMatchObject({ state: 'known', value: 0.4167 });
    expect(by.failure_allowance).toMatchObject({ state: 'unknown', value: null, note: 'print time is unknown' });

    const nothing = cost({
      material: 0,
      electricity: 0,
      machine: 0,
      total: null,
      per_plate: null,
      complete: false,
      missing: ['print time', 'filament weight'],
    });
    const all = costRows(nothing, { electricityCosted: true, failureAllowancePct: 0 });
    expect(all.filter((r) => r.state === 'unknown').map((r) => r.key)).toEqual(['material', 'electricity', 'machine', 'failure_allowance']);
    expect(all[0].note).toBe('filament weight is unknown');
    expect(all[4].note).toBe('print time and filament weight are unknown');
  });

  it('says electricity is not costed when the farm has not set its wattage', () => {
    const rows = costRows(cost({ electricity: 0 }), { electricityCosted: false, failureAllowancePct: 10 });
    expect(rows[1]).toMatchObject({ state: 'not_costed', value: null });
    expect(rows[1].note).toMatch(/wattage/);
    // An unknown print time is the more basic problem and wins.
    const noTime = costRows(cost({ complete: false, missing: ['print time'] }), { electricityCosted: false, failureAllowancePct: 10 });
    expect(noTime[1].state).toBe('unknown');
  });

  it('says where the plate figures come from', () => {
    expect(plateSourceLabel('file', 'clip.gcode.3mf')).toBe('from clip.gcode.3mf');
    expect(plateSourceLabel('file', null)).toBe('from the sliced file');
    expect(plateSourceLabel('manual', null)).toBe('entered by hand');
    expect(plateSourceLabel('mixed', 'clip.gcode.3mf')).toBe('clip.gcode.3mf, with overrides');
    expect(plateSourceLabel(null, 'model.stl')).toBe('no print figures yet');
  });
});

describe('draft costs', () => {
  it('keeps the server figure for a saved line whose quantity did not change', () => {
    expect(draftLineCost({ quantity: 100, saved: line(), product: product(), isProduct: true })).toBe(561);
  });

  it('re-estimates a resized or new line in whole plates', () => {
    expect(draftLineCost({ quantity: 120, saved: line(), product: product(), isProduct: true })).toBe(561);
    expect(draftLineCost({ quantity: 121, saved: line(), product: product(), isProduct: true })).toBe(673.2);
    expect(draftLineCost({ quantity: 10, saved: null, product: product(), isProduct: true })).toBe(112.2);
  });

  it('never re-estimates a line that is in production: its jobs decide', () => {
    const released = line({ released: true, cost: 600, job_ids: [4] });
    expect(draftLineCost({ quantity: 500, saved: released, product: product(), isProduct: true })).toBe(600);
  });

  it('has no cost for charges, unknown quantities or products without a cost', () => {
    expect(draftLineCost({ quantity: 1, saved: null, product: null, isProduct: false })).toBeNull();
    expect(draftLineCost({ quantity: null, saved: null, product: product(), isProduct: true })).toBeNull();
    const unknown = product({ cost: cost({ total: null, per_plate: null, complete: false, missing: ['print time'] }) });
    expect(draftLineCost({ quantity: 10, saved: null, product: unknown, isProduct: true })).toBeNull();
    expect(draftLineCost({ quantity: 10, saved: null, product: undefined, isProduct: true })).toBeNull();
    // A saved line whose cost the server could not work out stays unknown.
    expect(draftLineCost({ quantity: 100, saved: line({ cost: null }), product: product(), isProduct: true })).toBeNull();
  });

  it('counts the jobs queued on the order without a line', () => {
    expect(looseJobCount(order())).toBe(0);
    const o = order({
      progress: { jobs: 3, copies: 9, copies_done: 0, parts: 100, parts_done: 0 },
      lines: [line({ job_ids: [4, 5], released: true })],
    });
    expect(looseJobCount(o)).toBe(1);
  });

  it('adds the lines up into the order estimate', () => {
    expect(draftEstimate(order(), [561])).toBe(561);
    expect(draftEstimate(order(), [561, 112.2])).toBe(673.2);
  });

  it('keeps the cost of loose jobs in the estimate', () => {
    const o = order({
      progress: { jobs: 1, copies: 2, copies_done: 0, parts: 100, parts_done: 0 },
      costing: { estimated_cost: 600, estimated_margin_pct: null, complete: true, actual_cost: 0, actual_runs: 0 },
    });
    // 600 saved estimate - 561 on the line = 39 for the loose job, carried into the draft.
    expect(draftEstimate(o, [673.2])).toBe(712.2);
  });

  it('is unknown when a line, or a loose job, has no cost, and when nothing is produced', () => {
    expect(draftEstimate(order(), [561, null])).toBeNull();
    expect(draftEstimate(order(), [])).toBeNull();
    const unknownLoose = order({
      progress: { jobs: 1, copies: 2, copies_done: 0, parts: 100, parts_done: 0 },
      costing: { estimated_cost: null, estimated_margin_pct: null, complete: false, actual_cost: 0, actual_runs: 0 },
    });
    expect(draftEstimate(unknownLoose, [561])).toBeNull();
    // Only loose jobs, all costed: the estimate is theirs.
    const onlyLoose = order({
      lines: [],
      progress: { jobs: 1, copies: 1, copies_done: 0, parts: 0, parts_done: 0 },
      costing: { estimated_cost: 0.2, estimated_margin_pct: null, complete: true, actual_cost: 0, actual_runs: 0 },
    });
    expect(draftEstimate(onlyLoose, [])).toBe(0.2);
  });
});

describe('the order draft', () => {
  it('starts as a copy of the order and is not dirty', () => {
    const o = order();
    const d = toDraft(o);
    expect(d.reference).toBe('Q-204');
    expect(d.price).toBe('');
    expect(d.tax_pct).toBe('18');
    expect(d.lines.map((l) => [l.key, l.id, l.product_id, l.quantity, l.unit_price])).toEqual([
      ['id:11', 11, 1, '100', '12.00'],
      ['id:12', 12, null, '1', '150.00'],
    ]);
    expect(sameDraft(d, toDraft(o))).toBe(true);
    expect(sameDraft({ ...d, notes: 'changed' }, toDraft(o))).toBe(false);
    expect(sameDraft({ ...d, lines: d.lines.slice(0, 1) }, toDraft(o))).toBe(false);
  });

  it('round-trips dates through the date inputs in local time', () => {
    const iso = localDateToIso('2026-12-24');
    expect(iso).not.toBeNull();
    expect(isoToLocalDate(iso)).toBe('2026-12-24');
    // The end of the day: a quote valid until the 24th is still valid during the 24th.
    const d = new Date(iso!);
    expect([d.getFullYear(), d.getMonth() + 1, d.getDate(), d.getHours(), d.getMinutes()]).toEqual([2026, 12, 24, 23, 59]);
    expect(localDateToIso('')).toBeNull();
    expect(localDateToIso('24/12/2026')).toBeNull();
    expect(isoToLocalDate(null)).toBe('');
    expect(isoToLocalDate('nonsense')).toBe('');
  });

  it('finds what stops a draft from being saved', () => {
    const good = toDraft(order());
    expect(draftProblems(good)).toEqual({ lines: {}, count: 0 });

    const bad = {
      ...good,
      reference: '  ',
      price: '1,200',
      tax_pct: '',
      lines: [
        { ...good.lines[0], quantity: '2.5', unit_price: 'twelve' },
        { ...good.lines[1], description: ' ' },
        { key: 'new:1', id: null, product_id: 1, description: '', quantity: '3', unit_price: '' },
      ],
    };
    const p = draftProblems(bad);
    expect(p.reference).toBeDefined();
    expect(p.price).toBeDefined();
    expect(p.tax_pct).toBeDefined();
    expect(Object.keys(p.lines)).toEqual(['id:11', 'id:12']);
    expect(Object.keys(p.lines['id:11'])).toEqual(['quantity', 'unit_price']);
    // A charge needs words; a product line may leave them to the product's name.
    expect(Object.keys(p.lines['id:12'])).toEqual(['description']);
    expect(p.count).toBe(6);
    expect(draftProblems({ ...good, tax_pct: '101' }).tax_pct).toBe('The tax rate cannot be more than 100.');
    expect(draftProblems({ ...good, reference: 'x'.repeat(65) }).reference).toBe('At most 64 characters.');
  });

  it('builds the request, keeping line ids and leaving untouched dates alone', () => {
    const o = order({ due_at: '2026-12-20T09:30:45.250000+00:00' });
    const d = toDraft(o);
    const body = draftBody({ ...d, notes: 'call first' }, o);
    expect(body.reference).toBe('Q-204');
    expect(body.notes).toBe('call first');
    expect(body.price).toBeNull();
    expect(body.tax_pct).toBe(18);
    // Untouched: the server's exact time goes back, and the validity date is not sent at all.
    expect(body.due_at).toBe('2026-12-20T09:30:45.250000+00:00');
    expect('valid_until' in body).toBe(false);
    expect(body.lines).toEqual([
      { id: 11, product_id: 1, description: 'Cable clip', quantity: 100, unit_price: 12 },
      { id: 12, product_id: null, description: 'Express delivery', quantity: 1, unit_price: 150 },
    ]);
  });

  it('sends changed dates, prices and new lines', () => {
    const o = order({ due_at: '2026-12-20T09:30:45+00:00' });
    const d = toDraft(o);
    const due = isoToLocalInput('2026-12-22T15:00:00Z');
    const body = draftBody(
      {
        ...d,
        due_at: due,
        valid_until: '2026-12-31',
        price: '1200',
        tax_pct: '5',
        lines: [d.lines[0], { key: 'new:1', id: null, product_id: 1, description: '  Cable clip, grey ', quantity: '48', unit_price: '' }],
      },
      o,
    );
    expect(body.due_at).toBe('2026-12-22T15:00:00.000Z');
    expect(body.valid_until).toBe(localDateToIso('2026-12-31'));
    expect(body.price).toBe(1200);
    expect(body.tax_pct).toBe(5);
    expect(body.lines?.[1]).toEqual({ id: null, product_id: 1, description: 'Cable clip, grey', quantity: 48, unit_price: null });
    // Clearing the due date removes it.
    expect(draftBody({ ...d, due_at: '' }, o).due_at).toBeNull();
  });

  it('knows a line with any job, cancelled ones included, cannot be removed', () => {
    const jobs = [{ order_line_id: 11 }, { order_line_id: null }, {}];
    expect(lineHasJobs(11, jobs)).toBe(true);
    expect(lineHasJobs(12, jobs)).toBe(false);
    expect(lineHasJobs(null, jobs)).toBe(false);
  });
});

describe('the product form', () => {
  it('splits materials on commas', () => {
    expect(parseMaterials(' PLA:#161616 , PETG,, ')).toEqual(['PLA:#161616', 'PETG']);
    expect(parseMaterials('')).toEqual([]);
  });

  it('fills the form from a product and from nothing', () => {
    expect(productToForm(null)).toMatchObject({ name: '', sku: '', file_id: '', parts_per_plate: '1', unit_price: '', active: true });
    const f = productToForm(product({ print_time_min: 90, materials: ['PETG:#0A6CFF', 'PLA'] }));
    expect(f).toMatchObject({
      name: 'Cable clip',
      sku: 'CLIP',
      file_id: '7',
      parts_per_plate: '24',
      print_time_min: '90',
      filament_g: '',
      materials: 'PETG:#0A6CFF, PLA',
      unit_price: '12.00',
    });
  });

  it('turns a valid form into the request', () => {
    const f = {
      ...productToForm(null),
      name: ' Hinge ',
      sku: ' HNG ',
      parts_per_plate: '6',
      print_time_min: '90',
      filament_g: '30',
      materials: 'PETG:#0A6CFF',
      unit_price: '40',
    };
    const { problems, body } = productFormResult(f);
    expect(problems).toEqual({});
    expect(body).toEqual({
      name: 'Hinge',
      sku: 'HNG',
      description: '',
      file_id: null,
      parts_per_plate: 6,
      print_time_min: 90,
      filament_g: 30,
      materials: ['PETG:#0A6CFF'],
      printer_models: [],
      unit_price: 40,
      active: true,
      notes: '',
    });
    // No SKU is null, not an empty string: several products may have none.
    expect(productFormResult({ ...f, sku: '  ' }).body?.sku).toBeNull();
    expect(productFormResult({ ...f, unit_price: '' }).body?.unit_price).toBeNull();
    expect(productFormResult({ ...f, file_id: '7', print_time_min: '', filament_g: '' }).body).toMatchObject({
      file_id: 7,
      print_time_min: null,
      filament_g: null,
    });
  });

  it('names each problem and gives no request while there is one', () => {
    const f = {
      ...productToForm(null),
      name: '',
      parts_per_plate: '0',
      print_time_min: '0',
      filament_g: '25000',
      materials: 'PLA#fff',
      unit_price: '12,50',
    };
    const { problems, body } = productFormResult(f);
    expect(body).toBeNull();
    expect(Object.keys(problems).sort()).toEqual(['filament_g', 'materials', 'name', 'parts_per_plate', 'print_time_min', 'unit_price']);
    expect(problems.materials).toContain('PLA#fff');
    expect(productFormResult({ ...productToForm(null), name: 'x', sku: 's'.repeat(49) }).problems.sku).toBeDefined();
  });

  it('knows when the print figures changed, so a suggested price would be stale', () => {
    const p = product({ print_time_min: 90, materials: ['PLA'] });
    const f = productToForm(p);
    expect(figuresChanged(f, p)).toBe(false);
    expect(figuresChanged({ ...f, name: 'Renamed', unit_price: '9', notes: 'x' }, p)).toBe(false);
    expect(figuresChanged({ ...f, materials: ' PLA ,' }, p)).toBe(false);
    expect(figuresChanged({ ...f, parts_per_plate: '12' }, p)).toBe(true);
    expect(figuresChanged({ ...f, print_time_min: '' }, p)).toBe(true);
    expect(figuresChanged({ ...f, filament_g: '40' }, p)).toBe(true);
    expect(figuresChanged({ ...f, file_id: '' }, p)).toBe(true);
    expect(figuresChanged({ ...f, materials: 'PETG' }, p)).toBe(true);
    // A product that does not exist yet has no saved figures at all.
    expect(figuresChanged(productToForm(null), null)).toBe(true);
  });
});
