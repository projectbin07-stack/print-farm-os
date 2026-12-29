import { useEffect, useMemo, useState, type FormEvent } from 'react';
import { api, errorMessage } from '../api/client';
import type { FilamentRequirements, Printer, Spool, SpoolBody, StockRow } from '../api/types';
import { Button } from '../components/Button';
import { Dialog, useConfirm } from '../components/Dialog';
import { Drawer } from '../components/Drawer';
import { Empty } from '../components/Empty';
import { Field } from '../components/Field';
import { Icon } from '../components/Icon';
import { Na } from '../components/Na';
import { Tag } from '../components/Pill';
import { ProgressBar } from '../components/ProgressBar';
import { SkeletonRows } from '../components/Skeleton';
import { Swatch } from '../components/Swatch';
import { Table } from '../components/Table';
import { useToast } from '../components/Toast';
import { normalizeHex } from '../lib/color';
import { formatDate, formatGrams, parseOptionalNumber } from '../lib/format';
import { coverage, needFor, needLabel, needState } from '../lib/requirements';
import { useApi } from '../lib/useApi';
import { usePrinters, useRegistryMaterials, useRegistryPrinters } from '../lib/usePrinters';

export function slotLabel(unit: number | null, slot: number | null): string {
  if (unit == null || slot == null) return '';
  return unit === -1 ? 'external spool' : `AMS ${unit + 1} · slot ${slot + 1}`;
}

interface SpoolForm {
  material: string;
  variant: string;
  brand: string;
  color_hex: string;
  color_name: string;
  diameter_mm: number;
  net_weight_g: string;
  remaining_g: string;
  cost_per_kg: string;
  location: string;
}

function toForm(s: Spool | null): SpoolForm {
  return {
    material: s?.material ?? 'PLA',
    variant: s?.variant ?? '',
    brand: s?.brand ?? '',
    color_hex: s?.color_hex ?? '#808080',
    color_name: s?.color_name ?? '',
    diameter_mm: s?.diameter_mm ?? 1.75,
    net_weight_g: String(s?.net_weight_g ?? 1000),
    remaining_g: s ? String(s.remaining_g) : '',
    cost_per_kg: s?.cost_per_kg != null ? String(s.cost_per_kg) : '',
    location: s?.location ?? '',
  };
}

