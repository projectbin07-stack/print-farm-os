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
  /**
   * False from the moment a print starts until an operator confirms the plate was removed.
   * A printer keeps reporting "finished" until its next print: it cannot tell the bed is clear.
   */
  bed_clear: boolean;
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
  /** True when the job's file carries a plate preview (GET /files/{file_id}/thumbnail). */
  has_thumbnail: boolean;
  /** The order line this job produces parts for, when it was released from an order. */
  order_line_id?: number | null;
  /** Sellable parts each copy (plate) yields. */
  parts_per_plate?: number;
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
  /** True when a plate preview image was found in the file (GET /files/{id}/thumbnail). */
  thumbnail: boolean;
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

/** One spool kind the queue or the accepted orders need (GET /inventory/requirements). */
export interface FilamentNeed {
  material: string;
  /** Null when the jobs do not say which colour: any spool of the material will do. */
  color_hex: string | null;
  color_name: string;
  /** Grams for plates in the queue. */
  queued_g: number;
  /** Grams for product lines of accepted orders that are not released yet. */
  unreleased_g: number;
  needed_g: number;
  stock_g: number;
  spools: number;
  queue_shortfall_g: number;
  shortfall_g: number;
  earliest_due: string | null;
  jobs: { id: number; name: string; order_reference: string | null; plates: number; grams: number }[];
  orders: { id: number; reference: string; plates: number; grams: number }[];
}

export interface FilamentRequirements {
  materials: FilamentNeed[];
  /** Jobs and order lines whose filament is not known, so they are not in the figures. */
  unknown: { job_id: number | null; order_id: number | null; name: string; reason: string }[];
  summary: { needed_g: number; shortfall_g: number; short: number; short_for_queue: number; unknown: number };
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

/** When an order, or a loose job with a due date, ends according to the plan. */
export interface PlanDelivery {
  kind: 'order' | 'job';
  id: number;
  /** The order's reference or the job's name. */
  name: string;
  customer: string | null;
  due_at: string | null;
  /** When its last plate ends; null when something is not in the plan (see problems). */
  finish: string | null;
  /** Minutes after the due date (negative: before it); null without a finish or a due date. */
  late_min: number | null;
  state: 'late' | 'on_time' | 'unknown' | 'no_due_date';
  plates_planned: number;
  plates_printing: number;
  problems: string[];
}

/** GET /orders/{id}/forecast: the order planned as if its unreleased plates were queued now. */
export interface OrderForecast {
  order_id: number;
  reference: string;
  status: string;
  generated_at: string;
  planner: string;
  strategy: string;
  due_at: string | null;
  /** When the last plate ends; null when a date cannot be given (see problems). */
  finish: string | null;
  late_min: number | null;
  state: PlanDelivery['state'];
  plates_queued: number;
  plates_printing: number;
  /** Plates the forecast added for lines that are not in the queue. */
  plates_to_release: number;
  problems: string[];
  /** Product name -> printer -> why it cannot print there. */
  reasons: Record<string, Record<string, string[]>>;
  notes: string[];
  /** What this order still needs of each polymer and colour. Absent from servers before 0.6. */
  filament?: ForecastFilament[];
  /** Plates of this order whose filament use is not known. */
  filament_unknown?: string[];
}

export interface ForecastFilament {
  material: string;
  color_hex: string | null;
  color_name: string;
  /** Grams this order still needs. */
  order_g: number;
  /** Grams everything queued and accepted needs, this order included. */
  needed_g: number;
  stock_g: number;
  shortfall_g: number;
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
  /** The improvement search: null when it did not run (0 iterations or nothing to place). */
  search: { iterations: number; requested: number; stopped_by: string; seconds: number } | null;
  /** Late first, then what could not be forecast, then on time. Absent from older servers. */
  deliveries?: PlanDelivery[];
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
  // notifications
  webhook_format: WebhookFormat;
  notify_min_level: NotifyLevel;
  /** Event kinds (prefix match) sent even when below the minimum level. */
  notify_kinds: string[];
  // costing and tax (used by products, orders and quotes)
  failure_allowance_pct: number;
  margin_pct: number;
  tax_pct: number;
  tax_label: string;
  // business identity shown on quotes
  business_name: string;
  business_details: string;
  quote_valid_days: number;
  quote_footer: string;
}

export type WebhookFormat = 'json' | 'discord' | 'slack' | 'ntfy';
export type NotifyLevel = 'info' | 'warning' | 'error';

/** POST /notifications/test */
export interface NotificationTestResult {
  ok: boolean;
  /** HTTP status the webhook answered with; null when it could not be reached. */
  status: number | null;
  error: string | null;
  format?: string;
}

export interface BackupInfo {
  name: string;
  size_bytes: number;
  created_at: string;
}

/** GET /backups: snapshots written automatically before a schema migration. */
export interface BackupList {
  dir: string;
  automatic: BackupInfo[];
}

export type TaskKind = 'attention' | 'clear_plate' | 'start_print' | 'maintenance' | 'unscheduled';
export type TaskSeverity = 'error' | 'warning' | 'action' | 'info';

export interface TaskSpoolSuggestion {
  spool_id: number;
  label: string;
  remaining_g: number | null;
  /** Where the spool is: its storage location, or the printer and slot holding it. May be empty. */
  location: string | null;
}

/** One spool a plate needs, whether the printer has it loaded, and matching inventory spools. */
export interface TaskLoad {
  spool: string;
  loaded: boolean;
  suggestions: TaskSpoolSuggestion[];
}

export type TaskAction = { type: 'bed_clear'; printer_id: number } | { type: 'open'; href: string };

/** One entry of the operator's work list (GET /tasks). The list arrives sorted, most urgent first. */
export interface FarmTask {
  id: string;
  /** A TaskKind; typed as string so kinds a newer server adds still render. */
  kind: TaskKind | (string & {});
  severity: TaskSeverity | (string & {});
  printer_id: number | null;
  printer: string | null;
  title: string;
  detail: string;
  since: string | null;
  job_id: number | null;
  job: string | null;
  file_id: number | null;
  has_thumbnail: boolean;
  copy: number | null;
  copies: number | null;
  start: string | null;
  end: string | null;
  /** Spools the plate needs, as MATERIAL:#RRGGBB. */
  spools: string[];
  load: TaskLoad[];
  /** Id of a task that must be done first, or null. */
  blocked_by: string | null;
  action: TaskAction | null;
}

export interface TaskBoard {
  generated_at: string;
  tasks: FarmTask[];
  /** Task count per kind. */
  summary: Record<string, number>;
  notes: string[];
}

/** Messages on /api/v1/ws. */
export type LiveMessage =
  | { type: 'snapshot'; statuses: PrinterStatus[] }
  | { type: 'status'; status: PrinterStatus }
  | { type: 'event'; event: FarmEvent }
  | { type: 'printer.removed'; printer_id: number }
  /** A printer row changed (bed state included): refetch /printers and /tasks. */
  | { type: 'printer.changed'; printer_id: number };
