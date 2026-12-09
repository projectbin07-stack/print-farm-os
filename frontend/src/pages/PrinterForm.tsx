import { useEffect, useMemo, useState } from 'react';
import { api } from '../api/client';
import type { ConnectionKind, Printer, PrinterBody, RegistryPrinter } from '../api/types';
import { Button } from '../components/Button';
import { Drawer } from '../components/Drawer';
import { Field } from '../components/Field';
import { Tag } from '../components/Pill';
import { useToast } from '../components/Toast';
import { parseOptionalNumber } from '../lib/format';

export interface PrinterPrefill {
  name?: string;
  model_key?: string;
  host?: string;
  serial?: string;
  port?: number | null;
  connection_kind?: ConnectionKind;
}

interface FormState {
  name: string;
  model_key: string;
  connection_kind: ConnectionKind;
  host: string;
  port: string;
  serial: string;
  access_code: string;
  remove_code: boolean;
  nozzle_mm: number;
  ams_units: number;
  enabled: boolean;
  base_print_hours: string;
  notes: string;
}

function initial(printer: Printer | null, prefill: PrinterPrefill | undefined, models: RegistryPrinter[]): FormState {
  if (printer) {
    return {
      name: printer.name,
      model_key: printer.model_key,
      connection_kind: printer.connection_kind,
      host: printer.host ?? '',
      port: printer.port != null ? String(printer.port) : '',
      serial: printer.serial ?? '',
      access_code: '',
      remove_code: false,
      nozzle_mm: printer.nozzle_mm,
      ams_units: printer.ams_units,
      enabled: printer.enabled,
      base_print_hours: String(printer.base_print_hours),
      notes: printer.notes,
    };
  }
  const model = models.find((m) => m.key === prefill?.model_key) ?? models[0];
  return {
    name: prefill?.name ?? '',
    model_key: model?.key ?? '',
    connection_kind: prefill?.connection_kind ?? (prefill?.host ? 'bambu-lan' : 'bambu-lan'),
    host: prefill?.host ?? '',
    port: prefill?.port != null ? String(prefill.port) : '',
    serial: prefill?.serial ?? '',
    access_code: '',
    remove_code: false,
    nozzle_mm: model?.nozzle_options_mm.includes(0.4) ? 0.4 : model?.nozzle_options_mm[0] ?? 0.4,
    ams_units: 0,
    enabled: true,
    base_print_hours: '0',
    notes: '',
  };
}

