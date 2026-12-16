"use client";

import QRCode from "qrcode";
import { useMemo } from "react";
import { qrPath } from "@/lib/auth/qr";

const QUIET_ZONE = 4;

/** Black on white in both themes, with a quiet zone, so phone cameras can read it. */
export function QrCode({ value, label, size = 200 }: { value: string; label: string; size?: number }) {
  const { path, width } = useMemo(() => {
    const { modules } = QRCode.create(value, { errorCorrectionLevel: "M" });
    return { path: qrPath(modules), width: modules.size + QUIET_ZONE * 2 };
  }, [value]);

  return (
    <svg
      role="img"
      aria-label={label}
      width={size}
      height={size}
      viewBox={`-${QUIET_ZONE} -${QUIET_ZONE} ${width} ${width}`}
      shapeRendering="crispEdges"
      className="rounded-lg border border-line"
    >
      <rect x={-QUIET_ZONE} y={-QUIET_ZONE} width={width} height={width} fill="#ffffff" />
      <path d={path} fill="#000000" />
    </svg>
  );
}
