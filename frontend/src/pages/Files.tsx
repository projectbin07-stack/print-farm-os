import { useRef, useState, type DragEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { API, api, uploadFile } from '../api/client';
import type { PrintFile, PrintFileDetail } from '../api/types';
import { Button } from '../components/Button';
import { useConfirm } from '../components/Dialog';
import { Drawer } from '../components/Drawer';
import { Empty } from '../components/Empty';
import { Icon } from '../components/Icon';
import { Na, Val } from '../components/Na';
import { Tag } from '../components/Pill';
import { ProgressBar } from '../components/ProgressBar';
import { Skeleton, SkeletonRows } from '../components/Skeleton';
import { Swatch } from '../components/Swatch';
import { Table } from '../components/Table';
import { Thumb } from '../components/Thumb';
import { useToast } from '../components/Toast';
import { formatBytes, formatDateTime, formatDuration, formatGrams } from '../lib/format';
import { useApi } from '../lib/useApi';
import { useRegistryPrinters } from '../lib/usePrinters';

interface Upload {
  key: number;
  name: string;
  progress: number;
  error?: string;
  done?: boolean;
}

const NOT_ANALYSED = 'not found in the file analysis';

function FileMaterials({ f }: { f: PrintFile }) {
  const mats = f.materials ?? [];
  if (mats.length === 0) return <Na reason={f.kind === 'stl' || f.kind === '3mf' ? 'a model file has no materials until it is sliced' : NOT_ANALYSED} />;
  return (
    <span className="row tight">
      {mats.map((m, i) => (
        <span key={i} className="row tight small nowrap">
          <Swatch color={f.colors?.[i] ?? null} label={`${m}${f.colors?.[i] ? ` ${f.colors[i]}` : ''}`} />
          {m}
        </span>
      ))}
    </span>
  );
}

function verdictTone(v: string | null | undefined) {
  const s = (v ?? '').toLowerCase();
  if (s.includes('pass') || s === 'ok') return 'ok' as const;
  if (s.includes('warn')) return 'warn' as const;
  if (s.includes('fail') || s.includes('error')) return 'bad' as const;
  return undefined;
}

/** The analysers own their output shapes; show what is there without assuming more. */
function describe(item: unknown): string {
  if (item == null) return '';
  if (typeof item === 'string') return item;
  if (typeof item === 'object') {
    const o = item as Record<string, unknown>;
    const msg = o.message ?? o.detail ?? o.text ?? o.description;
    const code = o.code ?? o.check ?? o.kind ?? o.id;
    const sev = o.severity ?? o.level;
    if (typeof msg === 'string') return [sev, code].filter((x) => typeof x === 'string').join(' ') + (sev || code ? ': ' : '') + msg;
  }
  return JSON.stringify(item);
}

function FileDetail({ id, onClose, onDeleted }: { id: number; onClose: () => void; onDeleted: () => void }) {
  const q = useApi<PrintFileDetail>(`/files/${id}`);
  const navigate = useNavigate();
  const confirm = useConfirm();
  const toast = useToast();
  const models = useRegistryPrinters();
  const [busy, setBusy] = useState(false);
  const f = q.data;
  const findings = Array.isArray(f?.analysis?.findings) ? (f?.analysis?.findings as unknown[]) : [];
  const warnings = (f?.warnings ?? []) as unknown[];

  async function reanalyze() {
    setBusy(true);
    try {
      await api.post(`/files/${id}/reanalyze`);
      await q.reload();
      toast.ok('File analysed again.');
    } catch (e) {
      toast.error(e);
    } finally {
      setBusy(false);
    }
  }
  async function remove() {
    if (!f) return;
    if (!(await confirm({ title: `Delete ${f.filename}?`, body: 'The stored file is removed from the data directory. Jobs that used it keep their history.', confirmLabel: 'Delete file', danger: true }))) return;
    try {
      await api.del(`/files/${id}`);
      toast.ok(`Deleted ${f.filename}.`);
      onDeleted();
    } catch (e) {
      toast.error(e);
    }
  }

  return (
    <Drawer
      open
      wide
      onClose={onClose}
      title={f?.filename ?? 'File'}
      footer={
        f && (
          <>
            <Button variant="danger" onClick={remove}>
              <Icon name="trash" size={14} /> Delete
            </Button>
            <span className="spacer" />
            <a className="btn" href={`${API}/files/${id}/download`} download>
              <Icon name="download" size={14} /> Download
            </a>
            <Button onClick={reanalyze} busy={busy}>
              Analyse again
            </Button>
            <Button variant="primary" onClick={() => navigate(`/queue?new=1&file=${id}`)}>
              Create job from file
            </Button>
          </>
        )
      }
    >
      {!f ? (
        <div className="stack">
          <Skeleton height={16} width="50%" />
          <Skeleton height={120} />
        </div>
      ) : (
        <>
          {f.analysis_error && (
            <div className="notice" data-tone="bad">
              Analysis failed: <span className="mono">{f.analysis_error}</span>
            </div>
          )}
          <figure className="file-preview">
            <Thumb fileId={f.id} available={f.thumbnail} alt={`Plate preview of ${f.filename}`} size="lg" />
            <figcaption className="small faint">
              {f.thumbnail
                ? 'Plate preview stored in the file by the slicer.'
                : 'No plate preview: the slicer stores one in sliced .gcode.3mf files.'}
            </figcaption>
          </figure>
          <dl className="kv">
            <dt>Kind</dt>
            <dd>{f.kind}</dd>
            <dt>Size</dt>
            <dd>{formatBytes(f.size_bytes)}</dd>
            <dt>Uploaded</dt>
            <dd>{formatDateTime(f.uploaded_at)}</dd>
            <dt>SHA-256</dt>
            <dd className="mono small">{f.sha256}</dd>
            <dt>Analysed by</dt>
            <dd><Val v={f.tool} reason="not analysed" /></dd>
            {(f.kind === 'gcode' || f.kind === 'gcode.3mf') && (
              <>
                <dt>Print time</dt>
                <dd>
                  <Val v={f.print_time_s != null ? formatDuration(f.print_time_s / 60) : null} reason={NOT_ANALYSED} />
                  {f.time_source && <span className="faint small"> · source: {f.time_source}</span>}
                </dd>
                <dt>Filament</dt>
                <dd>
                  <Val v={formatGrams(f.filament_g)} reason={NOT_ANALYSED} />
                  {f.filament_g_by_tool && f.filament_g_by_tool.length > 1 && (
                    <span className="faint small"> ({f.filament_g_by_tool.map((g) => `${g.toFixed(1)} g`).join(' + ')})</span>
                  )}
                </dd>
                <dt>Layers</dt>
                <dd><Val v={f.layers} reason={NOT_ANALYSED} /></dd>
                <dt>Sliced for</dt>
                <dd><Val v={f.printer_model ? models?.find((m) => m.key === f.printer_model)?.name ?? f.printer_model : null} reason={NOT_ANALYSED} /></dd>
                <dt>Nozzle</dt>
                <dd><Val v={f.nozzle_mm != null ? `${Array.isArray(f.nozzle_mm) ? f.nozzle_mm.join(', ') : f.nozzle_mm} mm` : null} reason={NOT_ANALYSED} /></dd>
                <dt>Slicer</dt>
                <dd><Val v={f.slicer} reason={NOT_ANALYSED} /></dd>
                <dt>Materials</dt>
                <dd><FileMaterials f={f} /></dd>
              </>
            )}
            {(f.kind === 'stl' || f.kind === '3mf') && (
              <>
                <dt>stl-doctor verdict</dt>
                <dd>{f.verdict ? <Tag tone={verdictTone(f.verdict)}>{f.verdict}</Tag> : <Na reason="no verdict" />}</dd>
                <dt>Findings</dt>
                <dd>{f.findings ?? 0}</dd>
              </>
            )}
          </dl>
          {warnings.length > 0 && (
            <div className="stack" style={{ gap: 6 }}>
              <h3>Warnings</h3>
              <ul className="small" style={{ margin: 0, paddingLeft: 18 }}>
                {warnings.map((w, i) => (
                  <li key={i}>{describe(w)}</li>
                ))}
              </ul>
            </div>
          )}
          {(f.kind === 'gcode' || f.kind === 'gcode.3mf') && warnings.length === 0 && !f.analysis_error && (
            <div className="small faint">gcode-insight reported no warnings.</div>
          )}
          {findings.length > 0 && (
            <div className="stack" style={{ gap: 6 }}>
              <h3>Findings</h3>
              <ul className="small" style={{ margin: 0, paddingLeft: 18 }}>
                {findings.map((w, i) => (
                  <li key={i}>{describe(w)}</li>
                ))}
              </ul>
            </div>
          )}
        </>
      )}
    </Drawer>
  );
}

export function FilesPage() {
  const files = useApi<PrintFile[]>('/files');
  const models = useRegistryPrinters();
  const toast = useToast();
  const navigate = useNavigate();
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  const [uploads, setUploads] = useState<Upload[]>([]);
  const [selected, setSelected] = useState<number | null>(null);
  const seq = useRef(1);

  async function start(list: FileList | File[]) {
    for (const file of Array.from(list)) {
      const key = seq.current++;
      setUploads((u) => [...u, { key, name: file.name, progress: 0 }]);
      try {
        const res = await uploadFile<PrintFile>(file, (p) => setUploads((u) => u.map((x) => (x.key === key ? { ...x, progress: p } : x)))).promise;
        setUploads((u) => u.map((x) => (x.key === key ? { ...x, progress: 1, done: true } : x)));
        toast.ok(res.created === false ? `${file.name} was already uploaded (same content).` : `Uploaded ${file.name}.`);
        void files.reload();
        setTimeout(() => setUploads((u) => u.filter((x) => x.key !== key)), 2500);
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        setUploads((u) => u.map((x) => (x.key === key ? { ...x, error: msg } : x)));
      }
    }
  }

  function onDrop(e: DragEvent) {
    e.preventDefault();
    setOver(false);
    if (e.dataTransfer.files.length) void start(e.dataTransfer.files);
  }

  return (
    <div className="page">
      <div className="page-head">
        <h1>Files</h1>
        <Button variant="primary" onClick={() => input.current?.click()}>
          <Icon name="upload" size={14} /> Upload
        </Button>
        <input
          ref={input}
          type="file"
          multiple
          accept=".gcode,.gco,.g,.3mf,.stl"
          className="sr-only"
          tabIndex={-1}
          onChange={(e) => {
            if (e.target.files?.length) void start(e.target.files);
            e.target.value = '';
          }}
        />
      </div>
      <div
        className="dropzone"
        data-over={over}
        onDragOver={(e) => {
          e.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={onDrop}
      >
        <Icon name="upload" size={22} />
        <div style={{ marginTop: 6 }}>
          Drop <strong>.gcode</strong>, <strong>.gcode.3mf</strong>, <strong>.3mf</strong> or <strong>.stl</strong> files here, or{' '}
          <button type="button" className="btn ghost sm" onClick={() => input.current?.click()} style={{ color: 'var(--accent)' }}>
            choose files
          </button>
        </div>
        <div className="small faint">Sliced files are analysed with gcode-insight; meshes are checked with stl-doctor. Up to 512 MB.</div>
      </div>
      {uploads.length > 0 && (
        <div className="card card-body stack" aria-live="polite">
          {uploads.map((u) => (
            <div key={u.key} className="stack" style={{ gap: 4 }}>
              <div className="row small">
                <span className="ellipsis" style={{ maxWidth: '60%' }}>{u.name}</span>
                <span className="spacer" />
                {u.error ? (
                  <>
                    <span style={{ color: 'var(--bad)' }}>{u.error}</span>
                    <Button size="sm" variant="ghost" onClick={() => setUploads((x) => x.filter((y) => y.key !== u.key))}>
                      Dismiss
                    </Button>
                  </>
                ) : u.done ? (
                  <span style={{ color: 'var(--ok)' }}>uploaded and analysed</span>
                ) : u.progress >= 1 ? (
                  <span className="muted">analysing…</span>
                ) : (
                  <span className="tnum muted">{Math.round(u.progress * 100)}%</span>
                )}
              </div>
              <ProgressBar value={u.progress} tone={u.error ? 'bad' : u.done ? 'ok' : 'info'} label={`Upload ${u.name}`} />
            </div>
          ))}
        </div>
      )}
      <div className="card">
        {files.error && <div className="notice" data-tone="bad">{files.error}</div>}
        {files.data === undefined ? (
          <SkeletonRows rows={5} cols={7} />
        ) : files.data.length === 0 ? (
          <Empty icon={<Icon name="files" size={28} />} title="No files yet">
            Upload a sliced plate (.gcode.3mf from Bambu Studio) to get its print time, filament and materials, then create a job from it.
          </Empty>
        ) : (
          <Table label="Files" minWidth={1000}>
            <thead>
              <tr>
                <th>File</th>
                <th>Kind</th>
                <th className="num">Size</th>
                <th className="num">Print time</th>
                <th className="num">Filament</th>
                <th>Sliced for</th>
                <th>Slicer</th>
                <th>Materials</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {files.data.map((f) => {
                const sliced = f.kind === 'gcode' || f.kind === 'gcode.3mf';
                return (
                  <tr key={f.id} className={selected === f.id ? 'clickable selected' : 'clickable'} onClick={() => setSelected(f.id)}>
                    <td>
                      <div className="cell-thumb">
                        <Thumb fileId={f.id} available={f.thumbnail} alt={`Plate preview of ${f.filename}`} />
                        <div style={{ minWidth: 0 }}>
                          <div className="cell-title ellipsis" style={{ maxWidth: 280 }} title={f.filename}>{f.filename}</div>
                          <div className="cell-sub">
                            {formatDateTime(f.uploaded_at)}
                            {f.analysis_error && <> · <span style={{ color: 'var(--bad)' }}>analysis failed</span></>}
                            {!sliced && f.verdict && <> · stl-doctor: <Tag tone={verdictTone(f.verdict)}>{f.verdict}</Tag></>}
                          </div>
                        </div>
                      </div>
                    </td>
                    <td><Tag>{f.kind}</Tag></td>
                    <td className="num">{formatBytes(f.size_bytes)}</td>
                    <td className="num"><Val v={f.print_time_s != null ? formatDuration(f.print_time_s / 60) : null} reason={sliced ? NOT_ANALYSED : 'model files have no print time until sliced'} /></td>
                    <td className="num"><Val v={formatGrams(f.filament_g)} reason={sliced ? NOT_ANALYSED : 'model files have no filament estimate until sliced'} /></td>
                    <td className="small"><Val v={f.printer_model ? models?.find((m) => m.key === f.printer_model)?.name.replace('Bambu Lab ', '') ?? f.printer_model : null} reason={sliced ? NOT_ANALYSED : 'not sliced'} /></td>
                    <td className="small"><Val v={f.slicer} reason={sliced ? NOT_ANALYSED : 'not sliced'} /></td>
                    <td><FileMaterials f={f} /></td>
                    <td className="actions" onClick={(e) => e.stopPropagation()}>
                      <Button size="sm" variant="ghost" onClick={() => navigate(`/queue?new=1&file=${f.id}`)}>
                        Create job
                      </Button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </Table>
        )}
      </div>
      {selected != null && (
        <FileDetail
          key={selected}
          id={selected}
          onClose={() => setSelected(null)}
          onDeleted={() => {
            setSelected(null);
            void files.reload();
          }}
        />
      )}
    </div>
  );
}
