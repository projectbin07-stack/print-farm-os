/**
 * What the product, order and quote pages work out themselves, kept free of I/O so it can
 * be tested. Costs always come from the server; this file only does arithmetic on them
 * (plates for a quantity, amounts, draft totals while editing, margins) and never fills in
 * a figure the server reported as unknown.
 */
import type {
  OrderLineBody,
  OrderProgress,
  OrderTotals,
  PartCost,
  PlateSource,
  Product,
  ProductBody,
  SalesOrder,
  SalesOrderBody,
  SalesOrderLine,
  SalesOrderStatus,
} from '../api/commerce';
import { isoToLocalInput, localInputToIso } from './format';
import type { StatusLabel, Tone } from './status';

// ---------- statuses ----------

export const ORDER_STATUSES: SalesOrderStatus[] = ['quote', 'open', 'in_production', 'ready', 'shipped', 'cancelled'];

export const ORDER_STATUS_LABELS: Record<SalesOrderStatus, StatusLabel> = {
  quote: { label: 'Quote', tone: 'neutral' },
  open: { label: 'Open', tone: 'neutral' },
  in_production: { label: 'In production', tone: 'info' },
  ready: { label: 'Ready', tone: 'ok' },
  shipped: { label: 'Shipped', tone: 'ok' },
  cancelled: { label: 'Cancelled', tone: 'bad' },
};

/** Label for a status, with a readable fallback for one a newer server may add. */
export function orderStatusLabel(status: string): StatusLabel {
  return (
    (ORDER_STATUS_LABELS as Record<string, StatusLabel>)[status] ?? {
      label: status.replace(/_/g, ' '),
      tone: 'neutral',
    }
  );
}

/** Orders per status, plus `all`. */
export function statusCounts(orders: { status: string }[]): Record<string, number> {
  const counts: Record<string, number> = { all: orders.length };
  for (const o of orders) counts[o.status] = (counts[o.status] ?? 0) + 1;
  return counts;
}

export type OrderAction = 'accept' | 'release' | 'mark_ready' | 'mark_shipped' | 'reopen' | 'cancel' | 'delete';

/** The actions that make sense for an order in its current status: one main step, then the rest. */
export function orderActions(o: Pick<SalesOrder, 'status' | 'releasable'>): {
  primary: OrderAction | null;
  secondary: OrderAction[];
} {
  switch (o.status) {
    case 'quote':
      return { primary: 'accept', secondary: ['cancel', 'delete'] };
    case 'open':
      return { primary: o.releasable ? 'release' : null, secondary: ['mark_ready', 'cancel', 'delete'] };
    case 'in_production':
      return { primary: o.releasable ? 'release' : null, secondary: ['mark_ready', 'cancel'] };
    case 'ready':
      return { primary: 'mark_shipped', secondary: o.releasable ? ['release', 'cancel'] : ['cancel'] };
    case 'shipped':
      return { primary: null, secondary: ['delete'] };
    case 'cancelled':
      return { primary: null, secondary: ['reopen', 'delete'] };
    default:
      return { primary: null, secondary: [] };
  }
}

/** Past its due date while there is still something to make. Quotes are never overdue. */
export function isOverdue(o: Pick<SalesOrder, 'status' | 'due_at'>, now: Date): boolean {
  if (!o.due_at || (o.status !== 'open' && o.status !== 'in_production')) return false;
  const due = new Date(o.due_at);
  return !Number.isNaN(due.getTime()) && due < now;
}

/** A quote whose validity date has passed. */
export function isExpired(o: Pick<SalesOrder, 'status' | 'valid_until'>, now: Date): boolean {
  if (o.status !== 'quote' || !o.valid_until) return false;
  const until = new Date(o.valid_until);
  return !Number.isNaN(until.getTime()) && until < now;
}

export interface ProgressView {
  done: number;
  total: number;
  unit: 'parts' | 'plates';
}

/**
 * How far production is: parts when the order has product lines, plates when jobs were only
 * linked to it from the queue, null when there is nothing to make.
 */
export function orderProgress(p: OrderProgress): ProgressView | null {
  if (p.parts > 0) return { done: p.parts_done, total: p.parts, unit: 'parts' };
  if (p.copies > 0) return { done: p.copies_done, total: p.copies, unit: 'plates' };
  return null;
}

