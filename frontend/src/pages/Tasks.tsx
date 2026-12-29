import { useState } from 'react';
import { useClearPlate } from '../components/BedControl';
import { Button } from '../components/Button';
import { Empty } from '../components/Empty';
import { Icon } from '../components/Icon';
import { Skeleton } from '../components/Skeleton';
import { TaskRow } from '../components/TaskList';
import { formatClock, formatDateTime } from '../lib/format';
import { filterTasks, kindCounts, openTaskCount } from '../lib/tasks';
import { taskStore, useTasks } from '../lib/useTasks';

export function TasksPage() {
  const { board, error, loading } = useTasks();
  const clearPlate = useClearPlate();
  const [kind, setKind] = useState('all');

  const tasks = board?.tasks ?? [];
  const counts = kindCounts(tasks);
  // A filter for a kind that is no longer offered (a kind only a newer server sends) falls back to all.
  const active = kind === 'all' || counts.some((k) => k.kind === kind) ? kind : 'all';
  const rows = filterTasks(tasks, active);
  const open = openTaskCount(tasks);

  return (
    <div className="page">
      <div className="page-head">
        <div style={{ marginRight: 'auto', minWidth: 0 }}>
          <h1>To do</h1>
          <div className="sub">What needs a person at a printer, most urgent first.</div>
        </div>
        {board && (
          <span className="small faint" title={formatDateTime(board.generated_at) ?? undefined}>
            updated {formatClock(board.generated_at)}
          </span>
        )}
        <Button size="sm" onClick={() => void taskStore.refresh()} busy={loading && board !== undefined} title="Check again now">
          {!(loading && board !== undefined) && <Icon name="refresh" size={13} />} Refresh
        </Button>
      </div>
      <p className="sr-only" role="status">
        {board ? `${open} open ${open === 1 ? 'task' : 'tasks'}` : ''}
      </p>
      {error && (
        <div className="notice" data-tone="bad" role="alert">
          <Icon name="alert" size={14} />
          <span>
            Could not load the task list: {error}
            {board ? ' The list below may be out of date.' : ''}
          </span>
        </div>
      )}
      <section className="card" aria-label="Tasks">
        <div className="tabs task-tabs" role="tablist" aria-label="Filter by kind of task">
          <button role="tab" aria-selected={active === 'all'} onClick={() => setKind('all')}>
            All
            {/* no count until the list has loaded: an unknown number must not read as 0 */}
            {board && <span className="count">{tasks.length}</span>}
          </button>
          {counts.map((k) => (
            <button key={k.kind} role="tab" aria-selected={active === k.kind} onClick={() => setKind(k.kind)}>
              {k.label}
              {board && <span className="count">{k.count}</span>}
            </button>
          ))}
        </div>
        {board === undefined ? (
          error ? (
            <Empty title="The task list is not available" action={<Button onClick={() => void taskStore.refresh()}>Try again</Button>}>
              It is built by the server from the printers, the queue and the plan.
            </Empty>
          ) : (
            <div className="stack" style={{ padding: 16 }} aria-busy="true" aria-label="Loading tasks">
              {Array.from({ length: 4 }, (_, i) => (
                <Skeleton key={i} height={52} />
              ))}
            </div>
          )
        ) : tasks.length === 0 ? (
          <Empty icon={<Icon name="check" size={28} />} title="Nothing to do">
            Every printer is busy or the queue is empty.
          </Empty>
        ) : rows.length === 0 ? (
          <Empty title="No tasks of this kind" action={<Button onClick={() => setKind('all')}>Show all tasks</Button>} />
        ) : (
          <ul className="task-list">
            {rows.map((t) => (
              <TaskRow key={t.id} task={t} tasks={tasks} onClearPlate={clearPlate} />
            ))}
          </ul>
        )}
      </section>
      {board && board.notes.length > 0 && (
        <section className="card" aria-label="Notes from the planner">
          <div className="card-head">
            <h3>Notes from the planner</h3>
            <span className="small faint">why the list looks the way it does</span>
          </div>
          <ul className="task-notes">
            {board.notes.map((n, i) => (
              <li key={`${i}-${n}`}>{n}</li>
            ))}
          </ul>
        </section>
      )}
      <p className="small faint task-foot">
        Print Farm OS does not start prints. Send each plate from Bambu Studio: the running print is matched to its job by
        name, and the list updates when the printer reports it.
      </p>
    </div>
  );
}
