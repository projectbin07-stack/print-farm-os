/** A small set of line icons drawn on a 16px grid. */
const PATHS: Record<string, string> = {
  dashboard: 'M2 2h5v6H2zM9 2h5v3H9zM9 7h5v7H9zM2 10h5v4H2z',
  printer: 'M3 2h10v3H3zM2 5h12v6H2zM4 11h8v3H4zM5 8h2',
  queue: 'M2 3h12M2 6.5h12M2 10h8M2 13.5h6',
  plan: 'M2 3h5M4 6.5h7M7 10h7M2 13.5h4M2 1v14',
  files: 'M4 1.5h5l3 3v10H4zM9 1.5v3h3',
  inventory: 'M8 1.5a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13zM8 5.5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5z',
  orders: 'M3 1.5h10v13H3zM5.5 5h5M5.5 8h5M5.5 11h3',
  maintenance: 'M10.5 1.5a3.5 3.5 0 0 0-3.3 4.6L2 11.3 4.7 14l5.2-5.2a3.5 3.5 0 0 0 4.6-3.3l-2 .9-1.9-1.9z',
  analytics: 'M2 14h12M4 11V7M7 11V3M10 11V8M13 11V5',
  events: 'M8 1.5 1.5 13.5h13zM8 6v3.5M8 11.5v.5',
  settings: 'M8 5.5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5zM8 1v2M8 13v2M1 8h2M13 8h2M3 3l1.4 1.4M11.6 11.6 13 13M3 13l1.4-1.4M11.6 4.4 13 3',
  bell: 'M4 11V7a4 4 0 0 1 8 0v4l1.5 1.5h-11zM6.5 14h3',
  x: 'M4 4l8 8M12 4l-8 8',
  plus: 'M8 3v10M3 8h10',
  search: 'M7 2.5a4.5 4.5 0 1 0 0 9 4.5 4.5 0 0 0 0-9zM10.5 10.5 14 14',
  pause: 'M5 3v10M11 3v10',
  play: 'M5 3l8 5-8 5z',
  stop: 'M4 4h8v8H4z',
  alert: 'M8 1.5 1.5 13.5h13zM8 6v3.5M8 11.5v.5',
  info: 'M8 1.5a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13zM8 7v4.5M8 4.5v.5',
  upload: 'M8 11V2.5M4.5 6 8 2.5 11.5 6M2.5 11v2.5h11V11',
  download: 'M8 2.5V11M4.5 7.5 8 11l3.5-3.5M2.5 11v2.5h11V11',
  edit: 'M10.5 2.5l3 3L6 13H3v-3z',
  trash: 'M2.5 4h11M6 4V2.5h4V4M4 4l.7 9.5h6.6L12 4',
  check: 'M3 8.5l3 3 7-7',
  lock: 'M4 7h8v7H4zM5.5 7V5a2.5 2.5 0 0 1 5 0v2',
  wifi: 'M2 6a9 9 0 0 1 12 0M4 8.5a6 6 0 0 1 8 0M6 11a3 3 0 0 1 4 0M8 13.5v.5',
  chevron: 'M6 4l4 4-4 4',
  external: 'M9 2.5h4.5V7M13.5 2.5 7.5 8.5M11 9.5v4H2.5V5h4',
  // a checklist: the operator's to-do list
  todo: 'M2 4l1.5 1.5L6 3M2 10.5 3.5 12 6 9.5M8.5 4.5h5.5M8.5 11h5.5',
  // a part standing on a build plate
  plate: 'M1.5 11.5h13v2.5h-13zM5 11.5V6.5h6v5',
  // a solid: stands in for a file with no plate preview
  cube: 'M8 1.8l5.5 2.8v6.8L8 14.2l-5.5-2.8V4.6zM2.5 4.6 8 7.4l5.5-2.8M8 7.4v6.8',
  undo: 'M5.5 3.5 2.5 6.5l3 3M2.5 6.5h7a3.5 3.5 0 0 1 0 7H7',
  clock: 'M8 1.5a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13zM8 4.5V8l2.5 1.5',
  refresh: 'M13.5 8a5.5 5.5 0 1 1-1.6-3.9M13.5 2v3h-3',
};

export function Icon({ name, size = 16, title }: { name: keyof typeof PATHS | string; size?: number; title?: string }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.4}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden={title ? undefined : true}
      role={title ? 'img' : undefined}
    >
      {title && <title>{title}</title>}
      <path d={PATHS[name] ?? PATHS.info} />
    </svg>
  );
}
