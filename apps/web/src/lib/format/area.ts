/**
 * Area names for display: "ABIA CENTRAL (ABIA)" -> "Abia Central (Abia)",
 * "KANO MUNICIPAL" -> "Kano Municipal", "OGO-OLUWA/SURULERE" -> "Ogo-Oluwa/Surulere".
 * Stored names never change; this is only how they are shown. Acronyms
 * (FCT, LGA, AMAC), Roman numerals (II, III) and single letters (FOBUR 'A')
 * stay as they are.
 *
 * No "@/" imports: the Node test runner loads this file directly.
 */

const KEEP = new Set(["FCT", "LGA", "LG", "AMAC", "INEC", "PU", "PDP", "APC"]);
const ROMAN = /^(?=[IVXLC]+$)C{0,3}(XC|XL|L?X{0,3})(IX|IV|V?I{0,3})$/;

function word(w: string): string {
  const upper = w.toUpperCase();
  if (KEEP.has(upper) || w.length === 1 || ROMAN.test(upper)) return upper;
  // Letters after an apostrophe inside a word stay lower: "QUA'AN" -> "Qua'an".
  return upper[0] + w.slice(1).toLowerCase();
}

export function areaName(raw: string | null | undefined): string {
  if (!raw) return raw ?? "";
  return raw.replace(/[A-Za-z]+(?:['’][A-Za-z]+)*/g, word);
}
