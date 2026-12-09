import { useEffect, useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import { api, errorMessage } from '../api/client';
import { ORDER_STATUSES, type Job, type Order, type OrderBody, type OrderStatus } from '../api/types';
import { Button } from '../components/Button';
import { Drawer } from '../components/Drawer';
import { Empty } from '../components/Empty';
import { Field } from '../components/Field';
import { Icon } from '../components/Icon';
import { Na } from '../components/Na';
import { StatusPill } from '../components/Pill';
import { ProgressBar } from '../components/ProgressBar';
import { SkeletonRows } from '../components/Skeleton';
import { Table } from '../components/Table';
import { useToast } from '../components/Toast';
import { formatDateTime, isoToLocalInput, localInputToIso, parseOptionalNumber } from '../lib/format';
import { JOB_LABELS, labelOf, ORDER_LABELS } from '../lib/status';
import { useApi } from '../lib/useApi';

interface OrderForm {
  reference: string;
  customer_name: string;
  customer_email: string;
  due_at: string;
  price: string;
  notes: string;
}

function OrderDrawer({ open, order, jobs, onClose, onSaved }: { open: boolean; order: Order | null; jobs: Job[]; onClose: () => void; onSaved: () => void }) {
  const toast = useToast();
  const [f, setF] = useState<OrderForm>({ reference: '', customer_name: '', customer_email: '', due_at: '', price: '', notes: '' });
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (!open) return;
    setError(null);
    setF({
      reference: order?.reference ?? '',
      customer_name: order?.customer_name ?? '',
      customer_email: order?.customer_email ?? '',
      due_at: isoToLocalInput(order?.due_at),
      price: order?.price != null ? String(order.price) : '',
      notes: order?.notes ?? '',
    });
  }, [open, order]);
  const set = <K extends keyof OrderForm>(k: K, v: string) => setF((p) => ({ ...p, [k]: v }));
  const linked = order ? jobs.filter((j) => j.order_id === order.id) : [];

  async function save(e: FormEvent) {
    e.preventDefault();
    const body: OrderBody = {
      reference: f.reference.trim(),
      customer_name: f.customer_name.trim(),
      customer_email: f.customer_email.trim(),
      due_at: localInputToIso(f.due_at),
      price: parseOptionalNumber(f.price),
      notes: f.notes,
    };
    setSaving(true);
    setError(null);
    try {
      if (order) await api.put(`/orders/${order.id}`, body);
      else await api.post('/orders', body);
      toast.ok(order ? 'Order saved.' : `Order ${body.reference} created.`);
      onSaved();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <Drawer
      open={open}
      onClose={onClose}
      title={order ? `Order ${order.reference}` : 'New order'}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" type="submit" form="order-form" busy={saving}>
            {order ? 'Save' : 'Create order'}
          </Button>
        </>
      }
    >
      <form id="order-form" className="form-grid" onSubmit={save}>
        {error && <div className="notice span-2" data-tone="bad" role="alert">{error}</div>}
        <Field label="Reference" className="span-2">
          {(p) => <input {...p} className="input" required maxLength={64} value={f.reference} onChange={(e) => set('reference', e.target.value)} data-autofocus />}
        </Field>
        <Field label="Customer">
          {(p) => <input {...p} className="input" value={f.customer_name} onChange={(e) => set('customer_name', e.target.value)} />}
        </Field>
        <Field label="Customer email">
          {(p) => <input {...p} className="input" type="email" value={f.customer_email} onChange={(e) => set('customer_email', e.target.value)} />}
        </Field>
        <Field label="Due">
          {(p) => <input {...p} className="input" type="datetime-local" value={f.due_at} onChange={(e) => set('due_at', e.target.value)} />}
        </Field>
        <Field label="Price">
          {(p) => <input {...p} className="input tnum" inputMode="decimal" value={f.price} onChange={(e) => set('price', e.target.value)} />}
        </Field>
        <Field label="Notes" className="span-2">
          {(p) => <textarea {...p} className="textarea" value={f.notes} onChange={(e) => set('notes', e.target.value)} />}
        </Field>
      </form>
      {order && (
        <div className="stack" style={{ gap: 6 }}>
          <h3>Linked jobs</h3>
          {linked.length === 0 ? (
            <div className="small faint">
              No jobs yet. Link a job to this order from the <Link to="/queue">Queue</Link>.
            </div>
          ) : (
            <Table label="Linked jobs">
              <thead>
                <tr>
                  <th>Job</th>
                  <th className="num">Copies</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {linked.map((j) => (
                  <tr key={j.id}>
                    <td>{j.name}</td>
                    <td className="num">{j.copies_done} / {j.copies}</td>
                    <td><StatusPill status={labelOf(JOB_LABELS, j.status)} /></td>
                  </tr>
                ))}
              </tbody>
            </Table>
          )}
        </div>
      )}
    </Drawer>
  );
}

