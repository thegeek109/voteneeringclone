/**
 * Type-to-find for areas (pure helpers; no React). Nationally there are 774
 * LGAs and their names repeat across states, so pickers search the API
 * (GET /lgas?q=…, at most 20) and always show the state.
 *
 * No "@/" imports: the Node test runner loads this file directly.
 */

/** Ask the API once at least this many letters are typed. */
export const AREA_SEARCH_MIN = 2;
export const AREA_SEARCH_LIMIT = 20;

export function areaSearchReady(text: string): boolean {
  return text.trim().length >= AREA_SEARCH_MIN;
}

export function lgaSearchPath(text: string): string {
  return `/lgas?q=${encodeURIComponent(text.trim())}&limit=${AREA_SEARCH_LIMIT}`;
}

/** "Jos South · Plateau": the LGA with its state, names in title case. */
export function lgaLabel(lga: { name: string; state_name?: string | null }, show: (s: string) => string): string {
  return lga.state_name ? `${show(lga.name)} · ${show(lga.state_name)}` : show(lga.name);
}
