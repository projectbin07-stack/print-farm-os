import { useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { api, ApiError, errorMessage } from '../api/client';
import type { Fact, MaintenanceTask, Printer, Run } from '../api/types';
import { BedControl } from '../components/BedControl';
import { Button } from '../components/Button';
import { useConfirm } from '../components/Dialog';
import { Empty } from '../components/Empty';
import { Icon } from '../components/Icon';
import { Na, Val } from '../components/Na';
import { Pill, SimBadge, StatusPill, Tag } from '../components/Pill';
import { LinkNotice, PrinterActions, SIGNING_HELP, TelemetryStats, Trays } from '../components/PrinterCard';
import { ProgressBar } from '../components/ProgressBar';
import { Skeleton, SkeletonRows } from '../components/Skeleton';
import { Table } from '../components/Table';
import { useToast } from '../components/Toast';
import { saveJson } from '../lib/download';
import { formatDateTime, formatDuration, formatGrams, formatRelative, safeFilename } from '../lib/format';
import { labelOf, MAINTENANCE_LABELS, printerState, RUN_LABELS } from '../lib/status';
import { useApi } from '../lib/useApi';
import { useLive } from '../live/store';
import { useRegistryPrinters } from '../lib/usePrinters';
import { PrinterForm } from './PrinterForm';

const FACT_LABELS: Record<string, string> = {
  slicer_model_id: 'Bambu Studio model id',
  camera_stream: 'Camera stream',
  camera_port: 'Camera port',
  chamber_temperature: 'Chamber temperature in report',
};

/** Why the diagnostics file could not be made, in words an operator can act on. */
function diagnosticsProblem(e: unknown): string {
  if (e instanceof ApiError && e.status === 404) {
    return /^(404 )?not found$/i.test(e.message)
      ? 'This server has no diagnostics endpoint. Update Print Farm OS to download diagnostics.'
      : `Diagnostics are not available: ${e.message}`;
  }
  return `Could not build the diagnostics file: ${errorMessage(e)}`;
}

function FactRow({ name, fact }: { name: string; fact: Fact | null }) {
  return (
    <tr>
      <td className="small">{FACT_LABELS[name] ?? name}</td>
      <td className="mono small">{fact ? String(fact.value) : <Na reason="the registry has no sourced value for this model" />}</td>
      <td>
        {fact ? (
          <Tag tone={fact.basis === 'official' ? 'ok' : 'warn'} title={fact.basis === 'official' ? 'From Bambu Lab documentation or source' : 'Observed by the community, not documented by Bambu Lab'}>
            {fact.basis}
          </Tag>
        ) : null}
      </td>
      <td className="small">
        {fact?.note && <div className="faint">{fact.note}</div>}
        {fact?.sources.map((s, i) => (
          <div key={s} className="ellipsis" style={{ maxWidth: 360 }}>
            <a href={s} target="_blank" rel="noreferrer noopener" title={s}>
              source {i + 1} <Icon name="external" size={11} />
            </a>
          </div>
        ))}
      </td>
    </tr>
  );
}

export function PrinterDetailPage() {
  const { id } = useParams();
  const pid = Number(id);
  const live = useLive();
  const q = useApi<Printer>(`/printers/${pid}`);
  const runs = useApi<Run[]>(`/runs?printer_id=${pid}&limit=25`);
  const tasks = useApi<MaintenanceTask[]>('/maintenance');
  const models = useRegistryPrinters();
  const confirm = useConfirm();
  const toast = useToast();
  const [editOpen, setEditOpen] = useState(false);
  const [diagBusy, setDiagBusy] = useState(false);
  const [diagError, setDiagError] = useState<string | null>(null);

  const { reload: reloadRuns } = runs;
  useEffect(() => {
    if (live.eventSeq > 0) void reloadRuns();
  }, [live.eventSeq, reloadRuns]);
  // The printer row changed (its bed state, a rename): the stream says so, the row is refetched.
  const { reload: reloadPrinter } = q;
  useEffect(() => {
    if (live.printersSeq > 0) void reloadPrinter();
  }, [live.printersSeq, reloadPrinter]);

  // A failed refetch keeps the page: only a printer that never loaded is an error page.
  if (q.error && !q.data) {
    return (
      <div className="page">
        <div className="notice" data-tone="bad">{q.error}</div>
        <Link to="/printers">Back to printers</Link>
      </div>
    );
  }
  const printer = q.data ? { ...q.data, status: live.statuses[pid] ?? q.data.status } : undefined;
  const status = printer?.status ?? null;
  const model = models?.find((m) => m.key === printer?.model_key);
  const myTasks = tasks.data?.filter((t) => t.printer_id === pid) ?? [];

  async function forgetTrust() {
    if (!printer) return;
    const ok = await confirm({
      title: `Forget pinned certificate of ${printer.name}?`,
      body: 'Use this after a mainboard replacement. The next certificate the printer presents will be pinned. If you do not know why the certificate changed, do not continue.',
      confirmLabel: 'Forget certificate',
      danger: true,
    });
    if (!ok) return;
    try {
      const r = await api.del<{ cleared: boolean }>(`/printers/${printer.id}/trust`);
      toast.ok(r.cleared ? 'Pinned certificate forgotten.' : 'No pinned certificate was stored.');
    } catch (e) {
      toast.error(e);
    }
  }

  async function downloadDiagnostics() {
    if (!printer) return;
    setDiagBusy(true);
    setDiagError(null);
    try {
      const data = await api.get<unknown>(`/printers/${printer.id}/diagnostics`);
      const name = `diagnostics-${safeFilename(printer.name)}.json`;
      saveJson(name, data);
      toast.ok(`Saved ${name}.`);
    } catch (e) {
      setDiagError(diagnosticsProblem(e));
    } finally {
      setDiagBusy(false);
    }
  }

  return (
    <div className="page">
      <div className="page-head">
        <div className="row" style={{ marginRight: 'auto' }}>
          <Link to="/printers" className="small">
            Printers
          </Link>
          <span className="faint">/</span>
          {printer ? <h1>{printer.name}</h1> : <Skeleton width={160} height={20} />}
          {status?.simulated && <SimBadge />}
          {printer && <StatusPill status={printerState(status)} />}
        </div>
        {printer && <PrinterActions printer={printer} status={status} />}
        {printer && (
          <Button onClick={() => setEditOpen(true)}>
            <Icon name="edit" size={14} /> Edit
          </Button>
        )}
      </div>
      {printer?.signing_required && (
        <div className="notice" data-tone="warn">
          <Icon name="lock" size={14} /> {SIGNING_HELP}
        </div>
      )}

      <div className="grid-2">
        <section className="card" aria-label="Live status">
          <div className="card-head">
            <h3>Live status</h3>
            <span className="small faint" title={formatDateTime(status?.updated_at) ?? undefined}>
              {status?.updated_at ? `updated ${formatRelative(status.updated_at)}` : 'no update yet'}
            </span>
          </div>
          <div className="card-body stack">
            {printer && <BedControl printer={printer} variant="detail" onChanged={q.reload} />}
            {!printer ? (
              <Skeleton height={120} />
            ) : !status ? (
              <div className="faint">No status reported yet.</div>
            ) : (
              <>
                <LinkNotice printer={printer} status={status} onChanged={q.reload} />
                {status.link === 'online' && (
                  <>
                    <div>
                      <div className="row" style={{ justifyContent: 'space-between' }}>
                        <span className="pcard-task">{status.task_name ?? <span className="faint">No print</span>}</span>
                        <span className="tnum">{status.progress_pct != null ? `${Math.round(status.progress_pct)}%` : <Na />}</span>
                      </div>
                      <div style={{ marginTop: 6 }}>
                        <ProgressBar large value={status.progress_pct != null ? status.progress_pct / 100 : null} label="Progress" tone={status.activity === 'paused' ? 'warn' : 'info'} />
                      </div>
                    </div>
                    <TelemetryStats status={status} />
                    <Trays status={status} />
                    {status.errors.length > 0 && (
                      <ul className="errors">
                        {status.errors.map((e, i) => (
                          <li key={i} data-severity={e.severity}>
                            {e.code}: {e.message}
                          </li>
                        ))}
                      </ul>
                    )}
                    <dl className="kv small">
                      <dt>Printer state</dt>
                      <dd className="mono"><Val v={status.raw_state} /></dd>
                      <dt>Wi-Fi</dt>
                      <dd><Val v={status.wifi_dbm != null ? `${status.wifi_dbm} dBm` : null} /></dd>
                      <dt>Speed level</dt>
                      <dd><Val v={status.speed_level} /></dd>
                      <dt>Firmware</dt>
                      <dd><Val v={status.firmware} /></dd>
                    </dl>
                  </>
                )}
              </>
            )}
          </div>
        </section>

        <section className="card" aria-label="Printer details">
          <div className="card-head">
            <h3>Printer</h3>
          </div>
          <div className="card-body">
            {!printer ? (
              <Skeleton height={120} />
            ) : (
              <dl className="kv">
                <dt>Model</dt>
                <dd>{printer.model_name}</dd>
                <dt>Connection</dt>
                <dd>
                  {printer.connection_kind === 'manual' ? 'Manual' : 'Bambu LAN'}{' '}
                  {printer.host && <span className="mono faint">{printer.host}{printer.port ? `:${printer.port}` : ''}</span>}
                </dd>
                <dt>Serial</dt>
                <dd className="mono"><Val v={printer.serial} reason="not set" /></dd>
                <dt>Access code</dt>
                <dd>{printer.has_access_code ? <Tag tone="ok">stored</Tag> : <Tag>not stored</Tag>}</dd>
                <dt>Nozzle</dt>
                <dd>{printer.nozzle_mm} mm</dd>
                <dt>AMS units</dt>
                <dd>{printer.ams_units}</dd>
                <dt>Print hours</dt>
                <dd>
                  {printer.print_hours.toFixed(1)} h{' '}
                  <span className="faint small">(includes {printer.base_print_hours} base hours)</span>
                </dd>
                {model && (
                  <>
                    <dt>Build volume</dt>
                    <dd>{model.build_volume_mm.join(' × ')} mm{model.enclosed ? ' · enclosed' : ' · open frame'}</dd>
                  </>
                )}
                {printer.notes && (
                  <>
                    <dt>Notes</dt>
                    <dd>{printer.notes}</dd>
                  </>
                )}
              </dl>
            )}
            {printer?.connection_kind === 'bambu-lan' && (
              <div className="stack" style={{ marginTop: 12, gap: 6 }}>
                <div className="row">
                  <Button size="sm" variant="ghost" onClick={forgetTrust}>
                    <Icon name="lock" size={13} /> Forget pinned certificate…
                  </Button>
                  <Button size="sm" variant="ghost" onClick={downloadDiagnostics} busy={diagBusy} aria-describedby="diagnostics-hint">
                    {!diagBusy && <Icon name="download" size={13} />} Download diagnostics
                  </Button>
                </div>
                {diagError && (
                  <div className="notice" data-tone="bad" role="alert">
                    <Icon name="alert" size={14} />
                    <span>{diagError}</span>
                  </div>
                )}
                <div className="field-hint" id="diagnostics-hint">
                  Diagnostics: what this printer reports, as a JSON file for a hardware compatibility report. The serial
                  number, network addresses, access code and print names are replaced with placeholders on the server.
                </div>
              </div>
            )}
          </div>
        </section>
      </div>

      <section className="card" aria-label="Connection facts">
        <div className="card-head">
          <h3>Connection facts for {model?.name ?? 'this model'}</h3>
          <span className="small faint">from the shared printer registry, each with its basis</span>
        </div>
        <div className="card-body flush">
          {!model ? (
            <SkeletonRows rows={3} cols={4} />
          ) : (
            <Table label="Connection facts">
              <thead>
                <tr>
                  <th>Fact</th>
                  <th>Value</th>
                  <th>Basis</th>
                  <th>Sources</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(model.connection).map(([k, f]) => (
                  <FactRow key={k} name={k} fact={f} />
                ))}
              </tbody>
            </Table>
          )}
        </div>
      </section>

      <div className="grid-2">
        <section className="card" aria-label="Recent runs">
          <div className="card-head">
            <h3>Recent runs</h3>
          </div>
          <div className="card-body flush">
            {runs.data === undefined ? (
              <SkeletonRows rows={4} cols={4} />
            ) : runs.data.length === 0 ? (
              <Empty compact title="No runs recorded">Prints this printer runs are recorded automatically from its telemetry.</Empty>
            ) : (
              <Table label="Recent runs">
                <thead>
                  <tr>
                    <th>Print</th>
                    <th>Started</th>
                    <th className="num">Duration</th>
                    <th className="num">Filament</th>
                    <th>Outcome</th>
                  </tr>
                </thead>
                <tbody>
                  {runs.data.map((r) => (
                    <tr key={r.id}>
                      <td>
                        <div className="cell-title">{r.task_name || r.job || <Na reason="no name" />}</div>
                        {r.failure_reason && <div className="cell-sub">{r.failure_reason}</div>}
                      </td>
                      <td className="small nowrap">{formatDateTime(r.started_at)}</td>
                      <td className="num">
                        <Val v={formatDuration(r.duration_min)} reason={r.outcome === 'running' ? 'still running' : 'not recorded'} />
                      </td>
                      <td className="num">
                        <Val v={formatGrams(r.filament_g)} reason="not recorded" />
                      </td>
                      <td>
                        <StatusPill status={labelOf(RUN_LABELS, r.outcome)} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </Table>
            )}
          </div>
        </section>

        <section className="card" aria-label="Maintenance">
          <div className="card-head">
            <h3>Maintenance</h3>
            <Link to="/maintenance" className="small">
              Manage
            </Link>
          </div>
          <div className="card-body flush">
            {tasks.data === undefined ? (
              <SkeletonRows rows={3} cols={3} />
            ) : myTasks.length === 0 ? (
              <Empty compact title="No maintenance tasks">Add recurring tasks such as “lubricate rods every 200 h” on the Maintenance page.</Empty>
            ) : (
              <Table label="Maintenance tasks">
                <thead>
                  <tr>
                    <th>Task</th>
                    <th style={{ width: '40%' }}>Progress to due</th>
                    <th>State</th>
                  </tr>
                </thead>
                <tbody>
                  {myTasks.map((t) => {
                    const st = labelOf(MAINTENANCE_LABELS, t.state);
                    return (
                      <tr key={t.id}>
                        <td className="cell-title">{t.title}</td>
                        <td>
                          <div className="progress-row">
                            <ProgressBar value={t.fraction} tone={st.tone} label={`${t.title} progress to due`} />
                            <span className="tnum small">{Math.round(t.fraction * 100)}%</span>
                          </div>
                        </td>
                        <td>
                          <Pill tone={st.tone}>{st.label}</Pill>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </Table>
            )}
          </div>
        </section>
      </div>

      <PrinterForm
        open={editOpen}
        printer={q.data ?? null}
        models={models}
        onClose={() => setEditOpen(false)}
        onSaved={() => {
          setEditOpen(false);
          void q.reload();
        }}
      />
    </div>
  );
}
