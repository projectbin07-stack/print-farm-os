import type { CSSProperties } from 'react';

export function Skeleton({ width = '100%', height = 12, style }: { width?: number | string; height?: number | string; style?: CSSProperties }) {
  return <span className="skel" style={{ width, height, ...style }} aria-hidden="true" />;
}

export function SkeletonRows({ rows = 5, cols = 5 }: { rows?: number; cols?: number }) {
  return (
    <div className="stack" style={{ padding: 16, gap: 12 }} aria-busy="true" aria-label="Loading">
      {Array.from({ length: rows }, (_, r) => (
        <div key={r} style={{ display: 'grid', gridTemplateColumns: `repeat(${cols}, 1fr)`, gap: 16 }}>
          {Array.from({ length: cols }, (_, c) => (
            <Skeleton key={c} width={c === 0 ? '80%' : '55%'} />
          ))}
        </div>
      ))}
    </div>
  );
}

export function SkeletonCards({ count = 4, height = 220 }: { count?: number; height?: number }) {
  return (
    <div className="printer-grid" aria-busy="true" aria-label="Loading">
      {Array.from({ length: count }, (_, i) => (
        <div key={i} className="pcard" style={{ padding: 12, gap: 10, height }}>
          <Skeleton width="45%" height={14} />
          <Skeleton width="30%" height={10} />
          <Skeleton height={6} style={{ marginTop: 16 }} />
          <Skeleton width="70%" />
          <Skeleton width="60%" />
        </div>
      ))}
    </div>
  );
}
