export const EM_DASH = "—";

const numberFormatter = new Intl.NumberFormat("en-NG");

export function formatCount(n: number | null | undefined): string {
  return n == null || !Number.isFinite(n) ? EM_DASH : numberFormatter.format(n);
}

/** Floors to one decimal place so 99.96% never displays as 100.0%. */
export function formatShare(part: number | null, whole: number | null): string {
  if (
    part == null ||
    whole == null ||
    !Number.isFinite(part) ||
    !Number.isFinite(whole) ||
    whole <= 0
  ) {
    return EM_DASH;
  }

  const tenths = Math.floor((part * 1000) / whole);
  return Number.isFinite(tenths) ? `${(tenths / 10).toFixed(1)}%` : EM_DASH;
}
