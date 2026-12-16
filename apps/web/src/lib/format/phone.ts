/**
 * Nigerian mobile numbers. The API stores E.164 ("+2348031234567");
 * people read and type the local form ("0803 123 4567").
 */

/** "+2348031234567" -> "0803 123 4567". Anything else is returned unchanged. */
export function formatPhone(e164: string | null | undefined): string {
  if (!e164) return "—";
  const match = /^\+234(\d{3})(\d{3})(\d{4})$/.exec(e164);
  return match ? `0${match[1]} ${match[2]} ${match[3]}` : e164;
}

/** "+2348031234417" -> "0803 *** 4417" (for "we sent a code to ..."). */
export function maskPhone(raw: string): string {
  const digits = raw.replace(/\D/g, "");
  const national = digits.startsWith("234") ? digits.slice(3) : digits.replace(/^0/, "");
  if (national.length !== 10) return raw;
  return `0${national.slice(0, 3)} *** ${national.slice(6)}`;
}

/**
 * The part of a typed number that matches the stored E.164 form, for search:
 * "0803 123" -> "803123", "+234803" -> "803".
 */
export function phoneSearchTerm(raw: string): string {
  const digits = raw.replace(/\D/g, "");
  if (digits.startsWith("234")) return digits.slice(3);
  if (digits.startsWith("0")) return digits.slice(1);
  return digits;
}

/**
 * The situation room's number as a tap-to-call link: "+2348031234567" ->
 * { href: "tel:+2348031234567", text: "+234 803 123 4567" }. Anything that is
 * not a +234 mobile number (unset, or a placeholder) gives null, so the agent
 * sees "Call the situation room." with no number.
 */
export function roomPhoneLink(e164: string | null | undefined): { href: string; text: string } | null {
  const match = /^\+234([789]\d{2})(\d{3})(\d{4})$/.exec(e164 ?? "");
  if (!match) return null;
  return { href: `tel:${e164}`, text: `+234 ${match[1]} ${match[2]} ${match[3]}` };
}
