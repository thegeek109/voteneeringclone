/**
 * The browser's ImageTools: decode with createImageBitmap (which applies the
 * camera's EXIF orientation), draw on a canvas, encode as JPEG. Used only for
 * the over-limit fallback and the small preview; a photo within the limit is
 * never re-encoded.
 */
import type { ImageTools } from "./photo.ts";

const QUALITIES = [0.9, 0.82, 0.74, 0.66];

async function encode(bitmap: ImageBitmap, longEdge: number, quality: number): Promise<ArrayBuffer> {
  const scale = Math.min(1, longEdge / Math.max(bitmap.width, bitmap.height));
  const width = Math.max(1, Math.round(bitmap.width * scale));
  const height = Math.max(1, Math.round(bitmap.height * scale));
  if (typeof OffscreenCanvas !== "undefined") {
    const canvas = new OffscreenCanvas(width, height);
    const ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("No canvas on this phone.");
    ctx.drawImage(bitmap, 0, 0, width, height);
    const blob = await canvas.convertToBlob({ type: "image/jpeg", quality });
    return blob.arrayBuffer();
  }
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("No canvas on this phone.");
  ctx.drawImage(bitmap, 0, 0, width, height);
  const blob = await new Promise<Blob | null>((resolve) =>
    canvas.toBlob(resolve, "image/jpeg", quality),
  );
  if (!blob) throw new Error("The phone could not make the photo smaller.");
  return blob.arrayBuffer();
}

async function bitmapOf(original: ArrayBuffer): Promise<ImageBitmap> {
  return createImageBitmap(new Blob([original], { type: "image/jpeg" }));
}

export const browserImageTools: ImageTools = {
  async shrink(original, { maxLongEdge, maxBytes }) {
    const bitmap = await bitmapOf(original);
    try {
      let edge = maxLongEdge;
      let smallest: ArrayBuffer | null = null;
      // Lower the quality first, then the size, until it fits.
      for (let round = 0; round < 4; round++) {
        for (const quality of QUALITIES) {
          const out = await encode(bitmap, edge, quality);
          if (out.byteLength <= maxBytes) return out;
          if (!smallest || out.byteLength < smallest.byteLength) smallest = out;
        }
        edge = Math.round(edge * 0.8);
      }
      return smallest!;
    } finally {
      bitmap.close();
    }
  },

  async thumbnail(original, longEdge) {
    const bitmap = await bitmapOf(original);
    try {
      return await encode(bitmap, longEdge, 0.7);
    } finally {
      bitmap.close();
    }
  },
};
