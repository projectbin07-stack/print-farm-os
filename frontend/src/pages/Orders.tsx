import { useEffect, useMemo, useState, type FormEvent } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { errorMessage } from '../api/client';
import { commerce, type SalesOrder, type SalesOrderStatus } from '../api/commerce';
import type { FarmSettings } from '../api/types';
import { Button } from '../components/Button';
import { Dialog } from '../components/Dialog';
import { Empty } from '../components/Empty';
import { Field } from '../components/Field';
import { Icon } from '../components/Icon';
import { Na } from '../components/Na';
import { Pill } from '../components/Pill';
import { ProgressBar } from '../components/ProgressBar';
import { SkeletonRows } from '../components/Skeleton';
import { Table } from '../components/Table';
import { useToast } from '../components/Toast';
import { formatAmount, isExpired, isOverdue, nextReference, ORDER_STATUSES, orderProgress, orderStatusLabel, statusCounts } from '../lib/commerce';
import { formatDate, formatDateTime } from '../lib/format';
import { useApi } from '../lib/useApi';
import { useLive } from '../live/store';
import { MarginFigure } from './Products';
import '../styles/commerce.css';

type Filter = 'all' | SalesOrderStatus;
const FILTERS: Filter[] = ['all', ...ORDER_STATUSES];
const FILTER_LABELS: Record<Filter, string> = {
  all: 'All',
  quote: 'Quotes',
  open: 'Open',
  in_production: 'In production',
  ready: 'Ready',
  shipped: 'Shipped',
  cancelled: 'Cancelled',
};

type NewKind = 'quote' | 'open';

interface NewOrder {
  kind: NewKind;
  /** A reference continuing the farm's own numbering, when one can be told. */
  reference: string;
  /** The reference the suggestion continues. */
  after: string | null;
}

function newestFirst(orders: SalesOrder[]): SalesOrder[] {
  return [...orders].sort((a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime() || b.id - a.id);
}

/** Why an order has no estimated margin, in words for the cell's tooltip. */
function marginGap(o: SalesOrder): string {
  if (!o.totals.priced) return 'no complete price yet';
  if (o.progress.parts === 0 && o.progress.jobs === 0) return 'nothing is produced for this order';
  return 'the cost is incomplete: a product or job has no print time or filament weight';
}

function NewOrderDialog({ draft, orders, onClose }: { draft: NewOrder | null; orders: SalesOrder[]; onClose: () => void }) {
  const navigate = useNavigate();
  const toast = useToast();
  const [reference, setReference] = useState('');
  const [customer, setCustomer] = useState('');
  const [email, setEmail] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (!draft) return;
    setReference(draft.reference);
    setCustomer('');
    setEmail('');
    setError(null);
  }, [draft]);

  // Customers already on an order, newest first, to pick instead of retyping.
  const customers = useMemo(() => {
    const seen = new Map<string, string>();
    for (const o of newestFirst(orders)) {
      if (o.customer_name && !seen.has(o.customer_name)) seen.set(o.customer_name, o.customer_email);
    }
    return seen;
  }, [orders]);

  const isQuote = draft?.kind === 'quote';
  const noun = isQuote ? 'quote' : 'order';

  function pickCustomer(name: string) {
    setCustomer(name);
    const known = customers.get(name);
    if (known && !email) setEmail(known);
  }

  async function create(e: FormEvent) {
    e.preventDefault();
    if (!draft) return;
    const ref = reference.trim();
    if (!ref) {
      setError('Enter a reference.');
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const created = await commerce.createOrder({
        reference: ref,
        customer_name: customer.trim(),
        customer_email: email.trim(),
        due_at: null,
        price: null,
        notes: '',
        status: draft.kind,
      });
      toast.ok(`${isQuote ? 'Quote' : 'Order'} ${created.reference} created. Add its lines.`);
      navigate(`/orders/${created.id}`);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <Dialog
      open={draft != null}
      title={isQuote ? 'New quote' : 'New order'}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" type="submit" form="new-order-form" busy={saving}>
            Create {noun}
          </Button>
        </>
      }
    >
      <form id="new-order-form" className="stack" onSubmit={create} noValidate>
        {error && (
          <div className="notice" data-tone="bad" role="alert">
            {error}
          </div>
        )}
        <p className="small muted">
          {isQuote
            ? 'A quote is priced and sent first. Nothing is queued until the customer accepts it.'
            : 'An order is accepted work. Add its lines next, then release it to production.'}
        </p>
        <Field
          label="Reference"
          hint={draft?.after ? `Continues from ${draft.after}. Change it to fit your own numbering.` : `Your number for this ${noun}, printed on the document.`}
        >
          {(p) => <input {...p} className="input" maxLength={64} value={reference} onChange={(e) => setReference(e.target.value)} data-autofocus />}
        </Field>
        <Field label="Customer" hint="Optional. You can add it later.">
          {(p) => (
            <>
              <input {...p} className="input" list="order-customers" value={customer} onChange={(e) => pickCustomer(e.target.value)} />
              <datalist id="order-customers">
                {[...customers.keys()].map((name) => (
                  <option key={name} value={name} />
                ))}
              </datalist>
            </>
          )}
        </Field>
        <Field label="Customer email">
          {(p) => <input {...p} className="input" type="email" value={email} onChange={(e) => setEmail(e.target.value)} />}
        </Field>
      </form>
    </Dialog>
  );
}

