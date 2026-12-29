import { useEffect, useState, type FormEvent } from 'react';
import { API, api, errorMessage } from '../api/client';
import type { BackupList, FarmSettings, Health, NotificationTestResult, NotifyLevel, WebhookFormat } from '../api/types';
import { Button } from '../components/Button';
import { Field } from '../components/Field';
import { Icon } from '../components/Icon';
import { Skeleton, SkeletonRows } from '../components/Skeleton';
import { Table } from '../components/Table';
import { useToast } from '../components/Toast';
import { formatBytes, formatDateTime } from '../lib/format';
import {
  customKinds,
  describeTestResult,
  isDirty,
  NOTIFY_KIND_OPTIONS,
  NOTIFY_LEVELS,
  parseDecimal,
  testBlocker,
  toForm,
  toggleKind,
  toValues,
  WEBHOOK_FORMATS,
  type SettingsForm,
} from '../lib/settingsForm';
import { useApi } from '../lib/useApi';

/** "10.00" for the suggested price of a part that costs 6.00 at this margin, or null. */
function marginExample(marginText: string): string | null {
  const m = parseDecimal(marginText);
  if (m == null || m < 0 || m > 95) return null;
  return (6 / (1 - m / 100)).toFixed(2);
}

function BackupCard() {
  const backups = useApi<BackupList>('/backups');
  const list = backups.data?.automatic ?? [];
  return (
    <section className="card" aria-label="Backup">
      <div className="card-head">
        <h3>Backup</h3>
        <span className="small faint">database, uploaded files and pinned certificate fingerprints</span>
      </div>
      <div className="card-body stack">
        <div className="row">
          <a className="btn" href={`${API}/backup`} download>
            <Icon name="download" size={14} /> Download backup
          </a>
          <span className="small muted">One zip file. It is safe to take while Print Farm OS is running.</span>
        </div>
        <ul className="plain-list small">
          <li>
            <strong>Access codes are not included.</strong> They stay in this PC’s credential store. After restoring on
            another PC, enter each printer’s access code again.
          </li>
          <li>
            <strong>Restoring is done from the command line</strong>, with Print Farm OS stopped:{' '}
            <code>print-farm-os restore BACKUP.zip</code>. The data it replaces is moved to a{' '}
            <code>before-restore-…</code> folder in the data directory, not deleted.
          </li>
        </ul>
        <div className="stack" style={{ gap: 6 }}>
          <h4>Automatic backups</h4>
          <div className="small muted">
            A copy of the database is written before each database upgrade
            {backups.data?.dir ? (
              <>
                , in <span className="mono">{backups.data.dir}</span>
              </>
            ) : null}
            .
          </div>
          {backups.error ? (
            <div className="notice" data-tone="bad" role="alert">
              Could not list the automatic backups: {backups.error}
            </div>
          ) : backups.data === undefined ? (
            <SkeletonRows rows={2} cols={3} />
          ) : list.length === 0 ? (
            <div className="small faint">None yet: this database has not been upgraded.</div>
          ) : (
            <Table label="Automatic backups">
              <thead>
                <tr>
                  <th>File</th>
                  <th>Written</th>
                  <th className="num">Size</th>
                </tr>
              </thead>
              <tbody>
                {list.map((b) => (
                  <tr key={b.name}>
                    <td className="mono small">{b.name}</td>
                    <td className="small nowrap">{formatDateTime(b.created_at)}</td>
                    <td className="num">{formatBytes(b.size_bytes)}</td>
                  </tr>
                ))}
              </tbody>
            </Table>
          )}
        </div>
      </div>
    </section>
  );
}

