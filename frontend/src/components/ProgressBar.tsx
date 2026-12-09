import type { Tone } from '../lib/status';

/** value is 0..1. A null value renders an empty track labelled as not reported. */
export function ProgressBar({
  value,
  tone = 'info',
  label,
  large = false,
}: {
  value: number | null;
  tone?: Tone;
  label: string;
  large?: boolean;
}) {
  const v = value == null ? null : Math.max(0, Math.min(1, value));
  return (
    <div
      className={large ? 'progress lg' : 'progress'}
      data-tone={tone}
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={v == null ? undefined : Math.round(v * 100)}
      aria-valuetext={v == null ? 'not reported' : undefined}
    >
      {v != null && <span style={{ width: `${v * 100}%` }} />}
    </div>
  );
}
