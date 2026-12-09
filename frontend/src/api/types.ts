/**
 * Response shapes mirroring the backend's plain-dict responses (services/*.to_dict and
 * api/routes.py). Every telemetry field the printer may not report is `| null`.
 */

export type Link = 'online' | 'connecting' | 'offline' | 'auth_failed' | 'untrusted' | 'disabled';
export type Activity =
  | 'unknown'
  | 'idle'
  | 'preparing'
  | 'printing'
  | 'paused'
  | 'finished'
  | 'failed';

export interface AmsTray {
  unit: number;
  slot: number;
  material: string | null;
  color_hex: string | null;
  remaining_pct: number | null;
  name: string | null;
}

export interface AmsUnit {
  unit: number;
  humidity_level: number | null;
  temperature_c: number | null;
  trays: AmsTray[];
}

export interface PrinterError {
  code: string;
  message: string;
  severity: string;
}

export interface PrinterStatus {
  printer_id: number;
  link: Link;
  activity: Activity;
  raw_state: string | null;
  task_name: string | null;
  progress_pct: number | null;
  remaining_min: number | null;
  layer: number | null;
  total_layers: number | null;
  nozzle_c: number | null;
  nozzle_target_c: number | null;
  bed_c: number | null;
  bed_target_c: number | null;
  chamber_c: number | null;
  speed_level: number | null;
  wifi_dbm: number | null;
  active_tray: [number, number] | null;
  ams: AmsUnit[];
  external_spool: AmsTray | null;
  errors: PrinterError[];
  firmware: string | null;
  updated_at: string | null;
  link_detail: string | null;
  simulated: boolean;
}

export type ConnectionKind = 'bambu-lan' | 'manual';

export interface Printer {
  id: number;
  name: string;
  model_key: string;
  model_name: string;
  connection_kind: ConnectionKind;
  host: string | null;
  port: number | null;
  serial: string | null;
  has_access_code: boolean;
  nozzle_mm: number;
  ams_units: number;
  enabled: boolean;
  base_print_hours: number;
  notes: string;
  created_at: string;
  status: PrinterStatus | null;
  signing_required: boolean;
  print_hours: number;
}

export interface PrinterBody {
  name: string;
  model_key: string;
  connection_kind: ConnectionKind;
  host: string | null;
  port: number | null;
  serial: string | null;
  /** Write-only. Omit to keep, "" to remove. */
  access_code?: string;
  nozzle_mm: number;
  ams_units: number;
  enabled: boolean;
  base_print_hours: number;
  notes: string;
}

export interface Fact {
  value: unknown;
  basis: string;
  note: string | null;
  sources: string[];
}

export interface RegistryPrinter {
  key: string;
  name: string;
  build_volume_mm: number[];
  enclosed: boolean;
  nozzle_options_mm: number[];
  ams_max_slots: number;
  ams_slots_per_unit: number;
  ams_max_units: number;
  ams_lite_max_units: number;
  connection: {
    slicer_model_id: Fact | null;
    camera_stream: Fact | null;
    camera_port: Fact | null;
    chamber_temperature: Fact | null;
  };
  sources: string[];
}

export interface RegistryMaterial {
  key: string;
  name: string;
  aliases: string[];
  density_g_cm3: number;
}

export interface Discovered {
  serial: string;
  host: string;
  name: string | null;
  model_code: string | null;
  model_key: string | null;
  connect_mode: string | null;
  bind_state: string | null;
  port: number | null;
  printer_id: number | null;
}

export interface DiscoveryResult {
  seconds: number;
  printers: Discovered[];
}

export interface Health {
  status: string;
  version: string;
  data_dir: string;
  secret_backend: string;
}

export type JobStatus = 'queued' | 'printing' | 'done' | 'cancelled';

export interface Job {
  id: number;
  name: string;
  file_id: number | null;
  file_name: string | null;
  order_id: number | null;
  order_reference: string | null;
  copies: number;
  copies_done: number;
  priority: number;
  due_at: string | null;
  status: JobStatus;
  print_time_min: number | null;
  estimated_min: number | null;
  filament_g: number | null;
  /** The job's own grams per copy, if set (filament_g falls back to the file's figure). */
  filament_g_override: number | null;
  materials: string[];
  /** Spools the job's sliced file asks for (MATERIAL:#RRGGBB); empty without a file analysis. */
  file_materials: string[];
  printer_models: string[];
  notes: string;
  created_at: string;
}

export interface JobBody {
  name: string;
  file_id: number | null;
  order_id: number | null;
  copies: number;
  priority: number;
  due_at: string | null;
  print_time_min: number | null;
  filament_g: number | null;
  materials: string[];
  printer_models: string[];
  notes: string;
}

export interface PrintFile {
  id: number;
  filename: string;
  kind: 'gcode' | 'gcode.3mf' | '3mf' | 'stl';
  size_bytes: number;
  sha256: string;
  print_time_s: number | null;
  filament_g: number | null;
  printer_model: string | null;
  uploaded_at: string;
  analysis_error: string | null;
  tool: string | null;
  // sliced files
  layers?: number | null;
  materials?: string[];
  colors?: string[];
  filament_g_by_tool?: number[];
  slicer?: string | null;
  nozzle_mm?: number | number[] | null;
  time_source?: string | null;
  warnings?: unknown[];
  // meshes (stl-doctor)
  verdict?: string | null;
  findings?: number;
  // upload response
  created?: boolean;
}

