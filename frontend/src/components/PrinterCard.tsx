import { useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../api/client';
import type { AmsTray, Printer, PrinterStatus } from '../api/types';
import { formatDuration, formatEta, formatTempPair } from '../lib/format';
import { printerNeedsAttention, printerState } from '../lib/status';
import { BedControl } from './BedControl';
import { Button } from './Button';
import { useConfirm } from './Dialog';
import { Icon } from './Icon';
import { Na, Val } from './Na';
import { SimBadge, StatusPill } from './Pill';
import { ProgressBar } from './ProgressBar';
import { Swatch } from './Swatch';
import { useToast } from './Toast';

export const SIGNING_HELP =
  'This printer requires signed commands (Authorization Control). Enable Developer Mode in LAN Only Mode on the printer to control it from Print Farm OS.';

function trayLabel(t: AmsTray): string {
  if (t.unit === -1) return 'External spool';
  return `AMS ${t.unit + 1} · slot ${t.slot + 1}`;
}

function TraySwatch({ tray, active }: { tray: AmsTray; active: boolean }) {
  const empty = !tray.material && !tray.color_hex;
  const desc = [
    trayLabel(tray),
    tray.name ?? tray.material ?? 'empty or not reported',
    tray.color_hex ?? undefined,
    tray.remaining_pct != null ? `${tray.remaining_pct}% left` : 'remaining not reported',
    active ? 'active' : undefined,
  ]
    .filter(Boolean)
    .join(' · ');
  return (
    <div className={active ? 'tray active' : 'tray'} title={desc}>
      <Swatch color={empty ? null : tray.color_hex} label={desc} />
      <span className="tray-text">
        <span>{tray.material ?? <Na reason="no material reported for this slot" />}</span>
        <span className="tray-pct">
          {tray.remaining_pct != null ? `${tray.remaining_pct}%` : <Na reason="the AMS reports no remaining estimate for this spool" />}
          {active && <span className="sr-only"> (active)</span>}
        </span>
      </span>
    </div>
  );
}

export function Trays({ status }: { status: PrinterStatus }) {
  const active = status.active_tray;
  const isActive = (t: AmsTray) => !!active && active[0] === t.unit && active[1] === t.slot;
  const ext = status.external_spool;
  const showExt = ext && (ext.material || isActive(ext));
  if (status.ams.length === 0 && !showExt) {
    return <div className="small faint">No AMS reported</div>;
  }
  return (
    <div className="trays" aria-label="Filament slots">
      {status.ams.flatMap((u) => u.trays.map((t) => <TraySwatch key={`${t.unit}-${t.slot}`} tray={t} active={isActive(t)} />))}
      {showExt && ext && <TraySwatch tray={ext} active={isActive(ext)} />}
    </div>
  );
}

/** Explains a non-online link and offers the fix where there is one. */
export function LinkNotice({ printer, status, onChanged }: { printer: Printer; status: PrinterStatus; onChanged?: () => void | Promise<void> }) {
  const confirm = useConfirm();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  if (status.link === 'online') return null;
  if (status.link === 'disabled') {
    return (
      <div className="notice">
        {printer.connection_kind === 'manual'
          ? 'Manual printer: no live connection. Record its prints by hand under Maintenance › Failure log.'
          : 'Printer disabled: Print Farm OS is not connecting to it.'}
      </div>
    );
  }

  async function forget() {
    const ok = await confirm({
      title: `Forget pinned certificate of ${printer.name}?`,
      body: (
        <p>
          Print Farm OS will trust the next certificate this printer presents. Only do this if you know why it changed, for
          example after a mainboard replacement or a firmware reset. Otherwise another device could be impersonating the
          printer.
        </p>
      ),
      confirmLabel: 'Forget certificate',
      danger: true,
    });
    if (!ok) return;
    setBusy(true);
    try {
      const r = await api.del<{ cleared: boolean }>(`/printers/${printer.id}/trust`);
      toast.ok(r.cleared ? 'Pinned certificate forgotten; reconnecting.' : 'No pinned certificate was stored.');
      void onChanged?.();
    } catch (e) {
      toast.error(e);
    } finally {
      setBusy(false);
    }
  }

  const tone = status.link === 'connecting' ? undefined : 'bad';
  return (
    <div className="notice" data-tone={tone}>
      <Icon name={status.link === 'untrusted' ? 'lock' : 'alert'} size={14} />
      <div className="stack" style={{ gap: 6 }}>
        {status.link === 'untrusted' && (
          <span>
            The printer’s TLS certificate changed since it was first pinned. Print Farm OS refuses to connect until you
            confirm the change.
          </span>
        )}
        {status.link === 'auth_failed' && <span>The printer rejected the access code. Check it on the printer’s screen and edit the printer.</span>}
        {status.link_detail && <span className="mono small">{status.link_detail}</span>}
        {status.link === 'untrusted' && (
          <div>
            <Button size="sm" variant="danger" onClick={forget} busy={busy}>
              Forget pinned certificate…
            </Button>
          </div>
        )}
      </div>
    </div>
  );
}

export function PrinterActions({ printer, status }: { printer: Printer; status: PrinterStatus | null }) {
  const confirm = useConfirm();
  const toast = useToast();
  const [busy, setBusy] = useState<string | null>(null);
  const online = status?.link === 'online';
  const act = status?.activity;
  const running = act === 'printing' || act === 'preparing';
  const paused = act === 'paused';
  const blocked = printer.signing_required;
  const why = blocked ? SIGNING_HELP : !online ? 'The printer is not connected.' : undefined;

  async function send(command: 'pause' | 'resume' | 'stop') {
    if (command === 'stop') {
      const ok = await confirm({
        title: `Stop the print on ${printer.name}?`,
        body: `This cancels “${status?.task_name ?? 'the current print'}”. It cannot be resumed.`,
        confirmLabel: 'Stop print',
        danger: true,
      });
      if (!ok) return;
    }
    setBusy(command);
    try {
      await api.post(`/printers/${printer.id}/command`, { command });
      toast.ok(`${command[0].toUpperCase()}${command.slice(1)} sent to ${printer.name}.`);
    } catch (e) {
      toast.error(e);
    } finally {
      setBusy(null);
    }
  }

  return (
    <>
      {paused ? (
        <Button size="sm" disabled={!online || blocked} title={why} busy={busy === 'resume'} onClick={() => send('resume')}>
          <Icon name="play" size={12} /> Resume
        </Button>
      ) : (
        <Button size="sm" disabled={!online || blocked || !running} title={why ?? (!running ? 'Nothing is printing.' : undefined)} busy={busy === 'pause'} onClick={() => send('pause')}>
          <Icon name="pause" size={12} /> Pause
        </Button>
      )}
      <Button
        size="sm"
        variant="danger"
        disabled={!online || blocked || !(running || paused)}
        title={why ?? (!(running || paused) ? 'Nothing is printing.' : undefined)}
        busy={busy === 'stop'}
        onClick={() => send('stop')}
      >
        <Icon name="stop" size={12} /> Stop
      </Button>
    </>
  );
}

export function TelemetryStats({ status }: { status: PrinterStatus }) {
  const active = status.activity === 'printing' || status.activity === 'preparing' || status.activity === 'paused';
  return (
    <div className="pcard-stats">
      <div className="stat">
        <span className="stat-label">Layer</span>
        <span className="stat-value">
          {status.layer != null && status.total_layers != null ? (
            `${status.layer} / ${status.total_layers}`
          ) : (
            <Val v={status.layer} />
          )}
        </span>
      </div>
      <div className="stat">
        <span className="stat-label">Remaining</span>
        <span className="stat-value">
          <Val v={formatDuration(status.remaining_min)} />
        </span>
      </div>
      <div className="stat">
        <span className="stat-label">ETA</span>
        <span className="stat-value">
          {active ? <Val v={formatEta(status.remaining_min)} /> : <Na reason="not printing" />}
        </span>
      </div>
      <div className="stat">
        <span className="stat-label">Nozzle</span>
        <span className="stat-value">
          <Val v={formatTempPair(status.nozzle_c, status.nozzle_target_c)} />
        </span>
      </div>
      <div className="stat">
        <span className="stat-label">Bed</span>
        <span className="stat-value">
          <Val v={formatTempPair(status.bed_c, status.bed_target_c)} />
        </span>
      </div>
      <div className="stat">
        <span className="stat-label">Chamber</span>
        <span className="stat-value">
          <Val v={formatTempPair(status.chamber_c, null)} />
        </span>
      </div>
    </div>
  );
}

export function PrinterCard({ printer, onChanged }: { printer: Printer; onChanged?: () => void | Promise<void> }) {
  const status = printer.status;
  const state = printerState(status);
  const attention = printerNeedsAttention(printer);
  const online = status?.link === 'online';
  const showJob = online && status && status.activity !== 'idle';
  const cardTone = state.tone === 'bad' ? 'bad' : attention ? 'warn' : undefined;
  return (
    <article className="pcard" data-tone={cardTone} aria-label={`${printer.name}: ${state.label}`}>
      <div className="pcard-head">
        <div style={{ minWidth: 0, flex: 1 }}>
          <div className="row tight">
            <Link to={`/printers/${printer.id}`} className="pcard-name">
              {printer.name}
            </Link>
            {status?.simulated && <SimBadge />}
          </div>
          <div className="pcard-model">{printer.model_name}</div>
        </div>
        <StatusPill status={state} title={status?.raw_state ? `Printer state: ${status.raw_state}` : undefined} />
      </div>
      <div className="pcard-body">
        {status && <LinkNotice printer={printer} status={status} onChanged={onChanged} />}
        {status && online && (
          <>
            <div>
              <div className="row" style={{ justifyContent: 'space-between' }}>
                <span className="pcard-task" title={status.task_name ?? undefined}>
                  {showJob ? status.task_name ?? <Na reason="no print name reported" /> : <span className="faint">No print</span>}
                </span>
                <span className="tnum small">{showJob && status.progress_pct != null ? `${Math.round(status.progress_pct)}%` : showJob ? <Na /> : null}</span>
              </div>
              <div style={{ marginTop: 6 }}>
                <ProgressBar
                  value={showJob && status.progress_pct != null ? status.progress_pct / 100 : null}
                  tone={status.activity === 'paused' ? 'warn' : status.activity === 'failed' ? 'bad' : status.activity === 'finished' ? 'ok' : 'info'}
                  label={`${printer.name} progress`}
                />
              </div>
            </div>
            <TelemetryStats status={status} />
            <Trays status={status} />
            {status.errors.length > 0 && (
              <ul className="errors" aria-label="Printer errors">
                {status.errors.map((e, i) => (
                  <li key={`${e.code}-${i}`} data-severity={e.severity}>
                    {e.severity === 'warning' ? 'Warning' : 'Error'} {e.code}: {e.message}
                  </li>
                ))}
              </ul>
            )}
          </>
        )}
        {!status && <div className="small faint">No status yet.</div>}
        <BedControl printer={printer} onChanged={onChanged} />
      </div>
      <div className="pcard-foot">
        <PrinterActions printer={printer} status={status} />
        <span className="spacer" />
        {printer.signing_required && (
          <span className="tag" data-tone="warn" title={SIGNING_HELP}>
            Control locked
          </span>
        )}
      </div>
    </article>
  );
}
