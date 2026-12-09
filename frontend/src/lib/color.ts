/** Colour helpers for filament swatches and plan bars. */

const HEX = /^#?([0-9a-f]{6})$/i;

export function normalizeHex(hex: string | null | undefined): string | null {
  if (!hex) return null;
  const m = HEX.exec(hex.trim());
  return m ? `#${m[1].toUpperCase()}` : null;
}

/** Relative luminance (WCAG) of a #RRGGBB colour. */
export function luminance(hex: string): number {
  const h = normalizeHex(hex) ?? '#808080';
  const ch = [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16) / 255);
  const lin = ch.map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2];
}

/** Black or white text, whichever contrasts more with the background. */
export function textOn(hex: string): '#111111' | '#FFFFFF' {
  const l = luminance(hex);
  const withBlack = (l + 0.05) / (0.0111 + 0.05);
  const withWhite = 1.05 / (l + 0.05);
  return withBlack >= withWhite ? '#111111' : '#FFFFFF';
}

/** A job material string "PLA:#161616" -> parts. Colour is null when not given. */
export function parseSpool(text: string): { material: string; color: string | null } {
  const [material, color] = text.split(':');
  return { material: (material ?? '').trim().toUpperCase(), color: normalizeHex(color ?? null) };
}

/** Materials without a colour get a fixed neutral per material, never a guessed filament colour. */
const MATERIAL_NEUTRALS = ['#8A94A3', '#7B8796', '#9AA3AF', '#6E7A89', '#A7AFBA'];
export function materialNeutral(material: string): string {
  let h = 0;
  for (const c of material) h = (h * 31 + c.charCodeAt(0)) >>> 0;
  return MATERIAL_NEUTRALS[h % MATERIAL_NEUTRALS.length];
}

export function barColor(spools: string[]): string {
  const first = spools[0] ? parseSpool(spools[0]) : null;
  if (!first) return '#8A94A3';
  return first.color ?? materialNeutral(first.material);
}