function SpoolDrawer({ open, spool, onClose, onSaved }: { open: boolean; spool: Spool | null; onClose: () => void; onSaved: () => void }) {
  const materials = useRegistryMaterials();
  const toast = useToast();
  const [f, setF] = useState<SpoolForm>(toForm(null));
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (open) {
      setF(toForm(spool));
      setError(null);
    }
  }, [open, spool]);
  const set = <K extends keyof SpoolForm>(k: K, v: SpoolForm[K]) => setF((p) => ({ ...p, [k]: v }));
  const material = materials?.find((m) => m.key === f.material);

  async function save(e: FormEvent) {
    e.preventDefault();
    const hex = normalizeHex(f.color_hex);
    if (!hex) {
      setError('Colour must look like #1A2B3C.');
      return;
    }
    const body: SpoolBody = {
      material: f.material,
      variant: f.variant.trim(),
      brand: f.brand.trim(),
      color_hex: hex,
      color_name: f.color_name.trim(),
      diameter_mm: f.diameter_mm,
      net_weight_g: parseOptionalNumber(f.net_weight_g) ?? 1000,
      remaining_g: parseOptionalNumber(f.remaining_g),
      cost_per_kg: parseOptionalNumber(f.cost_per_kg),
      location: f.location.trim(),
    };
    setSaving(true);
    setError(null);
    try {
      if (spool) await api.put(`/spools/${spool.id}`, body);
      else await api.post('/spools', body);
      toast.ok(spool ? 'Spool saved.' : 'Spool added.');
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
      title={spool ? `Edit spool #${spool.id}` : 'Add spool'}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" type="submit" form="spool-form" busy={saving}>
            {spool ? 'Save' : 'Add spool'}
          </Button>
        </>
      }
    >
      <form id="spool-form" className="form-grid" onSubmit={save}>
        {error && <div className="notice span-2" data-tone="bad" role="alert">{error}</div>}
        <Field label="Material" hint={material ? material.name : undefined}>
          {(p) => (
            <select {...p} className="select" value={f.material} onChange={(e) => set('material', e.target.value)} data-autofocus>
              {!materials && <option value={f.material}>{f.material}</option>}
              {materials?.map((m) => (
                <option key={m.key} value={m.key}>
                  {m.key}
                </option>
              ))}
            </select>
          )}
        </Field>
        <Field label="Variant" hint={material?.aliases.length ? `e.g. ${material.aliases.slice(0, 3).join(', ')}` : undefined}>
          {(p) => <input {...p} className="input" value={f.variant} onChange={(e) => set('variant', e.target.value)} list="variant-options" />}
        </Field>
        <datalist id="variant-options">{material?.aliases.map((a) => <option key={a} value={a} />)}</datalist>
        <Field label="Brand">
          {(p) => <input {...p} className="input" value={f.brand} onChange={(e) => set('brand', e.target.value)} />}
        </Field>
        <Field label="Colour name">
          {(p) => <input {...p} className="input" value={f.color_name} onChange={(e) => set('color_name', e.target.value)} placeholder="Black" />}
        </Field>
        <Field label="Colour" className="span-2">
          {(p) => (
            <div className="row">
              <input type="color" aria-label="Pick colour" value={normalizeHex(f.color_hex) ?? '#808080'} onChange={(e) => set('color_hex', e.target.value.toUpperCase())} style={{ width: 40, height: 30, padding: 0, border: '1px solid var(--border-strong)', borderRadius: 6, background: 'none' }} />
              <input {...p} className="input mono" style={{ width: 120 }} value={f.color_hex} onChange={(e) => set('color_hex', e.target.value)} pattern="#?[0-9A-Fa-f]{6}" />
            </div>
          )}
        </Field>
        <Field label="Diameter">
          {(p) => (
            <select {...p} className="select" value={f.diameter_mm} onChange={(e) => set('diameter_mm', Number(e.target.value))}>
              <option value={1.75}>1.75 mm</option>
              <option value={2.85}>2.85 mm</option>
            </select>
          )}
        </Field>
        <Field label="Net weight (g)">
          {(p) => <input {...p} className="input tnum" inputMode="decimal" required value={f.net_weight_g} onChange={(e) => set('net_weight_g', e.target.value)} />}
        </Field>
        <Field label="Remaining (g)" hint="Empty means a full spool.">
          {(p) => <input {...p} className="input tnum" inputMode="decimal" value={f.remaining_g} onChange={(e) => set('remaining_g', e.target.value)} />}
        </Field>
        <Field label="Cost per kg" hint="Empty uses the farm default.">
          {(p) => <input {...p} className="input tnum" inputMode="decimal" value={f.cost_per_kg} onChange={(e) => set('cost_per_kg', e.target.value)} />}
        </Field>
        <Field label="Storage location" className="span-2" hint="Cleared when the spool is put in a printer.">
          {(p) => <input {...p} className="input" value={f.location} onChange={(e) => set('location', e.target.value)} placeholder="Shelf A, dry box 2…" />}
        </Field>
      </form>
    </Drawer>
  );
}

