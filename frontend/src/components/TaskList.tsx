import { Link } from 'react-router-dom';
import { API } from '../api/client';
import type { FarmTask } from '../api/types';
import { formatDateTime } from '../lib/format';
import {
  blockerTitle,
  formatWindow,
  isAppHref,
  kindMeta,
  openLabel,
  queueHref,
  severityLabel,
  severityTone,
  spoolNeeds,
  spoolText,
  suggestionText,
  taskHref,
  taskIcon,
  type SpoolNeed,
} from '../lib/tasks';
import { Button } from './Button';
import { Icon } from './Icon';
import { Swatch } from './Swatch';
import { Thumb } from './Thumb';

/** Shown on every print to start: Print Farm OS plans and tracks, the operator sends the plate. */
export const SEND_PLATE = 'Send this plate from Bambu Studio';

type ClearPlate = (task: FarmTask) => void;

function TaskBadge({ task, small = false }: { task: FarmTask; small?: boolean }) {
  const kind = kindMeta(task.kind).label;
  const label = task.severity === 'error' || task.severity === 'warning' ? `${severityLabel(task.severity)}: ${kind}` : kind;
  return (
    <span className={small ? 'task-badge sm' : 'task-badge'} data-tone={severityTone(task.severity)} title={label}>
      <Icon name={taskIcon(task)} size={small ? 13 : 16} />
      <span className="sr-only">{label}. </span>
    </span>
  );
}

function blockedText(task: FarmTask, tasks: readonly FarmTask[]): string | null {
  if (!task.blocked_by) return null;
  return `after: ${blockerTitle(task, tasks) ?? 'another task'}`;
}

function Spool({ need }: { need: SpoolNeed }) {
  return (
    <li className="task-spool" data-load={need.loaded === false ? true : undefined}>
      <span className="task-spool-name">
        <Swatch color={need.color} label={spoolText(need.spool)} />
        <span>{need.material}</span>
        {need.loaded === true && (
          <span className="tag" data-tone="ok" title="The printer reports this filament in one of its slots">
            loaded
          </span>
        )}
        {need.loaded === false && (
          <span className="tag" data-tone="warn" title="The printer does not report this filament in any slot">
            not loaded
          </span>
        )}
      </span>
      {need.loaded === false && (
        <span className="task-load">
          {need.suggestions.length > 0 ? (
            <>
              <span className="task-load-verb">Load</span>
              {need.suggestions.map((s, i) => (
                <span key={s.spool_id} className="task-load-option">
                  {i > 0 && <span className="faint">or </span>}
                  {suggestionText(s)}
                </span>
              ))}
            </>
          ) : (
            <>
              No matching spool in <Link to="/inventory">inventory</Link>
            </>
          )}
        </span>
      )}
    </li>
  );
}

/** One task with everything needed to do it: where, what to load, and the action. */
export function TaskRow({ task, tasks, onClearPlate }: { task: FarmTask; tasks: readonly FarmTask[]; onClearPlate: ClearPlate }) {
  const needs = spoolNeeds(task);
  const planned = formatWindow(task.start, task.end);
  const blocked = blockedText(task, tasks);
  const isStart = task.kind === 'start_print';
  const action = task.action;
  // names the row's buttons for screen readers: several rows carry the same button text
  const subject = task.job ?? task.title;
  return (
    <li className="task" data-kind={task.kind} data-blocked={blocked ? true : undefined}>
      <TaskBadge task={task} />
      {isStart && (
        <Thumb
          fileId={task.file_id}
          available={task.has_thumbnail}
          alt={`Plate preview of ${task.job ?? 'this job'}`}
          size="md"
        />
      )}
      <div className="task-main">
        <div className="task-title">{task.title}</div>
        {task.detail && (
          <div className="task-detail" title={task.since ? formatDateTime(task.since) ?? undefined : undefined}>
            {task.detail}
          </div>
        )}
        <div className="task-meta">
          {task.printer_id != null && (
            <Link to={`/printers/${task.printer_id}`} className="task-meta-item">
              <Icon name="printer" size={12} />
              {task.printer ?? `printer ${task.printer_id}`}
            </Link>
          )}
          {planned && (
            <span
              className="task-meta-item"
              title={`Planned ${formatDateTime(task.start) ?? ''}${task.end ? ` to ${formatDateTime(task.end) ?? ''}` : ''}`}
            >
              <Icon name="clock" size={12} />
              <span className="sr-only">Planned </span>
              <span className="tnum">{planned}</span>
            </span>
          )}
          {blocked && (
            <span className="tag" data-tone="warn">
              {blocked}
            </span>
          )}
        </div>
        {needs.length > 0 && (
          <ul className="task-spools" aria-label="Filament this plate needs">
            {needs.map((n) => (
              <Spool key={n.spool} need={n} />
            ))}
          </ul>
        )}
        {isStart && (
          <div className="task-how">
            <Icon name="info" size={12} />
            {SEND_PLATE}
          </div>
        )}
      </div>
      <div className="task-actions">
        {action?.type === 'bed_clear' && (
          <Button
            variant="primary"
            size="sm"
            onClick={() => onClearPlate(task)}
            aria-label={`Plate cleared on ${task.printer ?? 'this printer'}`}
          >
            <Icon name="check" size={13} /> Plate cleared
          </Button>
        )}
        {isStart && task.file_id != null && (
          <a
            className="btn sm"
            href={`${API}/files/${task.file_id}/download`}
            download
            aria-label={`Download file for ${subject}`}
          >
            <Icon name="download" size={13} /> Download file
          </a>
        )}
        {isStart ? (
          <Link className="btn sm" to={queueHref(task)} aria-label={`Show in queue: ${subject}`}>
            Show in queue
          </Link>
        ) : (
          action?.type === 'open' &&
          isAppHref(action.href) && (
            <Link className="btn sm" to={action.href} aria-label={`${openLabel(action.href)}: ${task.title}`}>
              {openLabel(action.href)}
            </Link>
          )
        )}
      </div>
    </li>
  );
}

/** A task on one or two lines, for the dashboard: the title leads to where it is dealt with. */
export function TaskLine({ task, tasks, onClearPlate }: { task: FarmTask; tasks: readonly FarmTask[]; onClearPlate: ClearPlate }) {
  const sub = blockedText(task, tasks) ?? task.detail;
  return (
    <li className="task-line">
      <TaskBadge task={task} small />
      <div className="task-line-main">
        <Link to={taskHref(task)} className="task-line-title">
          {task.title}
        </Link>
        {sub && <div className="task-line-sub">{sub}</div>}
      </div>
      {task.action?.type === 'bed_clear' && (
        <Button size="sm" onClick={() => onClearPlate(task)} aria-label={`Plate cleared on ${task.printer ?? 'this printer'}`}>
          <Icon name="check" size={12} /> Cleared
        </Button>
      )}
    </li>
  );
}
