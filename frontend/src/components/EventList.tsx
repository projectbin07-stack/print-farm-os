import type { FarmEvent } from '../api/types';
import { formatDateTime, formatRelative } from '../lib/format';
import { levelLabel } from '../lib/status';
import { Icon } from './Icon';

export function EventList({
  events,
  printerNames,
  selectable = false,
  selected,
  onToggle,
}: {
  events: FarmEvent[];
  printerNames: Map<number, string>;
  selectable?: boolean;
  selected?: Set<number>;
  onToggle?: (id: number) => void;
}) {
  return (
    <ul className="event-list">
      {events.map((e) => {
        const lvl = levelLabel(e.level);
        const printer = e.printer_id != null ? printerNames.get(e.printer_id) ?? `printer #${e.printer_id}` : null;
        return (
          <li key={e.id} className="event-item" style={selectable ? { gridTemplateColumns: 'auto auto minmax(0,1fr)' } : undefined}>
            {selectable && (
              <input
                type="checkbox"
                aria-label={`Select event ${e.id}`}
                checked={selected?.has(e.id) ?? false}
                onChange={() => onToggle?.(e.id)}
                style={{ gridRow: 'span 2', marginTop: 3, accentColor: 'var(--accent)' }}
              />
            )}
            <span className="level-icon" data-tone={lvl.tone} aria-hidden="true">
              <Icon name={lvl.tone === 'neutral' ? 'info' : 'alert'} size={13} />
            </span>
            <span style={{ fontWeight: e.acknowledged === false && selectable ? 500 : 400 }}>{e.message}</span>
            <span className="event-meta" style={selectable ? { gridColumn: 3 } : undefined}>
              <span title={formatDateTime(e.ts) ?? undefined}>{formatRelative(e.ts) ?? 'time not recorded'}</span>
              {' · '}
              {lvl.tone !== 'neutral' && <span style={{ color: `var(--${lvl.tone})`, fontWeight: 600 }}>{lvl.label} · </span>}
              <span className="mono">{e.kind}</span>
              {printer && <> · {printer}</>}
              {e.acknowledged && selectable && <> · acknowledged</>}
            </span>
          </li>
        );
      })}
    </ul>
  );
}
