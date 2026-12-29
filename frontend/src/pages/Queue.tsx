import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { api, errorMessage } from '../api/client';
import type { Job, JobBody, JobStatus, Order, PrintFile, RegistryPrinter } from '../api/types';
import { Button } from '../components/Button';
import { useConfirm } from '../components/Dialog';
import { Drawer } from '../components/Drawer';
import { Empty } from '../components/Empty';
import { Field } from '../components/Field';
import { Icon } from '../components/Icon';
import { Na } from '../components/Na';
import { StatusPill } from '../components/Pill';
import { ProgressBar } from '../components/ProgressBar';
import { SkeletonRows } from '../components/Skeleton';
import { Swatch } from '../components/Swatch';
import { Table } from '../components/Table';
import { Thumb } from '../components/Thumb';
import { useToast } from '../components/Toast';
import { parseSpool } from '../lib/color';
import { formatDateTime, formatDuration, isoToLocalInput, localInputToIso, parseOptionalNumber } from '../lib/format';
import { JOB_LABELS, labelOf } from '../lib/status';
import { useApi } from '../lib/useApi';
import { useLive } from '../live/store';
import { useRegistryPrinters } from '../lib/usePrinters';

export const SEND_FROM_STUDIO =
  'Send the plate from Bambu Studio; Print Farm OS matches the running print to the job by name.';