function AssignDialog({ spool, printers, onClose, onSaved }: { spool: Spool; printers: Printer[]; onClose: () => void; onSaved: () => void }) {
  const models = useRegistryPrinters();
  const toast = useToast();
  const [printerId, setPrinterId] = useState<string>(spool.printer_id != null ? String(spool.printer_id) : '');
  const [unit, setUnit] = useState<string>(spool.ams_unit != null ? String(spool.ams_unit) : '');
  const [slot, setSlot] = useState<string>(spool.ams_slot != null ? String(spool.ams_slot) : '0');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const printer = printers.find((p) => String(p.id) === printerId);
  const perUnit = models?.find((m) => m.key === printer?.model_key)?.ams_slots_per_unit ?? 4;

  useEffect(() => {
    if (printer && unit === '') setUnit(printer.ams_units > 0 ? '0' : '-1');
  }, [printer, unit]);

  async function save() {
    setSaving(true);
    setError(null);
    try {
      const body = printerId
        ? { printer_id: Number(printerId), unit: Number(unit), slot: Number(unit) === -1 ? 0 : Number(slot) }
        : { printer_id: null, unit: null, slot: null };
      await api.post(`/spools/${spool.id}/assign`, body);
      toast.ok(printerId ? `Spool #${spool.id} assigned to ${printer?.name}.` : `Spool #${spool.id} moved to storage.`);
      onSaved();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setSaving(false);
    }
  }

  return (
    <Dialog
      open
      title={`Assign spool #${spool.id}`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" onClick={save} busy={saving}>
            Assign
          </Button>
        </>
      }
    >
      {error && <div className="notice" data-tone="bad" role="alert">{error}</div>}
      <div className="row small">
        <Swatch color={spool.color_hex} /> {spool.material} {spool.variant} {spool.color_name}
      </div>
      <Field label="Printer">
        {(p) => (
          <select {...p} className="select" value={printerId} onChange={(e) => { setPrinterId(e.target.value); setUnit(''); setSlot('0'); }} data-autofocus>
            <option value="">None: in storage</option>
            {printers.map((pr) => (
              <option key={pr.id} value={pr.id}>
                {pr.name}
              </option>
            ))}
          </select>
        )}
      </Field>
      {printer && (
        <div className="form-grid">
          <Field label="Holder">
            {(p) => (
              <select {...p} className="select" value={unit} onChange={(e) => setUnit(e.target.value)}>
                {Array.from({ length: printer.ams_units }, (_, i) => (
                  <option key={i} value={i}>
                    AMS {i + 1}
                  </option>
                ))}
                <option value={-1}>External spool holder</option>
              </select>
            )}
          </Field>
          <Field label="Slot">
            {(p) => (
              <select {...p} className="select" value={Number(unit) === -1 ? '0' : slot} onChange={(e) => setSlot(e.target.value)} disabled={Number(unit) === -1}>
                {(Number(unit) === -1 ? [0] : Array.from({ length: perUnit }, (_, i) => i)).map((i) => (
                  <option key={i} value={i}>
                    {Number(unit) === -1 ? 'external' : `slot ${i + 1}`}
                  </option>
                ))}
              </select>
            )}
          </Field>
        </div>
      )}
      <p className="small faint">
        When the AMS reports a remaining percentage for that slot, Print Farm OS updates this spool’s remaining weight from it.
      </p>
    </Dialog>
  );
}

