import type { ReactNode } from 'react';
import type { StatusLabel, Tone } from '../lib/status';

export function Pill({ tone = 'neutral', children, title, dot = true }: { tone?: Tone; children: ReactNode; title?: string; dot?: boolean }) {
  return (
    <span className={dot ? 'pill' : 'pill no-dot'} data-tone={tone} title={title}>
      {children}
    </span>
  );
}

export function StatusPill({ status, title }: { status: StatusLabel; title?: string }) {
  return (
    <Pill tone={status.tone} title={title}>
      {status.label}
    </Pill>
  );
}

export function Tag({ tone, children, title }: { tone?: Tone; children: ReactNode; title?: string }) {
  return (
    <span className="tag" data-tone={tone} title={title}>
      {children}
    </span>
  );
}

export function SimBadge() {
  return (
    <span className="badge-sim" title="This printer is the development simulator: its telemetry is synthetic.">
      SIMULATED
    </span>
  );
}