const SPOOL_RE = /^[A-Za-z0-9+\- ]{2,24}(:#[0-9A-Fa-f]{6})?$/;

export function Materials({ list }: { list: string[] }) {
  if (list.length === 0) return <Na reason="no material set" />;
  return (
    <span className="row tight">
      {list.map((m, i) => {
        const s = parseSpool(m);
        return (
          <span key={`${m}-${i}`} className="row tight nowrap small">
            <Swatch color={s.color} label={m} />
            {s.material}
          </span>
        );
      })}
    </span>
  );
}

interface JobFormState {
  name: string;
  file_id: string;
  order_id: string;
  copies: string;
  priority: string;
  due_at: string;
  print_time_min: string;
  filament_g: string;
  materials: string;
  printer_models: string[];
  notes: string;
}

function toForm(job: Job | null, fileId: number | null, files: PrintFile[] | undefined): JobFormState {
  if (job) {
    return {
      name: job.name,
      file_id: job.file_id != null ? String(job.file_id) : '',
      order_id: job.order_id != null ? String(job.order_id) : '',
      copies: String(job.copies),
      priority: String(job.priority),
      due_at: isoToLocalInput(job.due_at),
      print_time_min: job.print_time_min != null ? String(job.print_time_min) : '',
      filament_g: job.filament_g_override != null ? String(job.filament_g_override) : '',
      materials: job.materials.join(', '),
      printer_models: job.printer_models,
      notes: job.notes,
    };
  }
  const f = fileId != null ? files?.find((x) => x.id === fileId) : undefined;
  return {
    name: f ? f.filename.replace(/(\.gcode)?\.3mf$|\.gcode$|\.stl$/i, '') : '',
    file_id: fileId != null ? String(fileId) : '',
    order_id: '',
    copies: '1',
    priority: '0',
    due_at: '',
    print_time_min: '',
    filament_g: '',
    materials: '',
    printer_models: [],
    notes: '',
  };
}

export function JobForm({
  open,
  job,
  fileId,
  onClose,
  onSaved,
}: {
  open: boolean;
  job: Job | null;
  fileId: number | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const toast = useToast();
  const files = useApi<PrintFile[]>(open ? '/files' : null);
  const orders = useApi<Order[]>(open ? '/orders' : null);
  const models = useRegistryPrinters();
  const [f, setF] = useState<JobFormState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const inited = useRef(false);
  useEffect(() => {
    if (!open) {
      inited.current = false;
      return;
    }
    if (inited.current) return;
    if (fileId == null || files.data) {
      setF(toForm(job, fileId, files.data));
      setError(null);
      inited.current = true;
    }
  }, [open, job, fileId, files.data]);

  const set = <K extends keyof JobFormState>(k: K, v: JobFormState[K]) => setF((p) => (p ? { ...p, [k]: v } : p));
  const materialList = (f?.materials ?? '')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);
  const badMaterial = materialList.find((m) => !SPOOL_RE.test(m));
  const selectedFile = files.data?.find((x) => String(x.id) === f?.file_id);

  async function save(e: FormEvent) {
    e.preventDefault();
    if (!f) return;
    if (badMaterial) {
      setError(`Material “${badMaterial}” must look like PLA or PLA:#161616.`);
      return;
    }
    const body: JobBody = {
      name: f.name.trim(),
      file_id: f.file_id ? Number(f.file_id) : null,
      order_id: f.order_id ? Number(f.order_id) : null,
      copies: Number(f.copies) || 1,
      priority: Number(f.priority) || 0,
      due_at: localInputToIso(f.due_at),
      print_time_min: parseOptionalNumber(f.print_time_min),
      filament_g: parseOptionalNumber(f.filament_g),
      materials: materialList,
      printer_models: f.printer_models,
      notes: f.notes,
    };
    if (body.file_id == null && body.print_time_min == null) {
      setError('A job needs an uploaded file or a print time.');
      return;
    }
    setSaving(true);
    setError(null);
    try {
      if (job) await api.put(`/jobs/${job.id}`, body);
      else await api.post('/jobs', body);
      toast.ok(job ? 'Job saved.' : `Queued ${body.name} × ${body.copies}.`);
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
      title={job ? `Edit job` : 'New job'}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" type="submit" form="job-form" busy={saving}>
            {job ? 'Save' : 'Queue job'}
          </Button>
        </>
      }
    >
      {!f ? (
        <SkeletonRows rows={5} cols={2} />
      ) : (
        <form id="job-form" className="form-grid" onSubmit={save}>
          {error && (
            <div className="notice span-2" data-tone="bad" role="alert">
              {error}
            </div>
          )}
          <Field label="Name" className="span-2" hint="Matched against the print name the printer reports, ignoring case, punctuation and extension.">
            {(p) => <input {...p} className="input" required maxLength={128} value={f.name} onChange={(e) => set('name', e.target.value)} data-autofocus />}
          </Field>
          <Field label="File" className="span-2" hint={files.data && files.data.length === 0 ? <>No files uploaded yet. <Link to="/files">Upload one</Link> or enter a print time below.</> : 'A sliced file supplies print time, filament and materials.'}>
            {(p) => (
              <select {...p} className="select" value={f.file_id} onChange={(e) => set('file_id', e.target.value)}>
                <option value="">No file: enter print time and materials</option>
                {files.data?.map((x) => (
                  <option key={x.id} value={x.id}>
                    {x.filename} {x.print_time_s ? `· ${formatDuration(x.print_time_s / 60)}` : ''}
                  </option>
                ))}
              </select>
            )}
          </Field>
          <Field label="Print time (min)" hint={selectedFile?.print_time_s ? `Overrides the file’s ${formatDuration(selectedFile.print_time_s / 60)}.` : f.file_id ? 'Optional with a sliced file.' : 'Required without a file.'}>
            {(p) => <input {...p} className="input tnum" inputMode="decimal" value={f.print_time_min} onChange={(e) => set('print_time_min', e.target.value)} />}
          </Field>
          <Field label="Filament per copy (g)" hint={selectedFile?.filament_g ? `Overrides the file’s ${Math.round(selectedFile.filament_g)} g.` : 'Optional. Used for filament and cost figures when there is no sliced file.'}>
            {(p) => <input {...p} className="input tnum" inputMode="decimal" value={f.filament_g} onChange={(e) => set('filament_g', e.target.value)} />}
          </Field>
          <Field label="Materials" error={badMaterial ? `“${badMaterial}” must look like PLA or PLA:#161616` : null} hint="Comma-separated, e.g. PLA:#161616, PETG">
            {(p) => <input {...p} className="input mono" value={f.materials} onChange={(e) => set('materials', e.target.value)} placeholder="PLA:#161616" />}
          </Field>
          <Field label="Copies">
            {(p) => <input {...p} className="input tnum" type="number" min={1} max={1000} required value={f.copies} onChange={(e) => set('copies', e.target.value)} />}
          </Field>
          <Field label="Priority" hint="Higher runs first.">
            {(p) => <input {...p} className="input tnum" type="number" value={f.priority} onChange={(e) => set('priority', e.target.value)} />}
          </Field>
          <Field label="Due">
            {(p) => <input {...p} className="input" type="datetime-local" value={f.due_at} onChange={(e) => set('due_at', e.target.value)} />}
          </Field>
          <Field label="Order">
            {(p) => (
              <select {...p} className="select" value={f.order_id} onChange={(e) => set('order_id', e.target.value)}>
                <option value="">None</option>
                {orders.data?.map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.reference}
                    {o.customer_name ? ` · ${o.customer_name}` : ''}
                  </option>
                ))}
              </select>
            )}
          </Field>
          <fieldset className="field span-2" style={{ border: 0, padding: 0, margin: 0 }}>
            <legend className="field-label">Allowed printer models</legend>
            <div className="row" style={{ marginTop: 4 }}>
              {(models ?? []).map((m: RegistryPrinter) => (
                <label key={m.key} className="check">
                  <input
                    type="checkbox"
                    checked={f.printer_models.includes(m.key)}
                    onChange={(e) =>
                      set('printer_models', e.target.checked ? [...f.printer_models, m.key] : f.printer_models.filter((k) => k !== m.key))
                    }
                  />
                  {m.name.replace('Bambu Lab ', '')}
                </label>
              ))}
            </div>
            <span className="field-hint">None selected: any printer the file fits.</span>
          </fieldset>
          <Field label="Notes" className="span-2">
            {(p) => <textarea {...p} className="textarea" value={f.notes} onChange={(e) => set('notes', e.target.value)} />}
          </Field>
        </form>
      )}
    </Drawer>
  );
}