export function InventoryPage() {
  const [showArchived, setShowArchived] = useState(false);
  const spools = useApi<Spool[]>(`/spools${showArchived ? '?include_archived=true' : ''}`);
  const stock = useApi<StockRow[]>('/inventory/stock');
  const needs = useApi<FilamentRequirements>('/inventory/requirements');
  const { printers } = usePrinters();
  const confirm = useConfirm();
  const toast = useToast();
  const [editing, setEditing] = useState<Spool | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  const [assigning, setAssigning] = useState<Spool | null>(null);
  const names = useMemo(() => new Map((printers ?? []).map((p) => [p.id, p.name])), [printers]);

  const reloadAll = () => {
    void spools.reload();
    void stock.reload();
    void needs.reload();
  };

  async function archive(s: Spool) {
    if (!(await confirm({ title: `Archive spool #${s.id}?`, body: 'Archived spools leave the stock totals and their printer slot. They stay in the history.', confirmLabel: 'Archive', danger: true }))) return;
    try {
      await api.post(`/spools/${s.id}/archive`);
      toast.ok(`Spool #${s.id} archived.`);
      reloadAll();
    } catch (e) {
      toast.error(e);
    }
  }

  const stockMax = Math.max(1, ...(stock.data ?? []).map((r) => r.remaining_g));

  return (
    <div className="page">
      <div className="page-head">
        <h1>Inventory</h1>
        <label className="check small">
          <input type="checkbox" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} /> Show archived
        </label>
        <Button variant="primary" onClick={() => { setEditing(null); setFormOpen(true); }}>
          <Icon name="plus" size={14} /> Add spool
        </Button>
      </div>

      {needs.data && (needs.data.materials.length > 0 || needs.data.unknown.length > 0) && (
        <section className="card" aria-label="Filament for the queue" style={{ marginBottom: 'var(--s4)' }}>
          <div className="card-head">
            <h3>Filament for the queue</h3>
            <span className="small faint">
              {needs.data.summary.short_for_queue > 0
                ? `${needs.data.summary.short_for_queue} short for the queue`
                : needs.data.summary.short > 0
                  ? `${needs.data.summary.short} short once every accepted order is released`
                  : 'the stock covers everything accepted'}
            </span>
          </div>
          {needs.data.materials.length > 0 && (
            <Table label="Filament for the queue" minWidth={860}>
              <thead>
                <tr>
                  <th>Filament</th>
                  <th className="num">In the queue</th>
                  <th className="num">Not released</th>
                  <th style={{ width: 220 }}>In stock</th>
                  <th>Status</th>
                  <th>For</th>
                </tr>
              </thead>
              <tbody>
                {needs.data.materials.map((n) => {
                  const state = needState(n);
                  return (
                    <tr key={`${n.material}-${n.color_hex ?? 'any'}`}>
                      <td>
                        <div className="row tight">
                          {n.color_hex && <Swatch color={n.color_hex} label={needLabel(n)} />}
                          <span className="cell-title">{needLabel(n)}</span>
                        </div>
                        {n.earliest_due && <div className="cell-sub nowrap">first due {formatDate(n.earliest_due)}</div>}
                      </td>
                      <td className="num tnum">{n.queued_g > 0 ? formatGrams(n.queued_g) : <span className="faint">–</span>}</td>
                      <td className="num tnum">{n.unreleased_g > 0 ? formatGrams(n.unreleased_g) : <span className="faint">–</span>}</td>
                      <td>
                        <div className="progress-row">
                          <ProgressBar value={coverage(n)} tone={state.tone} label={`${needLabel(n)}: share of the need in stock`} />
                          <span className="tnum small nowrap" style={{ minWidth: 92, textAlign: 'right' }}>
                            {formatGrams(n.stock_g)}
                            <span className="faint xs"> · {n.spools}</span>
                          </span>
                        </div>
                      </td>
                      <td>
                        <Tag tone={state.tone}>{state.text}</Tag>
                        <div className="cell-sub">{state.detail}</div>
                      </td>
                      <td className="small">{needFor(n)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </Table>
          )}
          {needs.data.unknown.length > 0 && (
            <div className="card-body small">
              <strong>Not in these figures:</strong>{' '}
              {needs.data.unknown.map((u) => `${u.name} (${u.reason})`).join(', ')}. Give the job or the product a filament weight and a material to count it.
            </div>
          )}
        </section>
      )}

      <div className="layout-side">
        <section className="card" aria-label="Spools">
          {spools.error && <div className="notice" data-tone="bad">{spools.error}</div>}
          {spools.data === undefined ? (
            <SkeletonRows rows={6} cols={6} />
          ) : spools.data.length === 0 ? (
            <Empty icon={<Icon name="inventory" size={28} />} title="No spools yet" action={<Button variant="primary" onClick={() => { setEditing(null); setFormOpen(true); }}>Add spool</Button>}>
              Add your filament spools to track stock and see which colour sits in which AMS slot.
            </Empty>
          ) : (
            <Table label="Spools" minWidth={820}>
              <thead>
                <tr>
                  <th>Spool</th>
                  <th>Brand</th>
                  <th style={{ width: 200 }}>Remaining</th>
                  <th>Location</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {spools.data.map((s) => (
                  <tr key={s.id} style={s.archived ? { opacity: 0.55 } : undefined}>
                    <td>
                      <div className="row tight">
                        <Swatch color={s.color_hex} label={`${s.color_name || 'colour'} ${s.color_hex}`} />
                        <span className="cell-title">{s.material}{s.variant && s.variant !== s.material ? ` · ${s.variant}` : ''}</span>
                        {s.low && <Tag tone="warn">low</Tag>}
                        {s.archived && <Tag>archived</Tag>}
                      </div>
                      <div className="cell-sub">#{s.id} · {s.color_name || s.color_hex} · {s.diameter_mm} mm</div>
                    </td>
                    <td className="small">{s.brand || <Na reason="not set" />}</td>
                    <td>
                      <div className="progress-row">
                        <ProgressBar value={s.remaining_pct / 100} tone={s.low ? 'warn' : 'ok'} label={`Spool ${s.id} remaining`} />
                        <span className="tnum small nowrap" style={{ minWidth: 92, textAlign: 'right' }}>
                          {formatGrams(s.remaining_g)} · {Math.round(s.remaining_pct)}%
                        </span>
                      </div>
                    </td>
                    <td className="small">
                      {s.printer_id != null ? (
                        <>
                          <strong>{names.get(s.printer_id) ?? `printer #${s.printer_id}`}</strong>
                          <div className="cell-sub">{slotLabel(s.ams_unit, s.ams_slot)}</div>
                        </>
                      ) : (
                        s.location || <span className="faint">storage</span>
                      )}
                    </td>
                    <td className="actions">
                      {!s.archived && (
                        <>
                          <Button size="sm" variant="ghost" onClick={() => setAssigning(s)}>Assign</Button>
                          <Button size="sm" variant="ghost" onClick={() => { setEditing(s); setFormOpen(true); }} aria-label={`Edit spool ${s.id}`}>
                            <Icon name="edit" size={14} />
                          </Button>
                          <Button size="sm" variant="ghost" onClick={() => archive(s)}>Archive</Button>
                        </>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </Table>
          )}
        </section>

        <aside className="card" aria-label="Stock by material">
          <div className="card-head">
            <h3>Stock by material</h3>
          </div>
          <div className="card-body">
            {stock.data === undefined ? (
              <SkeletonRows rows={4} cols={2} />
            ) : stock.data.length === 0 ? (
              <div className="small faint">No active spools.</div>
            ) : (
              <div className="stack" style={{ gap: 6 }}>
                {stock.data.map((r) => (
                  <div key={`${r.material}-${r.color_hex}`} className="hbar" style={{ gridTemplateColumns: '108px minmax(0,1fr) 70px' }}>
                    <span className="row tight nowrap ellipsis">
                      <Swatch color={r.color_hex} label={`${r.material} ${r.color_name || r.color_hex}`} />
                      <span className="ellipsis">{r.material} {r.color_name}</span>
                    </span>
                    <ProgressBar value={r.remaining_g / stockMax} tone="neutral" label={`${r.material} ${r.color_name} stock`} />
                    <span className="tnum num">
                      {formatGrams(r.remaining_g)}
                      <span className="faint xs"> · {r.spools}</span>
                    </span>
                  </div>
                ))}
                <div className="xs faint">Bars are relative to the largest stock. The number after the dot is the spool count.</div>
              </div>
            )}
          </div>
        </aside>
      </div>

      <SpoolDrawer open={formOpen} spool={editing} onClose={() => setFormOpen(false)} onSaved={() => { setFormOpen(false); reloadAll(); }} />
      {assigning && (
        <AssignDialog
          spool={assigning}
          printers={printers ?? []}
          onClose={() => setAssigning(null)}
          onSaved={() => {
            setAssigning(null);
            reloadAll();
          }}
        />
      )}
    </div>
  );
}
