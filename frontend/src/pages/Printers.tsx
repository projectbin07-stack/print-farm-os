import { useEffect, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { api, errorMessage } from '../api/client';
import type { Discovered, DiscoveryResult, Printer } from '../api/types';
import { Button } from '../components/Button';
import { useConfirm } from '../components/Dialog';
import { Drawer } from '../components/Drawer';
import { Empty } from '../components/Empty';
import { Icon } from '../components/Icon';
import { Na } from '../components/Na';
import { SimBadge, StatusPill, Tag } from '../components/Pill';
import { SIGNING_HELP } from '../components/PrinterCard';
import { Skeleton, SkeletonRows } from '../components/Skeleton';
import { Table } from '../components/Table';
import { useToast } from '../components/Toast';
import { bedState, printerState } from '../lib/status';
import { usePrinters, useRegistryPrinters } from '../lib/usePrinters';
import { PrinterForm, type PrinterPrefill } from './PrinterForm';

function DiscoveryDrawer({
  open,
  onClose,
  onAdd,
}: {
  open: boolean;
  onClose: () => void;
  onAdd: (d: Discovered) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<DiscoveryResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function run() {
    setBusy(true);
    setResult(null);
    setError(null);
    try {
      setResult(await api.post<DiscoveryResult>('/discovery?seconds=6'));
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    if (open) void run();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  return (
    <Drawer
      open={open}
      onClose={onClose}
      title="Discover printers on the LAN"
      footer={
        <>
          <Button onClick={onClose}>Close</Button>
          <Button variant="primary" onClick={run} busy={busy}>
            Listen again
          </Button>
        </>
      }
    >
      <p className="small muted">
        Print Farm OS listens for the SSDP announcements Bambu printers broadcast on UDP 2021. It sends nothing and needs
        no access code. Windows may ask to allow the server through the firewall.
      </p>
      {error && (
        <div className="notice" data-tone="bad" role="alert">
          <Icon name="alert" size={14} />
          <span>Discovery failed: {error}</span>
        </div>
      )}
      {busy && (
        <div className="stack" aria-busy="true" aria-label="Listening">
          <div className="row small muted">
            <span className="btn-spinner" aria-hidden="true" /> Listening for about 6 seconds…
          </div>
          <Skeleton height={44} />
          <Skeleton height={44} />
        </div>
      )}
      {result && result.printers.length === 0 && (
        <Empty compact title="No printers heard">
          Check that the printers are powered on, on the same network segment, and that LAN mode is enabled. You can also
          add a printer by hand with its IP address and serial number.
        </Empty>
      )}
      {result && result.printers.length > 0 && (
        <Table label="Discovered printers">
          <thead>
            <tr>
              <th>Printer</th>
              <th>Address</th>
              <th>Mode</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {result.printers.map((d) => (
              <tr key={d.serial}>
                <td>
                  <div className="cell-title">{d.name ?? <Na reason="name not announced" />}</div>
                  <div className="cell-sub mono">
                    {d.serial} · {d.model_key ?? d.model_code ?? 'unknown model'}
                  </div>
                </td>
                <td className="mono small">
                  {d.host}
                  {d.port ? `:${d.port}` : ''}
                </td>
                <td className="small">
                  {d.connect_mode ?? <Na reason="not announced" />}
                  {d.bind_state ? ` · ${d.bind_state}` : ''}
                </td>
                <td className="actions">
                  {d.printer_id != null ? (
                    <Tag tone="ok">already added</Tag>
                  ) : (
                    <Button size="sm" variant="primary" onClick={() => onAdd(d)}>
                      Add
                    </Button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
    </Drawer>
  );
}

export function PrintersPage() {
  const { printers, error, reload } = usePrinters();
  const models = useRegistryPrinters();
  const confirm = useConfirm();
  const toast = useToast();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const [editing, setEditing] = useState<Printer | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  const [prefill, setPrefill] = useState<PrinterPrefill | undefined>(undefined);
  const [discoverOpen, setDiscoverOpen] = useState(false);

  useEffect(() => {
    if (params.get('add')) {
      setEditing(null);
      setPrefill(undefined);
      setFormOpen(true);
      params.delete('add');
      setParams(params, { replace: true });
    }
  }, [params, setParams]);

  function openAdd(p?: PrinterPrefill) {
    setEditing(null);
    setPrefill(p);
    setFormOpen(true);
  }

  async function remove(p: Printer) {
    const ok = await confirm({
      title: `Delete ${p.name}?`,
      body: 'The printer, its stored access code and its live connection are removed. Recorded print runs stay in the history.',
      confirmLabel: 'Delete printer',
      danger: true,
    });
    if (!ok) return;
    try {
      await api.del(`/printers/${p.id}`);
      toast.ok(`Deleted ${p.name}.`);
      void reload();
    } catch (e) {
      toast.error(e);
    }
  }

  return (
    <div className="page">
      <div className="page-head">
        <h1>Printers</h1>
        <Button onClick={() => setDiscoverOpen(true)}>
          <Icon name="wifi" size={14} /> Discover on LAN
        </Button>
        <Button variant="primary" onClick={() => openAdd()}>
          <Icon name="plus" size={14} /> Add printer
        </Button>
      </div>
      {error && <div className="notice" data-tone="bad">Could not load printers: {error}</div>}
      <div className="card">
        {printers === undefined && !error ? (
          <SkeletonRows rows={4} cols={7} />
        ) : printers && printers.length === 0 ? (
          <Empty
            icon={<Icon name="printer" size={28} />}
            title="No printers yet"
            action={
              <>
                <Button onClick={() => setDiscoverOpen(true)}>Discover on LAN</Button>
                <Button variant="primary" onClick={() => openAdd()}>
                  Add printer
                </Button>
              </>
            }
          >
            Add one or discover printers on your network.
          </Empty>
        ) : (
          <Table label="Printers" minWidth={900}>
            <thead>
              <tr>
                <th>Name</th>
                <th>Status</th>
                <th>Connection</th>
                <th>Serial</th>
                <th className="num">Nozzle</th>
                <th className="num">AMS</th>
                <th className="num">Print hours</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {printers?.map((p) => (
                <tr key={p.id} className="clickable" onClick={() => navigate(`/printers/${p.id}`)}>
                  <td>
                    <div className="row tight">
                      <Link to={`/printers/${p.id}`} className="cell-title" onClick={(e) => e.stopPropagation()}>
                        {p.name}
                      </Link>
                      {p.status?.simulated && <SimBadge />}
                      {!p.enabled && <Tag>disabled</Tag>}
                      {p.signing_required && (
                        <Tag tone="warn" title={SIGNING_HELP}>
                          control locked
                        </Tag>
                      )}
                    </div>
                    <div className="cell-sub">{p.model_name}</div>
                  </td>
                  <td>
                    <div className="row tight">
                      <StatusPill status={printerState(p.status)} title={p.status?.link_detail ?? undefined} />
                      {bedState(p) === 'occupied' && (
                        <Tag tone="warn" title="A finished print has not been confirmed as removed. Confirm it on the printer's page or the To do list.">
                          plate on bed
                        </Tag>
                      )}
                    </div>
                  </td>
                  <td className="small">
                    {p.connection_kind === 'manual' ? (
                      'Manual'
                    ) : (
                      <>
                        Bambu LAN <span className="mono faint">{p.host}{p.port ? `:${p.port}` : ''}</span>
                      </>
                    )}
                    {p.connection_kind === 'bambu-lan' && !p.has_access_code && (
                      <div>
                        <Tag tone="warn">no access code</Tag>
                      </div>
                    )}
                  </td>
                  <td className="mono small">{p.serial ?? <Na reason="not set" />}</td>
                  <td className="num">{p.nozzle_mm} mm</td>
                  <td className="num">{p.ams_units}</td>
                  <td className="num">{p.print_hours.toFixed(1)}</td>
                  <td className="actions" onClick={(e) => e.stopPropagation()}>
                    <Button size="sm" variant="ghost" onClick={() => { setEditing(p); setPrefill(undefined); setFormOpen(true); }} aria-label={`Edit ${p.name}`}>
                      <Icon name="edit" size={14} /> Edit
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => remove(p)} aria-label={`Delete ${p.name}`}>
                      <Icon name="trash" size={14} />
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </div>

      <PrinterForm
        open={formOpen}
        printer={editing}
        prefill={prefill}
        models={models}
        onClose={() => setFormOpen(false)}
        onSaved={() => {
          setFormOpen(false);
          void reload();
        }}
      />
      <DiscoveryDrawer
        open={discoverOpen}
        onClose={() => setDiscoverOpen(false)}
        onAdd={(d) => {
          setDiscoverOpen(false);
          openAdd({
            name: d.name ?? '',
            model_key: d.model_key ?? undefined,
            host: d.host,
            serial: d.serial,
            port: d.port,
            connection_kind: 'bambu-lan',
          });
        }}
      />
    </div>
  );
}