const FILTERS: (JobStatus | 'all')[] = ['all', 'queued', 'printing', 'done', 'cancelled'];

export function QueuePage() {
  const [params, setParams] = useSearchParams();
  const live = useLive();
  const jobs = useApi<Job[]>('/jobs');
  const confirm = useConfirm();
  const toast = useToast();
  const [filter, setFilter] = useState<JobStatus | 'all'>('all');
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<Job | null>(null);
  const [fileId, setFileId] = useState<number | null>(null);
  // ?job=N (from the To do list) marks that job's row and scrolls it into view.
  const focusParam = params.get('job');
  const focusJob = focusParam != null && /^\d+$/.test(focusParam) ? Number(focusParam) : null;
  const focusRow = useRef<HTMLTableRowElement>(null);
  const scrolledTo = useRef<number | null>(null);

  useEffect(() => {
    if (params.get('new')) {
      const file = params.get('file');
      setEditing(null);
      setFileId(file ? Number(file) : null);
      setFormOpen(true);
      setParams({}, { replace: true });
    }
  }, [params, setParams]);

  const { reload } = jobs;
  useEffect(() => {
    if (live.eventSeq === 0) return;
    const t = setTimeout(() => void reload(), 400);
    return () => clearTimeout(t);
  }, [live.eventSeq, reload]);

  const counts = useMemo(() => {
    const c: Record<string, number> = { all: jobs.data?.length ?? 0 };
    for (const j of jobs.data ?? []) c[j.status] = (c[j.status] ?? 0) + 1;
    return c;
  }, [jobs.data]);
  const rows = (jobs.data ?? []).filter((j) => filter === 'all' || j.status === filter);
  const focusVisible = focusJob != null && rows.some((j) => j.id === focusJob);
  useEffect(() => {
    if (!focusVisible || scrolledTo.current === focusJob) return;
    scrolledTo.current = focusJob;
    focusRow.current?.scrollIntoView({ block: 'center' });
  }, [focusVisible, focusJob]);

  async function cancel(j: Job) {
    if (!(await confirm({ title: `Cancel ${j.name}?`, body: 'Remaining copies are no longer planned. Copies already printed stay recorded.', confirmLabel: 'Cancel job', danger: true }))) return;
    try {
      await api.post(`/jobs/${j.id}/cancel`);
      toast.ok(`Cancelled ${j.name}.`);
      void reload();
    } catch (e) {
      toast.error(e);
    }
  }
  async function remove(j: Job) {
    if (!(await confirm({ title: `Delete ${j.name}?`, body: 'The job is removed from the queue. Print runs linked to it stay in the history.', confirmLabel: 'Delete job', danger: true }))) return;
    try {
      await api.del(`/jobs/${j.id}`);
      toast.ok(`Deleted ${j.name}.`);
      void reload();
    } catch (e) {
      toast.error(e);
    }
  }

  return (
    <div className="page">
      <div className="page-head">
        <h1>Queue</h1>
        <Button variant="primary" onClick={() => { setEditing(null); setFileId(null); setFormOpen(true); }}>
          <Icon name="plus" size={14} /> New job
        </Button>
      </div>
      <div className="notice" data-tone="info">
        <Icon name="info" size={14} />
        <span>{SEND_FROM_STUDIO}</span>
      </div>
      <div className="card">
        <div className="tabs" role="tablist" aria-label="Filter by status" style={{ padding: '0 8px' }}>
          {FILTERS.map((s) => (
            <button key={s} role="tab" aria-selected={filter === s} onClick={() => setFilter(s)}>
              {s === 'all' ? 'All' : JOB_LABELS[s].label}
              <span className="count">{counts[s] ?? 0}</span>
            </button>
          ))}
        </div>
        {jobs.error && <div className="notice" data-tone="bad">{jobs.error}</div>}
        {jobs.data === undefined ? (
          <SkeletonRows rows={6} cols={8} />
        ) : rows.length === 0 ? (
          <Empty
            title={jobs.data.length === 0 ? 'The queue is empty' : 'No jobs with this status'}
            action={jobs.data.length === 0 ? <Button variant="primary" onClick={() => { setEditing(null); setFileId(null); setFormOpen(true); }}>New job</Button> : undefined}
          >
            {jobs.data.length === 0 ? 'Upload a sliced file and create a job from it, or queue a job with a print time and materials.' : null}
          </Empty>
        ) : (
          <Table label="Jobs" minWidth={1000}>
            <thead>
              <tr>
                <th className="num">Prio</th>
                <th>Job</th>
                <th>Materials</th>
                <th style={{ width: 150 }}>Copies</th>
                <th className="num">Estimate</th>
                <th>Due</th>
                <th>Status</th>
                <th>Order</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {rows.map((j) => {
                const overdue = j.due_at && j.status !== 'done' && j.status !== 'cancelled' && new Date(j.due_at) < new Date();
                return (
                  <tr key={j.id} ref={j.id === focusJob ? focusRow : undefined} className={j.id === focusJob ? 'selected' : undefined} aria-current={j.id === focusJob ? 'true' : undefined}>
                    <td className="num">{j.priority}</td>
                    <td>
                      <div className="cell-thumb">
                        <Thumb fileId={j.file_id} available={j.has_thumbnail} alt={`Plate preview of ${j.name}`} />
                        <div style={{ minWidth: 0 }}>
                          <div className="cell-title">{j.name}</div>
                          <div className="cell-sub">{j.file_name ?? 'no file'}{j.printer_models.length ? ` · ${j.printer_models.join(', ')} only` : ''}</div>
                        </div>
                      </div>
                    </td>
                    <td>{j.materials.length > 0 ? (
                      <Materials list={j.materials} />
                    ) : j.file_materials.length > 0 ? (
                      <Materials list={j.file_materials} />
                    ) : j.file_id != null ? (
                      <span className="small faint" title="The file's analysis names no filament">not in file</span>
                    ) : (
                      <Materials list={[]} />
                    )}</td>
                    <td>
                      <div className="progress-row">
                        <ProgressBar value={j.copies_done / j.copies} tone={j.status === 'done' ? 'ok' : 'info'} label={`${j.name} copies done`} />
                        <span className="tnum small nowrap">{j.copies_done} / {j.copies}</span>
                      </div>
                    </td>
                    <td className="num nowrap">
                      {j.estimated_min != null ? formatDuration(j.estimated_min) : <Na reason="no print time: upload a sliced file or set one" />}
                    </td>
                    <td className="small nowrap" style={overdue ? { color: 'var(--bad)' } : undefined}>
                      {j.due_at ? <>{formatDateTime(j.due_at)}{overdue && ' · overdue'}</> : <Na reason="no due date" />}
                    </td>
                    <td><StatusPill status={labelOf(JOB_LABELS, j.status)} /></td>
                    <td className="small">{j.order_reference ? <Link to="/orders">{j.order_reference}</Link> : <span className="faint">—</span>}</td>
                    <td className="actions">
                      <Button size="sm" variant="ghost" onClick={() => { setEditing(j); setFileId(null); setFormOpen(true); }} aria-label={`Edit ${j.name}`}>
                        <Icon name="edit" size={14} />
                      </Button>
                      {(j.status === 'queued' || j.status === 'printing') && (
                        <Button size="sm" variant="ghost" onClick={() => cancel(j)}>Cancel</Button>
                      )}
                      <Button size="sm" variant="ghost" onClick={() => remove(j)} aria-label={`Delete ${j.name}`} disabled={j.status === 'printing'} title={j.status === 'printing' ? 'A printing job cannot be deleted; cancel it first.' : undefined}>
                        <Icon name="trash" size={14} />
                      </Button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </Table>
        )}
      </div>
      <JobForm
        open={formOpen}
        job={editing}
        fileId={fileId}
        onClose={() => setFormOpen(false)}
        onSaved={() => {
          setFormOpen(false);
          void reload();
        }}
      />
    </div>
  );
}