/**
 * Propose the next reference after the newest one that ends in a number (Q-0041 -> Q-0042),
 * skipping any already in use. Null when no reference ends in a number: nothing is invented.
 */
export function nextReference(newestFirst: string[], taken: string[] = newestFirst): string | null {
  const used = new Set(taken.map((r) => r.trim().toLowerCase()));
  for (const ref of newestFirst) {
    const m = /^(.*?)(\d{1,12})$/.exec(ref.trim());
    if (!m) continue;
    const prefix = m[1];
    const width = m[2].length;
    let n = Number(m[2]);
    for (let tries = 0; tries < 10_000; tries++) {
      n += 1;
      const candidate = `${prefix}${String(n).padStart(width, '0')}`;
      if (!used.has(candidate.toLowerCase())) return candidate.length <= 64 ? candidate : null;
    }
    return null;
  }
  return null;
}

// ---------- numbers ----------

export function round2(v: number): number {
  return Math.round((v + Number.EPSILON) * 100) / 100;
}

/** An amount with two decimals and thousands separators, like the printed quote: 1,593.00. */
export function formatAmount(v: number | null | undefined): string | null {
  if (v == null || !Number.isFinite(v)) return null;
  const rounded = round2(Math.abs(v));
  const [whole, frac] = rounded.toFixed(2).split('.');
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  const negative = v < 0 && rounded !== 0;
  return `${negative ? '-' : ''}${grouped}.${frac}`;
}

export function formatCurrency(v: number | null | undefined, currency: string): string | null {
  const amount = formatAmount(v);
  return amount == null ? null : `${amount} ${currency}`;
}

/** Every figure of one part's cost. A figure the server could not work out is 0 here. */
export function costFigures(cost: PartCost): number[] {
  return [cost.material, cost.electricity, cost.machine, cost.labour, cost.failure_allowance, cost.total ?? 0];
}

/**
 * Decimals for the figures of one part's cost. Cents are enough unless they would hide a
 * figure: the electricity of a clip that costs 0.11 to make is 0.0022, not 0.00.
 */
export function costDecimals(figures: (number | null | undefined)[]): 2 | 4 {
  return figures.some((v) => v != null && Number.isFinite(v) && v !== 0 && Math.abs(v) < 0.005) ? 4 : 2;
}

/** A per-part cost at the precision `costDecimals` chose for its breakdown. */
export function formatUnitCost(v: number | null | undefined, decimals: 2 | 4): string | null {
  if (v == null || !Number.isFinite(v)) return null;
  return decimals === 2 ? formatAmount(v) : v.toFixed(4);
}

/** A percentage the server already expressed in percent: 58.4 -> "58.4%". */
export function formatPercent(v: number | null | undefined): string | null {
  if (v == null || !Number.isFinite(v)) return null;
  return `${v.toFixed(1)}%`;
}

export type Parsed = { ok: true; value: number | null } | { ok: false };

/**
 * A money or percentage field. Empty means "not set". Anything else must be a plain
 * non-negative number: "1,200" is rejected rather than read as 1.2 or 1200.
 */
export function parseMoney(text: string): Parsed {
  const t = text.trim();
  if (t === '') return { ok: true, value: null };
  if (!/^(\d+(\.\d*)?|\.\d+)$/.test(t)) return { ok: false };
  const n = Number(t);
  return Number.isFinite(n) ? { ok: true, value: n } : { ok: false };
}

/** A quantity or parts-per-plate field: a whole number from 1 to `max`, else null. */
export function parseCount(text: string, max = 1_000_000): number | null {
  const t = text.trim();
  if (!/^\d{1,9}$/.test(t)) return null;
  const n = Number(t);
  return n >= 1 && n <= max ? n : null;
}

// ---------- plates and amounts ----------

/** Whole plates needed for a quantity: a plate that is only partly needed is still printed. */
export function platesNeeded(quantity: number | null | undefined, partsPerPlate: number | null | undefined): number | null {
  if (quantity == null || !Number.isFinite(quantity) || quantity < 1) return null;
  if (partsPerPlate == null || !Number.isFinite(partsPerPlate)) return null;
  return Math.ceil(quantity / Math.max(1, partsPerPlate));
}

