import { useEffect, useState, type FormEvent } from 'react';
import { api, errorMessage } from '../api/client';
import type { FarmSettings, Health } from '../api/types';
import { Button } from '../components/Button';
import { Field } from '../components/Field';
import { Skeleton } from '../components/Skeleton';
import { useToast } from '../components/Toast';
import { useApi } from '../lib/useApi';

type Form = Record<keyof FarmSettings, string>;

const NUMERIC: (keyof FarmSettings)[] = [
  'electricity_per_kwh',
  'printer_watts',
  'machine_cost_per_hour',
  'labour_cost_per_hour',
  'default_cost_per_kg',
  'plate_change_min',
  'material_change_min',
];

function toForm(s: FarmSettings): Form {
  return {
    currency: s.currency,
    electricity_per_kwh: String(s.electricity_per_kwh),
    printer_watts: String(s.printer_watts),
    machine_cost_per_hour: String(s.machine_cost_per_hour),
    labour_cost_per_hour: String(s.labour_cost_per_hour),
    default_cost_per_kg: String(s.default_cost_per_kg),
    operator_hours: typeof s.operator_hours === 'string' ? s.operator_hours : JSON.stringify(s.operator_hours, null, 2),
    plate_change_min: String(s.plate_change_min),
    material_change_min: String(s.material_change_min),
    webhook_url: s.webhook_url,
  };
}

export function SettingsPage() {
  const settings = useApi<FarmSettings>('/settings');
  const health = useApi<Health>('/health');
  const toast = useToast();
  const [f, setF] = useState<Form | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (settings.data) setF(toForm(settings.data));
  }, [settings.data]);

  const set = (k: keyof FarmSettings, v: string) => setF((p) => (p ? { ...p, [k]: v } : p));

  async function save(e: FormEvent) {
    e.preventDefault();
    if (!f) return;
    const values: Record<string, unknown> = { currency: f.currency.trim(), webhook_url: f.webhook_url.trim() };
    for (const k of NUMERIC) {
      const n = Number(f[k]);
      if (f[k].trim() === '' || !Number.isFinite(n)) {
        setError(`${k.replace(/_/g, ' ')} must be a number.`);
        return;
      }
      values[k] = n;
    }
    const oh = f.operator_hours.trim();
    if (oh.startsWith('{')) {
      try {
        values.operator_hours = JSON.parse(oh);
      } catch {
        setError('Operator hours: the JSON mapping is not valid JSON.');
        return;
      }
    } else {
      values.operator_hours = oh;
    }
    setSaving(true);
    setError(null);
    try {
      const saved = await api.put<FarmSettings>('/settings', { values });
      settings.setData(() => saved);
      toast.ok('Settings saved.');
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  const cur = f?.currency || 'EUR';
  return (
    <div className="page" style={{ maxWidth: 880 }}>
      <div className="page-head">
        <h1>Settings</h1>
      </div>
      <section className="card">
        <div className="card-head">
          <h3>Farm settings</h3>
          <span className="small faint">used for costing and planning</span>
        </div>
        <div className="card-body">
          {settings.error && <div className="notice" data-tone="bad">{settings.error}</div>}
          {!f ? (
            <div className="stack">
              {Array.from({ length: 5 }, (_, i) => <Skeleton key={i} height={30} />)}
            </div>
          ) : (
            <form className="form-grid" onSubmit={save}>
              {error && <div className="notice span-2" data-tone="bad" role="alert">{error}</div>}
              <div className="form-section">Costs</div>
              <Field label="Currency" hint="Shown next to every cost.">
                {(p) => <input {...p} className="input" maxLength={8} value={f.currency} onChange={(e) => set('currency', e.target.value)} />}
              </Field>
              <Field label={`Default filament cost (${cur}/kg)`} hint="Used when a run’s spool has no cost.">
                {(p) => <input {...p} className="input tnum" inputMode="decimal" value={f.default_cost_per_kg} onChange={(e) => set('default_cost_per_kg', e.target.value)} />}
              </Field>
              <Field label={`Electricity price (${cur}/kWh)`}>
                {(p) => <input {...p} className="input tnum" inputMode="decimal" value={f.electricity_per_kwh} onChange={(e) => set('electricity_per_kwh', e.target.value)} />}
              </Field>
              <Field
                label="Measured printer draw (W)"
                hint="Average watts per printer while printing, from your own power meter. Print Farm OS assumes no figure for any model: 0 leaves electricity uncosted."
              >
                {(p) => <input {...p} className="input tnum" inputMode="decimal" value={f.printer_watts} onChange={(e) => set('printer_watts', e.target.value)} />}
              </Field>
              <Field label={`Machine cost (${cur}/h)`} hint="Depreciation and wear per print hour.">
                {(p) => <input {...p} className="input tnum" inputMode="decimal" value={f.machine_cost_per_hour} onChange={(e) => set('machine_cost_per_hour', e.target.value)} />}
              </Field>
              <Field label={`Labour cost (${cur}/h)`}>
                {(p) => <input {...p} className="input tnum" inputMode="decimal" value={f.labour_cost_per_hour} onChange={(e) => set('labour_cost_per_hour', e.target.value)} />}
              </Field>
              <div className="form-section">Planning</div>
              <Field
                label="Operator hours"
                className="span-2"
                hint={
                  <>
                    When someone can clear plates: <code>24/7</code>, or a JSON mapping such as{' '}
                    <code>{'{"mon-fri": "08:00-18:00", "sat": ["09:00-13:00"]}'}</code>
                  </>
                }
              >
                {(p) => <textarea {...p} className="textarea mono" rows={3} value={f.operator_hours} onChange={(e) => set('operator_hours', e.target.value)} />}
              </Field>
              <Field label="Plate change (min)">
                {(p) => <input {...p} className="input tnum" inputMode="decimal" value={f.plate_change_min} onChange={(e) => set('plate_change_min', e.target.value)} />}
              </Field>
              <Field label="Material change (min)">
                {(p) => <input {...p} className="input tnum" inputMode="decimal" value={f.material_change_min} onChange={(e) => set('material_change_min', e.target.value)} />}
              </Field>
              <div className="form-section">Notifications</div>
              <Field label="Webhook URL" className="span-2" hint="Optional. Warning and error events are POSTed here as JSON.">
                {(p) => <input {...p} className="input mono" type="url" value={f.webhook_url} onChange={(e) => set('webhook_url', e.target.value)} placeholder="https://" />}
              </Field>
              <div className="span-2 row" style={{ justifyContent: 'flex-end' }}>
                <Button onClick={() => settings.data && setF(toForm(settings.data))}>Reset</Button>
                <Button variant="primary" type="submit" busy={saving}>Save settings</Button>
              </div>
            </form>
          )}
        </div>
      </section>
      <section className="card">
        <div className="card-head">
          <h3>About</h3>
        </div>
        <div className="card-body">
          {health.data ? (
            <dl className="kv">
              <dt>Version</dt>
              <dd>Print Farm OS {health.data.version}</dd>
              <dt>Data directory</dt>
              <dd className="mono small">{health.data.data_dir}</dd>
              <dt>Secret storage</dt>
              <dd>{health.data.secret_backend}</dd>
              <dt>API</dt>
              <dd><a href="/api/docs" target="_blank" rel="noreferrer">OpenAPI documentation</a></dd>
            </dl>
          ) : health.error ? (
            <div className="notice" data-tone="bad">{health.error}</div>
          ) : (
            <Skeleton height={60} />
          )}
        </div>
      </section>
    </div>
  );
}
