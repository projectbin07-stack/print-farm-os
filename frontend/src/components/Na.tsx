import { DASH } from '../lib/format';

/** A value that may be missing. Missing is shown as a dash with the reason, never as 0. */
export function Val({ v, reason = 'not reported by the printer' }: { v: string | number | null | undefined; reason?: string }) {
  if (v == null || v === '') return <Na reason={reason} />;
  return <>{v}</>;
}

export function Na({ reason = 'not reported by the printer' }: { reason?: string }) {
  return (
    <span className="na" title={reason} aria-label={reason}>
      {DASH}
    </span>
  );
}
