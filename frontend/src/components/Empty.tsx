import type { ReactNode } from 'react';

export function Empty({
  title,
  children,
  action,
  compact = false,
  icon,
}: {
  title: string;
  children?: ReactNode;
  action?: ReactNode;
  compact?: boolean;
  icon?: ReactNode;
}) {
  return (
    <div className={compact ? 'empty compact' : 'empty'}>
      {icon && <div className="empty-icon">{icon}</div>}
      <div className="empty-title">{title}</div>
      {children && <div className="small">{children}</div>}
      {action && <div className="row" style={{ justifyContent: 'center', marginTop: 4 }}>{action}</div>}
    </div>
  );
}