/** Parts the whole plates yield beyond the quantity ordered. */
export function spareParts(quantity: number | null | undefined, partsPerPlate: number | null | undefined): number | null {
  const plates = platesNeeded(quantity, partsPerPlate);
  if (plates == null || quantity == null || partsPerPlate == null) return null;
  return plates * Math.max(1, partsPerPlate) - quantity;
}

export function lineAmount(quantity: number | null | undefined, unitPrice: number | null | undefined): number | null {
  if (quantity == null || unitPrice == null) return null;
  return round2(quantity * unitPrice);
}

/**
 * The unit price a line will have once saved: what was typed, else the product's catalogue
 * price (the server fills that in for a product line left without a price).
 */
export function effectiveUnitPrice(typed: number | null, product: Pick<Product, 'unit_price'> | null | undefined): number | null {
  return typed ?? product?.unit_price ?? null;
}

export interface PricedLine {
  quantity: number;
  unit_price: number | null;
}

/** The order's money as the server will compute it, for a draft that is not saved yet. */
export function draftTotals(lines: PricedLine[], agreedTotal: number | null, taxPct: number, taxLabel: string): OrderTotals {
  const priced = lines.filter((l) => l.unit_price != null);
  // As the server does it: each line in whole cents, then the sum; tax rounded once on the net.
  const linesNet = round2(priced.reduce((sum, l) => sum + round2(l.quantity * (l.unit_price ?? 0)), 0));
  let net = linesNet;
  let adjustment = 0;
  let allPriced = priced.length === lines.length && lines.length > 0;
  if (agreedTotal != null) {
    net = round2(agreedTotal);
    adjustment = lines.length > 0 ? net - linesNet : 0;
    allPriced = true;
  }
  const tax = round2((net * taxPct) / 100);
  return {
    lines_net: round2(linesNet),
    adjustment: round2(adjustment),
    net: round2(net),
    tax_pct: taxPct,
    tax_label: taxLabel,
    tax: round2(tax),
    gross: round2(net + tax),
    priced: allPriced,
  };
}

// ---------- margins ----------

/** Margin as a share of the price, in percent with one decimal. Null without both figures. */
export function marginPct(price: number | null | undefined, cost: number | null | undefined): number | null {
  if (price == null || cost == null || !(price > 0)) return null;
  return Math.round(((price - cost) / price) * 1000) / 10;
}

export type MarginKind = 'unknown' | 'loss' | 'below_target' | 'on_target';

export interface MarginClass {
  kind: MarginKind;
  /** Always shown next to the figure: the tone alone never carries the meaning. */
  label: string;
  tone: Tone;
}

export function classifyMargin(margin: number | null | undefined, targetPct: number): MarginClass {
  if (margin == null || !Number.isFinite(margin)) return { kind: 'unknown', label: 'Unknown', tone: 'neutral' };
  if (margin < 0) return { kind: 'loss', label: 'Loss', tone: 'bad' };
  if (margin < targetPct) return { kind: 'below_target', label: 'Below target', tone: 'warn' };
  return { kind: 'on_target', label: 'On target', tone: 'ok' };
}

// ---------- costs ----------

/** "print time and filament weight" from the server's list of missing figures. */
export function missingList(missing: string[]): string {
  if (missing.length <= 1) return missing[0] ?? '';
  return `${missing.slice(0, -1).join(', ')} and ${missing[missing.length - 1]}`;
}

/** Why a cost is unknown, as a sentence fragment: "print time is unknown". */
export function missingReason(missing: string[]): string {
  if (missing.length === 0) return 'a figure is unknown';
  return `${missingList(missing)} ${missing.length === 1 ? 'is' : 'are'} unknown`;
}

export type CostState = 'known' | 'unknown' | 'not_costed';

export interface CostRow {
  key: 'material' | 'electricity' | 'machine' | 'labour' | 'failure_allowance';
  label: string;
  /** Null unless `state` is `known`. */
  value: number | null;
  state: CostState;
  /** Why the value is not shown, when it is not. */
  note: string | null;
}

/**
 * The parts of a cost, per part. A part the server could not work out (it reports 0 for it
 * while a figure is missing) is shown as unknown, not as 0.
 */
