/**
 * What a PU code box accepts (HTML `pattern`): "31-12-02-006", as INEC's list
 * writes it, or the same with a leading 0 on the state ("031-12-02-006").
 * The server stores and shows "31-12-02-006" (parse_pu_code in the API).
 */
export const PU_CODE_PATTERN = "0?[0-9]{2}-[0-9]{2}-[0-9]{2}-[0-9]{3}";

/** Shown by the browser if the box refuses a value. */
export const PU_CODE_HINT = "Like 31-12-02-006 (state-LGA-ward-PU)";

/** The browser's check: the whole value must match (the "v" flag, as browsers compile `pattern`). */
export function isPuCodeShaped(value: string): boolean {
  return new RegExp(`^(?:${PU_CODE_PATTERN})$`, "v").test(value);
}

/**
 * Text split around the PU codes in it, so each code can be kept on one line
 * ("Musa Bello at 19-21-01-012" -> text, code). Codes break at their hyphens
 * otherwise ("19-21-" / "01-012").
 */
export function splitPuCodes(text: string): Array<{ code: boolean; text: string }> {
  const parts: Array<{ code: boolean; text: string }> = [];
  const re = new RegExp(`(?<![0-9-])(?:${PU_CODE_PATTERN})(?![0-9-])`, "g");
  let at = 0;
  for (const m of text.matchAll(re)) {
    if (m.index > at) parts.push({ code: false, text: text.slice(at, m.index) });
    parts.push({ code: true, text: m[0] });
    at = m.index + m[0].length;
  }
  if (at < text.length) parts.push({ code: false, text: text.slice(at) });
  return parts;
}
