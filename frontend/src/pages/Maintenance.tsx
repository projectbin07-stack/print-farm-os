import { useEffect, useMemo, useState, type FormEvent } from 'react';
import { api, errorMessage } from '../api/client';
import type { Job, MaintenanceLog, MaintenanceTask, Printer, Run, RunOutcome } from '../api/types';
import { Button } from '../components/Button';
import { Dialog, useConfirm } from '../components/Dialog';
import { Drawer } from '../components/Drawer';
import { Empty } from '../components/Empty';
import { Field } from '../components/Field';
import { Icon } from '../components/Icon';
import { Na, Val } from '../components/Na';
import { SimBadge, StatusPill } from '../components/Pill';
import { ProgressBar } from '../components/ProgressBar';
import { SkeletonRows } from '../components/Skeleton';
import { Table } from '../components/Table';
import { useToast } from '../components/Toast';
import { formatDateTime, formatDuration, formatRelative, localInputToIso, isoToLocalInput, parseOptionalNumber } from '../lib/format';
import { labelOf, MAINTENANCE_LABELS, RUN_LABELS } from '../lib/status';
import { useApi } from '../lib/useApi';
import { usePrinters } from '../lib/usePrinters';

function PrinterSelect({ printers, value, onChange, autoFocus }: { printers: Printer[]; value: string; onChange: (v: string) => void; autoFocus?: boolean }) {
  return (
    <Field label="Printer">
      {(p) => (
        <select {...p} className="select" required value={value} onChange={(e) => onChange(e.target.value)} data-autofocus={autoFocus || undefined}>
          <option value="" disabled>
            Choose a printer
          </option>
          {printers.map((pr) => (
            <option key={pr.id} value={pr.id}>
              {pr.name}
            </option>
          ))}
        </select>
      )}
    </Field>
  );
}

function TaskDrawer({ open, printers, onClose, onSaved }: { open: boolean; printers: Printer[]; onClose: () => void; onSaved: () => void }) {
  const toast = useToast();
  const [printerId, setPrinterId] = useState('');
  const [title, setTitle] = useState('');
  const [hours, setHours] = useState('');
  const [days, setDays] = useState('');
  const [notes, setNotes] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (open) {
      setPrinterId(printers[0] ? String(printers[0].id) : '');
      setTitle('');
      setHours('');
      setDays('');
      setNotes('');
      setError(null);
    }
  }, [open, printers]);

  async function save(e: FormEvent) {
    e.preventDefault();
    const interval_hours = parseOptionalNumber(hours);
    const interval_days = parseOptionalNumber(days);
    if (interval_hours == null && interval_days == null) {
      setError('Set an interval in print hours, days, or both.');
      return;
    }
    setSaving(true);
    setError(null);
    try {
      await api.post('/maintenance/tasks', {
        printer_id: Number(printerId),
        title: title.trim(),
        interval_hours,
        interval_days: interval_days != null ? Math.round(interval_days) : null,
        notes,
      });
      toast.ok('Maintenance task added.');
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
      title="New maintenance task"
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" type="submit" form="task-form" busy={saving}>Add task</Button>
        </>
      }
    >
      <form id="task-form" className="form-grid" onSubmit={save}>
        {error && <div className="notice span-2" data-tone="bad" role="alert">{error}</div>}
        <div className="span-2">
          <PrinterSelect printers={printers} value={printerId} onChange={setPrinterId} autoFocus />
        </div>
        <Field label="Title" className="span-2">
          {(p) => <input {...p} className="input" required maxLength={128} value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Lubricate carbon rods" />}
        </Field>
        <Field label="Every … print hours">
          {(p) => <input {...p} className="input tnum" inputMode="decimal" value={hours} onChange={(e) => setHours(e.target.value)} placeholder="200" />}
        </Field>
        <Field label="Every … days">
          {(p) => <input {...p} className="input tnum" inputMode="numeric" value={days} onChange={(e) => setDays(e.target.value)} placeholder="90" />}
        </Field>
        <div className="field-hint span-2">With both set, the task is due at whichever comes first.</div>
        <Field label="Notes" className="span-2">
          {(p) => <textarea {...p} className="textarea" value={notes} onChange={(e) => setNotes(e.target.value)} />}
        </Field>
      </form>
    </Drawer>
  );
}