export function costRows(cost: PartCost, opts: { electricityCosted: boolean; failureAllowancePct: number }): CostRow[] {
  const noTime = cost.missing.includes('print time');
  const noWeight = cost.missing.includes('filament weight');
  const row = (key: CostRow['key'], label: string, unknownBecause: string | null): CostRow =>
    unknownBecause
      ? { key, label, value: null, state: 'unknown', note: unknownBecause }
      : { key, label, value: cost[key], state: 'known', note: null };
  const electricity: CostRow = noTime
    ? row('electricity', 'Electricity', 'print time is unknown')
    : opts.electricityCosted
      ? row('electricity', 'Electricity', null)
      : {
          key: 'electricity',
          label: 'Electricity',
          value: null,
          state: 'not_costed',
          note: 'not costed: set the measured printer wattage in Settings',
        };
  const allowance = Number.isFinite(opts.failureAllowancePct) ? ` (${opts.failureAllowancePct}%)` : '';
  return [
    row('material', 'Filament', noWeight ? 'filament weight is unknown' : null),
    electricity,
    row('machine', 'Machine time', noTime ? 'print time is unknown' : null),
    row('labour', 'Labour (plate change)', null),
    row('failure_allowance', `Failure allowance${allowance}`, cost.complete ? null : missingReason(cost.missing)),
  ];
}

export function plateSourceLabel(source: PlateSource | null, fileName: string | null): string {
  switch (source) {
    case 'file':
      return fileName ? `from ${fileName}` : 'from the sliced file';
    case 'manual':
      return 'entered by hand';
    case 'mixed':
      return fileName ? `${fileName}, with overrides` : 'sliced file with overrides';
    default:
      return 'no print figures yet';
  }
}

/**
 * Estimated cost of an order line while the order is being edited. A saved line keeps the
 * server's figure unless its quantity changed; a new or resized line is whole plates times
 * the product's cost per plate. Null when that cost is unknown, and for lines without a product.
 */
export function draftLineCost(args: {
  quantity: number | null;
  saved: Pick<SalesOrderLine, 'quantity' | 'released' | 'cost'> | null | undefined;
  product: Pick<Product, 'parts_per_plate' | 'cost'> | null | undefined;
  isProduct: boolean;
}): number | null {
  const { quantity, saved, product, isProduct } = args;
  if (!isProduct) return null;
  if (saved && (saved.released || saved.quantity === quantity)) return saved.cost;
  if (quantity == null || !product || product.cost.per_plate == null) return null;
  const plates = platesNeeded(quantity, product.parts_per_plate);
  return plates == null ? null : round2(plates * product.cost.per_plate);
}

/** Jobs queued straight on the order, without an order line. */
export function looseJobCount(order: Pick<SalesOrder, 'progress' | 'lines'>): number {
  return Math.max(0, order.progress.jobs - order.lines.reduce((n, l) => n + l.job_ids.length, 0));
}

/**
 * Estimated production cost of the draft: its product lines plus the jobs queued straight on
 * the order. Null when any part is unknown, or when there is nothing to produce.
 */
export function draftEstimate(
  order: Pick<SalesOrder, 'progress' | 'lines' | 'costing'>,
  productLineCosts: (number | null)[],
): number | null {
  const loose = looseJobCount(order);
  let looseCost = 0;
  if (loose > 0) {
    // The server's estimate covers lines and loose jobs: what is not on a line is theirs.
    const saved = order.lines.filter((l) => l.product_id != null);
    if (order.costing.estimated_cost == null || saved.some((l) => l.cost == null)) return null;
    looseCost = order.costing.estimated_cost - saved.reduce((sum, l) => sum + (l.cost ?? 0), 0);
  }
  if (productLineCosts.length === 0 && loose === 0) return null;
  if (productLineCosts.some((c) => c == null)) return null;
  return round2(productLineCosts.reduce<number>((sum, c) => sum + (c ?? 0), 0) + looseCost);
}

// ---------- the order editor ----------

export interface DraftLine {
  /** Stable key for the list: `id:<n>` for a saved line, `new:<n>` otherwise. */
  key: string;
  id: number | null;
  product_id: number | null;
  description: string;
  quantity: string;
  unit_price: string;
}

export interface OrderDraft {
  reference: string;
  customer_name: string;
  customer_email: string;
  /** Value of a datetime-local input. */
  due_at: string;
  /** Value of a date input (YYYY-MM-DD, local). */
  valid_until: string;
  /** Agreed net total; empty means "the sum of the lines". */
  price: string;
  tax_pct: string;
  notes: string;
  lines: DraftLine[];
}

const pad = (n: number) => String(n).padStart(2, '0');

