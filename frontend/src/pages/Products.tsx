import { Fragment, useEffect, useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import { ApiError, errorMessage } from '../api/client';
import { commerce, productBody, type Product } from '../api/commerce';
import type { FarmSettings, PrintFile, RegistryPrinter } from '../api/types';
import { Button } from '../components/Button';
import { useConfirm } from '../components/Dialog';
import { Drawer } from '../components/Drawer';
import { Empty } from '../components/Empty';
import { Field } from '../components/Field';
import { Icon } from '../components/Icon';
import { Na } from '../components/Na';
import { Tag } from '../components/Pill';
import { SkeletonRows } from '../components/Skeleton';
import { Table } from '../components/Table';
import { Thumb } from '../components/Thumb';
import { useToast } from '../components/Toast';
import {
  classifyMargin,
  costDecimals,
  costFigures,
  costRows,
  figuresChanged,
  formatAmount,
  formatCurrency,
  formatPercent,
  formatUnitCost,
  marginPct,
  missingReason,
  moneyText,
  parseMoney,
  plateSourceLabel,
  productFormResult,
  productToForm,
  type ProductForm,
  type ProductProblems,
} from '../lib/commerce';
import { formatDuration, formatGrams } from '../lib/format';
import { useApi } from '../lib/useApi';
import { useRegistryPrinters } from '../lib/usePrinters';
import { Materials } from './Queue';
import '../styles/commerce.css';

/** A figure the server could not work out: the word, and why, never a number. */
export function Unknown({ reason, inline = false }: { reason: string; inline?: boolean }) {
  return (
    <span className="co-unknown" title={reason}>
      unknown
      {inline ? <span className="sr-only">: {reason}</span> : <span className="co-unknown-why">{reason}</span>}
    </span>
  );
}

/** Where a margin stands against the farm's target, in words as well as colour. */
export function MarginBadge({ margin, target }: { margin: number | null | undefined; target: number }) {
  const c = classifyMargin(margin, target);
  if (c.kind === 'unknown') return null;
  const title =
    c.kind === 'loss'
      ? 'Sells for less than it costs to make'
      : c.kind === 'below_target'
        ? `Below your ${target}% target margin`
        : `At or above your ${target}% target margin`;
  return (
    <Tag tone={c.tone} title={title}>
      {c.label}
    </Tag>
  );
}

export function MarginFigure({ margin, target, unknownReason }: { margin: number | null | undefined; target: number; unknownReason: string }) {
  if (margin == null) return <Na reason={unknownReason} />;
  return (
    <span className="co-margin">
      <span className="tnum">{formatPercent(margin)}</span>
      <MarginBadge margin={margin} target={target} />
    </span>
  );
}

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

function CostBreakdown({ product: p, settings, currency }: { product: Product; settings: FarmSettings | undefined; currency: string }) {
  const electricityCosted = (settings?.printer_watts ?? 0) > 0;
  const rows = costRows(p.cost, {
    electricityCosted,
    failureAllowancePct: settings?.failure_allowance_pct ?? Number.NaN,
  });
  const target = settings?.margin_pct ?? 0;
  const why = missingReason(p.cost.missing);
  // One precision for the whole breakdown, so its figures line up and add up.
  const decimals = costDecimals(costFigures(p.cost));
  return (
    <div className="co-breakdown" data-thumb={p.has_thumbnail ? 'yes' : 'no'}>
      {p.has_thumbnail && <Thumb fileId={p.file_id} available alt={`Plate preview of ${p.name}`} size="lg" />}
      <div>
        <h4>Cost of one part</h4>
        <dl className="co-rows">
          {rows.map((r) => (
            <Fragment key={r.key}>
              <dt>{r.label}</dt>
              <dd>
                {r.state === 'known' ? (
                  formatUnitCost(r.value, decimals)
                ) : (
                  <span className="co-unknown" title={r.note ?? undefined}>
                    {r.state === 'not_costed' ? 'not costed' : 'unknown'}
                  </span>
                )}
              </dd>
            </Fragment>
          ))}
          <dt className="co-sum">Cost per part</dt>
          <dd className="co-sum">{p.cost.total != null ? `${formatUnitCost(p.cost.total, decimals)} ${currency}`.trim() : <Unknown inline reason={why} />}</dd>
        </dl>
        {!p.cost.complete && (
          <p className="co-hint" style={{ marginTop: 6 }}>
            The cost is unknown because {why}. Attach a sliced file or enter the figures on the product.
          </p>
        )}
        {p.cost.complete && !electricityCosted && (
          <p className="co-hint" style={{ marginTop: 6 }}>
            Electricity is not costed: set the measured printer wattage in <Link to="/settings">Settings</Link>.
          </p>
        )}
      </div>
      <div>
        <h4>One plate</h4>
        <dl className="co-rows">
          <dt>Parts</dt>
          <dd>{p.parts_per_plate}</dd>
          <dt>Print time</dt>
          <dd>{formatDuration(p.plate.minutes) ?? <Unknown inline reason="no sliced file and no print time entered" />}</dd>
          <dt>Filament</dt>
          <dd>{formatGrams(p.plate.grams) ?? <Unknown inline reason="no sliced file and no filament weight entered" />}</dd>
          <dt>Cost of the plate</dt>
          <dd>{p.cost.per_plate != null ? formatAmount(p.cost.per_plate) : <Unknown inline reason={why} />}</dd>
        </dl>
        <h4 style={{ marginTop: 16 }}>Price of one part</h4>
        <dl className="co-rows">
          <dt>Suggested at {target}% margin</dt>
          <dd>{p.suggested_price != null ? formatAmount(p.suggested_price) : <Unknown inline reason={`no cost yet: ${why}`} />}</dd>
          <dt>Your price</dt>
          <dd>{p.unit_price != null ? formatAmount(p.unit_price) : <span className="faint">not set</span>}</dd>
          <dt>Margin</dt>
          <dd>
            <MarginFigure margin={p.margin_pct} target={target} unknownReason={p.unit_price == null ? 'no price set' : `no cost yet: ${why}`} />
          </dd>
        </dl>
      </div>
      <p className="co-breakdown-note">
        Filament is priced at the average of your spools of that material in <Link to="/inventory">Inventory</Link>, or at the default price per kg when none has a price. Rates, the failure allowance and the target
        margin are set in <Link to="/settings">Settings</Link>.
        {p.notes && (
          <>
            <br />
            <br />
            <span className="faint">Notes:</span> {p.notes}
          </>
        )}
      </p>
    </div>
  );
}

function ProductDrawer({
  open,
  product,
  settings,
  onClose,
  onSaved,
}: {
  open: boolean;
  product: Product | null;
  settings: FarmSettings | undefined;
  onClose: () => void;
  onSaved: (saved: Product, created: boolean) => void;
}) {
  const files = useApi<PrintFile[]>(open ? '/files' : null);
  const models = useRegistryPrinters();
  const [f, setF] = useState<ProductForm>(productToForm(null));
  const [problems, setProblems] = useState<ProductProblems>({});
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (!open) return;
    setF(productToForm(product));
    setProblems({});
    setError(null);
  }, [open, product]);
  const set = <K extends keyof ProductForm>(k: K, v: ProductForm[K]) => setF((p) => ({ ...p, [k]: v }));

  const currency = settings?.currency ?? '';
  const target = settings?.margin_pct ?? 0;
  const file = files.data?.find((x) => String(x.id) === f.file_id);
  const fileTime = file?.print_time_s ? formatDuration(file.print_time_s / 60) : null;
  const fileGrams = file?.filament_g ? formatGrams(file.filament_g) : null;

  // The server's cost and suggestion belong to the saved figures: they apply only while the
  // form still holds those figures.
  const stale = figuresChanged(f, product);
  const suggested = !stale && product ? product.suggested_price : null;
  const typedPrice = parseMoney(f.unit_price);
  const liveMargin = !stale && product && typedPrice.ok ? marginPct(typedPrice.value, product.cost.total) : null;
  let priceHint: string;
  if (suggested != null && product) {
    priceHint = `Suggested ${formatAmount(suggested)}: the cost of ${formatUnitCost(product.cost.total, costDecimals(costFigures(product.cost)))} at your ${target}% target margin.`;
    if (liveMargin != null) priceHint += ` This price leaves ${formatPercent(liveMargin)} (${classifyMargin(liveMargin, target).label.toLowerCase()}).`;
  } else if (product && !stale) {
    priceHint = `No suggested price yet: ${missingReason(product.cost.missing)}.`;
  } else {
    priceHint = 'The suggested price is worked out from the saved print figures: save the product to see it.';
  }

  async function save(e: FormEvent) {
    e.preventDefault();
    const result = productFormResult(f);
    setProblems(result.problems);
    if (!result.body) {
      setError('Some fields need fixing before this can be saved.');
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const saved = product ? await commerce.updateProduct(product.id, result.body) : await commerce.createProduct(result.body);
      onSaved(saved, !product);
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
      title={product ? `Edit ${product.name}` : 'New product'}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" type="submit" form="product-form" busy={saving}>
            {product ? 'Save' : 'Create product'}
          </Button>
        </>
      }
    >
      <form id="product-form" className="form-grid" onSubmit={save} noValidate>
        {error && (
          <div className="notice span-2" data-tone="bad" role="alert">
            {error}
          </div>
        )}
        <Field label="Name" className="span-2" error={problems.name} hint="Also the name of the jobs queued for it, which is matched against the print name the printer reports.">
          {(p) => <input {...p} className="input" maxLength={128} value={f.name} onChange={(e) => set('name', e.target.value)} data-autofocus />}
        </Field>
        <Field label="SKU" error={problems.sku} hint="Optional. Must be unique.">
          {(p) => <input {...p} className="input mono" maxLength={48} value={f.sku} onChange={(e) => set('sku', e.target.value)} />}
        </Field>
        <div className="field">
          <span className="field-label">Catalogue</span>
          <label className="check" style={{ minHeight: 30 }}>
            <input type="checkbox" checked={f.active} onChange={(e) => set('active', e.target.checked)} />
            Active
          </label>
          <span className="field-hint">Inactive products are hidden from the list and cannot be added to orders.</span>
        </div>
        <Field label="Description" className="span-2" hint="For your own catalogue. Order lines start with the product name.">
          {(p) => <input {...p} className="input" value={f.description} onChange={(e) => set('description', e.target.value)} />}
        </Field>

        <div className="form-section">Printing</div>
        <Field
          label="Sliced file"
          className="span-2"
          hint={
            files.data && files.data.length === 0 ? (
              <>
                No files uploaded yet. <Link to="/files">Upload one</Link>, or enter the print time and filament below.
              </>
            ) : file && !fileTime && !fileGrams ? (
              'This file has no print time or filament weight (it is not sliced): enter them below.'
            ) : file ? (
              `Supplies ${[fileTime, fileGrams].filter(Boolean).join(' and ')} per plate, and its materials.`
            ) : (
              'A sliced file supplies the print time, filament and materials of one plate.'
            )
          }
        >
          {(p) => (
            <select {...p} className="select" value={f.file_id} onChange={(e) => set('file_id', e.target.value)}>
              <option value="">No file: enter the figures below</option>
              {files.data?.map((x) => (
                <option key={x.id} value={x.id}>
                  {x.filename}
                  {x.print_time_s ? ` · ${formatDuration(x.print_time_s / 60)}` : ' · not sliced'}
                </option>
              ))}
            </select>
          )}
        </Field>
        <Field label="Parts per plate" error={problems.parts_per_plate} hint="Sellable parts one print of the plate yields.">
          {(p) => <input {...p} className="input tnum" inputMode="numeric" value={f.parts_per_plate} onChange={(e) => set('parts_per_plate', e.target.value)} />}
        </Field>
        <Field
          label="Materials"
          error={problems.materials}
          hint={file?.materials?.length ? 'Overrides the materials of the file. Comma-separated.' : 'Comma-separated, e.g. PLA:#161616, PETG'}
        >
          {(p) => <input {...p} className="input mono" value={f.materials} onChange={(e) => set('materials', e.target.value)} placeholder="PLA:#161616" />}
        </Field>
        <Field
          label="Print time per plate (min)"
          error={problems.print_time_min}
          hint={fileTime ? `Overrides the file’s ${fileTime}. Leave empty to use the file.` : 'Needed for a cost when there is no sliced file.'}
        >
          {(p) => <input {...p} className="input tnum" inputMode="decimal" value={f.print_time_min} onChange={(e) => set('print_time_min', e.target.value)} />}
        </Field>
        <Field
          label="Filament per plate (g)"
          error={problems.filament_g}
          hint={fileGrams ? `Overrides the file’s ${fileGrams}. Leave empty to use the file.` : 'Needed for a cost when there is no sliced file.'}
        >
          {(p) => <input {...p} className="input tnum" inputMode="decimal" value={f.filament_g} onChange={(e) => set('filament_g', e.target.value)} />}
        </Field>
        <fieldset className="field span-2 co-fieldset">
          <legend className="field-label">Allowed printer models</legend>
          <div className="row" style={{ marginTop: 4 }}>
            {(models ?? []).map((m: RegistryPrinter) => (
              <label key={m.key} className="check">
                <input
                  type="checkbox"
                  checked={f.printer_models.includes(m.key)}
                  onChange={(e) => set('printer_models', e.target.checked ? [...f.printer_models, m.key] : f.printer_models.filter((k) => k !== m.key))}
                />
                {m.name.replace('Bambu Lab ', '')}
              </label>
            ))}
          </div>
          <span className="field-hint">None selected: any printer the plate fits.</span>
        </fieldset>

        <div className="form-section">Pricing</div>
        <Field label={currency ? `Price per part (${currency}, without tax)` : 'Price per part (without tax)'} className="span-2" error={problems.unit_price} hint={priceHint}>
          {(p) => (
            <div className="co-input-action">
              <input {...p} className="input tnum" inputMode="decimal" value={f.unit_price} onChange={(e) => set('unit_price', e.target.value)} />
              <Button
                size="sm"
                disabled={suggested == null}
                title={suggested == null ? 'Available once the product is saved with a print time and a filament weight' : undefined}
                onClick={() => suggested != null && set('unit_price', moneyText(suggested))}
              >
                Use suggested price
              </Button>
            </div>
          )}
        </Field>
        <Field label="Notes" className="span-2" hint="Internal. Never shown to customers.">
          {(p) => <textarea {...p} className="textarea" value={f.notes} onChange={(e) => set('notes', e.target.value)} />}
        </Field>
      </form>
    </Drawer>
  );
}