export function PrinterForm({
  open,
  printer,
  prefill,
  models,
  onClose,
  onSaved,
}: {
  open: boolean;
  printer: Printer | null;
  prefill?: PrinterPrefill;
  models: RegistryPrinter[] | undefined;
  onClose: () => void;
  onSaved: (p: Printer) => void;
}) {
  const toast = useToast();
  const [f, setF] = useState<FormState | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (open && models) {
      setF(initial(printer, prefill, models));
      setError(null);
    }
  }, [open, printer, prefill, models]);

  const model = useMemo(() => models?.find((m) => m.key === f?.model_key), [models, f?.model_key]);
  const maxUnits = model ? Math.max(model.ams_max_units, model.ams_lite_max_units) : 0;

  function set<K extends keyof FormState>(k: K, v: FormState[K]) {
    setF((prev) => (prev ? { ...prev, [k]: v } : prev));
  }

  function changeModel(key: string) {
    const m = models?.find((x) => x.key === key);
    setF((prev) => {
      if (!prev) return prev;
      const nozzle = m && !m.nozzle_options_mm.includes(prev.nozzle_mm) ? (m.nozzle_options_mm.includes(0.4) ? 0.4 : m.nozzle_options_mm[0]) : prev.nozzle_mm;
      const max = m ? Math.max(m.ams_max_units, m.ams_lite_max_units) : 0;
      return { ...prev, model_key: key, nozzle_mm: nozzle, ams_units: Math.min(prev.ams_units, max) };
    });
  }

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (!f) return;
    const lan = f.connection_kind === 'bambu-lan';
    const body: PrinterBody = {
      name: f.name.trim(),
      model_key: f.model_key,
      connection_kind: f.connection_kind,
      host: lan ? f.host.trim() || null : f.host.trim() || null,
      port: parseOptionalNumber(f.port),
      serial: f.serial.trim() || null,
      nozzle_mm: f.nozzle_mm,
      ams_units: f.ams_units,
      enabled: f.enabled,
      base_print_hours: parseOptionalNumber(f.base_print_hours) ?? 0,
      notes: f.notes,
    };
    if (f.remove_code) body.access_code = '';
    else if (f.access_code.trim()) body.access_code = f.access_code.trim();
    setSaving(true);
    setError(null);
    try {
      const saved = printer
        ? await api.put<Printer>(`/printers/${printer.id}`, body)
        : await api.post<Printer>('/printers', body);
      toast.ok(printer ? `Saved ${saved.name}.` : `Added ${saved.name}.`);
      onSaved(saved);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  }

  const lan = f?.connection_kind === 'bambu-lan';
  return (
    <Drawer
      open={open}
      onClose={onClose}
      title={printer ? `Edit ${printer.name}` : 'Add printer'}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" type="submit" form="printer-form" busy={saving}>
            {printer ? 'Save' : 'Add printer'}
          </Button>
        </>
      }
    >
      {!f || !models ? (
        <div className="faint">Loading printer models…</div>
      ) : (
        <form id="printer-form" className="form-grid" onSubmit={save}>
          {error && (
            <div className="notice span-2" data-tone="bad" role="alert">
              {error}
            </div>
          )}
          <Field label="Name" className="span-2">
            {(p) => <input {...p} className="input" required maxLength={64} value={f.name} onChange={(e) => set('name', e.target.value)} data-autofocus />}
          </Field>
          <Field label="Model">
            {(p) => (
              <select {...p} className="select" value={f.model_key} onChange={(e) => changeModel(e.target.value)}>
                {models.map((m) => (
                  <option key={m.key} value={m.key}>
                    {m.name}
                  </option>
                ))}
              </select>
            )}
          </Field>
          <Field label="Connection">
            {(p) => (
              <select {...p} className="select" value={f.connection_kind} onChange={(e) => set('connection_kind', e.target.value as ConnectionKind)}>
                <option value="bambu-lan">Bambu LAN (MQTT over TLS)</option>
                <option value="manual">Manual (no connection)</option>
              </select>
            )}
          </Field>

          {lan && (
            <>
              <div className="form-section">LAN connection</div>
              <Field label="Host (IP address)" hint="Shown on the printer under Settings › Network.">
                {(p) => <input {...p} className="input mono" required value={f.host} onChange={(e) => set('host', e.target.value)} placeholder="192.168.1.50" />}
              </Field>
              <Field label="Port" hint="Leave empty for the default MQTT port.">
                {(p) => <input {...p} className="input tnum" inputMode="numeric" value={f.port} onChange={(e) => set('port', e.target.value)} placeholder="8883" />}
              </Field>
              <Field label="Serial number" className="span-2">
                {(p) => (
                  <input {...p} className="input mono" required pattern="[A-Za-z0-9]{6,32}" value={f.serial} onChange={(e) => set('serial', e.target.value)} />
                )}
              </Field>
              <Field
                label={
                  <span className="row tight">
                    Access code {printer?.has_access_code && <Tag tone="ok">stored</Tag>}
                  </span>
                }
                className="span-2"
                hint={
                  printer?.has_access_code
                    ? 'Write-only: the stored code is never shown. Leave empty to keep it, or type a new one to replace it.'
                    : 'Shown on the printer in LAN Only Mode. Stored in the OS keychain, never returned by the API.'
                }
              >
                {(p) => (
                  <input
                    {...p}
                    className="input mono"
                    type="password"
                    autoComplete="new-password"
                    value={f.access_code}
                    disabled={f.remove_code}
                    pattern="[A-Za-z0-9]{4,32}"
                    placeholder={printer?.has_access_code ? '•••••••• (stored)' : ''}
                    onChange={(e) => set('access_code', e.target.value)}
                  />
                )}
              </Field>
              {printer?.has_access_code && (
                <label className="check span-2">
                  <input type="checkbox" checked={f.remove_code} onChange={(e) => set('remove_code', e.target.checked)} />
                  Remove the stored access code
                </label>
              )}
            </>
          )}

          <div className="form-section">Hardware</div>
          <Field label="Nozzle" hint={model ? `${model.name} takes ${model.nozzle_options_mm.join(', ')} mm` : undefined}>
            {(p) => (
              <select {...p} className="select" value={f.nozzle_mm} onChange={(e) => set('nozzle_mm', Number(e.target.value))}>
                {(model?.nozzle_options_mm ?? [f.nozzle_mm]).map((n) => (
                  <option key={n} value={n}>
                    {n} mm
                  </option>
                ))}
              </select>
            )}
          </Field>
          <Field label="AMS units" hint={maxUnits === 0 ? 'This model takes no AMS.' : model && model.ams_lite_max_units > 0 ? 'AMS lite' : undefined}>
            {(p) => (
              <select {...p} className="select" value={f.ams_units} onChange={(e) => set('ams_units', Number(e.target.value))} disabled={maxUnits === 0}>
                {Array.from({ length: maxUnits + 1 }, (_, i) => (
                  <option key={i} value={i}>
                    {i}
                  </option>
                ))}
              </select>
            )}
          </Field>
          <Field label="Base print hours" hint="Hours already on the printer before Print Farm OS; used for maintenance intervals.">
            {(p) => <input {...p} className="input tnum" inputMode="decimal" value={f.base_print_hours} onChange={(e) => set('base_print_hours', e.target.value)} />}
          </Field>
          <div className="field" style={{ justifyContent: 'flex-end' }}>
            <label className="check">
              <input type="checkbox" checked={f.enabled} onChange={(e) => set('enabled', e.target.checked)} />
              Enabled
            </label>
            <span className="field-hint">Disabled printers are not connected and not planned.</span>
          </div>
          <Field label="Notes" className="span-2">
            {(p) => <textarea {...p} className="textarea" value={f.notes} onChange={(e) => set('notes', e.target.value)} />}
          </Field>
        </form>
      )}
    </Drawer>
  );
}