/** ISO time -> value of a date input, in local time. */
export function isoToLocalDate(iso: string | null | undefined): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/** Value of a date input -> ISO time at the end of that local day, or null. */
export function localDateToIso(value: string): string | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!m) return null;
  const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]), 23, 59, 0, 0);
  return Number.isNaN(d.getTime()) ? null : d.toISOString();
}

function numberText(v: number | null | undefined): string {
  return v == null ? '' : String(v);
}

/** A stored amount as the text of its input: two decimals, more only where the amount has them. */
export function moneyText(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return '';
  const fixed = v.toFixed(2);
  return Number(fixed) === v ? fixed : String(v);
}

export function toDraft(o: SalesOrder): OrderDraft {
  return {
    reference: o.reference,
    customer_name: o.customer_name,
    customer_email: o.customer_email,
    due_at: isoToLocalInput(o.due_at),
    valid_until: isoToLocalDate(o.valid_until),
    price: moneyText(o.price),
    tax_pct: numberText(o.tax_pct),
    notes: o.notes,
    lines: o.lines.map((l) => ({
      key: `id:${l.id}`,
      id: l.id,
      product_id: l.product_id,
      description: l.description,
      quantity: String(l.quantity),
      unit_price: moneyText(l.unit_price),
    })),
  };
}

export function sameDraft(a: OrderDraft, b: OrderDraft): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}

export interface LineProblems {
  description?: string;
  quantity?: string;
  unit_price?: string;
}

export interface DraftProblems {
  reference?: string;
  price?: string;
  tax_pct?: string;
  /** By line key. */
  lines: Record<string, LineProblems>;
  /** How many fields need fixing. */
  count: number;
}

/** What stops a draft from being saved, field by field, in words the form can show. */
export function draftProblems(d: OrderDraft): DraftProblems {
  const out: DraftProblems = { lines: {}, count: 0 };
  if (!d.reference.trim()) out.reference = 'Enter a reference.';
  else if (d.reference.trim().length > 64) out.reference = 'At most 64 characters.';
  if (!parseMoney(d.price).ok) out.price = 'The agreed total must be an amount such as 1200 or 1200.50, or empty.';
  const tax = parseMoney(d.tax_pct);
  if (!tax.ok || tax.value == null) out.tax_pct = 'The tax rate must be a number from 0 to 100 (0 for no tax).';
  else if (tax.value > 100) out.tax_pct = 'The tax rate cannot be more than 100.';
  for (const line of d.lines) {
    const p: LineProblems = {};
    if (line.product_id == null && !line.description.trim()) p.description = 'Describe what this line is for.';
    else if (line.description.trim().length > 255) p.description = 'The description can have at most 255 characters.';
    if (parseCount(line.quantity) == null) p.quantity = 'The quantity must be a whole number, 1 or more.';
    if (!parseMoney(line.unit_price).ok) p.unit_price = 'The unit price must be an amount such as 12 or 12.50, or empty.';
    if (Object.keys(p).length > 0) out.lines[line.key] = p;
  }
  out.count =
    (out.reference ? 1 : 0) +
    (out.price ? 1 : 0) +
    (out.tax_pct ? 1 : 0) +
    Object.values(out.lines).reduce((n, p) => n + Object.keys(p).length, 0);
  return out;
}

function moneyValue(text: string): number | null {
  const p = parseMoney(text);
  return p.ok ? p.value : null;
}

/**
 * The request that saves a draft. Dates the user did not touch go back exactly as the server
 * sent them (the inputs hold less precision), and an untouched validity date is not sent.
 */
export function draftBody(d: OrderDraft, order: SalesOrder): SalesOrderBody {
  const lines: OrderLineBody[] = d.lines.map((l) => ({
    id: l.id,
    product_id: l.product_id,
    description: l.description.trim(),
    quantity: parseCount(l.quantity) ?? 1,
    unit_price: moneyValue(l.unit_price),
  }));
  const body: SalesOrderBody = {
    reference: d.reference.trim(),
    customer_name: d.customer_name.trim(),
    customer_email: d.customer_email.trim(),
    due_at: d.due_at === isoToLocalInput(order.due_at) ? order.due_at : localInputToIso(d.due_at),
    price: moneyValue(d.price),
    notes: d.notes,
    tax_pct: moneyValue(d.tax_pct),
    lines,
  };
  if (d.valid_until !== isoToLocalDate(order.valid_until)) body.valid_until = localDateToIso(d.valid_until);
  return body;
}