export interface PrintFileDetail extends PrintFile {
  /** Raw analyser output: shape owned by gcode-insight / stl-doctor. */
  analysis: Record<string, unknown> | null;
}

export interface Spool {
  id: number;
  material: string;
  variant: string;
  brand: string;
  color_hex: string;
  color_name: string;
  diameter_mm: number;
  net_weight_g: number;
  remaining_g: number;
  remaining_pct: number;
  cost_per_kg: number | null;
  printer_id: number | null;
  ams_unit: number | null;
  ams_slot: number | null;
  location: string;
  archived: boolean;
  low: boolean;
}

export interface SpoolBody {
  material: string;
  variant: string;
  brand: string;
  color_hex: string;
  color_name: string;
  diameter_mm: number;
  net_weight_g: number;
  remaining_g: number | null;
  cost_per_kg: number | null;
  location: string;
}

export interface StockRow {
  material: string;
  color_hex: string;
  color_name: string;
  spools: number;
  remaining_g: number;
}

export type OrderStatus = 'open' | 'in_production' | 'ready' | 'shipped' | 'cancelled';
export const ORDER_STATUSES: OrderStatus[] = [
  'open',
  'in_production',
  'ready',
  'shipped',
  'cancelled',
];

export interface Order {
  id: number;
  reference: string;
  customer_name: string;
  customer_email: string;
  status: OrderStatus;
  due_at: string | null;
  price: number | null;
  notes: string;
  created_at: string;
  progress: { jobs: number; copies: number; copies_done: number };
  job_ids: number[];
}

export interface OrderBody {
  reference: string;
  customer_name: string;
  customer_email: string;
  due_at: string | null;
  price: number | null;
  notes: string;
}

export type MaintenanceState = 'ok' | 'due_soon' | 'overdue';

export interface MaintenanceTask {
  id: number;
  printer_id: number;
  title: string;
  interval_hours: number | null;
  interval_days: number | null;
  last_done_at: string | null;
  hours_since: number;
  days_since: number;
  fraction: number;
  state: MaintenanceState;
  notes: string;
}

export interface MaintenanceLog {
  id: number;
  printer_id: number;
  task_id?: number | null;
  done_at: string;
  print_hours: number;
  description: string;
  parts_cost: number | null;
}

export type RunOutcome = 'running' | 'success' | 'failed' | 'cancelled' | 'unknown';

export interface Run {
  id: number;
  printer_id: number;
  printer: string | null;
  job_id: number | null;
  job: string | null;
  task_name: string;
  started_at: string;
  ended_at: string | null;
  duration_min: number | null;
  outcome: RunOutcome;
  failure_reason: string;
  filament_g: number | null;
  progress_pct: number | null;
  source: string;
  simulated: boolean;
  errors: unknown[];
}

export interface FarmEvent {
  id: number;
  ts: string | null;
  level: string;
  kind: string;
  printer_id: number | null;
  message: string;
  data?: Record<string, unknown>;
  acknowledged?: boolean;
}

export interface EventsPage {
  unacknowledged: number;
  events: FarmEvent[];
}

export interface Analytics {
  days: number;
  from: string;
  to: string;
  currency: string;
  electricity_costed: boolean;
  totals: {
    print_hours: number;
    runs_finished: number;
    success: number;
    failed: number;
    success_rate: number | null;
    fleet_utilisation: number | null;
    filament_g: number;
    jobs_done: number;
    simulated_runs: number;
    /** Finished runs with no filament figure; their filament is not in filament_g. */
    runs_without_filament: number;
  };
  cost: { material: number; electricity: number; machine: number; total: number };
  per_printer: {
    printer_id: number;
    name: string;
    hours: number;
    runs: number;
    success: number;
    failed: number;
    cancelled: number;
    filament_g: number;
    utilisation: number;
    success_rate: number | null;
  }[];
  daily: { date: string; hours: number; success: number; failed: number; filament_g: number }[];
  failure_reasons: { reason: string; count: number }[];
  material_g: { material: string; grams: number }[];
}

export interface PlanAssignment {
  printer_id: number;
  printer: string;
  job_id: number | null;
  job: string;
  copy: number;
  setup_start: string;
  start: string;
  end: string;
  material_change: boolean;
  spools: string[];
}

export interface Plan {
  generated_at: string;
  planner: string;
  strategy: string;
  assignments: PlanAssignment[];
  /** printer id (as a JSON object key) -> ISO time */
  busy_until: Record<string, string>;
  unscheduled: { job_id: number | null; job: string; reasons: Record<string, string[]> }[];
  skipped: { job_id: number; name: string; reason: string }[];
  notes: string[];
  metrics: {
    makespan_min: number;
    plates: number;
    print_min: number;
    fleet_utilisation: number;
    material_changes: number;
    operator_tasks: number;
    wait_off_hours_min: number;
  };
  objective: { before_search: number; total: number };
}

export interface FarmSettings {
  currency: string;
  electricity_per_kwh: number;
  printer_watts: number;
  machine_cost_per_hour: number;
  labour_cost_per_hour: number;
  default_cost_per_kg: number;
  operator_hours: string | Record<string, string | string[]>;
  plate_change_min: number;
  material_change_min: number;
  webhook_url: string;
}

/** Messages on /api/v1/ws. */
export type LiveMessage =
  | { type: 'snapshot'; statuses: PrinterStatus[] }
  | { type: 'status'; status: PrinterStatus }
  | { type: 'event'; event: FarmEvent }
  | { type: 'printer.removed'; printer_id: number };
