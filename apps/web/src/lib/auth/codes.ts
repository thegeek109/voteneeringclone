/**
 * Small checks for sign-in codes and PINs, done in the browser before calling
 * the API so people get a clear message. The API still checks everything.
 * No "@/" imports: the Node test runner loads this file directly.
 */

/** Keep digits only, at most `length` of them (pasted "482 913" → "482913"). */
export function cleanCode(raw: string, length = 6): string {
  return raw.replace(/\D/g, "").slice(0, length);
}

export function isSixDigitCode(code: string): boolean {
  return /^\d{6}$/.test(code);
}

/** Groups an authenticator setup key in fours so it is easier to type. */
export function groupSecret(secret: string): string {
  return secret.replace(/\s/g, "").replace(/(.{4})/g, "$1 ").trim();
}