export function SettingsPage() {
  const settings = useApi<FarmSettings>('/settings');
  const health = useApi<Health>('/health');
  const toast = useToast();
  const [f, setF] = useState<SettingsForm | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<{ ok: boolean; text: string } | null>(null);

  const saved = settings.data;
  useEffect(() => {
    if (saved) setF(toForm(saved));
  }, [saved]);

  const set = <K extends keyof SettingsForm>(k: K, v: SettingsForm[K]) => setF((p) => (p ? { ...p, [k]: v } : p));

  async function save(e: FormEvent) {
    e.preventDefault();
    if (!f) return;
    const out = toValues(f);
    if (!out.ok) {
      setError(out.error);
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const next = await api.put<FarmSettings>('/settings', { values: out.values });
      settings.setData(() => next);
      setTestResult(null);
      toast.ok('Settings saved.');
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  async function sendTest() {
    setTesting(true);
    setTestResult(null);
    try {
      setTestResult(describeTestResult(await api.post<NotificationTestResult>('/notifications/test')));
    } catch (err) {
      setTestResult({ ok: false, text: `The test notification was not sent: ${errorMessage(err)}` });
    } finally {
      setTesting(false);
    }
  }

  const cur = f?.currency.trim() || 'EUR';
  const dirty = !!f && !!saved && isDirty(f, saved);
  const blocker = f && saved ? testBlocker(f, saved) : null;
  const format = WEBHOOK_FORMATS.find((x) => x.value === f?.webhook_format) ?? WEBHOOK_FORMATS[0];
  const example = f ? marginExample(f.margin_pct) : null;

  return (
    <div className="page" style={{ maxWidth: 880 }}>
      <div className="page-head">
        <h1>Settings</h1>
      </div>
      <section className="card" aria-label="Farm settings">
        <div className="card-head">
          <h3>Farm settings</h3>
          <span className="small faint">costing, planning, notifications and quotes</span>
        </div>
        <div className="card-body">
          {settings.error && <div className="notice" data-tone="bad">{settings.error}</div>}
          {!f ? (
            !settings.error && (
              <div className="stack" aria-busy="true" aria-label="Loading settings">
                {Array.from({ length: 5 }, (_, i) => (
                  <Skeleton key={i} height={30} />
                ))}
              </div>
            )
          ) : (
            <form className="form-grid" onSubmit={save} noValidate>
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

              <div className="form-section">Pricing and tax</div>
              <Field label="Failure allowance (%)" hint="Added to each part’s cost to cover prints that fail. 0 adds nothing.">
                {(p) => <input {...p} className="input tnum" inputMode="decimal" value={f.failure_allowance_pct} onChange={(e) => set('failure_allowance_pct', e.target.value)} />}
              </Field>
              <Field
                label="Target margin (%)"
                hint={
                  <>
                    The share of the price that is profit, used for suggested prices
                    {example ? `: a part that costs 6.00 ${cur} is suggested at ${example} ${cur}.` : ' (0 to 95).'}
                  </>
                }
              >
                {(p) => <input {...p} className="input tnum" inputMode="decimal" value={f.margin_pct} onChange={(e) => set('margin_pct', e.target.value)} />}
              </Field>
              <Field label="Tax rate (%)" hint="Added to quotes and orders. 0 for no tax.">
                {(p) => <input {...p} className="input tnum" inputMode="decimal" value={f.tax_pct} onChange={(e) => set('tax_pct', e.target.value)} />}
              </Field>
              <Field label="Tax label" hint="The name printed next to the tax amount, such as GST or VAT.">
                {(p) => <input {...p} className="input" maxLength={24} value={f.tax_label} onChange={(e) => set('tax_label', e.target.value)} />}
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
              <Field label="Webhook URL" className="span-2" hint="Optional. Events are POSTed to this address; leave it empty to send nothing.">
                {(p) => (
                  <input
                    {...p}
                    className="input mono"
                    type="url"
                    maxLength={2000}
                    value={f.webhook_url}
                    onChange={(e) => set('webhook_url', e.target.value)}
                    placeholder="https://"
                    autoComplete="off"
                    spellCheck={false}
                  />
                )}
              </Field>
              <Field label="Format" hint={format.hint}>
                {(p) => (
                  <select {...p} className="select" value={f.webhook_format} onChange={(e) => set('webhook_format', e.target.value as WebhookFormat)}>
                    {WEBHOOK_FORMATS.map((x) => (
                      <option key={x.value} value={x.value}>
                        {x.label}
                      </option>
                    ))}
                  </select>
                )}
              </Field>
              <Field label="Send" hint="Events at or above this level are sent.">
                {(p) => (
                  <select {...p} className="select" value={f.notify_min_level} onChange={(e) => set('notify_min_level', e.target.value as NotifyLevel)}>
                    {NOTIFY_LEVELS.map((x) => (
                      <option key={x.value} value={x.value}>
                        {x.label}
                      </option>
                    ))}
                  </select>
                )}
              </Field>
              <fieldset className="field span-2 fieldset-plain">
                <legend className="field-label">Also send when</legend>
                <div className="check-grid">
                  {NOTIFY_KIND_OPTIONS.map((o) => (
                    <label key={o.kind} className="check">
                      <input
                        type="checkbox"
                        checked={f.notify_kinds.includes(o.kind)}
                        onChange={(e) => set('notify_kinds', toggleKind(f.notify_kinds, o.kind, e.target.checked))}
                      />
                      {o.label}
                    </label>
                  ))}
                  {customKinds(f.notify_kinds).map((k) => (
                    <label key={k} className="check" title="Set through the API. Untick to remove it.">
                      <input type="checkbox" checked onChange={() => set('notify_kinds', toggleKind(f.notify_kinds, k, false))} />
                      <span className="mono small">{k}</span>
                    </label>
                  ))}
                </div>
                <span className="field-hint">These events are sent even when they are below the level chosen above.</span>
              </fieldset>
              <div className="span-2 test-row">
                <Button onClick={sendTest} busy={testing} disabled={blocker != null} aria-describedby="notify-test-note">
                  Send test notification
                </Button>
                <div id="notify-test-note" className="test-note" role="status">
                  {blocker ? (
                    <span className="muted">{blocker}</span>
                  ) : testing ? (
                    <span className="muted">Sending a test message to the saved webhook…</span>
                  ) : testResult ? (
                    <span className="test-result" data-ok={testResult.ok}>
                      <Icon name={testResult.ok ? 'check' : 'alert'} size={13} />
                      {testResult.text}
                    </span>
                  ) : (
                    <span className="muted">Sends one message marked as a test, using the saved webhook and format.</span>
                  )}
                </div>
              </div>

              <div className="form-section">Quotes</div>
              <Field label="Business name" hint="Printed at the top of quotes and order confirmations.">
                {(p) => <input {...p} className="input" maxLength={128} value={f.business_name} onChange={(e) => set('business_name', e.target.value)} autoComplete="organization" />}
              </Field>
              <Field label="Quote validity (days)" hint="How long a new quote stays valid.">
                {(p) => <input {...p} className="input tnum" inputMode="numeric" value={f.quote_valid_days} onChange={(e) => set('quote_valid_days', e.target.value)} />}
              </Field>
              <Field label="Business details" className="span-2" hint="Address and contact lines, printed under the business name.">
                {(p) => <textarea {...p} className="textarea" rows={3} maxLength={2000} value={f.business_details} onChange={(e) => set('business_details', e.target.value)} />}
              </Field>
              <Field label="Quote footer" className="span-2" hint="Terms printed at the bottom of quotes, such as payment and delivery.">
                {(p) => <textarea {...p} className="textarea" rows={3} maxLength={4000} value={f.quote_footer} onChange={(e) => set('quote_footer', e.target.value)} />}
              </Field>

              <div className="span-2 form-actions">
                {error ? (
                  <span className="form-actions-note" data-tone="bad" role="alert">
                    <Icon name="alert" size={13} /> {error}
                  </span>
                ) : (
                  <span className="form-actions-note" role="status">
                    {dirty ? 'Unsaved changes' : ''}
                  </span>
                )}
                <Button
                  onClick={() => {
                    if (saved) setF(toForm(saved));
                    setError(null);
                  }}
                  disabled={!dirty && !error}
                >
                  Reset
                </Button>
                <Button variant="primary" type="submit" busy={saving}>
                  Save settings
                </Button>
              </div>
            </form>
          )}
        </div>
      </section>
      <BackupCard />
      <section className="card" aria-label="About">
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
