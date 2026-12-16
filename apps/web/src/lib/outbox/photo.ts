/**
 * Getting a camera photo ready to queue.
 *
 * The camera's original bytes are kept unchanged (spec: never modified). The
 * only exception: a file over the election's photo_max_bytes is shrunk to
 * photo_max_long_edge_px and recorded as shrunk, with the original's size and
 * SHA-256. A file within the limit is never shrunk.
 */
import type { ElectionCopy } from "./types.ts";

/** A photo whose file is older than this did not come straight from the camera. */
export const MAX_PHOTO_AGE_MS = 2 * 60 * 1000;
/** Longest side of the small preview shown after capture. */
export const THUMBNAIL_LONG_EDGE_PX = 320;

export class PhotoRefused extends Error {
  constructor(message: string) {
    super(message);
    this.name = "PhotoRefused";
  }
}

/** Decoding and re-encoding images (the browser's canvas; a fake in tests). */
export interface ImageTools {
  /** A JPEG no longer than maxLongEdge on its longest side and at most maxBytes, if it can. */
  shrink(original: ArrayBuffer, opts: { maxLongEdge: number; maxBytes: number }): Promise<ArrayBuffer>;
  thumbnail(original: ArrayBuffer, longEdge: number): Promise<ArrayBuffer>;
}

export interface PreparedPhoto {
  /** Exactly what will be uploaded: the original, or the shrunk copy. */
  bytes: ArrayBuffer;
  sha256: string;
  size: number;
  contentType: string;
  capturedAt: string;
  shrunk: boolean;
  originalSize: number | null;
  originalSha256: string | null;
  thumbnail: ArrayBuffer | null;
}

export async function sha256Hex(bytes: ArrayBuffer): Promise<string> {
  const digest = await globalThis.crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}

function isJpeg(bytes: ArrayBuffer): boolean {
  const head = new Uint8Array(bytes, 0, Math.min(3, bytes.byteLength));
  return head.length === 3 && head[0] === 0xff && head[1] === 0xd8 && head[2] === 0xff;
}

function tooOld(subject: string): string {
  return `This photo was not taken just now (it may be from the gallery). Take a new photo of ${subject} with the camera.`;
}

/** Check a photo from the camera and get it ready to save. Throws PhotoRefused. */
export async function preparePhoto(
  file: Blob & { lastModified: number },
  election: Pick<ElectionCopy, "settings" | "photo_content_types">,
  images: ImageTools,
  now: number = Date.now(),
  /** What the photo should show, for the "not taken just now" message. */
  subject = "the result sheet",
): Promise<PreparedPhoto> {
  if (!Number.isFinite(file.lastModified) || now - file.lastModified > MAX_PHOTO_AGE_MS) {
    throw new PhotoRefused(tooOld(subject));
  }
  const type = (file.type || "").toLowerCase();
  const original = await file.arrayBuffer();
  if (!election.photo_content_types.includes(type) || !isJpeg(original)) {
    throw new PhotoRefused("Only a JPEG photo from the phone's camera can be sent. Take it again.");
  }
  const originalSha256 = await sha256Hex(original);
  const capturedAt = new Date(file.lastModified).toISOString();
  const limit = election.settings.photo_max_bytes;

  let bytes = original;
  let shrunk = false;
  if (original.byteLength > limit) {
    bytes = await images.shrink(original, {
      maxLongEdge: election.settings.photo_max_long_edge_px,
      maxBytes: limit,
    });
    if (bytes.byteLength > limit || !isJpeg(bytes)) {
      throw new PhotoRefused(
        "The photo is too large to send, even made smaller. Take it again from a little further away.",
      );
    }
    shrunk = true;
  }

  let thumbnail: ArrayBuffer | null = null;
  try {
    thumbnail = await images.thumbnail(original, THUMBNAIL_LONG_EDGE_PX);
  } catch {
    // A missing preview never stops the photo being saved.
  }

  return {
    bytes,
    sha256: shrunk ? await sha256Hex(bytes) : originalSha256,
    size: bytes.byteLength,
    contentType: "image/jpeg",
    capturedAt,
    shrunk,
    originalSize: shrunk ? original.byteLength : null,
    originalSha256: shrunk ? originalSha256 : null,
    thumbnail,
  };
}