export function ProductsPage() {
  const [showInactive, setShowInactive] = useState(false);
  const products = useApi<Product[]>(commerce.products(showInactive));
  const settings = useApi<FarmSettings>('/settings');
  const confirm = useConfirm();
  const toast = useToast();
  const [editing, setEditing] = useState<Product | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  const [expanded, setExpanded] = useState<ReadonlySet<number>>(new Set());

  const currency = settings.data?.currency ?? '';
  const target = settings.data?.margin_pct ?? 0;
  const { reload } = products;

  function openForm(p: Product | null) {
    setEditing(p);
    setFormOpen(true);
  }
  function toggle(id: number) {
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  async function change(p: Product, patch: Partial<ReturnType<typeof productBody>>, done: string) {
    try {
      await commerce.updateProduct(p.id, { ...productBody(p), ...patch });
      toast.ok(done);
      void reload();
    } catch (e) {
      toast.error(e);
    }
  }

  async function remove(p: Product) {
    const ok = await confirm({
      title: `Delete ${p.name}?`,
      body: 'The product leaves the catalogue. A product that is on an order cannot be deleted: deactivate it instead.',
      confirmLabel: 'Delete product',
      danger: true,
    });
    if (!ok) return;
    try {
      await commerce.deleteProduct(p.id);
      toast.ok(`Deleted ${p.name}.`);
      void reload();
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        // The server says which order uses it and to deactivate instead: offer exactly that.
        toast.info(e.message, p.active ? { label: 'Deactivate', onClick: () => void change(p, { active: false }, `${p.name} is inactive.`) } : undefined);
      } else {
        toast.error(e);
      }
    }
  }

  function saved(p: Product, created: boolean) {
    setFormOpen(false);
    void reload();
    const what = created ? `${p.name} created.` : `${p.name} saved.`;
    if (p.unit_price == null && p.suggested_price != null) {
      const price = p.suggested_price;
      toast.ok(`${what} Suggested price: ${formatCurrency(price, currency) ?? price} at ${target}% margin.`, {
        label: 'Use it',
        onClick: () => void change(p, { unit_price: price }, `${p.name} is priced at ${formatCurrency(price, currency) ?? price}.`),
      });
    } else {
      toast.ok(what);
    }
  }

  const rows = products.data ?? [];
  return (
    <div className="page">
      <div className="page-head">
        <div className="co-head-text">
          <h1>Products</h1>
          <div className="sub">
            What the farm sells, how each product is printed and what it costs to make.
            {currency ? ` Amounts in ${currency}, without tax.` : ''}
          </div>
        </div>
        <label className="check">
          <input type="checkbox" checked={showInactive} onChange={(e) => setShowInactive(e.target.checked)} />
          Show inactive
        </label>
        <Button variant="primary" onClick={() => openForm(null)}>
          <Icon name="plus" size={14} /> New product
        </Button>
      </div>
      {(products.error || settings.error) && (
        <div className="notice" data-tone="bad" role="alert">
          <Icon name="alert" size={14} />
          <span>
            {products.error ? `Could not load the products: ${products.error}` : `Could not load the farm settings: ${settings.error}`}
            {products.data ? ' The list below may be out of date.' : ''}
          </span>
        </div>
      )}
      <section className="card" aria-label="Product catalogue">
        {products.data === undefined ? (
          products.error ? null : (
            <SkeletonRows rows={5} cols={7} />
          )
        ) : rows.length === 0 ? (
          <Empty
            icon={<Icon name="cube" size={28} />}
            title={showInactive ? 'No products yet' : 'No active products'}
            action={
              <Button variant="primary" onClick={() => openForm(null)}>
                New product
              </Button>
            }
          >
            A product is something you sell: a sliced plate, the number of parts it yields and a price. Print Farm OS works out what one part costs and what to charge for it.
            {!showInactive && ' Inactive products are hidden: tick “Show inactive” to see them.'}
          </Empty>
        ) : (
          <div className="co-table wide">
            <Table label="Products">
              <thead>
                <tr>
                  <th>Product</th>
                  <th>Plate</th>
                  <th>Materials</th>
                  <th className="num">Cost / part</th>
                  <th className="num" title={`The price that leaves your ${target}% target margin`}>
                    Suggested
                  </th>
                  <th className="num">Price</th>
                  <th>Margin</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {rows.map((p) => {
                  const open = expanded.has(p.id);
                  const why = missingReason(p.cost.missing);
                  const time = formatDuration(p.plate.minutes);
                  const grams = formatGrams(p.plate.grams);
                  return (
                    <Fragment key={p.id}>
                      <tr className={p.active ? undefined : 'co-inactive'}>
                        <td className="co-span">
                          <div className="cell-thumb">
                            <Thumb fileId={p.file_id} available={p.has_thumbnail} alt={`Plate preview of ${p.name}`} />
                            <div style={{ minWidth: 0 }}>
                              <div className="cell-title">
                                {p.name} {!p.active && <Tag title="Hidden from the list and from orders">Inactive</Tag>}
                              </div>
                              <div className="cell-sub">{[p.sku, p.description].filter(Boolean).join(' · ') || 'no SKU'}</div>
                            </div>
                          </div>
                        </td>
                        <td data-label="Plate" className="co-span">
                          <div className="tnum">
                            {plural(p.parts_per_plate, 'part', 'parts')}
                            {' · '}
                            {time ?? <Unknown inline reason="no print time: attach a sliced file or enter one" />}
                            {time == null && ' time'}
                            {' · '}
                            {grams ?? <Unknown inline reason="no filament weight: attach a sliced file or enter one" />}
                            {grams == null && ' weight'}
                          </div>
                          <div className="cell-sub">
                            {plateSourceLabel(p.plate.source, p.file_name)}
                            {p.printer_models.length > 0 && ` · ${p.printer_models.join(', ')} only`}
                          </div>
                        </td>
                        <td data-label="Materials">
                          <Materials list={p.plate.materials} />
                        </td>
                        <td data-label="Cost / part" className="num">
                          <button
                            type="button"
                            className="co-cost-toggle"
                            aria-expanded={open}
                            aria-controls={`product-cost-${p.id}`}
                            onClick={() => toggle(p.id)}
                            title={open ? 'Hide the cost breakdown' : 'Show the cost breakdown'}
                          >
                            <span className={p.cost.total == null ? 'co-unknown' : undefined}>{p.cost.total != null ? formatUnitCost(p.cost.total, costDecimals(costFigures(p.cost))) : 'unknown'}</span>
                            <span className="sr-only">{open ? ', hide the cost breakdown' : ', show the cost breakdown'}</span>
                            <Icon name="chevron" size={12} />
                          </button>
                          {p.cost.total == null && <span className="co-unknown-why">{why}</span>}
                        </td>
                        <td data-label="Suggested" className="num">
                          {p.suggested_price != null ? formatAmount(p.suggested_price) : <Na reason={`no cost yet: ${why}`} />}
                        </td>
                        <td data-label="Price" className="num">
                          {p.unit_price != null ? formatAmount(p.unit_price) : <span className="faint">not set</span>}
                        </td>
                        <td data-label="Margin">
                          <MarginFigure margin={p.margin_pct} target={target} unknownReason={p.unit_price == null ? 'no price set' : `no cost yet: ${why}`} />
                        </td>
                        <td className="actions">
                          <Button size="sm" variant="ghost" onClick={() => openForm(p)} aria-label={`Edit ${p.name}`} title="Edit">
                            <Icon name="edit" size={14} />
                          </Button>
                          {!p.active && (
                            <Button size="sm" variant="ghost" onClick={() => void change(p, { active: true }, `${p.name} is active again.`)}>
                              Activate
                            </Button>
                          )}
                          <Button size="sm" variant="ghost" onClick={() => void remove(p)} aria-label={`Delete ${p.name}`} title="Delete">
                            <Icon name="trash" size={14} />
                          </Button>
                        </td>
                      </tr>
                      {open && (
                        <tr className="co-detail-row" id={`product-cost-${p.id}`}>
                          <td colSpan={8}>
                            <CostBreakdown product={p} settings={settings.data} currency={currency} />
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </Table>
          </div>
        )}
      </section>
      <ProductDrawer open={formOpen} product={editing} settings={settings.data} onClose={() => setFormOpen(false)} onSaved={saved} />
    </div>
  );
}
