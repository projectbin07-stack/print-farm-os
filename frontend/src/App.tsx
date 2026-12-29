import { useEffect } from 'react';
import { Link, NavLink, Navigate, Route, Routes, useLocation } from 'react-router-dom';
import { Icon } from './components/Icon';
import { openTaskCount, worstTone } from './lib/tasks';
import { useTasks } from './lib/useTasks';
import { liveStore, useLive } from './live/store';
import { AnalyticsPage } from './pages/Analytics';
import { DashboardPage } from './pages/Dashboard';
import { EventsPage } from './pages/Events';
import { FilesPage } from './pages/Files';
import { InventoryPage } from './pages/Inventory';
import { MaintenancePage } from './pages/Maintenance';
import { OrderDetailPage } from './pages/OrderDetail';
import { OrdersPage } from './pages/Orders';
import { PlanPage } from './pages/Plan';
import { PrinterDetailPage } from './pages/PrinterDetail';
import { PrintersPage } from './pages/Printers';
import { ProductsPage } from './pages/Products';
import { QueuePage } from './pages/Queue';
import { SettingsPage } from './pages/Settings';
import { TasksPage } from './pages/Tasks';

const NAV: { to: string; label: string; icon: string }[] = [
  { to: '/', label: 'Dashboard', icon: 'dashboard' },
  { to: '/tasks', label: 'To do', icon: 'todo' },
  { to: '/printers', label: 'Printers', icon: 'printer' },
  { to: '/queue', label: 'Queue', icon: 'queue' },
  { to: '/plan', label: 'Plan', icon: 'plan' },
  { to: '/files', label: 'Files', icon: 'files' },
  { to: '/inventory', label: 'Inventory', icon: 'inventory' },
  { to: '/products', label: 'Products', icon: 'cube' },
  { to: '/orders', label: 'Orders', icon: 'orders' },
  { to: '/maintenance', label: 'Maintenance', icon: 'maintenance' },
  { to: '/analytics', label: 'Analytics', icon: 'analytics' },
  { to: '/events', label: 'Events', icon: 'events' },
];

function titleFor(path: string): string {
  if (path === '/') return 'Dashboard';
  if (path.startsWith('/settings')) return 'Settings';
  return NAV.find((n) => n.to !== '/' && path.startsWith(n.to))?.label ?? 'Print Farm OS';
}

function LiveIndicator() {
  const { connection, synced } = useLive();
  const text = connection === 'live' ? 'Live' : connection === 'connecting' ? 'Connecting' : 'Reconnecting';
  const title =
    connection === 'live'
      ? 'Receiving live printer status'
      : synced
        ? 'Live stream interrupted: printer status shown may be out of date. Reconnecting.'
        : 'Connecting to the live stream';
  return (
    <span className="live-indicator" data-state={connection} title={title} role="status">
      <span className="live-dot" aria-hidden="true" />
      {text}
    </span>
  );
}

function Bell() {
  const { unacknowledged } = useLive();
  const n = unacknowledged ?? 0;
  return (
    <Link to="/events?unacknowledged=1" className="bell" aria-label={`${n} unacknowledged alerts`} title={`${n} unacknowledged events`}>
      <Icon name="bell" size={18} />
      {n > 0 && <span className="bell-count">{n > 99 ? '99+' : n}</span>}
    </Link>
  );
}

/** How many tasks are waiting for an operator, on the To do navigation entry. */
function TaskCount() {
  const { board } = useTasks();
  const tasks = board?.tasks ?? [];
  const n = openTaskCount(tasks);
  if (n === 0) return null;
  return (
    <span className="nav-count" data-tone={worstTone(tasks)} aria-label={`${n} open ${n === 1 ? 'task' : 'tasks'}`}>
      {n > 99 ? '99+' : n}
    </span>
  );
}

function SimBanner() {
  const { statuses } = useLive();
  const any = Object.values(statuses).some((s) => s.simulated);
  if (!any) return null;
  return (
    <div className="banner" role="note">
      <Icon name="alert" size={14} />
      Simulated printers connected: telemetry is synthetic.
    </div>
  );
}

export function App() {
  const loc = useLocation();
  const title = titleFor(loc.pathname);
  useEffect(() => {
    document.title = `${title} · Print Farm OS`;
  }, [title]);
  useEffect(() => {
    void liveStore.refreshUnacknowledged();
  }, []);

  return (
    <div className="shell">
      <nav className="sidebar" aria-label="Main">
        <div className="brand">
          <svg className="brand-mark" viewBox="0 0 22 22" aria-hidden="true">
            <rect x="1" y="1" width="20" height="20" rx="5" fill="var(--accent)" />
            <rect x="5" y="13" width="12" height="4" rx="1" fill="#fff" />
            <rect x="8.5" y="5" width="5" height="7" rx="1" fill="#fff" opacity="0.85" />
          </svg>
          <span className="brand-name">Print Farm OS</span>
        </div>
        {NAV.map((n) => (
          <NavLink key={n.to} to={n.to} end={n.to === '/'} className="nav-link" title={n.label}>
            <Icon name={n.icon} />
            <span className="nav-label">{n.label}</span>
            {n.to === '/tasks' && <TaskCount />}
          </NavLink>
        ))}
        <div className="nav-sep" />
        <NavLink to="/settings" className="nav-link" title="Settings">
          <Icon name="settings" />
          <span className="nav-label">Settings</span>
        </NavLink>
        <div className="sidebar-foot">Local-first · data stays on this machine</div>
      </nav>
      <SimBanner />
      <header className="topbar">
        <span className="topbar-title faint small">Print Farm OS</span>
        <span className="topbar-spacer" />
        <LiveIndicator />
        <Bell />
      </header>
      <main className="main" id="main">
        <Routes>
          <Route path="/" element={<DashboardPage />} />
          <Route path="/tasks" element={<TasksPage />} />
          <Route path="/printers" element={<PrintersPage />} />
          <Route path="/printers/:id" element={<PrinterDetailPage />} />
          <Route path="/queue" element={<QueuePage />} />
          <Route path="/plan" element={<PlanPage />} />
          <Route path="/files" element={<FilesPage />} />
          <Route path="/inventory" element={<InventoryPage />} />
          <Route path="/products" element={<ProductsPage />} />
          <Route path="/orders" element={<OrdersPage />} />
          <Route path="/orders/:id" element={<OrderDetailPage />} />
          <Route path="/maintenance" element={<MaintenancePage />} />
          <Route path="/analytics" element={<AnalyticsPage />} />
          <Route path="/events" element={<EventsPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>
    </div>
  );
}
