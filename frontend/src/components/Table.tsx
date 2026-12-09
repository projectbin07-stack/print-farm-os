import type { ReactNode } from 'react';

/** A dense, scrollable data table. Children are the <thead>/<tbody>. */
export function Table({ children, label, minWidth }: { children: ReactNode; label: string; minWidth?: number }) {
  return (
    <div className="table-wrap">
      <table className="tbl" aria-label={label} style={minWidth ? { minWidth } : undefined}>
        {children}
      </table>
    </div>
  );
}