export function OrdersPage() {
  const orders = useApi<SalesOrder[]>('/orders');
  const settings = useApi<FarmSettings>('/settings');
  const live = useLive();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const [creating, setCreating] = useState<NewOrder | null>(null);

  // Prints finishing move orders forward: keep the list current.
  const { reload } = orders;
  useEffect(() => {
    if (live.eventSeq === 0) return;
    const t = setTimeout(() => void reload(), 400);
    return () => clearTimeout(t);
  }, [live.eventSeq, reload]);

  const all = useMemo(() => orders.data ?? [], [orders.data]);
  const counts = useMemo(() => statusCounts(all), [all]);
  const asked = params.get('status');
  const filter: Filter = FILTERS.includes(asked as Filter) ? (asked as Filter) : 'all';
  const rows = all.filter((o) => filter === 'all' || o.status === filter);
  const currency = settings.data?.currency ?? '';
  const target = settings.data?.margin_pct ?? 0;
  const now = new Date();

  function openNew(kind: NewKind) {
    // Continue the numbering of the newest quote (or order): quotes and orders often differ.
    const sameKind = newestFirst(all).filter((o) => (o.status === 'quote') === (kind === 'quote'));
    const refs = sameKind.map((o) => o.reference);
    const next = nextReference(
      refs,
      all.map((o) => o.reference),
    );
    setCreating({ kind, reference: next ?? '', after: next ? (refs.find((r) => /\d$/.test(r.trim())) ?? null) : null });
  }

  const newButtons = (
    <>
      <Button onClick={() => openNew('quote')}>
        <Icon name="plus" size={14} /> New quote
      </Button>
      <Button variant="primary" onClick={() => openNew('open')}>
        <Icon name="plus" size={14} /> New order
      </Button>
    </>
  );

  return (
    <div className="page">
      <div className="page-head">
        <div className="co-head-text">
          <h1>Orders</h1>
          <div className="sub">
            Quotes and orders: what was asked for, what it is worth and how far production is.
            {currency ? ` Totals in ${currency}.` : ''}
          </div>
        </div>
        {newButtons}
      </div>
      {orders.error && (
        <div className="notice" data-tone="bad" role="alert">
          <Icon name="alert" size={14} />
          <span>
            Could not load the orders: {orders.error}
            {orders.data ? ' The list below may be out of date.' : ''}
          </span>
        </div>
      )}
      <section className="card" aria-label="Orders">
        <div className="tabs co-tabs" role="tablist" aria-label="Filter by status">
          {FILTERS.map((f) => (
            <button key={f} role="tab" aria-selected={filter === f} onClick={() => setParams(f === 'all' ? {} : { status: f }, { replace: true })}>
              {FILTER_LABELS[f]}
              <span className="count">{counts[f] ?? 0}</span>
            </button>
          ))}
        </div>
        {orders.data === undefined ? (
          orders.error ? null : (
            <SkeletonRows rows={5} cols={6} />
          )
        ) : all.length === 0 ? (
          <Empty icon={<Icon name="orders" size={28} />} title="No quotes or orders yet" action={newButtons}>
            Start with a quote, or enter an order directly. Add lines from your product catalogue, then release the order to queue its plates. Orders move to “in production” and “ready” on their own as plates
            finish.
          </Empty>
        ) : rows.length === 0 ? (
          <Empty compact title={`Nothing under “${FILTER_LABELS[filter]}” right now`} />
        ) : (
          <div className="co-table">
            <Table label="Orders">
              <thead>
                <tr>
                  <th>Order</th>
                  <th>Status</th>
                  <th>Due</th>
                  <th style={{ width: 210 }}>Progress</th>
                  <th className="num">Total</th>
                  <th>Est. margin</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((o) => {
                  const status = orderStatusLabel(o.status);
                  const isQuote = o.status === 'quote';
                  const overdue = isOverdue(o, now);
                  const expired = isExpired(o, now);
                  const progress = orderProgress(o.progress);
                  const t = o.totals;
                  const unpriced = !t.priced && o.lines.length === 0;
                  return (
                    <tr key={o.id} className="clickable" onClick={() => navigate(`/orders/${o.id}`)}>
                      <td className="co-span">
                        <Link to={`/orders/${o.id}`} className="cell-title" onClick={(e) => e.stopPropagation()}>
                          {o.reference}
                        </Link>
                        <div className="cell-sub">
                          {o.customer_name || 'no customer'} · {o.lines.length} {o.lines.length === 1 ? 'line' : 'lines'}
                        </div>
                      </td>
                      <td data-label="Status">
                        <Pill tone={status.tone} dot={!isQuote}>
                          {status.label}
                        </Pill>
                      </td>
                      <td data-label={isQuote ? 'Valid until' : 'Due'} className="small nowrap" style={overdue || expired ? { color: 'var(--bad)' } : undefined}>
                        {isQuote ? (
                          o.valid_until ? (
                            <>
                              <span className="co-wide-only">valid until </span>
                              {formatDate(o.valid_until)}
                              {expired && ' · expired'}
                            </>
                          ) : (
                            <Na reason="no validity date" />
                          )
                        ) : o.due_at ? (
                          <>
                            {formatDateTime(o.due_at)}
                            {overdue && ' · overdue'}
                          </>
                        ) : (
                          <Na reason="no due date" />
                        )}
                      </td>
                      <td data-label="Progress">
                        {isQuote ? (
                          <span className="small faint">not accepted yet</span>
                        ) : progress ? (
                          <>
                            <div className="progress-row">
                              <ProgressBar
                                value={progress.done / progress.total}
                                tone={progress.done >= progress.total ? 'ok' : 'info'}
                                label={`${o.reference}: ${progress.unit} made`}
                              />
                              <span className="tnum small nowrap">
                                {progress.done} / {progress.total} {progress.unit}
                              </span>
                            </div>
                            {o.releasable && <div className="cell-sub">waiting to be released to production</div>}
                          </>
                        ) : (
                          <span className="small faint">nothing to print</span>
                        )}
                      </td>
                      <td data-label="Total" className="num">
                        {unpriced ? (
                          <Na reason="no lines and no agreed total yet" />
                        ) : (
                          <>
                            {formatAmount(t.gross)}
                            <div className="cell-sub">
                              {!t.priced ? 'incomplete: a line has no price' : t.tax_pct > 0 ? `incl. ${t.tax_label} ${t.tax_pct}%` : 'no tax'}
                            </div>
                          </>
                        )}
                      </td>
                      <td data-label="Est. margin">
                        <MarginFigure margin={o.costing.estimated_margin_pct} target={target} unknownReason={marginGap(o)} />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </Table>
          </div>
        )}
      </section>
      <NewOrderDialog draft={creating} orders={all} onClose={() => setCreating(null)} />
    </div>
  );
}