/** A line can only be taken off an order while it has no jobs at all, cancelled ones included. */
export function lineHasJobs(lineId: number | null, jobs: { order_line_id?: number | null }[]): boolean {
  return lineId != null && jobs.some((j) => j.order_line_id === lineId);
}

// ---------- the product form ----------

export const SPOOL_RE = /^[A-Za-z0-9+\- ]{2,24}(:#[0-9A-Fa-f]{6})?$/;

export function parseMaterials(text: string): string[] {
  return text
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);
}

export interface ProductForm {
  name: string;
  sku: string;
  description: string;
  file_id: string;
  parts_per_plate: string;
  print_time_min: string;
  filament_g: string;
  materials: string;
  printer_models: string[];
  unit_price: string;
  active: boolean;
  notes: string;
}

export function productToForm(p: Product | null): ProductForm {
  return {
    name: p?.name ?? '',
    sku: p?.sku ?? '',
    description: p?.description ?? '',
    file_id: p?.file_id != null ? String(p.file_id) : '',
    parts_per_plate: String(p?.parts_per_plate ?? 1),
    print_time_min: numberText(p?.print_time_min),
    filament_g: numberText(p?.filament_g),
    materials: (p?.materials ?? []).join(', '),
    printer_models: p?.printer_models ?? [],
    unit_price: moneyText(p?.unit_price),
    active: p?.active ?? true,
    notes: p?.notes ?? '',
  };
}

export type ProductProblems = Partial<Record<'name' | 'sku' | 'parts_per_plate' | 'print_time_min' | 'filament_g' | 'materials' | 'unit_price', string>>;

/** Check the product form; `body` is the request when nothing needs fixing. */
export function productFormResult(f: ProductForm): { problems: ProductProblems; body: ProductBody | null } {
  const problems: ProductProblems = {};
  const name = f.name.trim();
  if (!name) problems.name = 'Enter a name.';
  else if (name.length > 128) problems.name = 'At most 128 characters.';
  const sku = f.sku.trim();
  if (sku.length > 48) problems.sku = 'At most 48 characters.';
  const parts = parseCount(f.parts_per_plate, 100_000);
  if (parts == null) problems.parts_per_plate = 'A whole number, 1 or more.';
  const time = parseMoney(f.print_time_min);
  if (!time.ok || (time.value != null && time.value <= 0)) problems.print_time_min = 'Minutes, more than 0, or leave it empty.';
  const grams = parseMoney(f.filament_g);
  if (!grams.ok || (grams.value != null && (grams.value <= 0 || grams.value > 20_000))) {
    problems.filament_g = 'Grams, more than 0 and at most 20000, or leave it empty.';
  }
  const materials = parseMaterials(f.materials);
  const bad = materials.find((m) => !SPOOL_RE.test(m));
  if (bad) problems.materials = `“${bad}” must look like PLA or PLA:#161616.`;
  const price = parseMoney(f.unit_price);
  if (!price.ok) problems.unit_price = 'An amount such as 12 or 12.50, or leave it empty.';
  if (Object.keys(problems).length > 0 || parts == null || !time.ok || !grams.ok || !price.ok) {
    return { problems, body: null };
  }
  return {
    problems,
    body: {
      name,
      sku: sku || null,
      description: f.description.trim(),
      file_id: f.file_id ? Number(f.file_id) : null,
      parts_per_plate: parts,
      print_time_min: time.value,
      filament_g: grams.value,
      materials,
      printer_models: f.printer_models,
      unit_price: price.value,
      active: f.active,
      notes: f.notes,
    },
  };
}

/**
 * True when the form's print figures differ from the saved product's: the server's cost and
 * suggested price were worked out for the saved figures and no longer apply.
 */
export function figuresChanged(f: ProductForm, p: Product | null): boolean {
  if (!p) return true;
  const saved = productToForm(p);
  return (
    f.file_id !== saved.file_id ||
    f.parts_per_plate.trim() !== saved.parts_per_plate ||
    f.print_time_min.trim() !== saved.print_time_min ||
    f.filament_g.trim() !== saved.filament_g ||
    parseMaterials(f.materials).join(',') !== parseMaterials(saved.materials).join(',')
  );
}