function CompleteDialog({ task, onClose, onSaved }: { task: MaintenanceTask; onClose: () => void; onSaved: () => void }) {
  const toast = useToast();
  const [description, setDescription] = useState('');
  const [cost, setCost] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  async function save() {
    setSaving(true);
    try {
      await api.post(`/maintenance/tasks/${task.id}/complete`, { description, parts_cost: parseOptionalNumber(cost) });
      toast.ok(`${task.title} marked done.`);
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
      title={`Complete: ${task.title}`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" onClick={save} busy={saving}>Mark done</Button>
        </>
      }
    >
      {error && <div className="notice" data-tone="bad" role="alert">{error}</div>}
      <Field label="What was done" hint={`Empty uses the task title.`}>
        {(p) => <textarea {...p} className="textarea" value={description} onChange={(e) => setDescription(e.target.value)} data-autofocus />}
      </Field>
      <Field label="Parts cost">
        {(p) => <input {...p} className="input tnum" inputMode="decimal" value={cost} onChange={(e) => setCost(e.target.value)} style={{ width: 140 }} />}
      </Field>
    </Dialog>
  );
}

function LogDialog({ printers, onClose, onSaved }: { printers: Printer[]; onClose: () => void; onSaved: () => void }) {
  const toast = useToast();
  const [printerId, setPrinterId] = useState(printers[0] ? String(printers[0].id) : '');
  const [description, setDescription] = useState('');
  const [cost, setCost] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  async function save() {
    if (!description.trim()) {
      setError('Describe what was done.');
      return;
    }
    setSaving(true);
    try {
      await api.post('/maintenance/logs', { printer_id: Number(printerId), description: description.trim(), parts_cost: parseOptionalNumber(cost) });
      toast.ok('Log entry added.');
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
      title="Add maintenance log entry"
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" onClick={save} busy={saving}>Add entry</Button>
        </>
      }
    >
      {error && <div className="notice" data-tone="bad" role="alert">{error}</div>}
      <PrinterSelect printers={printers} value={printerId} onChange={setPrinterId} autoFocus />
      <Field label="Description">
        {(p) => <textarea {...p} className="textarea" required value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Replaced hotend heater cartridge" />}
      </Field>
      <Field label="Parts cost">
        {(p) => <input {...p} className="input tnum" inputMode="decimal" value={cost} onChange={(e) => setCost(e.target.value)} style={{ width: 140 }} />}
      </Field>
    </Dialog>
  );
}

function RunEditDialog({ run, onClose, onSaved }: { run: Run; onClose: () => void; onSaved: () => void }) {
  const toast = useToast();
  const [outcome, setOutcome] = useState<RunOutcome>(run.outcome);
  const [reason, setReason] = useState(run.failure_reason);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  async function save() {
    setSaving(true);
    try {
      await api.patch(`/runs/${run.id}`, { outcome: outcome !== run.outcome ? outcome : null, failure_reason: reason });
      toast.ok('Run updated.');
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
      title={`Run #${run.id}: ${run.task_name || run.job || 'print'}`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" onClick={save} busy={saving}>Save</Button>
        </>
      }
    >
      {error && <div className="notice" data-tone="bad" role="alert">{error}</div>}
      <p className="small muted">
        {run.printer} · {formatDateTime(run.started_at)} · source: {run.source}
      </p>
      <Field label="Outcome" hint="Changing to or from success adjusts the job’s copy count.">
        {(p) => (
          <select {...p} className="select" value={outcome} onChange={(e) => setOutcome(e.target.value as RunOutcome)} data-autofocus>
            {(['success', 'failed', 'cancelled', 'unknown'] as const).map((o) => (
              <option key={o} value={o}>{RUN_LABELS[o].label}</option>
            ))}
          </select>
        )}
      </Field>
      <Field label="Failure reason">
        {(p) => <input {...p} className="input" value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Spaghetti, bed adhesion, clog…" list="reason-options" />}
      </Field>
      <datalist id="reason-options">
        {['bed adhesion', 'spaghetti', 'nozzle clog', 'filament runout', 'warping', 'layer shift', 'power loss', 'operator cancelled'].map((r) => (
          <option key={r} value={r} />
        ))}
      </datalist>
    </Dialog>
  );
}

function ManualRunDrawer({ open, printers, onClose, onSaved }: { open: boolean; printers: Printer[]; onClose: () => void; onSaved: () => void }) {
  const toast = useToast();
  const jobs = useApi<Job[]>(open ? '/jobs' : null);
  const now = new Date();
  const [f, setF] = useState({ printer_id: '', job_id: '', task_name: '', started: '', ended: '', outcome: 'success', reason: '', grams: '' });
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (open) {
      const end = new Date();
      const start = new Date(end.getTime() - 2 * 3600_000);
      setF({ printer_id: printers[0] ? String(printers[0].id) : '', job_id: '', task_name: '', started: isoToLocalInput(start.toISOString()), ended: isoToLocalInput(end.toISOString()), outcome: 'success', reason: '', grams: '' });
      setError(null);
    }
  }, [open, printers]);
  const set = (k: keyof typeof f, v: string) => setF((p) => ({ ...p, [k]: v }));

  async function save(e: FormEvent) {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      await api.post('/runs', {
        printer_id: Number(f.printer_id),
        job_id: f.job_id ? Number(f.job_id) : null,
        task_name: f.task_name.trim(),
        started_at: localInputToIso(f.started),
        ended_at: localInputToIso(f.ended),
        outcome: f.outcome,
        failure_reason: f.outcome === 'success' ? '' : f.reason,
        filament_g: parseOptionalNumber(f.grams),
      });
      toast.ok('Run recorded.');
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
      title="Record a print by hand"
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" type="submit" form="run-form" busy={saving}>Record run</Button>
        </>
      }
    >
      <p className="small muted">For manual printers, or prints made while Print Farm OS was not connected.</p>
      <form id="run-form" className="form-grid" onSubmit={save}>
        {error && <div className="notice span-2" data-tone="bad" role="alert">{error}</div>}
        <div className="span-2">
          <PrinterSelect printers={printers} value={f.printer_id} onChange={(v) => set('printer_id', v)} autoFocus />
        </div>
        <Field label="Job" hint="A successful run counts as one copy of the job.">
          {(p) => (
            <select {...p} className="select" value={f.job_id} onChange={(e) => set('job_id', e.target.value)}>
              <option value="">None</option>
              {jobs.data?.filter((j) => j.status === 'queued' || j.status === 'printing').map((j) => (
                <option key={j.id} value={j.id}>{j.name}</option>
              ))}
            </select>
          )}
        </Field>
        <Field label="Print name">
          {(p) => <input {...p} className="input" value={f.task_name} onChange={(e) => set('task_name', e.target.value)} placeholder="Defaults to the job name" />}
        </Field>
        <Field label="Started">
          {(p) => <input {...p} className="input" type="datetime-local" required value={f.started} max={isoToLocalInput(now.toISOString())} onChange={(e) => set('started', e.target.value)} />}
        </Field>
        <Field label="Ended">
          {(p) => <input {...p} className="input" type="datetime-local" required value={f.ended} onChange={(e) => set('ended', e.target.value)} />}
        </Field>
        <Field label="Outcome">
          {(p) => (
            <select {...p} className="select" value={f.outcome} onChange={(e) => set('outcome', e.target.value)}>
              <option value="success">Success</option>
              <option value="failed">Failed</option>
              <option value="cancelled">Cancelled</option>
            </select>
          )}
        </Field>
        <Field label="Filament (g)" hint="Empty: taken from the job’s file for a success.">
          {(p) => <input {...p} className="input tnum" inputMode="decimal" value={f.grams} onChange={(e) => set('grams', e.target.value)} />}
        </Field>
        {f.outcome !== 'success' && (
          <Field label="Failure reason" className="span-2">
            {(p) => <input {...p} className="input" value={f.reason} onChange={(e) => set('reason', e.target.value)} list="reason-options" />}
          </Field>
        )}
      </form>
    </Drawer>
  );
}

const FAILURE_OUTCOMES: RunOutcome[] = ['failed', 'cancelled', 'unknown'];

export function MaintenancePage() {
  const tasks = useApi<MaintenanceTask[]>('/maintenance');
  const logs = useApi<MaintenanceLog[]>('/maintenance/logs');
  const { printers } = usePrinters();
  const confirm = useConfirm();
  const toast = useToast();
  const [taskOpen, setTaskOpen] = useState(false);
  const [completing, setCompleting] = useState<MaintenanceTask | null>(null);
  const [logOpen, setLogOpen] = useState(false);
  const [outcome, setOutcome] = useState<RunOutcome>('failed');
  const runs = useApi<Run[]>(`/runs?outcome=${outcome}&limit=100`);
  const [editingRun, setEditingRun] = useState<Run | null>(null);
  const [manualOpen, setManualOpen] = useState(false);
  const names = useMemo(() => new Map((printers ?? []).map((p) => [p.id, p.name])), [printers]);
  const plist = printers ?? [];

  async function removeTask(t: MaintenanceTask) {
    if (!(await confirm({ title: `Delete “${t.title}”?`, body: 'The task stops being tracked. Its log entries stay.', confirmLabel: 'Delete task', danger: true }))) return;
    try {
      await api.del(`/maintenance/tasks/${t.id}`);
      toast.ok('Task deleted.');
      void tasks.reload();
    } catch (e) {
      toast.error(e);
    }
  }

  return (
    <div className="page">
      <div className="page-head">
        <h1>Maintenance</h1>
        <Button onClick={() => setLogOpen(true)} disabled={plist.length === 0}>Add log entry</Button>
        <Button variant="primary" onClick={() => setTaskOpen(true)} disabled={plist.length === 0} title={plist.length === 0 ? 'Add a printer first' : undefined}>
          <Icon name="plus" size={14} /> New task
        </Button>
      </div>

      <section className="card" aria-label="Maintenance tasks">
        <div className="card-head">
          <h3>Tasks</h3>
          <span className="small faint">sorted by how close they are to due</span>
        </div>
        {tasks.error && <div className="notice" data-tone="bad">{tasks.error}</div>}
        {tasks.data === undefined ? (
          <SkeletonRows rows={3} cols={5} />
        ) : tasks.data.length === 0 ? (
          <Empty compact title="No maintenance tasks">
            Add recurring tasks per printer, by print hours or days, such as “clean and lubricate rods every 200 h”.
          </Empty>
        ) : (
          <Table label="Maintenance tasks" minWidth={860}>
            <thead>
              <tr>
                <th>Task</th>
                <th>Printer</th>
                <th>Interval</th>
                <th style={{ width: 220 }}>Progress to due</th>
                <th>State</th>
                <th>Last done</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {tasks.data.map((t) => {
                const st = labelOf(MAINTENANCE_LABELS, t.state);
                const interval = [t.interval_hours ? `${t.interval_hours} h` : null, t.interval_days ? `${t.interval_days} d` : null].filter(Boolean).join(' or ');
                return (
                  <tr key={t.id}>
                    <td>
                      <div className="cell-title">{t.title}</div>
                      {t.notes && <div className="cell-sub">{t.notes}</div>}
                    </td>
                    <td className="small">{names.get(t.printer_id) ?? `#${t.printer_id}`}</td>
                    <td className="small nowrap">every {interval}</td>
                    <td>
                      <div className="progress-row">
                        <ProgressBar value={t.fraction} tone={st.tone} label={`${t.title} progress to due`} />
                        <span className="tnum small nowrap" style={{ minWidth: 40, textAlign: 'right' }}>{Math.round(t.fraction * 100)}%</span>
                      </div>
                      <div className="cell-sub tnum">
                        {t.interval_hours ? `${t.hours_since} / ${t.interval_hours} h` : ''}
                        {t.interval_hours && t.interval_days ? ' · ' : ''}
                        {t.interval_days ? `${t.days_since} / ${t.interval_days} d` : ''}
                      </div>
                    </td>
                    <td><StatusPill status={st} /></td>
                    <td className="small nowrap">{t.last_done_at ? formatRelative(t.last_done_at) : <span className="faint">never</span>}</td>
                    <td className="actions">
                      <Button size="sm" onClick={() => setCompleting(t)}>
                        <Icon name="check" size={13} /> Done
                      </Button>
                      <Button size="sm" variant="ghost" onClick={() => removeTask(t)} aria-label={`Delete ${t.title}`}>
                        <Icon name="trash" size={14} />
                      </Button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </Table>
        )}
      </section>

      <div className="grid-2">
        <section className="card" aria-label="Failure log">
          <div className="card-head">
            <h3>Failure log</h3>
            <Button size="sm" onClick={() => setManualOpen(true)} disabled={plist.length === 0}>
              <Icon name="plus" size={12} /> Record a print
            </Button>
          </div>
          <div className="tabs" role="tablist" aria-label="Outcome" style={{ padding: '0 8px' }}>
            {FAILURE_OUTCOMES.map((o) => (
              <button key={o} role="tab" aria-selected={outcome === o} onClick={() => setOutcome(o)}>
                {RUN_LABELS[o].label}
              </button>
            ))}
          </div>
          {runs.data === undefined ? (
            <SkeletonRows rows={4} cols={4} />
          ) : runs.data.length === 0 ? (
            <Empty compact title={`No ${RUN_LABELS[outcome].label.toLowerCase()} runs`}>Runs are recorded from printer telemetry; record others by hand.</Empty>
          ) : (
            <Table label="Runs">
              <thead>
                <tr>
                  <th>Print</th>
                  <th>When</th>
                  <th className="num">Duration</th>
                  <th>Reason</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {runs.data.map((r) => (
                  <tr key={r.id}>
                    <td>
                      <div className="row tight">
                        <span className="cell-title">{r.task_name || r.job || <Na reason="no name recorded" />}</span>
                        {r.simulated && <SimBadge />}
                      </div>
                      <div className="cell-sub">{r.printer} · {r.source}{r.progress_pct != null ? ` · stopped at ${Math.round(r.progress_pct)}%` : ''}</div>
                    </td>
                    <td className="small nowrap">{formatDateTime(r.started_at)}</td>
                    <td className="num nowrap"><Val v={formatDuration(r.duration_min)} reason="not recorded" /></td>
                    <td className="small">{r.failure_reason || <span className="faint">no reason recorded</span>}</td>
                    <td className="actions">
                      <Button size="sm" variant="ghost" onClick={() => setEditingRun(r)} aria-label={`Edit run ${r.id}`}>
                        <Icon name="edit" size={14} />
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </Table>
          )}
        </section>

        <section className="card" aria-label="Maintenance log">
          <div className="card-head">
            <h3>Maintenance log</h3>
          </div>
          {logs.data === undefined ? (
            <SkeletonRows rows={4} cols={3} />
          ) : logs.data.length === 0 ? (
            <Empty compact title="Nothing logged yet">Completed tasks and manual entries appear here.</Empty>
          ) : (
            <Table label="Maintenance log">
              <thead>
                <tr>
                  <th>Done</th>
                  <th>Printer</th>
                  <th>Description</th>
                  <th className="num">At hours</th>
                  <th className="num">Parts</th>
                </tr>
              </thead>
              <tbody>
                {logs.data.map((l) => (
                  <tr key={l.id}>
                    <td className="small nowrap">{formatDateTime(l.done_at)}</td>
                    <td className="small">{names.get(l.printer_id) ?? `#${l.printer_id}`}</td>
                    <td>{l.description}</td>
                    <td className="num">{l.print_hours.toFixed(1)}</td>
                    <td className="num"><Val v={l.parts_cost != null ? l.parts_cost.toFixed(2) : null} reason="no cost recorded" /></td>
                  </tr>
                ))}
              </tbody>
            </Table>
          )}
        </section>
      </div>

      <TaskDrawer open={taskOpen} printers={plist} onClose={() => setTaskOpen(false)} onSaved={() => { setTaskOpen(false); void tasks.reload(); }} />
      {completing && <CompleteDialog task={completing} onClose={() => setCompleting(null)} onSaved={() => { setCompleting(null); void tasks.reload(); void logs.reload(); }} />}
      {logOpen && <LogDialog printers={plist} onClose={() => setLogOpen(false)} onSaved={() => { setLogOpen(false); void logs.reload(); }} />}
      {editingRun && <RunEditDialog run={editingRun} onClose={() => setEditingRun(null)} onSaved={() => { setEditingRun(null); void runs.reload(); }} />}
      <ManualRunDrawer open={manualOpen} printers={plist} onClose={() => setManualOpen(false)} onSaved={() => { setManualOpen(false); void runs.reload(); }} />
    </div>
  );
}
