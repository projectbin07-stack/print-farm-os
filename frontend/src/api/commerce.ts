/**
 * Products, orders and quotes: response shapes mirroring services/products.py,
 * services/orders.py and services/costing.py, and the calls the pages make.
 *
 * A cost is `null` when a figure it needs is unknown. The UI shows that as unknown with the
 * reason (`missing`), never as 0.
 */
import { api, API } from './client';

/** Where a plate's time, filament and materials come from. Null: nothing is known yet. */
export type PlateSource = 'file' | 'manual' | 'mixed';

export interface Plate {
  /** Print time of one plate, minutes. */
  minutes: number | null;
  /** Filament one plate uses, grams. */
  grams: number | null;
  /** Spools as MATERIAL or MATERIAL:#RRGGBB. */
  materials: string[];
  source: PlateSource | null;
}

/** What one part costs to make: the plate's cost shared by the parts it yields. */
export interface PartCost {
  material: number;
  electricity: number;
  machine: number;
  labour: number;
  failure_allowance: number;
  /** Null while `missing` is not empty. */
  total: number | null;
  /** Cost of printing the plate once. */
  per_plate: number | null;
  complete: boolean;
  /** Figures the cost needs and does not have: "print time", "filament weight". */
  missing: string[];
}

export interface Product {
  id: number;
  sku: string | null;
  name: string;
  description: string;
  file_id: number | null;
  file_name: string | null;
  has_thumbnail: boolean;
  parts_per_plate: number;
  /** The product's own figure per plate; null means "use the file's". */
  print_time_min: number | null;
  filament_g: number | null;
  materials: string[];
  printer_models: string[];
  /** Net price of one part. */
  unit_price: number | null;
  active: boolean;
  notes: string;
  created_at: string;
  /** The figures in effect: overrides first, then the sliced file. */
  plate: Plate;
  cost: PartCost;
  /** Price at which the cost leaves the farm's target margin. */
  suggested_price: number | null;
  /** Margin of `unit_price` over the cost, as a share of the price. */
  margin_pct: number | null;
}

export interface ProductBody {
  name: string;
  sku: string | null;
  description: string;
  file_id: number | null;
  parts_per_plate: number;
  print_time_min: number | null;
  filament_g: number | null;
  materials: string[];
  printer_models: string[];
  unit_price: number | null;
  active: boolean;
  notes: string;
}

export type SalesOrderStatus = 'quote' | 'open' | 'in_production' | 'ready' | 'shipped' | 'cancelled';

export interface SalesOrderLine {
  id: number;
  product_id: number | null;
  product_name: string | null;
  sku: string | null;
  description: string;
  quantity: number;
  unit_price: number | null;
  /** quantity x unit_price; null without a price. */
  amount: number | null;
  parts_per_plate: number | null;
  /** Plates the line needs (or has queued); null for a line without a product. */
  plates: number | null;
  /** Plates still to queue: the whole line, or what a cancelled job left unprinted. */
  plates_to_release?: number;
  plates_done: number;
  parts_done: number;
  /** Jobs producing this line that are not cancelled. */
  job_ids: number[];
  released: boolean;
  unit_cost: number | null;
  cost: number | null;
}

export interface OrderTotals {
  lines_net: number;
  /** Agreed total minus the lines: negative is a discount. */
  adjustment: number;
  net: number;
  tax_pct: number;
  tax_label: string;
  tax: number;
  gross: number;
  /** False while a line has no price and no total was agreed. */
  priced: boolean;
}

export interface OrderCosting {
  estimated_cost: number | null;
  estimated_margin_pct: number | null;
  complete: boolean;
  /** What the order's finished and failed prints have cost so far. */
  actual_cost: number;
  actual_runs: number;
}

export interface OrderProgress {
  jobs: number;
  /** Plates queued for the order, and how many are printed. */
  copies: number;
  copies_done: number;
  /** Parts ordered on product lines, and how many are made. */
  parts: number;
  parts_done: number;
}

export interface SalesOrder {
  id: number;
  reference: string;
  customer_name: string;
  customer_email: string;
  status: SalesOrderStatus;
  due_at: string | null;
  /** Agreed net total; null means "the sum of the lines". */
  price: number | null;
  tax_pct: number;
  valid_until: string | null;
  notes: string;
  created_at: string;
  lines: SalesOrderLine[];
  totals: OrderTotals;
  costing: OrderCosting;
  progress: OrderProgress;
  job_ids: number[];
  /** True when the order is accepted and a product line has no plates queued yet. */
  releasable: boolean;
}

export interface OrderLineBody {
  /** Send an existing line's id back to keep it; a line without an id is new. */
  id: number | null;
  product_id: number | null;
  description: string;
  quantity: number;
  unit_price: number | null;
}

export interface SalesOrderBody {
  reference: string;
  customer_name: string;
  customer_email: string;
  due_at: string | null;
  price: number | null;
  notes: string;
  /** Read only when the order is created. */
  status?: 'quote' | 'open' | null;
  /** Null keeps the order's rate. */
  tax_pct?: number | null;
  /** Null keeps the order's date. */
  valid_until?: string | null;
  /** Omit to leave the lines alone; a list replaces them. */
  lines?: OrderLineBody[];
}

export const commerce = {
  products: (includeInactive: boolean) => `/products${includeInactive ? '?include_inactive=true' : ''}`,
  createProduct: (body: ProductBody) => api.post<Product>('/products', body),
  updateProduct: (id: number, body: ProductBody) => api.put<Product>(`/products/${id}`, body),
  deleteProduct: (id: number) => api.del(`/products/${id}`),

  createOrder: (body: SalesOrderBody) => api.post<SalesOrder>('/orders', body),
  updateOrder: (id: number, body: SalesOrderBody) => api.put<SalesOrder>(`/orders/${id}`, body),
  deleteOrder: (id: number) => api.del(`/orders/${id}`),
  setStatus: (id: number, status: SalesOrderStatus) => api.post<SalesOrder>(`/orders/${id}/status`, { status }),
  /** Queue the plates of every product line that has none yet. */
  release: (id: number) => api.post<SalesOrder>(`/orders/${id}/release`),
  /**
   * The printable quote (while the order is a quote) or order confirmation. A same-origin
   * link, like the analytics reports: the browser sends the session cookie with it.
   */
  documentUrl: (id: number) => `${API}/orders/${id}/quote.html`,
};

/** The product's body as it is stored, for a change to one field (activate, deactivate, price). */
export function productBody(p: Product): ProductBody {
  return {
    name: p.name,
    sku: p.sku,
    description: p.description,
    file_id: p.file_id,
    parts_per_plate: p.parts_per_plate,
    print_time_min: p.print_time_min,
    filament_g: p.filament_g,
    materials: p.materials,
    printer_models: p.printer_models,
    unit_price: p.unit_price,
    active: p.active,
    notes: p.notes,
  };
}
