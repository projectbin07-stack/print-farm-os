import { normalizeHex } from '../lib/color';

export function Swatch({ color, label, className = '' }: { color: string | null | undefined; label?: string; className?: string }) {
  const hex = normalizeHex(color);
  return (
    <span
      className={`swatch ${hex ? '' : 'empty'} ${className}`}
      style={hex ? { background: hex } : undefined}
      title={label ?? (hex ?? 'no colour reported')}
      role="img"
      aria-label={label ?? (hex ? `colour ${hex}` : 'no colour reported')}
    />
  );
}
