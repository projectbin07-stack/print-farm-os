import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { errorMessage } from '../api/client';
import { commerce, type OrderTotals, type Product, type SalesOrder, type SalesOrderLine } from '../api/commerce';
import type { FarmSettings, Job } from '../api/types';
import { Button } from '../components/Button';
import { useConfirm } from '../components/Dialog';
import { Empty } from '../components/Empty';
import { Field } from '../components/Field';
import { Icon } from '../components/Icon';
import { Na } from '../components/Na';
import { OrderForecast } from '../components/OrderForecast';
import { Pill, StatusPill, Tag } from '../components/Pill';
import { ProgressBar } from '../components/ProgressBar';
import { Skeleton, SkeletonRows } from '../components/Skeleton';
import { Table } from '../components/Table';
import { useToast } from '../components/Toast';
import {
  draftBody,
  draftEstimate,
  draftLineCost,
  draftProblems,
  draftTotals,
  effectiveUnitPrice,
  formatAmount,
  formatCurrency,
  isExpired,
  isOverdue,
  lineAmount,
  lineHasJobs,
  looseJobCount,
  marginPct,
  missingReason,
  moneyText,
  orderActions,
  orderStatusLabel,
  parseCount,
  parseMoney,
  platesNeeded,
  sameDraft,
  toDraft,
  type DraftLine,
  type LineProblems,
  type OrderAction,
  type OrderDraft,
} from '../lib/commerce';
import { formatDate, formatDateTime } from '../lib/format';
import { JOB_LABELS, labelOf } from '../lib/status';
import { useApi } from '../lib/useApi';
import { useLive } from '../live/store';
import { MarginBadge, MarginFigure, Unknown } from './Products';
import '../styles/commerce.css';

const DIRTY_FIRST = 'Save or discard your changes first.';

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

/** Everything the editor shows for one draft line, worked out once per render. */
interface LineView {
  line: DraftLine;
  saved: SalesOrderLine | undefined;
  product: Product | undefined;
  isProduct: boolean;
  quantity: number | null;
  /** The price the line will have once saved: typed, else the catalogue price. */
  price: number | null;
  amount: number | null;
  /** Released: the server refuses a new product or quantity once the line has plates. */
  locked: boolean;
  /** Released and every plate is printed. */
  finished: boolean;
  /** No job at all points at the line, so it can be taken off the order. */
  removable: boolean;
  perPlate: number | null;
  plates: number | null;
  spare: number | null;
  cost: number | null;
  problems: LineProblems | undefined;
}

function viewOf(
  line: DraftLine,
  savedLines: Map<number, SalesOrderLine>,
  products: Map<number, Product>,
  jobs: Job[],
  problems: LineProblems | undefined,
): LineView {
  const saved = line.id != null ? savedLines.get(line.id) : undefined;
  const isProduct = line.product_id != null;
  const product = line.product_id != null ? products.get(line.product_id) : undefined;
  const quantity = parseCount(line.quantity);
  const typed = parseMoney(line.unit_price);
  const price = effectiveUnitPrice(typed.ok ? typed.value : null, isProduct ? product : null);
  const locked = !!saved?.released;
  const perPlate = (locked ? saved?.parts_per_plate : (product?.parts_per_plate ?? saved?.parts_per_plate)) ?? null;
  const plates = locked ? (saved?.plates ?? null) : platesNeeded(quantity, perPlate);
  const spare = plates != null && perPlate != null && quantity != null ? Math.max(0, plates * perPlate - quantity) : null;
  return {
    line,
    saved,
    product,
    isProduct,
    quantity,
    price,
    amount: lineAmount(quantity, price),
    locked,
    finished: locked && !!saved?.plates && saved.plates_done >= saved.plates,
    removable: !lineHasJobs(line.id, jobs),
    perPlate,
    plates,
    spare,
    cost: draftLineCost({ quantity, saved, product, isProduct }),
    problems,
  };
}

/** Why the cost of the draft is incomplete, one sentence per cause. */
function costGaps(views: LineView[], order: SalesOrder): string[] {
  const gaps = new Set<string>();
  for (const v of views) {
    if (!v.isProduct || v.cost != null || v.quantity == null) continue;
    const name = v.product?.name ?? v.line.description ?? 'A line';
    if (!v.product) gaps.add(`${name}: its product is no longer in the catalogue.`);
    else if (v.product.cost.per_plate == null) gaps.add(`${name}: ${missingReason(v.product.cost.missing)}.`);
    else gaps.add(`${name}: a job queued for it has no print time or filament weight.`);
  }
  if (gaps.size === 0 && looseJobCount(order) > 0 && order.costing.estimated_cost == null) {
    gaps.add('A job queued for this order without a line has no print time or filament weight.');
  }
  return [...gaps];
}

