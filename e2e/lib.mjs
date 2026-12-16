// Shared helpers for the end-to-end walk (local stack only; see stack.sh).
import crypto from "node:crypto";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { chromium } from "playwright-core";

export const BASE = process.env.E2E_BASE ?? "http://127.0.0.1:3031";
if (!/^http:\/\/(127\.0\.0\.1|localhost)[:/]/.test(BASE)) throw new Error("The walk runs on a local stack only.");
export const WORK = process.env.E2E_WORK ?? `${process.env.TEMP ?? "/tmp"}/ballot-e2e`;
export const SHOTS = `${WORK}/shots`;
mkdirSync(SHOTS, { recursive: true });

const CHROME = process.env.CHROME_PATH ??
  ["C:/Program Files/Google/Chrome/Application/chrome.exe", "/usr/bin/google-chrome",
   "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"].find((p) => existsSync(p));

/** A phone-sized or desk-sized browser with its own saved profile (sign-ins persist between runs). */
export async function browser(name, { phone = false, offline = false } = {}) {
  const ctx = await chromium.launchPersistentContext(`${WORK}/profile-${name}`, {
    executablePath: CHROME,
    headless: process.env.HEADED ? false : true,
    viewport: phone ? { width: 390, height: 844 } : { width: 1366, height: 900 },
    deviceScaleFactor: phone ? 2 : 1,
    isMobile: phone,
    hasTouch: phone,
    locale: "en-NG",
    timezoneId: "Africa/Lagos",
    geolocation: { latitude: 9.2, longitude: 9.6, accuracy: 15 },
    // The microphone too: speech is stood in for, but a real prompt must never wait for a click.
    permissions: ["geolocation", "microphone"],
    offline,
  });
  // Every wait has a limit: an action or wait 30 s, a page load 45 s.
  ctx.setDefaultTimeout(30_000);
  ctx.setDefaultNavigationTimeout(45_000);
  const page = ctx.pages()[0] ?? (await ctx.newPage());
  const problems = [];
  // window.confirm / alert: accept, as a person pressing OK would; the words are kept.
  page.on("dialog", (d) => { problems.push(`dialog (${d.type()}): ${d.message().slice(0, 200)}`); void d.accept(); });
  page.on("pageerror", (e) => problems.push(`page error: ${e.message.slice(0, 200)}`));
  page.on("console", (m) => { if (m.type() === "error") problems.push(`console: ${m.text().slice(0, 200)}`); });
  page.on("response", (r) => {
    if (r.url().includes("/api/v1/") && r.status() >= 500) problems.push(`HTTP ${r.status()} ${new URL(r.url()).pathname}`);
  });
  return { ctx, page, problems };
}

/** Hide what must never reach a log: MFA setup keys, phone numbers (last 4 kept), PINs and codes. */
export function mask(s) {
  return String(s)
    .replace(/\b(?:[A-Z2-7]{4}\s){3,}[A-Z2-7]{4}\b/g, "<setup key>")
    .replace(/\b[A-Z2-7]{16,}\b/g, "<setup key>")
    .replace(/(?:\+?234|\b0)[789][01]\d[\s-]?\d{3}[\s-]?(\d{4})\b/g, "…$1")
    .replace(/\b(PIN|code)(\W{1,3})\d{4,8}\b/gi, "$1$2<hidden>");
}
const maskAll = (o) => JSON.parse(mask(JSON.stringify(o)));

/** What a person sees: headings, alerts, buttons, fields and the visible text (trimmed, masked). */
export async function seen(page, opts = {}) {
  return maskAll(await seenRaw(page, opts));
}

/** The same, unmasked: for reading a secret off the screen into accounts.json. Never print it. */
export async function seenRaw(page, { text = 1500 } = {}) {
  // page.evaluate has no timeout of its own: a stuck page must not stop the walk.
  return within(15_000, "reading the screen", page.evaluate((max) => {
    const vis = (el) => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
    const t = (el) => (el.innerText || el.value || el.getAttribute("aria-label") || "").replace(/\s+/g, " ").trim();
    const label = (el) => {
      const id = el.id && document.querySelector(`label[for="${el.id}"]`);
      return (id && t(id)) || el.getAttribute("aria-label") || el.getAttribute("placeholder") || el.name || el.type;
    };
    return {
      url: location.pathname + location.search,
      headings: [...document.querySelectorAll("h1,h2,h3")].filter(vis).map(t).slice(0, 20),
      alerts: [...document.querySelectorAll('[role="alert"],[role="status"]')].filter(vis).map(t).filter(Boolean).slice(0, 10),
      buttons: [...document.querySelectorAll("button,a[href]")].filter(vis).map((b) => t(b).slice(0, 60)).filter(Boolean).slice(0, 60),
      fields: [...document.querySelectorAll("input,select,textarea")].filter((e) => vis(e) || e.type === "file")
        .map((e) => `${e.tagName.toLowerCase()}[${e.type}] ${label(e)}`).slice(0, 40),
      text: document.body.innerText.replace(/\s+/g, " ").trim().slice(0, max),
    };
  }, text));
}

export async function shot(page, name) {
  await page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true, timeout: 20_000 });
}

/** The promise, or an error after ms: nothing in the walk may wait for ever. */
export function within(ms, what, promise) {
  let timer;
  return Promise.race([
    promise,
    new Promise((_, reject) => { timer = setTimeout(() => reject(new Error(`${what}: no answer in ${Math.round(ms / 1000)} s`)), ms); }),
  ]).finally(() => clearTimeout(timer));
}

/** A TOTP code (RFC 6238, SHA-1, 6 digits, 30 s) for a base32 secret. */
export function totp(secret, at = Date.now()) {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  let bits = "";
  for (const ch of secret.replace(/=+$/, "").replace(/\s+/g, "").toUpperCase()) bits += alphabet.indexOf(ch).toString(2).padStart(5, "0");
  const key = Buffer.from(bits.match(/.{8}/g).map((b) => parseInt(b, 2)));
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(at / 1000 / 30)));
  const h = crypto.createHmac("sha1", key).update(counter).digest();
  const o = h[h.length - 1] & 15;
  return String((h.readUInt32BE(o) & 0x7fffffff) % 1_000_000).padStart(6, "0");
}

/** Local accounts the walk creates (passwords, MFA secrets, PINs): kept in the work folder only. */
export function accounts() {
  const f = `${WORK}/accounts.json`;
  return existsSync(f) ? JSON.parse(readFileSync(f, "utf8")) : {};
}
export function saveAccounts(a) {
  writeFileSync(`${WORK}/accounts.json`, JSON.stringify(a, null, 2));
}

/** Findings, appended as the walk goes: [step, ok | FAIL | NOTE, words]. */
export const findings = [];
export function check(step, ok, words) {
  findings.push([step, ok ? "ok" : "FAIL", words]);
  console.log(mask(`${ok ? "ok  " : "FAIL"} ${step}: ${words}`));
}
export function note(step, words) {
  findings.push([step, "NOTE", words]);
  console.log(mask(`NOTE ${step}: ${words}`));
}
/** A check that could not run (e.g. its phase was not run): neither ok nor FAIL. */
export function skip(step, words) {
  findings.push([step, "SKIP", words]);
  console.log(mask(`skip ${step}: ${words}`));
}
export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
