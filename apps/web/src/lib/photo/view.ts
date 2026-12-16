/**
 * The photo viewer's state: zoom step and rotation, and how the picture is
 * fitted to the viewer at each angle (components/photo-viewer.tsx).
 *
 * Display only. Rotation turns the picture on screen (a CSS transform); the
 * stored file is never modified, re-encoded or uploaded again, so its SHA-256
 * and the evidence pack stay exactly as they were. Nothing here is saved: each
 * photo opens at its original angle and 100%.
 */

/** Zoom steps; 100% fits the picture's width to the viewer, as before rotation existed. */
export const ZOOMS = [1, 1.5, 2, 3, 4] as const;

export type Angle = 0 | 90 | 180 | 270;

export interface ViewState {
  /** Index into ZOOMS. */
  zoom: number;
  /** Clockwise, in degrees. */
  angle: Angle;
}

export const START: ViewState = { zoom: 0, angle: 0 };

export type ViewAction = "zoom_in" | "zoom_out" | "zoom_cycle" | "rotate_left" | "rotate_right" | "reset";

const turn = (angle: Angle, by: 90 | -90): Angle => ((((angle + by) % 360) + 360) % 360) as Angle;

export function viewReducer(s: ViewState, action: ViewAction): ViewState {
  switch (action) {
    case "zoom_in":
      return { ...s, zoom: Math.min(ZOOMS.length - 1, s.zoom + 1) };
    case "zoom_out":
      return { ...s, zoom: Math.max(0, s.zoom - 1) };
    case "zoom_cycle":
      return { ...s, zoom: s.zoom === ZOOMS.length - 1 ? 0 : s.zoom + 1 };
    case "rotate_left":
      return { ...s, angle: turn(s.angle, -90) };
    case "rotate_right":
      return { ...s, angle: turn(s.angle, 90) };
    case "reset":
      return START;
  }
}

export const isStart = (s: ViewState): boolean => s.zoom === START.zoom && s.angle === START.angle;

/** On its side: the picture's width and height swap on screen. */
export const sideways = (angle: Angle): boolean => angle === 90 || angle === 270;

/**
 * Sizes in CSS pixels for a picture of natural size natW × natH in a viewer
 * boxW wide, at this angle and zoom:
 * - frameW × frameH: the space the turned picture takes (what scrolls, so pan
 *   works at any angle); at 100% frameW is exactly boxW: no cropping and no
 *   sideways overflow. A tall result scrolls down, as an upright sheet always has.
 * - imgW × imgH: the image element before it is turned (centred in the frame,
 *   then rotated about its centre).
 * Null until both the box and the picture have a size.
 */
export function fit(natW: number, natH: number, boxW: number, angle: Angle, zoom: number):
  { frameW: number; frameH: number; imgW: number; imgH: number } | null {
  if (!(natW > 0 && natH > 0 && boxW > 0)) return null;
  const scale = ZOOMS[Math.max(0, Math.min(ZOOMS.length - 1, zoom))];
  const frameW = boxW * scale;
  if (sideways(angle)) {
    // On screen the picture's height runs across the viewer.
    const imgH = frameW;
    const imgW = imgH * (natW / natH);
    return { frameW, frameH: imgW, imgW, imgH };
  }
  const imgW = frameW;
  const imgH = imgW * (natH / natW);
  return { frameW, frameH: imgH, imgW, imgH };
}

export interface KeyPress {
  key: string;
  shiftKey: boolean;
  ctrlKey: boolean;
  metaKey: boolean;
  altKey: boolean;
}

/**
 * "Rotate right" for R, "Rotate left" for Shift+R. Nothing while typing in a
 * field, and nothing with Ctrl, Cmd or Alt (Ctrl+R still reloads the page).
 */
export function keyAction(k: KeyPress, typing: boolean): ViewAction | null {
  if (typing || k.ctrlKey || k.metaKey || k.altKey || k.key.toLowerCase() !== "r") return null;
  return k.shiftKey ? "rotate_left" : "rotate_right";
}