export function OrdersPage() {
  const orders = useApi<Order[]>('/orders');
  const jobs = useApi<Job[]>('/jobs');
  const toast = useToast();
  const [editing, setEditing] = useState<Order | null>(null);
  const [open, setOpen] = useState(false);

  async function changeStatus(o: Order, status: OrderStatus) {
    try {
      await api.post(`/orders/${o.id}/status`, { status });
      toast.ok(`Order ${o.reference} is ${ORDER_LABELS[status].label.toLowerCase()}.`);
      void orders.reload();
    } catch (e) {
      toast.error(e);
    }
  }

  return (
    <div className="page">
      <div className="page-head">
        <h1>Orders</h1>
        <Button variant="primary" onClick={() => { setEditing(null); setOpen(true); }}>
          <Icon name="plus" size={14} /> New order
        </Button>
      </div>
      <div className="card">
        {orders.error && <div className="notice" data-tone="bad">{orders.error}</div>}
        {orders.data === undefined ? (
          <SkeletonRows rows={5} cols={6} />
        ) : orders.data.length === 0 ? (
          <Empty icon={<Icon name="orders" size={28} />} title="No orders yet" action={<Button variant="primary" onClick={() => { setEditing(null); setOpen(true); }}>New order</Button>}>
            Create an order, then link queue jobs to it to follow its progress. Orders move to “in production” and “ready” automatically as copies finish.
          </Empty>
        ) : (
          <Table label="Orders" minWidth={900}>
            <thead>
              <tr>
                <th>Order</th>
                <th style={{ width: 200 }}>Progress</th>
                <th>Due</th>
                <th className="num">Price</th>
                <th>Status</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {orders.data.map((o) => {
                const p = o.progress;
                const overdue = o.due_at && !['shipped', 'cancelled', 'ready'].includes(o.status) && new Date(o.due_at) < new Date();
                return (
                  <tr key={o.id} className="clickable" onClick={() => { setEditing(o); setOpen(true); }}>
                    <td>
                      <div className="cell-title">{o.reference}</div>
                      <div className="cell-sub">{o.customer_name || 'no customer'} · {p.jobs} job{p.jobs === 1 ? '' : 's'}</div>
                    </td>
                    <td>
                      {p.copies > 0 ? (
                        <div className="progress-row">
                          <ProgressBar value={p.copies_done / p.copies} tone={p.copies_done >= p.copies ? 'ok' : 'info'} label={`${o.reference} progress`} />
                          <span className="tnum small nowrap">{p.copies_done} / {p.copies}</span>
                        </div>
                      ) : (
                        <span className="small faint">no jobs linked</span>
                      )}
                    </td>
                    <td className="small nowrap" style={overdue ? { color: 'var(--bad)' } : undefined}>
                      {o.due_at ? <>{formatDateTime(o.due_at)}{overdue && ' · overdue'}</> : <Na reason="no due date" />}
                    </td>
                    <td className="num">{o.price != null ? o.price.toFixed(2) : <Na reason="no price set" />}</td>
                    <td><StatusPill status={labelOf(ORDER_LABELS, o.status)} /></td>
                    <td className="actions" onClick={(e) => e.stopPropagation()}>
                      <select className="select sm" aria-label={`Change status of ${o.reference}`} value={o.status} onChange={(e) => changeStatus(o, e.target.value as OrderStatus)}>
                        {ORDER_STATUSES.map((s) => (
                          <option key={s} value={s}>
                            {ORDER_LABELS[s].label}
                          </option>
                        ))}
                      </select>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </Table>
        )}
      </div>
      <OrderDrawer
        open={open}
        order={editing}
        jobs={jobs.data ?? []}
        onClose={() => setOpen(false)}
        onSaved={() => {
          setOpen(false);
          void orders.reload();
        }}
      />
    </div>
  );
}