const ACTION_LABELS: Record<OrderAction, string> = {
  accept: 'Accept quote',
  release: 'Release to production',
  mark_ready: 'Mark ready',
  mark_shipped: 'Mark shipped',
  reopen: 'Reopen',
  cancel: 'Cancel order',
  delete: 'Delete',
};

function OrderDetail({ oid }: { oid: number }) {
  const q = useApi<SalesOrder>(`/orders/${oid}`);
  const jobsQ = useApi<Job[]>('/jobs');
  const productsQ = useApi<Product[]>(commerce.products(true));
  const settings = useApi<FarmSettings>('/settings');
  const live = useLive();
  const navigate = useNavigate();
  const confirm = useConfirm();
  const toast = useToast();

  const order = q.data && q.data.id === oid ? q.data : undefined;
  const [draft, setDraft] = useState<OrderDraft | null>(null);
  const [tried, setTried] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [busy, setBusy] = useState<OrderAction | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [pick, setPick] = useState('');
  const [focusId, setFocusId] = useState<string | null>(null);
  const nextKey = useRef(1);

  // The draft follows the server's order until the user changes something; after that it is
  // theirs until they save or discard, whatever a background refresh brings.
  const saved = useMemo(() => (order ? toDraft(order) : null), [order]);
  const lastSaved = useRef<OrderDraft | null>(null);
  useEffect(() => {
    if (!saved) return;
    const before = lastSaved.current;
    lastSaved.current = saved;
    setDraft((d) => (d == null || before == null || sameDraft(d, before) ? saved : d));
  }, [saved]);
  const dirty = draft != null && saved != null && !sameDraft(draft, saved);

  // Prints finishing change the order's progress and status.
  const { reload: reloadOrder, setData: setOrder } = q;
  const { reload: reloadJobs } = jobsQ;
  useEffect(() => {
    if (live.eventSeq === 0) return;
    const t = setTimeout(() => {
      void reloadOrder();
      void reloadJobs();
    }, 400);
    return () => clearTimeout(t);
  }, [live.eventSeq, reloadOrder, reloadJobs]);

  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [dirty]);

  useEffect(() => {
    if (!focusId) return;
    const el = document.getElementById(focusId);
    if (el instanceof HTMLInputElement) {
      el.focus();
      el.select();
    }
    setFocusId(null);
  }, [focusId]);

  const products = useMemo(() => new Map((productsQ.data ?? []).map((p) => [p.id, p])), [productsQ.data]);
  const savedLines = useMemo(() => new Map((order?.lines ?? []).map((l) => [l.id, l])), [order]);
  const orderJobs = useMemo(() => (jobsQ.data ?? []).filter((j) => j.order_id === oid), [jobsQ.data, oid]);

  if (q.error && !order) {
    return (
      <div className="page">
        <div className="notice" data-tone="bad" role="alert">
          <Icon name="alert" size={14} />
          <span>Could not open this order: {q.error}</span>
        </div>
        <Link to="/orders">Back to orders</Link>
      </div>
    );
  }
  if (!order || !draft) {
    return (
      <div className="page" aria-busy="true">
        <div className="page-head">
          <div className="co-crumb">
            <Link to="/orders" className="small">
              Orders
            </Link>
            <span className="faint">/</span>
            <Skeleton width={160} height={20} />
          </div>
        </div>
        <div className="card">
          <SkeletonRows rows={4} cols={4} />
        </div>
      </div>
    );
  }

  const currency = settings.data?.currency ?? '';
  const target = settings.data?.margin_pct ?? 0;
  const isQuote = order.status === 'quote';
  const status = orderStatusLabel(order.status);
  const now = new Date();
  const overdue = isOverdue(order, now);
  const expired = isExpired(order, now);

  const problems = draftProblems(draft);
  const views = draft.lines.map((l) => viewOf(l, savedLines, products, orderJobs, problems.lines[l.key]));
  const agreed = parseMoney(draft.price);
  const tax = parseMoney(draft.tax_pct);
  const taxPct = tax.ok && tax.value != null && tax.value <= 100 ? tax.value : order.tax_pct;
  const totals: OrderTotals = dirty
    ? draftTotals(
        views.flatMap((v) => (v.quantity != null ? [{ quantity: v.quantity, unit_price: v.price }] : [])),
        agreed.ok ? agreed.value : order.price,
        taxPct,
        order.totals.tax_label,
      )
    : order.totals;
  const productViews = views.filter((v) => v.isProduct);
  const estimated = dirty
    ? draftEstimate(
        order,
        productViews.map((v) => v.cost),
      )
    : order.costing.estimated_cost;
  const margin = dirty ? (totals.priced ? marginPct(totals.net, estimated) : null) : order.costing.estimated_margin_pct;
  const nothingToProduce = productViews.length === 0 && looseJobCount(order) === 0;
  const gaps = costGaps(views, order);
  const pickable = (productsQ.data ?? []).filter((p) => p.active);
  const actions = orderActions(order);
  const unreleased = order.lines.filter((l) => l.product_id != null && !l.released);
  const unreleasedPlates = unreleased.reduce((n, l) => n + (l.plates_to_release ?? l.plates ?? 0), 0);

  const setField = <K extends keyof OrderDraft>(k: K, v: OrderDraft[K]) => setDraft((d) => (d ? { ...d, [k]: v } : d));
  const setLine = (key: string, patch: Partial<DraftLine>) =>
    setDraft((d) => (d ? { ...d, lines: d.lines.map((l) => (l.key === key ? { ...l, ...patch } : l)) } : d));
  const removeLine = (key: string) => setDraft((d) => (d ? { ...d, lines: d.lines.filter((l) => l.key !== key) } : d));

  function addLine(line: Omit<DraftLine, 'key' | 'id'>, focus: 'qty' | 'desc') {
    const key = `new:${nextKey.current++}`;
    setDraft((d) => (d ? { ...d, lines: [...d.lines, { ...line, key, id: null }] } : d));
    setFocusId(`line-${key}-${focus}`);
  }
  function addProduct() {
    const p = products.get(Number(pick));
    if (!p) return;
    addLine({ product_id: p.id, description: p.name, quantity: '1', unit_price: moneyText(p.unit_price) }, 'qty');
    setPick('');
  }

  /** Take the server's answer as the new saved state and start a clean draft from it. */
  function adopt(next: SalesOrder) {
    const fresh = toDraft(next);
    lastSaved.current = fresh;
    setDraft(fresh);
    setOrder(() => next);
    setTried(false);
    setSaveError(null);
  }

  async function save() {
    if (!order || !draft) return;
    setTried(true);
    if (problems.count > 0) {
      setSaveError(null);
      return;
    }
    setSaving(true);
    setSaveError(null);
    try {
      adopt(await commerce.updateOrder(order.id, draftBody(draft, order)));
      toast.ok(`${order.reference} saved.`);
    } catch (e) {
      setSaveError(errorMessage(e));
    } finally {
      setSaving(false);
    }
  }

  function discard() {
    if (!saved) return;
    setDraft(saved);
    setTried(false);
    setSaveError(null);
  }

  async function run(action: OrderAction) {
    if (!order) return;
    const ref = order.reference;
    if (action === 'cancel') {
      const left = orderJobs.filter((j) => j.status === 'queued' || j.status === 'printing').reduce((n, j) => n + (j.copies - j.copies_done), 0);
      const ok = await confirm({
        title: `Cancel ${ref}?`,
        body:
          left > 0
            ? `Its ${plural(left, 'queued plate leaves', 'queued plates leave')} the queue. A plate that is printing right now runs to its end and stays recorded. You can reopen the order later.`
            : `The ${isQuote ? 'quote' : 'order'} is marked cancelled. You can reopen it later.`,
        confirmLabel: isQuote ? 'Cancel quote' : 'Cancel order',
        danger: true,
      });
      if (!ok) return;
    }
    if (action === 'delete') {
      const ok = await confirm({
        title: `Delete ${ref}?`,
        body: 'The order and its lines are deleted for good. Jobs and print history that belonged to it stay in the queue and the records.',
        confirmLabel: isQuote ? 'Delete quote' : 'Delete order',
        danger: true,
      });
      if (!ok) return;
    }
    setBusy(action);
    setActionError(null);
    try {
      switch (action) {
        case 'accept':
          adopt(await commerce.setStatus(order.id, 'open'));
          toast.ok(`${ref} accepted: it is now an open order.`);
          break;
        case 'release':
          adopt(await commerce.release(order.id));
          toast.ok(`Plates of ${ref} are in the queue.`, { label: 'Open the queue', onClick: () => navigate('/queue') });
          break;
        case 'mark_ready':
          adopt(await commerce.setStatus(order.id, 'ready'));
          toast.ok(`${ref} is ready.`);
          break;
        case 'mark_shipped':
          adopt(await commerce.setStatus(order.id, 'shipped'));
          toast.ok(`${ref} is shipped.`);
          break;
        case 'reopen':
          adopt(await commerce.setStatus(order.id, 'open'));
          toast.ok(`${ref} is open again.`);
          break;
        case 'cancel':
          adopt(await commerce.setStatus(order.id, 'cancelled'));
          toast.ok(`${ref} is cancelled.`);
          break;
        case 'delete':
          await commerce.deleteOrder(order.id);
          toast.ok(`Deleted ${ref}.`);
          navigate('/orders');
          return;
      }
      void reloadJobs();
    } catch (e) {
      setActionError(errorMessage(e));
    } finally {
      setBusy(null);
    }
  }

  function actionButton(action: OrderAction, primary: boolean) {
    let label = ACTION_LABELS[action];
    if (action === 'cancel' && isQuote) label = 'Cancel quote';
    if (action === 'release' && order && order.lines.some((l) => l.released)) label = 'Release remaining lines';
    const danger = action === 'cancel' || action === 'delete';
    return (
      <Button
        key={action}
        variant={primary ? 'primary' : danger ? 'danger' : 'default'}
        onClick={() => void run(action)}
        busy={busy === action}
        disabled={dirty || (busy != null && busy !== action)}
        title={dirty ? DIRTY_FIRST : undefined}
      >
        {label}
      </Button>
    );
  }

  const documentLabel = isQuote ? 'Printable quote' : 'Order confirmation';
  // Number formats are checked as they are typed (they change the totals); what is merely
  // empty is only pointed out once the user tries to save.
  const lineError = (v: LineView, field: keyof LineProblems): string | undefined => (field !== 'description' || tried ? v.problems?.[field] : undefined);

  return (
    <div className="page">
      <div className="page-head">
        <div className="co-crumb">
          <Link to="/orders" className="small">
            Orders
          </Link>
          <span className="faint">/</span>
          <h1>{order.reference}</h1>
          <Pill tone={status.tone} dot={!isQuote}>
            {status.label}
          </Pill>
          {expired && (
            <Tag tone="warn" title={`Valid until ${formatDate(order.valid_until)}`}>
              Expired
            </Tag>
          )}
          {overdue && (
            <Tag tone="bad" title={`Due ${formatDateTime(order.due_at)}`}>
              Overdue
            </Tag>
          )}
        </div>
        {actions.primary && actionButton(actions.primary, true)}
        {dirty ? (
          <Button disabled title={DIRTY_FIRST}>
            <Icon name="external" size={14} /> {documentLabel}
          </Button>
        ) : (
          <a className="btn" href={commerce.documentUrl(order.id)} target="_blank" rel="noreferrer" title="Opens a page to print or save as PDF">
            <Icon name="external" size={14} /> {documentLabel}
          </a>
        )}
        {actions.secondary.map((a) => actionButton(a, false))}
        <div className="sub">
          {order.customer_name || 'No customer'} · created {formatDate(order.created_at)}
          {order.due_at && !isQuote ? ` · due ${formatDateTime(order.due_at)}` : ''}
          {isQuote && order.valid_until ? ` · valid until ${formatDate(order.valid_until)}` : ''}
        </div>
      </div>

      {actionError && (
        <div className="notice" data-tone="bad" role="alert">
          <Icon name="alert" size={14} />
          <span>{actionError}</span>
        </div>
      )}
      {q.error && (
        <div className="notice" data-tone="warn" role="status">
          <Icon name="alert" size={14} />
          <span>Could not refresh this order: {q.error} What you see may be out of date.</span>
        </div>
      )}
      {isQuote && (
        <div className="notice" data-tone={expired ? 'warn' : 'info'}>
          <Icon name="info" size={14} />
          <span>
            {expired
              ? `This quote was valid until ${formatDate(order.valid_until)}. Set a new date under Details if it still stands.`
              : 'This is a quote: nothing is queued until the customer accepts it. Accept it to turn it into an order.'}
          </span>
        </div>
      )}
      {order.releasable && (
        <div className="notice" data-tone="info">
          <Icon name="info" size={14} />
          <span>
            {plural(unreleased.length, 'product line is', 'product lines are')} not in the queue yet. Release {unreleased.length === 1 ? 'it' : 'them'} to production to queue{' '}
            {plural(unreleasedPlates, 'plate', 'plates')}.
          </span>
        </div>
      )}

      <div className="co-order">
        <section className="card" aria-label="Lines">
          <div className="card-head">
            <h3>Lines</h3>
            <span className="small faint">{currency ? `prices in ${currency}, without tax` : 'prices without tax'}</span>
          </div>
          {views.length === 0 ? (
            <Empty compact title="No lines yet">
              Add a product from your catalogue, or a free-text line for delivery, design work or anything else you charge for.
            </Empty>
          ) : (
            <>
              <div className="co-line-head" aria-hidden="true">
                <span>Description</span>
                <span className="num">Quantity</span>
                <span className="num">Unit price</span>
                <span className="num">Amount</span>
                <span />
              </div>
              <ol className="co-lines">
                {views.map((v, i) => {
                  const { line } = v;
                  const base = `line-${line.key}`;
                  const lineMargin = marginPct(v.amount, v.cost);
                  const descError = lineError(v, 'description');
                  const qtyError = lineError(v, 'quantity');
                  const priceError = lineError(v, 'unit_price');
                  const catalogue = v.product?.unit_price;
                  return (
                    <li key={line.key} className="co-line" aria-label={`Line ${i + 1}: ${line.description || v.product?.name || 'new line'}`}>
                      <div className="co-line-main">
                        <div className="co-line-field co-desc">
                          <label htmlFor={`${base}-desc`}>Description</label>
                          <input
                            id={`${base}-desc`}
                            className="input"
                            maxLength={255}
                            value={line.description}
                            placeholder={v.isProduct ? (v.product?.name ?? 'Product') : 'e.g. Delivery, design work'}
                            aria-invalid={descError ? true : undefined}
                            aria-describedby={descError ? `${base}-desc-error` : undefined}
                            onChange={(e) => setLine(line.key, { description: e.target.value })}
                          />
                        </div>
                        <div className="co-line-field num">
                          <label htmlFor={`${base}-qty`}>Quantity</label>
                          <input
                            id={`${base}-qty`}
                            className="input tnum"
                            inputMode="numeric"
                            value={line.quantity}
                            readOnly={v.locked}
                            aria-invalid={qtyError ? true : undefined}
                            aria-describedby={qtyError ? `${base}-qty-error` : v.locked ? `${base}-lock` : undefined}
                            onChange={(e) => setLine(line.key, { quantity: e.target.value })}
                          />
                        </div>
                        <div className="co-line-field num">
                          <label htmlFor={`${base}-price`}>Unit price</label>
                          <input
                            id={`${base}-price`}
                            className="input tnum"
                            inputMode="decimal"
                            value={line.unit_price}
                            placeholder={catalogue != null ? (formatAmount(catalogue) ?? '') : ''}
                            title={catalogue != null ? `Leave empty to charge the catalogue price of ${formatAmount(catalogue)}` : undefined}
                            aria-invalid={priceError ? true : undefined}
                            aria-describedby={priceError ? `${base}-price-error` : undefined}
                            onChange={(e) => setLine(line.key, { unit_price: e.target.value })}
                          />
                        </div>
                        <div className="co-line-amount">
                          <span className="co-line-label">Amount</span>
                          {v.amount != null ? formatAmount(v.amount) : <Na reason="no price yet" />}
                        </div>
                        <Button
                          size="sm"
                          variant="ghost"
                          icon
                          aria-label={`Remove line ${i + 1}`}
                          title={v.removable ? 'Remove this line' : 'This line has jobs. Delete them in the Queue before removing the line.'}
                          disabled={!v.removable}
                          onClick={() => removeLine(line.key)}
                        >
                          <Icon name="trash" size={14} />
                        </Button>
                      </div>
                      {(descError || qtyError || priceError) && (
                        <div className="co-line-errors">
                          {descError && <span id={`${base}-desc-error`}>{descError}</span>}
                          {qtyError && <span id={`${base}-qty-error`}>{qtyError}</span>}
                          {priceError && <span id={`${base}-price-error`}>{priceError}</span>}
                        </div>
                      )}
                      {v.isProduct ? (
                        <div className="co-line-facts">
                          <span className="co-fact">
                            <Icon name="cube" size={12} />
                            {v.product ? (
                              <>
                                {v.product.name}
                                {v.product.sku ? ` · ${v.product.sku}` : ''}
                              </>
                            ) : (
                              'product no longer in the catalogue'
                            )}
                          </span>
                          {v.perPlate != null && v.plates != null && (
                            <span className="co-fact tnum">
                              {v.perPlate} per plate: {plural(v.plates, 'plate', 'plates')}
                              {v.spare ? `, ${v.spare} spare` : ''}
                            </span>
                          )}
                          {v.quantity != null && (
                            <span className="co-fact tnum">
                              cost{' '}
                              {v.cost != null ? (
                                formatAmount(v.cost)
                              ) : (
                                <Unknown
                                  inline
                                  reason={v.product && v.product.cost.per_plate == null ? missingReason(v.product.cost.missing) : 'no cost figure for this line'}
                                />
                              )}
                            </span>
                          )}
                          {lineMargin != null && (
                            <span className="co-fact tnum">
                              margin {lineMargin.toFixed(1)}% <MarginBadge margin={lineMargin} target={target} />
                            </span>
                          )}
                          {v.saved?.released && (
                            <span className="co-fact tnum">
                              <ProgressBar
                                value={v.saved.quantity > 0 ? v.saved.parts_done / v.saved.quantity : null}
                                tone={v.saved.parts_done >= v.saved.quantity ? 'ok' : 'info'}
                                label={`Parts made of line ${i + 1}`}
                              />
                              {v.saved.parts_done} / {v.saved.quantity} made · {v.saved.plates_done} / {v.saved.plates ?? 0} plates
                            </span>
                          )}
                        </div>
                      ) : (
                        <div className="co-line-facts">
                          <span className="co-fact faint">Charge or service: nothing is printed for this line.</span>
                        </div>
                      )}
                      {v.locked && (
                        <div className="co-line-note" id={`${base}-lock`}>
                          <Icon name="lock" size={12} />
                          {v.finished ? (
                            <span>Printed: the quantity can no longer change. For more parts, add another line.</span>
                          ) : (
                            <span>
                              In production: the quantity is fixed while its plates are queued. To change it, change or cancel its job in the{' '}
                              <Link to={v.saved?.job_ids.length ? `/queue?job=${v.saved.job_ids[0]}` : '/queue'}>Queue</Link>.
                            </span>
                          )}
                        </div>
                      )}
                    </li>
                  );
                })}
              </ol>
            </>
          )}
          <div className="co-add">
            <Field
              label="Add a product"
              hint={
                productsQ.error ? (
                  `Could not load the catalogue: ${productsQ.error}`
                ) : productsQ.data && pickable.length === 0 ? (
                  <>
                    No active products yet. <Link to="/products">Create one</Link> first.
                  </>
                ) : undefined
              }
            >
              {(p) => (
                <div className="co-input-action">
                  <select {...p} className="select" value={pick} onChange={(e) => setPick(e.target.value)} disabled={pickable.length === 0}>
                    <option value="">Choose from the catalogue…</option>
                    {pickable.map((x) => (
                      <option key={x.id} value={x.id}>
                        {x.name}
                        {x.sku ? ` (${x.sku})` : ''}
                        {x.unit_price != null ? ` · ${formatAmount(x.unit_price)}` : ' · no price'}
                      </option>
                    ))}
                  </select>
                  <Button onClick={addProduct} disabled={!pick}>
                    <Icon name="plus" size={14} /> Add
                  </Button>
                </div>
              )}
            </Field>
            <span className="co-add-or">or</span>
            <Button onClick={() => addLine({ product_id: null, description: '', quantity: '1', unit_price: '' }, 'desc')}>
              <Icon name="plus" size={14} /> Add a charge or service
            </Button>
          </div>
        </section>

        <div className="stack co-side">
          <section className="card" aria-label="Totals">
            <div className="card-head">
              <h3>Totals</h3>
              {currency && <span className="small faint">{currency}</span>}
            </div>
            <div className="card-body stack">
              <dl className="co-money">
                <dt>Lines</dt>
                <dd>{formatAmount(totals.lines_net)}</dd>
                <dt>
                  <label htmlFor="order-agreed">Agreed total</label>
                </dt>
                <dd>
                  <input
                    id="order-agreed"
                    className="input sm tnum"
                    inputMode="decimal"
                    placeholder={formatAmount(totals.lines_net) ?? ''}
                    value={draft.price}
                    aria-invalid={problems.price ? true : undefined}
                    aria-describedby="order-agreed-hint"
                    onChange={(e) => setField('price', e.target.value)}
                  />
                </dd>
                {totals.adjustment !== 0 && (
                  <>
                    <dt>{totals.adjustment < 0 ? 'Discount' : 'Adjustment'}</dt>
                    <dd>{formatAmount(totals.adjustment)}</dd>
                  </>
                )}
                <dt>Net</dt>
                <dd>{formatAmount(totals.net)}</dd>
                <dt>
                  <label htmlFor="order-tax">
                    {totals.tax_label}
                    <input
                      id="order-tax"
                      className="input sm tnum co-pct"
                      inputMode="decimal"
                      value={draft.tax_pct}
                      aria-invalid={problems.tax_pct ? true : undefined}
                      aria-describedby={problems.tax_pct ? 'order-tax-error' : undefined}
                      onChange={(e) => setField('tax_pct', e.target.value)}
                    />
                    %
                  </label>
                </dt>
                <dd>{formatAmount(totals.tax)}</dd>
                <dt className="co-grand">Total</dt>
                <dd className="co-grand">{formatCurrency(totals.gross, currency)}</dd>
              </dl>
              {problems.price ? (
                <p className="co-error" id="order-agreed-hint">
                  {problems.price}
                </p>
              ) : (
                <p className="co-hint" id="order-agreed-hint">
                  Agreed total: a net amount settled with the customer. Leave it empty to charge the lines.
                </p>
              )}
              {problems.tax_pct && (
                <p className="co-error" id="order-tax-error">
                  {problems.tax_pct}
                </p>
              )}
              {!totals.priced && (
                <div className="notice" data-tone="warn">
                  <Icon name="alert" size={14} />
                  <span>
                    {views.length === 0
                      ? 'No lines and no agreed total yet: there is nothing to charge.'
                      : `A line has no price yet, so the total is incomplete${isQuote ? ' and the quote prints as a draft' : ''}.`}
                  </span>
                </div>
              )}
            </div>
          </section>

          <section className="card" aria-label="Costing">
            <div className="card-head">
              <h3>Costing</h3>
              <span className="small faint">internal, never printed</span>
            </div>
            <div className="card-body stack">
              <dl className="co-money">
                <dt>Estimated cost</dt>
                <dd>
                  {estimated != null ? (
                    formatAmount(estimated)
                  ) : nothingToProduce ? (
                    <span className="faint">nothing to produce</span>
                  ) : (
                    <Unknown inline reason={gaps[0] ?? 'a figure is missing'} />
                  )}
                </dd>
                <dt title={`Your target margin is ${target}%`}>Estimated margin</dt>
                <dd>
                  <MarginFigure
                    margin={margin}
                    target={target}
                    unknownReason={!totals.priced ? 'no complete price yet' : nothingToProduce ? 'nothing is produced for this order' : 'the cost is incomplete'}
                  />
                </dd>
                <dt>Spent so far</dt>
                <dd>{order.costing.actual_runs > 0 ? formatAmount(order.costing.actual_cost) : <span className="faint">nothing printed yet</span>}</dd>
              </dl>
              {order.costing.actual_runs > 0 && (
                <p className="co-hint">
                  Filament, electricity and machine time of the {plural(order.costing.actual_runs, 'print', 'prints')} recorded for this order, failed ones included. Labour is not counted.
                </p>
              )}
              {gaps.length > 0 && (
                <div className="notice" data-tone="warn">
                  <Icon name="alert" size={14} />
                  <div>
                    The cost is incomplete:
                    {gaps.map((g) => (
                      <div key={g}>{g}</div>
                    ))}
                    <Link to="/products">Open the products</Link>
                  </div>
                </div>
              )}
              {dirty && <p className="co-hint">These estimates include your unsaved changes.</p>}
            </div>
          </section>
        </div>

        <section className="card" aria-label="Production">
          <div className="card-head">
            <h3>Production</h3>
            {orderJobs.length > 0 && (
              <Link to="/queue" className="small">
                Open the queue
              </Link>
            )}
          </div>
          <div className="card-body flush">
            {jobsQ.data === undefined ? (
              jobsQ.error ? (
                <div className="notice" data-tone="bad" style={{ margin: 12 }}>
                  Could not load the jobs: {jobsQ.error}
                </div>
              ) : (
                <SkeletonRows rows={2} cols={4} />
              )
            ) : orderJobs.length === 0 ? (
              <Empty
                compact
                title={order.releasable ? 'Not released yet' : 'Nothing queued'}
                action={order.releasable && !dirty ? actionButton('release', true) : undefined}
              >
                {isQuote
                  ? 'A quote does not print. Accept it, then release it to production to queue its plates.'
                  : order.status === 'cancelled'
                    ? 'This order is cancelled.'
                    : order.releasable
                      ? `Releasing queues ${plural(unreleasedPlates, 'plate', 'plates')} for its product lines.`
                      : 'This order has no product lines, so there is nothing to print. Add one above, or link a job to the order from the Queue.'}
              </Empty>
            ) : (
              <div className="co-table compact">
                <Table label="Jobs of this order">
                  <thead>
                    <tr>
                      <th>Job</th>
                      <th style={{ width: 190 }}>Plates</th>
                      <th className="num">Parts made</th>
                      <th>Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {orderJobs.map((j) => {
                      const perPlate = j.parts_per_plate ?? 1;
                      return (
                        <tr key={j.id}>
                          <td className="co-span">
                            <Link to={`/queue?job=${j.id}`} className="cell-title">
                              {j.name}
                            </Link>
                            <div className="cell-sub">
                              {j.file_name ?? 'no file'}
                              {j.order_line_id == null ? ' · linked from the queue' : ''}
                            </div>
                          </td>
                          <td data-label="Plates">
                            <div className="progress-row">
                              <ProgressBar value={j.copies > 0 ? j.copies_done / j.copies : null} tone={j.status === 'done' ? 'ok' : 'info'} label={`${j.name}: plates printed`} />
                              <span className="tnum small nowrap">
                                {j.copies_done} / {j.copies}
                              </span>
                            </div>
                          </td>
                          <td data-label="Parts made" className="num">
                            {j.copies_done * perPlate} / {j.copies * perPlate}
                          </td>
                          <td data-label="Status">
                            <StatusPill status={labelOf(JOB_LABELS, j.status)} />
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </Table>
              </div>
            )}
          </div>
        </section>

        {['quote', 'open', 'in_production'].includes(order.status) && (unreleasedPlates > 0 || orderJobs.some((j) => j.status === 'queued' || j.status === 'printing')) && (
          <OrderForecast orderId={order.id} isQuote={isQuote} dirty={dirty} />
        )}

        <section className="card" aria-label="Details">
          <div className="card-head">
            <h3>Details</h3>
          </div>
          <div className="card-body form-grid">
            <Field label="Customer">
              {(p) => <input {...p} className="input" value={draft.customer_name} onChange={(e) => setField('customer_name', e.target.value)} />}
            </Field>
            <Field label="Customer email">
              {(p) => <input {...p} className="input" type="email" value={draft.customer_email} onChange={(e) => setField('customer_email', e.target.value)} />}
            </Field>
            <Field label="Reference" error={tried ? problems.reference : undefined}>
              {(p) => <input {...p} className="input" maxLength={64} value={draft.reference} onChange={(e) => setField('reference', e.target.value)} />}
            </Field>
            <Field label={isQuote ? 'Requested by' : 'Due'} hint={isQuote ? 'When the customer wants it. Printed on the quote.' : 'Printed on the order confirmation, and the due date of its jobs when released.'}>
              {(p) => <input {...p} className="input" type="datetime-local" value={draft.due_at} onChange={(e) => setField('due_at', e.target.value)} />}
            </Field>
            {isQuote && (
              <Field
                label="Valid until"
                hint={
                  draft.valid_until === '' && order.valid_until
                    ? `A validity date can be changed but not removed: saving keeps ${formatDate(order.valid_until)}.`
                    : 'Printed on the quote.'
                }
              >
                {(p) => <input {...p} className="input" type="date" value={draft.valid_until} onChange={(e) => setField('valid_until', e.target.value)} />}
              </Field>
            )}
            <Field label="Internal notes" className="span-2" hint="For you only: never printed on the quote or the order confirmation.">
              {(p) => <textarea {...p} className="textarea" value={draft.notes} onChange={(e) => setField('notes', e.target.value)} />}
            </Field>
          </div>
        </section>
      </div>

      {dirty && (
        <div className="co-savebar" role="region" aria-label="Unsaved changes">
          <span className="co-savebar-text" data-tone={saveError || (tried && problems.count > 0) ? 'bad' : undefined} role={saveError || tried ? 'alert' : undefined}>
            {saveError
              ? `Not saved: ${saveError}`
              : tried && problems.count > 0
                ? `${plural(problems.count, 'field needs', 'fields need')} fixing before this can be saved.`
                : 'You have unsaved changes.'}
          </span>
          <Button onClick={discard} disabled={saving}>
            Discard
          </Button>
          <Button variant="primary" onClick={() => void save()} busy={saving}>
            Save changes
          </Button>
        </div>
      )}
    </div>
  );
}

export function OrderDetailPage() {
  const { id } = useParams();
  const oid = Number(id);
  if (!Number.isInteger(oid) || oid < 1) {
    return (
      <div className="page">
        <div className="notice" data-tone="bad" role="alert">
          <Icon name="alert" size={14} />
          <span>There is no order at this address.</span>
        </div>
        <Link to="/orders">Back to orders</Link>
      </div>
    );
  }
  // Keyed by id: moving from one order to another starts with a clean editor.
  return <OrderDetail key={oid} oid={oid} />;
}
