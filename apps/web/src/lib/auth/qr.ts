/**
 * Draws a QR code as one SVG path. The code is built in the browser (the
 * `qrcode` package), so the authenticator secret never leaves the page.
 * No "@/" imports: the Node test runner loads this file directly.
 */

export interface QrModules {
  size: number;
  get(row: number, col: number): number | boolean;
}

/** One `M x y h1 v1 h-1 z` square per dark module, merged along each row. */
export function qrPath(modules: QrModules): string {
  const parts: string[] = [];
  for (let row = 0; row < modules.size; row++) {
    let col = 0;
    while (col < modules.size) {
      if (!modules.get(row, col)) {
        col++;
        continue;
      }
      const start = col;
      while (col < modules.size && modules.get(row, col)) col++;
      parts.push(`M${start} ${row}h${col - start}v1h-${col - start}z`);
    }
  }
  return parts.join("");
}
