// End-to-end walk of the room and the agent app, in a real browser (Playwright,
// installed Chrome), on the local stack only (e2e/stack.sh). Never staging.
//
//   cd e2e && npm install && PY=<api python> bash stack.sh up --build   (fresh database each time)
//   node walk.mjs                 every phase, in order
//   node walk.mjs setup agent     only these phases (each picks up the saved state)
//
// Phases:
//   setup    super admin signs in (MFA set up on the screen), makes Presidential current,
//            creates a TEST day open now, adds TEST Governorship limited to Plateau,
//            uploads an agent list (2 polling-unit agents + 1 ward agent), confirms it,
//            prints PIN slips for Mikang on the TEST day (polling-unit and ward agents), then gives
//            anyone the slips missed a PIN on the Agents screen (Find agent / Ward agents);
//            then PINs by SMS through the fake eBulkSMS (stack.sh): the balance, a bulk send for
//            Garkawa Central (sent / failed / not sent), and one agent's PIN by SMS, signed in with
//   agent    polling-unit agent on a phone: sign in, polling unit, I have arrived, both taps,
//            photo, OCR, confirm, send, correction, incident with photo, danger,
//            offline then online, app closed and reopened mid-way
//   ward     ward coalition agent: sign in, sheet, photo, send, incident
//   room     the room shows each step: Overview, Agents (arrivals), Results, PU detail,
//            Incidents (danger banner), Review queue
//   staff    admin, coordinator (Mikang) and legal accounts (made by seed_staff.py, not the
//            Staff screen) each sign in, set up MFA and walk every sidebar page, by default and
//            with the TEST election; the coordinator must never see Jos North
//   exec     the super admin adds a TEST Senate to the TEST day and sets "our party"; adds an
//            executive (TEST Governorship, Mikang) on the Staff screen, who signs in (own password,
//            MFA), sees only the candidate view (labelled figures, no names or phones) and a new
//            incident within 15 s; a Senate-district executive (Plateau South) at 390 px sees their
//            race, opens an incident photo and gets 403 for another race; an "everything" executive
//            sees party leadership (TEST labelled) and opens a race from it
//   live     the public live site (spec 8.20): the TEST election cannot be published (no switch, and
//            the API refuses); the super admin publishes the real Presidential 2027 (seed), then a
//            signed-out visitor opens every level (country, zone, state, LGA, ward, unit) on a desk
//            and a phone, with nothing personal on any page; the sign-in page's "See live results";
//            the live host (LIVE_HOSTS in stack.sh) serves only the live site; switched off, the
//            pages say "Not published yet"
//
// Output: a line per check (ok / FAIL / NOTE), screenshots and findings.json in
// $E2E_WORK. Secrets, phone numbers, PINs and codes are masked in every line printed.
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { BASE, WORK, SHOTS, accounts, browser, check, findings, mask, note, saveAccounts, seen, seenRaw, shot, skip, sleep, totp, within } from "./lib.mjs";

const DEBUG = Boolean(process.env.E2E_DEBUG);
const lagos = (d) => new Date(d.getTime() + 3600_000).toISOString(); // Lagos is UTC+1, no DST
const local = (d) => lagos(d).slice(0, 16); // datetime-local value in Lagos time
const DAY_NAME = "TEST Walk Day";
const ELECTION = "TEST Walk Governorship";
const AGENTS = [
  // name, phone, pu_code, type, area_code
  ["TEST Walk Agent One", "07000008101", "31-12-02-001", "polling_unit", ""],
  ["TEST Walk Agent Two", "07000008102", "31-05-01-001", "polling_unit", ""],
  ["TEST Walk Ward Agent", "07000008201", "", "ward", "31-12-02"],
  // Real-looking numbers on SMS_TEST_ALLOWLIST (stack.sh), texted only through the fake
  // eBulkSMS: one that works and one it answers INVALID_RECIPIENT for (ends 8199).
  ["TEST Walk SMS Agent", "08030008103", "31-12-02-002", "polling_unit", ""],
  ["TEST Walk Bad Number", "08030008199", "31-12-02-003", "polling_unit", ""],
];

let current = null; // the page in use, for a screenshot when a phase stops
async function dump(page, label) {
  current = page;
  if (DEBUG) console.log(`--- ${label}`, JSON.stringify(await seen(page, { text: 2500 }), null, 1));
}

async function roomSignIn(name, who) {
  const a = accounts()[who];
  const b = await browser(name);
  const { page } = b;
  await page.goto(`${BASE}/room/overview`);
  await page.waitForLoadState("networkidle");
  if (!page.url().includes("/room/login")) return b;
  await page.getByLabel(/email/i).fill(a.email);
  await page.getByLabel(/^password/i).fill(a.password);
  await page.getByRole("button", { name: /continue/i }).click();
  await page.getByLabel(/6-digit code/i).waitFor();
  await page.getByLabel(/6-digit code/i).fill(totp(a.mfa));
  await page.getByRole("button", { name: /sign in|finish|continue/i }).last().click();
  await page.waitForURL(/\/room(?!\/login)/, { timeout: 20_000 });
  return b;
}

// --- setup ------------------------------------------------------------------------------------------

async function setup() {
  const a = accounts();
  const { ctx, page, problems } = a.super.mfa ? await roomSignIn("super", "super") : await firstSignIn("super");
  current = page;
  // Elections: make Presidential & National Assembly current (as on staging), then a TEST day open now.
  await page.goto(`${BASE}/room/elections`);
  await page.getByRole("button", { name: "New election day" }).waitFor();
  await pickDay(page, /^Presidential/);
  if (await page.getByText("No current election").count()) {
    await page.getByRole("button", { name: "Make current" }).first().click();
    await page.getByText("Current day", { exact: true }).waitFor({ timeout: 15_000 }).catch(() => {});
    await sleep(1500);
    if (await page.getByText("No current election").count()) {
      note("room", "Elections > Make current: the page says Current day but the header keeps saying \"No current election\" until the page is reloaded");
    }
    await page.reload();
    await page.waitForLoadState("networkidle");
    check("setup", !(await page.getByText("No current election").count()), "Presidential & National Assembly made current (after reload)");
  }
  await dump(page, "elections after make current");

  const now = new Date();
  await page.getByRole("button", { name: "New election day" }).click();
  const dlg = page.getByRole("dialog");
  await dlg.getByRole("checkbox").check();
  await dlg.getByLabel("Name", { exact: true }).fill(DAY_NAME);
  await dlg.getByLabel("Date", { exact: true }).fill(lagos(now).slice(0, 10));
  await dlg.getByLabel("Check-in opens").fill(local(new Date(now.getTime() - 10 * 60_000)));
  await dlg.getByLabel(/^Late from/).fill(local(new Date(now.getTime() + 60 * 60_000)));
  await dlg.getByLabel("Results close").fill(local(new Date(now.getTime() + 8 * 3600_000)));
  await dump(page, "new day dialog filled");
  await dlg.getByRole("button", { name: "Create day" }).click();
  await dlg.waitFor({ state: "detached", timeout: 15_000 }).catch(async () => {
    check("setup", false, `new TEST day not created: ${(await seen(page)).alerts.join(" | ")}`);
  });
  await dump(page, "after create day");
  check("setup", (await page.getByText(DAY_NAME).count()) > 0, "TEST day created on the Elections page");

  // Add TEST Governorship limited to Plateau.
  await page.getByRole("button", { name: "Add an election" }).click();
  const add = page.getByRole("dialog");
  await add.getByRole("radio", { name: /Governorship/ }).check();
  await add.getByLabel("Name (optional)").fill(ELECTION);
  await add.getByLabel(/Limit to states|Only these states/).fill("Plateau");
  await add.getByRole("button", { name: "Check what it covers" }).click();
  await add.getByRole("status").waitFor({ timeout: 15_000 }).catch(() => {});
  note("setup", `Add election preview: ${(await add.getByRole("status").allTextContents()).join(" ") || "(none)"}`);
  await add.getByRole("button", { name: "Add election" }).click();
  await add.waitFor({ state: "detached", timeout: 20_000 }).catch(async () => {
    check("setup", false, `election not added: ${(await seen(page)).alerts.join(" | ")}`);
  });
  await dump(page, "after add election");
  await shot(page, "setup-elections");

  // Setup > agent lists: upload, review, confirm.
  const csv = ["name,phone,pu_code,type,area_code", ...AGENTS.map((r) => r.join(","))].join("\n") + "\n";
  writeFileSync(`${WORK}/agents.csv`, csv);
  await page.goto(`${BASE}/room/setup`);
  await page.waitForLoadState("networkidle");
  await dump(page, "setup page");
  await page.getByRole("tab", { name: /agent/i }).first().click().catch(() => {});
  await dump(page, "setup agents tab");
  const daySel = page.getByRole("combobox", { name: "Election day" });
  await daySel.locator("option").first().waitFor({ state: "attached" });
  const dayOpts = await daySel.locator("option").allTextContents();
  check("setup", dayOpts.some((o) => o.includes(DAY_NAME)), `TEST day offered on Agent lists (${dayOpts.length} days)`);
  await daySel.selectOption({ label: dayOpts.find((o) => o.includes(DAY_NAME)) });
  await page.waitForLoadState("networkidle");
  const tick = page.getByRole("checkbox", { name: /Governorship/ });
  // The tick lives in the URL (router.replace), so it shows a moment after the click.
  if (!(await tick.isChecked())) {
    await tick.click();
    await page.waitForURL(/elections=/, { timeout: 10_000 });
  }
  await page.waitForLoadState("networkidle");
  const ids = new URL(page.url()).searchParams;
  writeFileSync(`${WORK}/state.json`, JSON.stringify({ day: DAY_NAME, election: ELECTION, dayId: ids.get("day"), electionId: ids.get("elections") }));
  await dump(page, "agent lists: day and election chosen");
  const area = page.getByRole("combobox", { name: /^State$/ });
  if (await area.count()) {
    await area.locator("option", { hasText: /Plateau/i }).first().waitFor({ state: "attached" });
    const o = (await area.locator("option").allTextContents()).find((x) => /plateau/i.test(x));
    await area.selectOption({ label: o });
  }
  await page.waitForLoadState("networkidle");
  await page.locator('input[type="file"]').last().setInputFiles(`${WORK}/agents.csv`);
  await page.getByRole("button", { name: "Upload and review" }).click();
  await page.getByRole("button", { name: "Confirm and save" }).waitFor({ timeout: 60_000 });
  await page.waitForTimeout(1500);
  await dump(page, "review");
  await shot(page, "setup-agent-list-review");
  const review = (await seen(page, { text: 4000 })).text;
  note("setup", `review: ${review.slice(review.indexOf("Review the list"), review.indexOf("Review the list") + 500)}`);
  await page.getByRole("button", { name: "Confirm and save" }).click();
  await page.getByText(/^Saved\./).waitFor({ timeout: 60_000 }).catch(() => {});
  const saved = (await seen(page, { text: 4000 })).text;
  check("setup", /Saved\./.test(saved), `agent list confirmed: ${(saved.match(/Saved\.[^.]*\./) || ["(no Saved notice)"])[0]}`);
  await shot(page, "setup-agent-list-saved");

  // PIN slips for Mikang (agent one and the ward agent's LGA), read off the slips page.
  await page.getByRole("button", { name: "Print PIN slips" }).click();
  const lgaBox = page.getByRole("combobox", { name: /LGA/ }).or(page.getByLabel(/^LGA/)).first();
  await lgaBox.fill("MIKANG");
  await page.getByRole("option", { name: /MIKANG/i }).first().click().catch(() => {});
  await page.getByRole("button", { name: "Generate PINs" }).click();
  await page.getByRole("button", { name: "Yes, generate PINs" }).click();
  const region = page.getByRole("region", { name: "PIN slips" });
  await region.waitFor({ timeout: 120_000 });
  await page.waitForTimeout(500);
  const header = mask(await region.locator(".pin-slips-toolbar").first().innerText());
  // Each slip: name, phone, PU, "PIN", the PIN (spaced). Read into accounts.json only.
  const slips = await region.locator(".pin-slip").evaluateAll((els) => els.map((el) => {
    const part = (k) => (el.querySelector(`[data-slip="${k}"]`)?.innerText ?? "").trim();
    return { name: part("name"), pu: part("where"), pin: part("pin").replace(/\s+/g, "") };
  }));
  const names = slips.map((s) => s.name);
  check("setup", names.includes("TEST Walk Agent One") && names.includes("TEST Walk Ward Agent"),
    `PIN slips for Mikang on the TEST day list ${slips.length} agent(s) (want Agent One and the ward agent): ${header.replace(/\s+/g, " ")} — ` +
    slips.map((s) => `${s.name} @ ${s.pu}`).join("; "));
  const wardSlip = slips.find((s) => s.name === "TEST Walk Ward Agent");
  check("setup", Boolean(wardSlip && /Ward agent/.test(wardSlip.pu)), `the ward agent's slip names their ward: ${wardSlip?.pu ?? "(no slip)"}`);
  const acc = accounts();
  acc.pins = acc.pins || {};
  for (const s of slips) if (/^\d{4,8}$/.test(s.pin)) acc.pins[s.name] = s.pin;
  saveAccounts(acc);
  note("setup", `PINs read from the slips for: ${Object.keys(acc.pins).join(", ") || "nobody"}`);
  await region.getByRole("button", { name: "Done" }).click();
  await page.waitForTimeout(500);

  // Anyone the slips missed: one PIN at a time, as an admin would (Agents > find > Generate PIN).
  const st = state();
  for (const [name, , pu, type] of AGENTS) {
    if (acc.pins[name]) continue;
    if (type === "polling_unit") {
      await page.goto(`${BASE}/room/agents?election=${st.electionId}`);
      await page.waitForLoadState("networkidle");
      await page.getByRole("textbox", { name: "Find agent" }).fill(name);
      await page.getByRole("button", { name: "Search" }).click();
      await page.getByText(/agents? match/).waitFor({ timeout: 15_000 }).catch(() => {});
      await dump(page, `find ${name}`);
      const found = (await seen(page, { text: 3000 })).text;
      check("setup", found.includes(pu), `Agents > Find agent (TEST election) finds ${name} at ${pu}`);
      await page.getByRole("button", { name: "Generate PIN" }).first().click();
    } else {
      await page.goto(`${BASE}/room/agents?type=ward&day=${st.dayId}`);
      await page.waitForLoadState("networkidle");
      await page.waitForTimeout(1000);
      await dump(page, "ward agents list");
      const listed = (await seen(page, { text: 3000 })).text;
      check("setup", listed.includes(name), `Agents > Ward agents (TEST day) lists ${name}`);
      await page.getByRole("button", { name: /Issue PIN|New PIN/ }).first().click();
    }
    const dlg = page.getByRole("dialog");
    await dlg.getByRole("button", { name: "Generate PIN" }).click();
    const pinEl = dlg.locator('p[aria-label^="PIN "]');
    await pinEl.waitFor({ timeout: 15_000 });
    const pin = (await pinEl.innerText()).replace(/\s+/g, "");
    if (/^\d{4,8}$/.test(pin)) acc.pins[name] = pin;
    await dlg.getByRole("button", { name: "Done" }).click();
    check("setup", Boolean(acc.pins[name]), `single PIN issued on the Agents screen for ${name}`);
  }
  saveAccounts(acc);
  await smsWalk(page, acc);
  console.log(problems.map(mask));
  await within(20_000, "closing the browser", ctx.close()).catch(() => {});
}

/** The PINs the fake eBulkSMS received (stack.sh), newest last: { msgid, last4, status, text }. */
function smsOutbox() {
  try {
    return readFileSync(`${WORK}/sms-outbox.jsonl`, "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l));
  } catch {
    return [];
  }
}

const smsPin = (m) => ((m?.text ?? "").match(/PIN is (\d{6})\./) || [])[1] ?? null;

async function agentLoginStatus(phone, pin) {
  const r = await fetch(`${BASE}/api/v1/auth/agent/login`, {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ phone, pin }),
  });
  return r.status;
}

/** PINs by SMS, through the fake eBulkSMS: balance, a bulk send, one agent's PIN. */
async function smsWalk(page, acc) {
  const P = "setup";
  const APPROVED = /^Kefiano: Your agent PIN is \d{6}\. Do not share it with anyone\. Use it to sign in to the Situation Room app\.$/;
  const st = state();
  await page.goto(`${BASE}/room/setup`);
  await page.waitForLoadState("networkidle");
  await page.getByRole("tab", { name: /agent/i }).first().click().catch(() => {});
  await pickDay(page, new RegExp(DAY_NAME));
  await page.getByText("PINs by SMS").first().waitFor({ timeout: 15_000 }).catch(() => {});
  await page.waitForTimeout(1500);
  const summary = (await seen(page, { text: 6000 })).text;
  const line = (summary.match(/PINs by SMS[^\n]{0,160}/) || ["(no SMS line)"])[0];
  check(P, /Ready \(eBulkSMS\)/.test(summary) && /1,234\.5 units left/.test(summary), `Setup shows SMS ready and the balance to the super admin: ${line}`);

  // Bulk: Garkawa Central, every agent (not only those without a PIN), by SMS.
  await page.getByRole("button", { name: "Print PIN slips" }).click();
  const lgaBox = page.getByRole("combobox", { name: /LGA/ }).or(page.getByLabel(/^LGA/)).first();
  await lgaBox.fill("MIKANG");
  await page.getByRole("option", { name: /MIKANG/i }).first().click().catch(() => {});
  const wardSel = page.getByRole("combobox", { name: "Ward" });
  await wardSel.locator("option", { hasText: /Garkawa Central/i }).first().waitFor({ state: "attached", timeout: 15_000 });
  const wardOpt = (await wardSel.locator("option").allTextContents()).find((o) => /Garkawa Central/i.test(o));
  await wardSel.selectOption({ label: wardOpt });
  const only = page.getByRole("checkbox", { name: "Only agents without a PIN" });
  if (await only.isChecked()) await only.click();
  await page.getByRole("radio", { name: /Send by SMS/ }).check();
  const before = smsOutbox().length;
  await page.getByRole("button", { name: "Send PINs by SMS" }).click();
  await page.getByRole("button", { name: "Yes, send by SMS" }).click();
  const region = page.getByRole("region", { name: "PINs by SMS" });
  await region.waitFor({ timeout: 60_000 });
  let text = "";
  for (let i = 0; i < 40; i++) {
    text = (await region.innerText().catch(() => "")) || "";
    if (/TEST Walk SMS Agent[\s\S]*?(Sent|Delivered)/.test(text) && /TEST Walk Bad Number[\s\S]*?Failed/.test(text)) break;
    await sleep(1500);
  }
  await shot(page, "setup-sms-batch");
  const flat = mask(text).replace(/\s+/g, " ");
  check(P, /TEST Walk SMS Agent.*?(Sent|Delivered)/.test(flat), `bulk SMS: the SMS agent's message sent (${(flat.match(/TEST Walk SMS Agent.{0,120}/) || ["(not listed)"])[0]})`);
  check(P, /TEST Walk Bad Number.*?Failed.*?not valid for SMS/.test(flat) && /Resend \(new PIN\)/.test(flat),
    `bulk SMS: INVALID_RECIPIENT shown as Failed with its reason and a Resend button (${(flat.match(/TEST Walk Bad Number.{0,160}/) || ["(not listed)"])[0]})`);
  check(P, /Not sent \(\d+\)/.test(flat) && /never receive SMS/.test(flat), `bulk SMS: synthetic test numbers not sent, with the reason (${(flat.match(/Not sent \(\d+\).{0,120}/) || ["(none)"])[0]})`);
  const sent = smsOutbox().slice(before);
  check(P, sent.length === 2 && sent.every((m) => APPROVED.test(m.text) && m.dnd === "1" && m.flash === "0"),
    `the fake eBulkSMS got ${sent.length} message(s) (want 2: the SMS agent and the bad number), each the approved text, DND 1, flash 0`);
  const bulkPin = smsPin(sent.find((m) => m.last4 === "8103" && m.status === "SUCCESS"));
  check(P, Boolean(bulkPin) && (await agentLoginStatus("08030008103", bulkPin)) === 200, "the SMS agent signs in with the PIN from the SMS");
  await region.getByRole("button", { name: "Done" }).click();

  // One agent: Agents > find > Generate PIN > Send by SMS; the dialog follows the message.
  await page.goto(`${BASE}/room/agents?election=${st.electionId}`);
  await page.waitForLoadState("networkidle");
  await page.getByRole("textbox", { name: "Find agent" }).fill("TEST Walk SMS Agent");
  await page.getByRole("button", { name: "Search" }).click();
  await page.getByText(/agents? match/).waitFor({ timeout: 15_000 }).catch(() => {});
  await page.getByRole("button", { name: "Generate PIN" }).first().click();
  const dlg = page.getByRole("dialog");
  await dlg.getByRole("radio", { name: /Send by SMS/ }).check();
  const n = smsOutbox().length;
  await dlg.getByRole("button", { name: "Send PIN by SMS" }).click();
  await dlg.getByText(/^(Sent|Delivered)$/).first().waitFor({ timeout: 45_000 }).catch(() => {});
  const dtext = mask(await dlg.innerText()).replace(/\s+/g, " ");
  check(P, /PIN sent by SMS/.test(dtext) && /(Sent|Delivered)/.test(dtext) && !/\b\d{6}\b/.test(await dlg.innerText()),
    `single PIN by SMS: the dialog shows the status and never the PIN (${dtext.slice(0, 160)})`);
  await shot(page, "setup-sms-single");
  await dlg.getByRole("button", { name: "Done" }).click();
  const single = smsOutbox().slice(n).find((m) => m.last4 === "8103");
  const newPin = smsPin(single);
  check(P, Boolean(newPin) && newPin !== bulkPin && (await agentLoginStatus("08030008103", newPin)) === 200,
    "the new PIN by SMS works");
  check(P, (await agentLoginStatus("08030008103", bulkPin)) !== 200, "the earlier PIN no longer works");
  if (newPin) acc.pins["TEST Walk SMS Agent"] = newPin;
  saveAccounts(acc);
}

async function pickDay(page, re) {
  const sel = page.getByRole("combobox", { name: "Election day" }).first();
  await sel.locator("option").first().waitFor({ state: "attached", timeout: 20_000 });
  let opts = [];
  for (let i = 0; i < 20 && !opts.some((o) => re.test(o)); i++) {
    opts = await sel.locator("option").allTextContents();
    if (!opts.some((o) => re.test(o))) await sleep(500);
  }
  const want = opts.find((o) => re.test(o));
  if (!want) throw new Error(`no election day like ${re} in ${opts.join(" | ")}`);
  await sel.selectOption({ label: want });
  await page.waitForLoadState("networkidle");
}

async function confirmIfAsked(page) {
  const dlg = page.getByRole("dialog");
  if (await dlg.count()) {
    await dlg.getByRole("button").filter({ hasText: /make current|confirm|yes|continue/i }).last().click();
    await dlg.waitFor({ state: "detached" }).catch(() => {});
  }
  await page.waitForLoadState("networkidle");
}

async function firstSignIn(who) {
  const a = accounts();
  const b = await browser(who);
  const { page } = b;
  await page.goto(`${BASE}/room/login`);
  await page.getByLabel(/email/i).fill(a[who].email);
  await page.getByLabel(/^password/i).fill(a[who].password);
  await page.getByRole("button", { name: /continue/i }).click();
  await page.getByText(/type a setup key/i).click();
  const raw = (await seenRaw(page)).text;
  a[who].mfa = (raw.match(/\b(?:[A-Z2-7]{4}\s){3,}[A-Z2-7]{1,4}\b/) || [])[0]?.replace(/\s+/g, "");
  saveAccounts(a);
  await page.getByLabel(/6-digit code/i).fill(totp(a[who].mfa));
  await page.getByRole("button", { name: /finish and sign in/i }).click();
  await page.waitForURL(/\/room(?!\/login)/);
  return b;
}

/** Written by the ward phase when its incident was sent (the room checks it). */
const WARD_INCIDENT = `${WORK}/ward-incident.json`;

function state() {
  return JSON.parse(readFileSync(`${WORK}/state.json`, "utf8"));
}

/** One step: errors are recorded as a FAIL and the phase goes on. */
const STEP_MS = 240_000; // no step may take longer than 4 minutes

async function step(phase, label, page, fn) {
  try {
    await within(STEP_MS, label, fn());
  } catch (e) {
    check(phase, false, `${label}: stopped: ${String(e.message).split("\n")[0]}`);
    await shot(page, `${phase}-${label.replace(/\W+/g, "-")}-stopped`).catch(() => {});
    const s = await seen(page, { text: 900 }).catch(() => null);
    if (s) note(phase, `${label}: screen was ${s.url} · ${s.headings.join(" / ")} · ${s.alerts.join(" | ")} · ${s.text.slice(0, 500)}`);
  }
}

const visible = async (page) => (await seen(page, { text: 4000 })).text;

async function agentSignIn(name, profile = name) {
  const a = accounts();
  const row = AGENTS.find((r) => r[0] === name);
  const b = await browser(profile, { phone: true });
  const { page } = b;
  await page.goto(`${BASE}/agent`);
  await page.waitForLoadState("networkidle");
  if (page.url().includes("/agent/login")) {
    await page.getByLabel("Phone number").fill(row[1]);
    await page.getByLabel(/^PIN/).fill(a.pins?.[name] ?? "000000");
    await page.getByRole("button", { name: "Sign in" }).click();
    await page.waitForURL((u) => !u.pathname.startsWith("/agent/login"), { timeout: 20_000 });
  }
  await page.waitForLoadState("networkidle");
  return b;
}

/** Take the photo with the phone's camera (the file chooser), as a fresh camera file. */
async function takePhoto(page, buttonName = /Take photo|Take the photo|Add a photo|photo/i) {
  const button = page.getByRole("button", { name: buttonName }).first();
  await button.waitFor({ timeout: 15_000 });
  // The camera button is off until the form is ready; the screen says why (audit B7).
  const started = Date.now();
  let reason = "";
  while (!(await button.isEnabled()) && Date.now() - started < 60_000) {
    reason = (await page.getByRole("status").allInnerTexts()).join(" | ") || reason;
    await sleep(500);
  }
  if (Date.now() - started > 2_000) note("photo", `camera button was off for ${Math.round((Date.now() - started) / 1000)} s: ${reason || "no reason shown"}`);
  const chooser = page.waitForEvent("filechooser", { timeout: 15_000 });
  await button.click();
  const fc = await chooser;
  await fc.setFiles({ name: `IMG_${Date.now()}.jpg`, mimeType: "image/jpeg", buffer: readFileSync(`${WORK}/sheet.jpg`) });
}

/** After the photo: "Continue: enter the figures" (the photo screen waits for it). */
/** The "Is this the right sheet?" warning on the confirm screen (spec 8.23): its text, or null if none came. */
async function wrongSheet(page, ms = 12_000) {
  const dlg = page.getByRole("alertdialog");
  if (!(await dlg.waitFor({ timeout: ms }).then(() => true, () => false))) return null;
  return (await dlg.innerText()).replace(/\s+/g, " ").trim();
}

async function continueToFigures(page) {
  const go = page.getByRole("link", { name: /Continue: enter the figures/ }).or(page.getByRole("button", { name: /Continue: enter the figures/ }));
  await go.first().waitFor({ timeout: 30_000 });
  await go.first().click();
  await page.waitForURL(/confirm/, { timeout: 20_000 });
}

async function agent() {
  const P = "agent";
  const st = state();
  const [name, , pu] = AGENTS[0];
  let { ctx, page, problems } = await agentSignIn(name, "agent-one");
  let ocrFirst = "";
  current = page;

  await step(P, "sign in and home", page, async () => {
    // Home loads the polling unit after sign-in: wait up to 10 s for it.
    await page.getByText(pu).first().waitFor({ timeout: 10_000 }).catch(() => {});
    await dump(page, "agent home");
    await shot(page, "agent-01-home");
    const t = await visible(page);
    check(P, t.includes(pu), `home shows the polling unit ${pu}`);
    check(P, /Governorship/i.test(t), `home names the TEST election (${(t.match(/[^.]{0,40}Governorship[^.]{0,40}/i) || [""])[0]})`);
    check(P, !/No polling unit yet|not been given a polling unit/i.test(t), "home does not say 'no polling unit'");
    if (!/TEST|test/.test(t)) note(P, "home does not tell the agent this is a TEST day");
    if (/official/i.test(t) && !/not (an )?official|Neither is an official/i.test(t)) check(P, false, "agent home uses the word 'official'");
  });

  await step(P, "I have arrived", page, async () => {
    await page.getByRole("button", { name: "I have arrived" }).click();
    await page.getByRole("button", { name: "Accreditation started" }).waitFor({ timeout: 20_000 });
    await page.waitForTimeout(1500);
    await dump(page, "after arrived");
    await shot(page, "agent-02-arrived");
    const t = await visible(page);
    check(P, !/Try check-in again/.test(t), `check-in accepted (${(t.match(/(Checked in|Arrived|Sent|Saved on phone)[^.]{0,60}/) || ["no confirmation text"])[0]})`);
  });

  await step(P, "accreditation and voting taps", page, async () => {
    for (const label of ["Accreditation started", "Voting started"]) {
      await page.getByRole("button", { name: label }).click();
      await page.waitForTimeout(1500);
    }
    await dump(page, "after taps");
    await shot(page, "agent-03-taps");
    const t = await visible(page);
    check(P, /Accreditation started\s+(Received|Saved on (the )?phone|Sent)/.test(t) && /Voting started\s+(Received|Saved on (the )?phone|Sent)/.test(t), "both taps show their time");
  });

  await step(P, "photo of the sheet", page, async () => {
    await page.getByRole("link", { name: /form|result|sheet|Next form|Start/i }).first().click();
    await page.waitForLoadState("networkidle");
    await dump(page, "forms");
    await shot(page, "agent-04-forms");
    // The form's name arrives with today's forms: wait up to 10 s for it.
    await page.getByText(/Governorship/i).first().waitFor({ timeout: 10_000 }).catch(() => {});
    const t = await visible(page);
    check(P, /Governorship/i.test(t), "Today's forms lists the TEST Governorship form");
    if (!page.url().includes("/capture")) {
      await page.getByRole("link", { name: /Next form|Start|Governorship/ }).first().click();
      await page.waitForLoadState("networkidle");
    }
    await dump(page, "capture");
    await takePhoto(page, /Take photo of the sheet/);
    await continueToFigures(page);
    await page.waitForURL(/confirm/, { timeout: 30_000 }).catch(() => {});
    await page.waitForTimeout(1500);
    await dump(page, "after photo");
    await shot(page, "agent-05-after-photo");
    check(P, page.url().includes("confirm") || /Photo saved/i.test(await visible(page)), "photo saved and the confirm screen opens");
  });

  await step(P, "confirm screen photo: rotation where it can be zoomed", page, async () => {
    // Rotation sits beside zoom. Today the confirm screen shows a small preview with no zoom;
    // if a zoomable viewer is added there, it must carry the rotate buttons too.
    const preview = page.getByRole("img", { name: /Photo of the .* result sheet/ });
    check(P, (await preview.count()) > 0, "confirm screen shows the small preview of the photo just taken");
    const zoom = await page.getByRole("button", { name: /^Zoom (in|out)$/ }).count();
    const rotate = await page.getByRole("button", { name: /^Rotate (left|right) 90 degrees$/ }).count();
    if (zoom === 0) note(P, "confirm screen: the photo preview has no zoom, so no rotation either (as specified: rotation goes with zoom)");
    else {
      check(P, rotate === 2, `confirm screen: zoomable photo has Rotate left and Rotate right (${rotate} found)`);
      const r = await page.getByRole("button", { name: "Rotate right 90 degrees" }).boundingBox();
      check(P, Boolean(r) && r.height >= 44 && r.width >= 44, "confirm screen: rotate buttons are at least 44 px");
      await page.getByRole("button", { name: "Rotate right 90 degrees" }).click();
      check(P, (await page.locator("figure img").first().getAttribute("data-angle")) === "90", "confirm screen: Rotate right turns the photo");
      await page.getByRole("button", { name: "Reset angle and zoom" }).click();
    }
  });

  await step(P, "OCR reading", page, async () => {
    // The fake OCR answers within a few seconds once the worker has checked the photo.
    let t = "";
    for (let i = 0; i < 40; i++) {
      t = await visible(page);
      const filled = await page.locator('input[inputmode="numeric"]').evaluateAll((els) => els.filter((e) => e.value !== "").length);
      if (filled >= 5) break;
      await sleep(1500);
    }
    await dump(page, "confirm with OCR");
    await shot(page, "agent-06-confirm-ocr");
    const filled = await page.locator('input[inputmode="numeric"]').evaluateAll((els) => els.filter((e) => e.value !== "").length);
    const total = await page.locator('input[inputmode="numeric"]').count();
    check(P, filled >= 5, `OCR filled ${filled} of ${total} figure boxes`);
    note(P, `confirm screen says: ${t.slice(0, 600)}`);
  });

  await step(P, "app closed and reopened mid-way (draft kept)", page, async () => {
    const boxes = page.locator('input[inputmode="numeric"]');
    const first = boxes.first();
    ocrFirst = await first.inputValue();
    await first.fill("");
    await first.fill("123");
    await page.waitForTimeout(1200);
    const url = page.url();
    await within(20_000, "closing the browser", ctx.close()).catch(() => {});
    ({ ctx, page, problems } = await agentSignIn(name, "agent-one"));
    current = page;
    await page.goto(url);
    await page.waitForLoadState("networkidle");
    await page.waitForTimeout(2000);
    await dump(page, "confirm after reopen");
    const v = await page.locator('input[inputmode="numeric"]').first().inputValue().catch(() => "");
    check(P, v === "123", `after closing and reopening, the typed figure is kept (box 1 = "${v}")`);
  });

  await step(P, "confirm and send", page, async () => {
    // Box 1 back to what OCR read; any empty box 0.
    const boxes = page.locator('input[inputmode="numeric"]');
    const n = await boxes.count();
    for (let i = 0; i < n; i++) {
      const b = boxes.nth(i);
      if ((await b.isVisible()) && (await b.isEditable()) && (await b.inputValue()) === "") await b.fill("0");
    }
    await boxes.first().fill("");
    await boxes.first().fill(ocrFirst || "0");
    const sn = page.getByLabel("S/N printed on the sheet");
    if ((await sn.count()) && !(await sn.inputValue())) await sn.fill("0012345");
    await page.getByRole("button", { name: /Confirm and send/ }).click();
    // The fake reading names PRESIDENTIAL on the Governorship walk: warned before Send (spec 8.23).
    const warned = await wrongSheet(page);
    await shot(page, "agent-07a-wrong-sheet");
    check(P, Boolean(warned) && /looks like a PRESIDENTIAL result sheet/.test(warned) && /sending the GOVERNORSHIP result for \d+-/.test(warned),
      `wrong sheet: warned before Send (${(warned ?? "no warning").slice(0, 160)})`);
    check(P, (await page.getByRole("link", { name: "Retake photo" }).count()) === 1, "wrong sheet: Retake photo is offered");
    await page.getByRole("button", { name: "This is the right sheet, send it" }).click({ timeout: 10_000 });
    await page.waitForURL(/sent|forms/, { timeout: 30_000 }).catch(() => {});
    await page.waitForTimeout(3000);
    await dump(page, "after send");
    await shot(page, "agent-07-sent");
    const t = await visible(page);
    check(P, /Sent|sent to the situation room|Received/i.test(t), `send: ${(t.match(/[^.]{0,60}(Sent|Saved on (the )?phone|Received)[^.]{0,80}/i) || ["(no sent text)"])[0]}`);
  });

  await step(P, "correction", page, async () => {
    await page.getByRole("link", { name: "Send a correction" }).click();
    await page.waitForLoadState("networkidle");
    await takePhoto(page, /Take photo of the sheet/);
    await continueToFigures(page);
    await page.waitForURL(/confirm/, { timeout: 30_000 });
    for (let i = 0; i < 30; i++) {
      const filled = await page.locator('input[inputmode="numeric"]').evaluateAll((els) => els.filter((e) => e.value !== "").length);
      if (filled >= 5) break;
      await sleep(1500);
    }
    await page.waitForTimeout(1000);
    await dump(page, "correction confirm");
    const reason = page.getByRole("textbox", { name: /why|reason/i });
    if (await reason.count()) await reason.fill("Walk test: correcting the figures");
    else note(P, "correction: no reason box found on the confirm screen");
    const boxes = page.locator('input[inputmode="numeric"]');
    const n = await boxes.count();
    for (let i = 0; i < n; i++) {
      const b = boxes.nth(i);
      if ((await b.isVisible()) && (await b.isEditable()) && (await b.inputValue()) === "") await b.fill("0");
    }
    await page.getByRole("button", { name: /Send .* correction/ }).click();
    // Warned again: this time Retake photo, then send the new photo anyway (spec 8.23).
    const first = await wrongSheet(page);
    check(P, Boolean(first), `correction: wrong sheet warned (${(first ?? "no warning").slice(0, 80)})`);
    if (first) {
      await page.getByRole("link", { name: "Retake photo" }).click({ timeout: 10_000 });
      await page.waitForURL(/capture/, { timeout: 30_000 });
      const fresh = await page.getByRole("button", { name: "Take photo of the sheet" }).waitFor({ timeout: 15_000 }).then(() => true, () => false);
      check(P, fresh && (await page.getByRole("link", { name: /Continue: enter the figures/ }).count()) === 0,
        "correction: Retake photo opens a fresh camera step (the wrong photo is not offered to continue with)");
      await takePhoto(page, /Take photo of the sheet/);
      await continueToFigures(page);
      await page.waitForURL(/confirm/, { timeout: 30_000 });
      await page.waitForTimeout(20_000); // the new photo is uploaded and read
      for (let i = 0; i < n; i++) {
        const b = boxes.nth(i);
        if ((await b.isVisible()) && (await b.isEditable()) && (await b.inputValue()) === "") await b.fill("0");
      }
      if (await reason.count() && !(await reason.inputValue())) await reason.fill("Walk test: correcting the figures");
      await page.getByRole("button", { name: /Send .* correction/ }).click();
      const again = await wrongSheet(page, 20_000);
      check(P, Boolean(again), "correction: the retaken photo is warned about too (same fake reading)");
      if (again) await page.getByRole("button", { name: "This is the right sheet, send it" }).click({ timeout: 10_000 });
    }
    await page.waitForURL(/sent|forms/, { timeout: 30_000 }).catch(() => {});
    await page.waitForTimeout(4000);
    await shot(page, "agent-08-correction-sent");
    const t = await visible(page);
    check(P, /Received|Sent/i.test(t), `correction: ${(t.match(/[^.]{0,60}(Received|Sent|Saved on (the )?phone|did not accept)[^.]{0,100}/i) || ["(no status text)"])[0]}`);
  });

  await step(P, "incident with photo, sent while offline, then online", page, async () => {
    await page.goto(`${BASE}/agent/incident`);
    await page.waitForLoadState("networkidle");
    await ctx.setOffline(true);
    await page.getByRole("button", { name: "Vote buying" }).click();
    await page.getByRole("button", { name: /Serious/ }).click();
    await page.getByLabel("Describe it briefly").fill("Walk incident: money seen near the queue");
    await takePhoto(page, /Add photo/);
    await page.waitForTimeout(1500);
    await page.getByRole("button", { name: "Send incident report" }).click();
    await page.waitForTimeout(2500);
    await shot(page, "agent-09-incident-offline");
    const off = await visible(page);
    check(P, /Saved on (the )?phone|Waiting to send|will be sent|sends by itself/i.test(off), `incident while offline: ${(off.match(/[^.]{0,60}(Saved on|Waiting to send|will be sent|sends by itself)[^.]{0,80}/i) || [off.slice(0, 160)])[0]}`);
    await ctx.setOffline(false);
    let on = "";
    for (let i = 0; i < 40; i++) {
      on = await visible(page);
      if (/\bSent\b|received/i.test(on) && !/Waiting to send/i.test(on)) break;
      await sleep(1500);
    }
    await shot(page, "agent-10-incident-online");
    check(P, /\bSent\b|received/i.test(on) && !/Waiting to send/i.test(on), `incident after back online: ${(on.match(/[^.]{0,60}(Sent|received|Waiting to send)[^.]{0,80}/i) || [on.slice(0, 160)])[0]}`);
  });

  await step(P, "danger alert", page, async () => {
    await page.goto(`${BASE}/agent/danger`);
    await page.waitForLoadState("networkidle");
    await page.waitForTimeout(1500);
    const hold = page.locator('button[aria-describedby="hold-how"]');
    await hold.focus();
    await page.keyboard.down(" ");
    await page.waitForTimeout(2600);
    await page.keyboard.up(" ");
    await page.getByRole("button", { name: "Yes, send the alert" }).click();
    let t = "";
    for (let i = 0; i < 20; i++) {
      t = await visible(page);
      if (/has your alert/i.test(t)) break;
      await sleep(1000);
    }
    await shot(page, "agent-11-danger");
    check(P, /has your alert/i.test(t), `danger: ${(t.match(/[^.]{0,20}(has your alert|will be sent as soon)[^.]{0,40}/i) || [t.slice(0, 120)])[0]}`);
  });

  await step(P, "home after everything", page, async () => {
    await page.goto(`${BASE}/agent`);
    await page.waitForLoadState("networkidle");
    await page.waitForTimeout(1500);
    await shot(page, "agent-12-home-end");
    note(P, `home at the end: ${(await visible(page)).slice(0, 600)}`);
  });

  console.log([...new Set(problems)].map(mask));
  await within(20_000, "closing the browser", ctx.close()).catch(() => {});
}

async function ward() {
  const P = "ward";
  const [name] = AGENTS[2];
  const { ctx, page, problems } = await agentSignIn(name, "ward-agent");
  current = page;
  await step(P, "home", page, async () => {
    await shot(page, "ward-01-home");
    const t = await visible(page);
    note(P, `home: ${t.slice(0, 500)}`);
    check(P, /31-12-02|GARKAWA CENTRAL/i.test(t), "home names the ward (31-12-02, Garkawa Central)");
  });
  await step(P, "I have arrived (if offered)", page, async () => {
    const b = page.getByRole("button", { name: "I have arrived" });
    if (await b.count()) {
      await b.click();
      await page.waitForTimeout(3000);
      note(P, `after arrived: ${(await visible(page)).slice(0, 300)}`);
    } else note(P, "no check-in for a ward agent");
  });
  await step(P, "ward sheet photo and send", page, async () => {
    await page.getByRole("link", { name: /form|sheet|Next form|Start|Governorship/i }).first().click();
    await page.waitForLoadState("networkidle");
    if (!page.url().includes("/capture")) {
      await page.getByRole("link", { name: /Next form|Start|Governorship/ }).first().click();
      await page.waitForLoadState("networkidle");
    }
    await shot(page, "ward-02-capture");
    await takePhoto(page, /Take photo of the sheet/);
    await continueToFigures(page);
    await page.waitForURL(/confirm/, { timeout: 30_000 });
    for (let i = 0; i < 30; i++) {
      const filled = await page.locator('input[inputmode="numeric"]').evaluateAll((els) => els.filter((e) => e.value !== "").length);
      if (filled >= 3) break;
      await sleep(1500);
    }
    await shot(page, "ward-03-confirm");
    note(P, `ward confirm: ${(await visible(page)).slice(0, 600)}`);
    const boxes = page.locator('input[inputmode="numeric"]');
    const n = await boxes.count();
    for (let i = 0; i < n; i++) {
      const b = boxes.nth(i);
      if ((await b.isVisible()) && (await b.isEditable()) && (await b.inputValue()) === "") await b.fill("0");
    }
    await page.getByRole("button", { name: /Confirm and send/ }).click();
    check(P, (await wrongSheet(page, 3_000)) === null, "ward sheet: no wrong-sheet warning (collation sheets are not checked this way)");
    await page.waitForURL(/sent|forms/, { timeout: 30_000 }).catch(() => {});
    await page.waitForTimeout(4000);
    await shot(page, "ward-04-sent");
    const t = await visible(page);
    check(P, /Received|Sent/i.test(t), `ward sheet: ${(t.match(/[^.]{0,60}(Received|Sent|Saved on (the )?phone|did not accept)[^.]{0,100}/i) || [t.slice(0, 200)])[0]}`);
  });
  await step(P, "ward incident", page, async () => {
    await page.goto(`${BASE}/agent/incident`);
    await page.waitForLoadState("networkidle");
    await page.getByRole("button", { name: "Agents blocked" }).click();
    await page.getByRole("button", { name: /Low/ }).click();
    await page.getByLabel("Describe it briefly").fill("Walk incident: ward collation centre door shut");
    await page.getByRole("button", { name: "Send incident report" }).click();
    await page.waitForTimeout(4000);
    await shot(page, "ward-05-incident");
    const t = await visible(page);
    const sent = /\bSent\b|received/i.test(t);
    check(P, sent, `ward incident: ${(t.match(/[^.]{0,60}(Sent|received|Waiting|Saved)[^.]{0,80}/i) || [t.slice(0, 200)])[0]}`);
    if (sent) writeFileSync(WARD_INCIDENT, JSON.stringify({ at: new Date().toISOString() }));
  });
  console.log([...new Set(problems)].map(mask));
  await within(20_000, "closing the browser", ctx.close()).catch(() => {});
}

// --- Room ------------------------------------------------------------------------------------

/** "official" not in a "not official" sentence. */
const saysOfficial = (t) => t.split(/(?<=[.!?])\s+/).some((s) => /\bofficial\b/i.test(s) && !/\bnot\b|\bnever\b|\bneither\b|\bnone is\b|\bno\b/i.test(s));

/** Visit every page in the sidebar, by default and with the TEST election chosen; note what each shows. */
async function tour(P, page, problems, { outOfScope = null } = {}) {
  const st = state();
  await page.goto(`${BASE}/room/overview`);
  await page.waitForLoadState("networkidle");
  const nav = await page.locator("nav a[href^='/room/']").evaluateAll((as) =>
    [...new Set(as.map((a) => a.getAttribute("href")))]);
  note(P, `sidebar: ${nav.join(" ")}`);
  for (const href of nav) {
    for (const withTest of [false, true]) {
      const sep = href.includes("?") ? "&" : "?";
      const url = withTest ? `${href}${sep}election=${st.electionId}&day=${st.dayId}` : href;
      const before = problems.length;
      await step(P, `${url}`, page, async () => {
        await page.goto(`${BASE}${url}`);
        await page.waitForLoadState("networkidle");
        await page.waitForTimeout(1200);
        const s = await seen(page, { text: 5000 });
        const label = `${href}${withTest ? " (TEST election)" : ""}`;
        const head = s.headings.slice(0, 3).join(" / ");
        if (saysOfficial(s.text)) check(P, false, `${label}: says "official": ${(s.text.match(/[^.]*\bofficial\b[^.]*/i) || [""])[0].slice(0, 160)}`);
        if (outOfScope && new RegExp(outOfScope, "i").test(s.text)) check(P, false, `${label}: shows ${outOfScope} (outside this account's area)`);
        if (/Not allowed|Admins only|Something went wrong|Could not load|error/i.test(s.alerts.join(" "))) note(P, `${label}: alert: ${s.alerts.join(" | ").slice(0, 200)}`);
        const fresh = problems.slice(before);
        if (fresh.length) note(P, `${label}: ${[...new Set(fresh)].join(" ; ").slice(0, 300)}`);
        if (withTest) {
          const testShown = /TEST Walk|test, not real/i.test(s.text);
          note(P, `${label}: ${head} · TEST election ${testShown ? "shown" : "NOT shown"} · ${s.alerts.join(" | ").slice(0, 160)}`);
        } else {
          note(P, `${label}: ${head} · ${s.alerts.join(" | ").slice(0, 160)}`);
        }
        await shot(page, `${P}${href.replace(/\W+/g, "-")}${withTest ? "-test" : ""}`);
      });
    }
  }
}

/**
 * The photo viewer's rotation on PU detail: buttons, R / Shift+R, Reset, fit at 90°, zoom and
 * pan while turned, nothing sent to the server, the file's bytes unchanged, not kept on reload.
 */
async function rotateWalk(P, page, puCode, electionId) {
  const viewer = page.locator("figure").filter({ has: page.getByRole("button", { name: "Rotate right 90 degrees" }) }).first();
  await viewer.waitFor({ timeout: 20_000 });
  const img = viewer.locator("img");
  await page.waitForFunction((el) => el && el.complete && el.naturalWidth > 0, await img.elementHandle(), { timeout: 20_000 });
  const box = viewer.locator("[data-photo-frame]").locator("..");
  const frame = viewer.locator("[data-photo-frame]");
  const angle = async () => Number(await img.getAttribute("data-angle"));
  const sizes = async () => ({
    box: await box.evaluate((el) => ({ w: el.clientWidth, sw: el.scrollWidth, sh: el.scrollHeight, h: el.clientHeight })),
    frame: await frame.evaluate((el) => ({ w: el.offsetWidth, h: el.offsetHeight })),
    turned: await img.evaluate((el) => { const r = el.getBoundingClientRect(); return { w: r.width, h: r.height }; }),
    nat: await img.evaluate((el) => ({ w: el.naturalWidth, h: el.naturalHeight })),
  });
  const near = (a, b) => Math.abs(a - b) <= 2;
  // The file's own bytes, hashed in the page, before and after turning.
  const digest = () => img.evaluate(async (el) => {
    const buf = await (await fetch(el.src)).arrayBuffer();
    return [...new Uint8Array(await crypto.subtle.digest("SHA-256", buf))].map((b) => b.toString(16).padStart(2, "0")).join("");
  });
  const sent = [];
  const watch = (r) => { if (r.url().includes("/api/v1/") && r.method() !== "GET") sent.push(`${r.method()} ${new URL(r.url()).pathname}`); };
  const before = await digest();
  page.on("request", watch);

  for (const name of ["Rotate left 90 degrees", "Rotate right 90 degrees", "Reset angle and zoom", "Zoom in", "Zoom out"]) {
    const b = viewer.getByRole("button", { name, exact: true });
    const r = await b.boundingBox();
    check(P, Boolean(r) && r.height >= 44 && r.width >= 44, `photo viewer: "${name}" button is labelled and at least 44 px (${r ? `${Math.round(r.width)}×${Math.round(r.height)}` : "not found"})`);
  }
  check(P, await viewer.getByRole("button", { name: "Reset angle and zoom" }).isDisabled(), "Reset is off while the photo is at its original angle and 100%");

  await viewer.getByRole("button", { name: "Rotate right 90 degrees" }).click();
  await page.waitForTimeout(300);
  let s = await sizes();
  const ratio = s.nat.w / s.nat.h;
  check(P, (await angle()) === 90, "Rotate right turns the photo to 90°");
  check(P, near(s.frame.w, s.box.w) && near(s.frame.h, s.box.w * ratio) && near(s.turned.w, s.frame.w) && near(s.turned.h, s.frame.h),
    `at 90° the turned photo fits the viewer's width, uncropped (viewer ${s.box.w} wide; turned photo ${Math.round(s.turned.w)}×${Math.round(s.turned.h)}; frame ${s.frame.w}×${s.frame.h})`);
  check(P, s.box.sw <= s.box.w + 1, `at 90° and 100% nothing spills sideways (scroll width ${s.box.sw}, viewer ${s.box.w})`);
  await shot(page, "room-pu-photo-rotated-90");

  await viewer.getByRole("button", { name: "Zoom in" }).click();
  await page.waitForTimeout(300);
  s = await sizes();
  check(P, near(s.frame.w, s.box.w * 1.5) && (await angle()) === 90, `zoom works on the turned photo (150%: frame ${s.frame.w} for a viewer ${s.box.w} wide)`);
  const panned = await box.evaluate((el) => { const x0 = el.scrollLeft; el.scrollLeft = x0 + 120; return el.scrollLeft !== x0; });
  check(P, panned, "the turned, zoomed photo can be panned (the viewer scrolls)");

  await box.focus();
  await page.keyboard.press("r");
  await page.waitForTimeout(200);
  check(P, (await angle()) === 180, "R turns right (90° → 180°)");
  await page.keyboard.press("Shift+R");
  await page.keyboard.press("Shift+R");
  await page.waitForTimeout(200);
  check(P, (await angle()) === 0, "Shift+R turns left (180° → 90° → 0°)");
  await page.keyboard.press("Shift+R");
  await page.waitForTimeout(200);
  check(P, (await angle()) === 270, "Shift+R from 0° goes to 270°");
  s = await sizes();
  check(P, near(s.turned.w, s.frame.w) && near(s.frame.w, s.box.w * 1.5), "at 270° the photo still fits its frame");

  await viewer.getByRole("button", { name: "Reset angle and zoom" }).click();
  await page.waitForTimeout(300);
  s = await sizes();
  check(P, (await angle()) === 0 && near(s.frame.w, s.box.w) && /100%/.test(await viewer.innerText()), "Reset puts the angle and zoom back (0°, 100%)");

  page.off("request", watch);
  check(P, sent.length === 0, `turning sends nothing to the server${sent.length ? `: ${sent.join(", ")}` : ""}`);
  check(P, (await digest()) === before, "the photo file's bytes (SHA-256) are the same after turning");

  // Dark mode, turned: a screenshot for the eye.
  await viewer.getByRole("button", { name: "Rotate right 90 degrees" }).click();
  const dark = page.getByRole("button", { name: "Switch to dark mode" }).filter({ visible: true });
  if (await dark.count()) {
    await dark.first().click();
    await page.waitForTimeout(400);
    await shot(page, "room-pu-photo-rotated-dark");
    await page.getByRole("button", { name: "Switch to light mode" }).filter({ visible: true }).first().click().catch(() => {});
  }

  // Not kept: the photo opens at its original angle again.
  await page.goto(`${BASE}/room/pu?code=${puCode}&election=${electionId}`);
  await page.waitForLoadState("networkidle");
  await page.locator("figure img").first().waitFor({ timeout: 20_000 });
  check(P, (await page.locator("figure img").first().getAttribute("data-angle")) === "0", "after a reload the photo opens at its original angle");
}

async function room() {
  const P = "room";
  const st = state();
  const { ctx, page, problems } = await roomSignIn("super", "super");
  current = page;
  const [one, two] = AGENTS;

  await step(P, "Agents: arrivals on the TEST day", page, async () => {
    await page.goto(`${BASE}/room/agents?election=${st.electionId}`);
    await page.waitForLoadState("networkidle");
    await page.getByRole("textbox", { name: "Find agent" }).fill(one[0]);
    await page.getByRole("button", { name: "Search" }).click();
    await page.getByText(/agents? match/).waitFor({ timeout: 15_000 }).catch(() => {});
    await page.waitForTimeout(800);
    await shot(page, "room-agents-find");
    const t = await visible(page);
    // Audit B2: "Arrived 07:42" (or "Not arrived"), with the status taps.
    const arrived = t.match(/Arrived \d{2}:\d{2}/);
    check(P, Boolean(arrived), `Agents shows ${one[0]}'s arrival (${arrived ? arrived[0] : (t.match(/(Not arrived|Checked in)[^.]{0,40}/i) || ["no arrival text"])[0]})`);
    check(P, /Accreditation started \d{2}:\d{2}/.test(t) && /Voting started \d{2}:\d{2}/.test(t),
      `Agents shows ${one[0]}'s status taps (${(t.match(/(Accreditation|Voting) started[^.]{0,20}/gi) || ["none"]).join(", ")})`);
  });

  await step(P, "check-in summary", page, async () => {
    const r = await page.evaluate(async (e) => (await fetch(`/api/v1/check-ins/summary?election=${e}`)).json(), st.electionId);
    note(P, `check-ins summary (TEST election): ${JSON.stringify(r).slice(0, 300)}`);
    const d = await page.evaluate(async () => (await fetch(`/api/v1/check-ins/summary`)).json());
    note(P, `check-ins summary with no ?election= (the room's default): ${JSON.stringify(d).slice(0, 200)}`);
  });

  await step(P, "Results and PU detail", page, async () => {
    await page.goto(`${BASE}/room/results?election=${st.electionId}`);
    await page.waitForLoadState("networkidle");
    await page.waitForTimeout(1500);
    await shot(page, "room-results-test");
    const t = await visible(page);
    const tileIn = await page.evaluate(() => [...document.querySelectorAll('ul[aria-label="Summary"] li')].find((x) => x.textContent.includes("Results in"))?.querySelector(".font-mono")?.textContent ?? "");
    check(P, tileIn.trim() === "1", `Results (TEST election) counts the one PU sent (Results in: ${tileIn})`);
    await page.goto(`${BASE}/room/pu?code=${one[2]}&election=${st.electionId}`);
    await page.waitForLoadState("networkidle");
    await page.waitForTimeout(1500);
    await shot(page, "room-pu-detail");
    const p = await visible(page);
    check(P, /Version v?[2-9]|\bv[2-9]\b|Correct/i.test(p), "PU detail shows the correction (version 2 or later)");
    check(P, /agent-reported|Agent-reported/i.test(p), "PU detail says the figures are agent-reported");
    note(P, `PU detail: ${p.slice(0, 700)}`);
  });

  await step(P, "PU detail: rotate the photo (on screen only)", page, async () => rotateWalk(P, page, one[2], st.electionId));

  await step(P, "Review queue: wrong sheet flagged, Sheet not verified filter", page, async () => {
    // The fake OCR (stack.sh) reads a Presidential title and no code boxes on this Governorship result.
    await page.goto(`${BASE}/room/flags?election=${st.electionId}&view=all`);
    await page.waitForLoadState("networkidle");
    await page.waitForTimeout(1500);
    await shot(page, "room-queue-wrong-sheet");
    const t = await visible(page);
    check(P, t.includes("This sheet looks like Presidential but was sent as Governorship."),
      "Review queue shows the wrong-election reason in plain words");
    await page.getByRole("checkbox", { name: "Sheet not verified" }).click(); // navigates; the URL holds the state
    await page.waitForURL(/sheet=1/, { timeout: 15_000 });
    await page.waitForLoadState("networkidle");
    await page.waitForTimeout(1500);
    await shot(page, "room-queue-sheet-not-verified");
    const f = await visible(page);
    check(P, f.includes("The polling unit code on the sheet could not be read.") && f.includes(one[2]),
      `"Sheet not verified" filter lists ${one[2]} with the unreadable-code note`);
    await page.goto(`${BASE}/room/pu?code=${one[2]}&election=${st.electionId}`);
    await page.waitForLoadState("networkidle");
    await page.waitForTimeout(1500);
    // The page is long (photo, figures, findings): look for the lines themselves.
    const flag = await page.getByText("This sheet looks like Presidential but was sent as Governorship.").count();
    const label = await page.getByText("Sheet not verified", { exact: true }).count();
    const unread = await page.getByText("The polling unit code on the sheet could not be read.").count();
    check(P, flag > 0 && label > 0 && unread > 0,
      `PU detail shows the wrong-sheet flag and the Sheet not verified note (flag ${flag}, label ${label}, note ${unread})`);
  });

  await step(P, "Edit in the review queue, approve, publish (spec 8.21)", page, async () => editApprovePublish(P, page, one[2], st.electionId));

  await step(P, "Election tabs keep the area (spec 8.22)", page, async () => sameAreaWalk(P, page, one[2]));
  await step(P, "Wrong uploads (spec 8.23)", page, async () => wrongUploadsWalk(P, page, st.electionId));
  await step(P, "Voice calling (spec 8.22, speech stood in for)", page, async () => voiceWalk(P, ctx, page, one[2], st.electionId));

  await step(P, "Incidents: danger alarm and incident", page, async () => {
    await page.goto(`${BASE}/room/incidents?election=${st.electionId}`);
    await page.waitForLoadState("networkidle");
    await page.waitForTimeout(1500);
    await shot(page, "room-incidents-test");
    const t = await visible(page);
    check(P, /danger/i.test(t), "Incidents (TEST day) shows the danger alert");
    check(P, /Vote buying/.test(t), "Incidents (TEST election) lists the PU incident");
    // The ward incident exists only if the ward phase ran (now or in an earlier run on this stack).
    if (chosen.includes("ward") || existsSync(WARD_INCIDENT)) {
      check(P, /Agents blocked/.test(t), "Incidents (TEST election) lists the ward incident");
    } else {
      skip(P, "Incidents (TEST election) lists the ward incident: skipped: the ward phase did not run");
    }
    await page.goto(`${BASE}/room/incidents`);
    await page.waitForLoadState("networkidle");
    await page.waitForTimeout(1500);
    const d = await visible(page);
    note(P, `Incidents with no day chosen (room default): danger ${/danger/i.test(d) ? "shown" : "NOT shown"}; ${(await seen(page)).headings.join(" / ")}`);
    await shot(page, "room-incidents-default");
    await page.goto(`${BASE}/room/overview`);
    await page.waitForLoadState("networkidle");
    await page.waitForTimeout(1500);
    const o = await visible(page);
    note(P, `Overview (default day): danger banner ${/danger/i.test(o) ? "shown" : "NOT shown"}`);
    await shot(page, "room-overview-default");
  });

  await step(P, "queue line (super admin)", page, async () => queueLineWalk(P, page, true));
  await step(P, "tour", page, async () => tour(P, page, problems));
  console.log([...new Set(problems)].map(mask));
  await within(20_000, "closing the browser", ctx.close()).catch(() => {});
}

/** Results waiting count, approved count and the Waiting for approval line on Results (TEST election). */
async function resultsCounts(page, electionId) {
  await page.goto(`${BASE}/room/results?election=${electionId}`);
  await page.waitForLoadState("networkidle");
  await page.getByText("Waiting for approval").first().waitFor({ timeout: 15_000 });
  return page.evaluate(() => {
    const tile = (label) => {
      const li = [...document.querySelectorAll('ul[aria-label="Summary"] li')].find((x) => x.textContent.includes(label));
      return li ? Number((li.querySelector(".font-mono")?.textContent ?? "").replace(/,/g, "")) : null;
    };
    return { approved: tile("Approved, in the totals"), waiting: tile("Waiting for approval") };
  });
}

/** Spec 8.21: the room edits a flagged result (a new version), approves it, publishes it. */
async function editApprovePublish(P, page, puCode, electionId) {
  // A rerun on the same stack: reopen the result the last run approved, so it waits again.
  await page.goto(`${BASE}/room/overview`);
  const again = await page.evaluate(async ([code, e]) => {
    const d = await (await fetch(`/api/v1/polling-units/${code}?election=${e}`)).json();
    const r = d.elections.find((x) => x.id === e)?.result;
    if (!r || r.status !== "checked") return false;
    const res = await fetch(`/api/v1/results/${r.id}/review`, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action: "reopen", version_id: r.current_version.id, reason: "Walk rerun" }) });
    return res.status;
  }, [puCode, electionId]);
  if (again) note(P, `rerun: reopened the result the last run approved (${again})`);
  const before = await resultsCounts(page, electionId);
  check(P, before.approved === 0 && before.waiting >= 1,
    `Results: an unapproved result is not in the totals (approved ${before.approved}, waiting ${before.waiting})`);
  check(P, /Waiting for approval: \d+ units?/.test(await visible(page)), 'Results says "Waiting for approval: N units" beside the totals');

  await page.goto(`${BASE}/room/flags?election=${electionId}&view=all`);
  await page.waitForLoadState("networkidle");
  await page.getByRole("link", { name: `Edit the figures for ${puCode}` }).click();
  await page.getByRole("heading", { name: "Figures in EC8A order" }).waitFor({ timeout: 15_000 });
  await shot(page, "room-edit-screen");
  const heads = await page.locator("thead th").allTextContents();
  check(P, ["Agent sent", "Read by the system", "Corrected figure"].every((h) => heads.includes(h)),
    "the edit screen shows the agent's figures, the system's reading and editable boxes side by side");
  check(P, (await page.getByText("EC8A photo (original, unchanged)").count()) > 0, "the edit screen shows the photo");
  // Move one vote from the party with the most to another: the sums still hold.
  const names = ["PDP", "APC", "ADC", "LP", "NDC", "All other parties"];
  const boxes = [];
  for (const n of names) {
    const box = page.getByLabel(`${n}, corrected figure`, { exact: true });
    if (await box.count()) boxes.push({ n, box, v: Number(await box.inputValue()) });
  }
  boxes.sort((a, b) => b.v - a.v);
  const pdpBox = boxes.find((b) => b.n === "PDP");
  const target = "PDP";
  const p0 = pdpBox.v;
  if (boxes[0].v > 0 && boxes[0] !== pdpBox) {
    // Move one vote to PDP: the sums still hold.
    await boxes[0].box.fill(String(boxes[0].v - 1));
    await pdpBox.box.fill(String(p0 + 1));
  } else {
    // Nothing to move (the walk's agent sent zeros): one more PDP vote and valid vote; a check may warn.
    const valid = page.getByLabel("Total valid votes, corrected figure", { exact: true });
    await pdpBox.box.fill(String(p0 + 1));
    await valid.fill(String(Number(await valid.inputValue()) + 1));
    const warn = await page.getByRole("region", { name: "Checks" }).or(page.locator('[aria-label="Checks"]')).first().innerText().catch(() => "");
    note(P, `edit screen checks after the change: ${warn.replace(/\s+/g, " ").slice(0, 300)}`);
    check(P, await page.getByRole("button", { name: "Save corrected figures" }).isEnabled(), "a failed check warns and never blocks Save");
  }
  await page.getByRole("button", { name: "Save corrected figures" }).click();
  check(P, /Say why/.test(await visible(page)), "Save without a reason is refused on screen");
  await page.getByLabel("Why are you changing the figures?").fill(`Walk: the sheet shows one more vote for ${target}.`);
  await page.getByRole("button", { name: "Save corrected figures" }).click();
  await page.getByRole("heading", { name: /Saved as version v\d+/ }).waitFor({ timeout: 15_000 });
  await shot(page, "room-edit-saved");
  const saved = await visible(page);
  check(P, /Corrected by situation room · .+ · /.test(saved) && /still needs Approve/.test(saved),
    "saved: labelled Corrected by situation room with who and when, and still needs Approve");

  await page.goto(`${BASE}/room/pu?code=${puCode}&election=${electionId}`);
  await page.waitForLoadState("networkidle");
  await page.getByText(/Corrected by situation room · /).first().waitFor({ timeout: 15_000 });
  const pu = await visible(page);
  const pdpRow = (await page.getByRole("row", { name: new RegExp(`^${target}\\b`) }).first().innerText()).replace(/,/g, "");
  check(P, pdpRow.includes(String(p0 + 1)), `the PU page shows the corrected figures (${target} row: ${pdpRow.replace(/\s+/g, " ")})`);
  const hist = await page.getByRole("region", { name: "History", exact: true }).innerText();
  check(P, /History · \d+ versions/i.test(hist) && /Sent by the agent/.test(hist) && /Corrected by situation room/.test(hist),
    "History keeps the agent's own version beside the room's");
  check(P, (await page.getByText("Not published: approve it first").count()) > 0, "not published before approval");
  await page.getByRole("button", { name: "Approve", exact: true }).click();
  await page.getByText("Approved, not published").waitFor({ timeout: 15_000 });
  await page.getByRole("button", { name: "Publish", exact: true }).click();
  await page.getByText("Published on the live site").first().waitFor({ timeout: 15_000 });
  await shot(page, "room-pu-published");
  check(P, true, "approved, then published from the PU page");

  const after = await resultsCounts(page, electionId);
  check(P, after.approved === before.approved + 1 && after.waiting === before.waiting - 1,
    `Results: the approved result is in the totals (approved ${after.approved}, waiting ${after.waiting})`);
  // Down to the ward: North Central › Plateau › Mikang › Garkawa Central.
  for (let i = 0; i < 6 && !(await page.getByRole("heading", { name: /^Polling units ·/ }).count()); i++) {
    const link = page.locator("main a").filter({ hasText: /North Central|Plateau|Mikang|Garkawa Central/i }).last();
    await link.click();
    await page.waitForLoadState("networkidle");
    await page.waitForTimeout(800);
  }
  await page.getByRole("heading", { name: /^Polling units ·/ }).waitFor({ timeout: 15_000 });
  const row = page.locator("tbody tr", { hasText: puCode }).first();
  check(P, /Published/.test(await row.innerText()), "the PU row on Results says Published");
  await shot(page, "room-results-approved");
}

/** Spec 8.22: PU tabs open the same unit; Results tabs keep the ward along each election's own path. */
async function wrongUploadsWalk(P, page, electionId) {
  await page.goto(`${BASE}/room/wrong-uploads?election=${electionId}`);
  await page.getByRole("heading", { name: "Wrong uploads" }).waitFor({ timeout: 15_000 });
  const table = page.getByRole("table");
  await table.waitFor({ timeout: 20_000 });
  await shot(page, "room-wrong-uploads");
  check(P, (await page.getByRole("navigation").getByRole("link", { name: "Wrong uploads" }).count()) >= 1, "Wrong uploads is in the menu");
  const t = (await table.innerText()).replace(/\s+/g, " ");
  check(P, /TEST Walk Agent One/.test(t) && /Presidential sheet/.test(t) && /Governorship/.test(t),
    "a row: agent, what the sheet looked like (Presidential) and what it was sent as (Governorship)");
  check(P, /Sent anyway/.test(t) && /Retook the photo/.test(t), "outcomes: Sent anyway and Retook the photo");
  check(P, /…\d{4}/.test(t) && !/\+234|0\d{10}/.test(t), "phone: last 4 digits only");
  check(P, (await table.getByRole("link", { name: /^Call/ }).count()) >= 1, "a Call button on each row");
  const shown = Number((await page.locator("dt", { hasText: "Warnings shown" }).locator("xpath=following-sibling::dd").innerText()).replace(/\D/g, ""));
  check(P, shown >= 3, `counts: ${shown} warnings shown (agent send, correction, retaken correction)`);
  await page.getByRole("group", { name: "Outcome" }).getByRole("button", { name: /^Sent anyway/ }).click();
  await page.waitForURL(/outcome=sent_anyway/, { timeout: 10_000 });
  await page.waitForTimeout(1500);
  const filtered = (await page.getByRole("table").innerText()).replace(/\s+/g, " ");
  check(P, /Sent anyway/.test(filtered) && !/Retook the photo/.test(filtered), "filter: Sent anyway shows only those");
  check(P, (await page.getByRole("main").getByRole("button", { name: "Call by voice" }).count()) === 1, "voice calling on the page");
}

async function sameAreaWalk(P, page, puCode) {
  await page.goto(`${BASE}/room/overview`);
  const days = await page.evaluate(async () => (await fetch("/api/v1/results/days")).json());
  const all = days.flatMap((d) => d.elections);
  const pres = all.find((e) => e.type === "presidential" && !e.is_test);
  const sen = all.find((e) => e.type === "senate" && !e.is_test);
  if (!pres || !sen) throw new Error("no Presidential or Senate election in the seed");
  await page.goto(`${BASE}/room/pu?code=${puCode}&election=${pres.id}`);
  const tab = page.getByRole("tab", { name: new RegExp(sen.name) });
  await tab.waitFor({ timeout: 15_000 });
  await tab.click();
  await page.waitForURL(new RegExp(`election=${sen.id}`), { timeout: 15_000 });
  check(P, new URL(page.url()).searchParams.get("code") === puCode, `the PU page's ${sen.name} tab opens the same polling unit (${new URL(page.url()).search})`);

  // Results at the ward (the breadcrumb names only the ward; the screen finds its path), then the Senate tab.
  await page.getByRole("navigation", { name: "Breadcrumb" }).getByRole("link").nth(2).click();
  await page.waitForURL(/within=ward/, { timeout: 15_000 });
  await page.getByRole("heading", { name: /^Polling units ·/ }).waitFor({ timeout: 15_000 });
  const ward = (await page.getByRole("heading", { level: 1 }).innerText()).trim();
  check(P, /within=senatorial_district/.test(decodeURIComponent(page.url())), `the breadcrumb's ward link opens the ward on Senate's own path (${ward})`);
  await page.getByRole("tab", { name: /Presidential/ }).first().click();
  await page.waitForURL(new RegExp(`election=${pres.id}`), { timeout: 15_000 });
  await page.getByRole("heading", { name: /^Polling units ·/ }).waitFor({ timeout: 15_000 });
  const after = (await page.getByRole("heading", { level: 1 }).innerText()).trim();
  const u = decodeURIComponent(page.url());
  check(P, after === ward && /within=state:/.test(u) && /within=ward:/.test(u),
    `switching to Presidential keeps the ward (${after}), along Presidential's path`);
  await shot(page, "room-results-same-ward");
}

/** Spec 8.22: voice calling with the browser's speech recognition stood in for (no microphone in the walk). */
/** Click the microphone until the voice dialog opens: a click before the page is ready does nothing. */
async function openVoice(page, mic) {
  const dialog = page.getByRole("dialog", { name: "Call by voice" });
  for (let i = 0; i < 3; i++) {
    await mic.click({ timeout: 10_000 });
    if (await dialog.waitFor({ timeout: 5_000 }).then(() => true, () => false)) return dialog;
  }
  const why = await within(5_000, "reading dialogs", page.evaluate(() => `${document.querySelectorAll("dialog[open]").length} dialog(s) open`)).catch((e) => e.message);
  throw new Error(`the voice dialog did not open after 3 clicks (${why})`);
}

/** Never a full number on screen: no +234 and no run of 10 or more digits (codes have dashes). */
function noFullNumber(text) {
  return !/\+234/.test(text) && !/\d{10,}/.test(text.replace(/\s/g, ""));
}

/** Ctrl+K: typed calling (no microphone; works without speech recognition). */
async function typedCallWalk(P, page, electionId) {
  await page.goto(`${BASE}/room/agents?election=${electionId}`);
  await page.waitForLoadState("networkidle", { timeout: 30_000 });
  await page.getByRole("main").first().waitFor({ timeout: 15_000 });
  const dialog = page.getByRole("dialog", { name: "Call an agent" });
  for (let i = 0; i < 3 && !(await dialog.isVisible()); i++) {
    await page.locator("body").click({ position: { x: 5, y: 5 } }).catch(() => {});
    await page.keyboard.press("Control+KeyK");
    await dialog.waitFor({ timeout: 5_000 }).catch(() => {});
  }
  check(P, await dialog.isVisible(), "Ctrl+K opens the call dialog");
  const focused = await page.evaluate(() => document.activeElement?.closest("dialog[open]") != null && document.activeElement?.tagName === "INPUT");
  check(P, focused, "the typing box has the focus, no microphone started");
  check(P, (await dialog.getByText("Listening…").count()) === 0, "not listening");
  await page.keyboard.type("agent one", { delay: 40 });
  await dialog.getByText(/Calling in \d/).waitFor({ timeout: 15_000 }).catch(async (e) => {
    throw new Error(`no countdown; the dialog says: ${(await dialog.innerText()).replace(/\s+/g, " ").slice(0, 400)}`, { cause: e });
  });
  const t = await dialog.innerText();
  check(P, /TEST Walk Agent One/.test(t) && /…\d{4}/.test(t) && noFullNumber(t),
    "typing part of the name: the match with the last 4 digits only, counting down");
  await shot(page, "room-call-typed");
  await dialog.getByRole("button", { name: "Cancel" }).click({ timeout: 10_000 });
  await dialog.getByText("Cancelled. Nothing was dialled.").waitFor({ timeout: 5_000 });
  check(P, true, "Cancel during the countdown: nothing dialled");
  // Below the floor: never a bare "No match".
  await dialog.getByRole("searchbox").fill("zzqx vvvq");
  await dialog.getByText(/No agent found for “zzqx vvvq”\. Type the name instead\./).waitFor({ timeout: 10_000 });
  check(P, true, "nothing close: “No agent found for … Type the name instead.”");
  await dialog.getByRole("button", { name: "Close" }).click({ timeout: 10_000 });
  await dialog.waitFor({ state: "hidden", timeout: 10_000 });
}

async function voiceWalk(P, ctx, page, puCode, electionId) {
  await typedCallWalk(P, page, electionId);
  await ctx.addInitScript(() => {
    // Refuses en-NG (as some browsers do), so the dialog must fall back quietly.
    class FakeRecognition {
      constructor() { this.onresult = null; this.onend = null; this.onerror = null; this.lang = ""; this.maxAlternatives = 1; }
      start() {
        window.__langs = [...(window.__langs ?? []), this.lang];
        setTimeout(() => {
          if (this.lang === "en-NG") {
            this.onerror?.({ error: "language-not-supported" });
            this.onend?.();
            return;
          }
          window.__maxAlternatives = this.maxAlternatives;
          const said = [].concat(window.__said ?? "");
          this.onresult?.({ results: [said.slice(0, this.maxAlternatives).map((transcript) => ({ transcript }))] });
          this.onend?.();
        }, 300);
      }
      stop() {}
      abort() {}
    }
    window.webkitSpeechRecognition = FakeRecognition;
    window.SpeechRecognition = FakeRecognition;
  });
  await page.goto(`${BASE}/room/agents?election=${electionId}`);
  await page.waitForLoadState("load", { timeout: 30_000 });
  const mic = page.getByRole("main").getByRole("button", { name: "Call by voice" });
  await mic.waitFor({ timeout: 15_000 });
  check(P, (await page.getByRole("banner").getByRole("button", { name: "Call by voice" }).count()) + (await page.getByRole("button", { name: "Call by voice" }).count()) >= 2,
    "the microphone is on the Agents screen and in the top bar");

  // "call polling unit 3 1 1 2 0 2 0 0 1": one match, 3-second countdown, Cancel.
  await page.evaluate((c) => { window.__said = [`call polling unit ${c.replace(/-/g, "").split("").join(" ")}`, "call holding unit"]; }, puCode);
  const dialog = await openVoice(page, mic);
  await dialog.getByText(/Calling in \d/).waitFor({ timeout: 15_000 });
  const t = await dialog.innerText();
  check(P, /TEST Walk Agent One/.test(t) && t.includes(puCode) && /…\d{4}/.test(t) && noFullNumber(t),
    "one match: name, polling unit and the last 4 digits only, counting down");
  check(P, /sends what you say to its speech service/.test(t), "the dialog says the browser sends the voice to its speech service");
  const langs = await page.evaluate(() => ({ langs: window.__langs, max: window.__maxAlternatives }));
  check(P, langs.langs?.[0] === "en-NG" && langs.langs?.[1] === "en-GB" && langs.max === 5 && !/stopped|not allowed/i.test(t),
    `en-NG refused: en-GB used without an error; 5 alternatives asked for (${langs.langs?.join(" → ")})`);
  const box = await dialog.getByRole("searchbox").inputValue();
  check(P, /^polling unit/.test(box), `what it heard is in the box to fix (${box})`);
  await dialog.getByRole("button", { name: "Cancel" }).click({ timeout: 10_000 });
  await dialog.getByText("Cancelled. Nothing was dialled.").waitFor({ timeout: 5_000 });
  check(P, true, "Cancel stops the call before it dials");
  await shot(page, "room-voice-cancelled");
  await dialog.getByRole("button", { name: "Close" }).click({ timeout: 10_000 });
  await dialog.waitFor({ state: "hidden", timeout: 10_000 });

  // "call ward agent Garkawa Central": the countdown runs out, the call is logged and the outcome asked.
  await page.evaluate(() => { window.__said = "call ward agent Garkawa Central"; });
  await openVoice(page, mic);
  await dialog.getByText(/TEST Walk Ward Agent/).waitFor({ timeout: 15_000 });
  await page.getByRole("radiogroup", { name: "Outcome" }).waitFor({ timeout: 10_000 });
  const panel = await page.getByRole("dialog", { name: "How did the call go?" }).innerText().catch(() => "");
  check(P, noFullNumber(panel) && /…\d{4}/.test(panel), "after 3 seconds the call is logged (call started) and the outcome is asked; the last 4 digits only");
  await page.getByRole("radio", { name: "No answer" }).click({ timeout: 10_000 }).catch(() => {});
  await shot(page, "room-voice-called");

  // Several matches: the best 3 to tap; tapping one whose name was misheard offers
  // to save what was heard. A fresh tab: the dial above sent this one to a tel: link,
  // which the walk's Chrome cannot hand on.
  const tab = await ctx.newPage();
  try {
    await tab.goto(`${BASE}/room/agents?election=${electionId}`);
    await tab.waitForLoadState("load", { timeout: 30_000 });
    const mic2 = tab.getByRole("main").getByRole("button", { name: "Call by voice" });
    await mic2.waitFor({ timeout: 15_000 });
    await tab.evaluate(() => { window.__said = ["call agent won", "call agent wan"]; });
    const d2 = await openVoice(tab, mic2);
    await d2.getByText(/Best match first/).waitFor({ timeout: 15_000 }).catch(async (e) => {
      throw new Error(`no list; the dialog says: ${(await d2.innerText()).replace(/\s+/g, " ").slice(0, 400)}`, { cause: e });
    });
    const rows = await d2.locator("[data-voice-match]").count();
    check(P, rows >= 2 && rows <= 3, `several close matches: ${rows} to tap, best first`);
    // The call is logged on the server as usual; the walk drops the number from the answer so
    // this tab does not follow the tel: link (its Chrome cannot hand it on, and the page then stalls).
    await tab.route(/\/api\/v1\/agents\/[^/]+\/calls\?dial=true$/, async (route) => {
      const res = await route.fetch();
      const body = await res.json();
      delete body.dial;
      await route.fulfill({ response: res, json: body });
    });
    const one = d2.locator("[data-voice-match]", { hasText: "TEST Walk Agent One" });
    await one.getByRole("button", { name: "Call" }).click({ timeout: 10_000 });
    const offer = tab.getByRole("button", { name: /^Save “agent won” as another name for TEST Walk Agent One/ });
    await offer.waitFor({ timeout: 10_000 });
    check(P, true, "after the call starts: “Save ‘agent won’ as another name for TEST Walk Agent One”");
    await offer.click({ timeout: 10_000 });
    await tab.getByText(/is now another name for TEST Walk Agent One/).waitFor({ timeout: 10_000 }).catch(async (e) => {
      const panel = await within(5_000, "reading the panel", tab.getByRole("dialog", { name: "How did the call go?" }).innerText()).catch((x) => x.message);
      throw new Error(`not saved; the panel says: ${String(panel).replace(/\s+/g, " ").slice(0, 400)}`, { cause: e });
    });
    check(P, true, "one tap saves it");
    await shot(tab, "room-voice-alias-saved");
  } finally {
    await within(10_000, "closing the tab", tab.close()).catch(() => {});
  }
}

/** The background-jobs line under the top bar: admins and super admins see it, others never. */
async function queueLineWalk(P, page, expected) {
  await page.goto(`${BASE}/room/overview`);
  await page.waitForLoadState("networkidle");
  const line = page.getByRole("status", { name: "Background jobs" });
  if (expected) {
    const shown = await line.waitFor({ timeout: 15_000 }).then(() => true, () => false);
    const text = shown ? (await line.innerText()).trim() : "";
    check(P, shown && /^(Background jobs:|Behind:)/.test(text), `queue line shown: ${text || "(none)"}`);
  } else {
    await page.waitForTimeout(2000);
    check(P, (await line.count()) === 0, "no queue line for this role");
  }
}

async function staff() {
  const P = "staff";
  const st = state();
  const { spawnSync } = await import("node:child_process");
  const r = spawnSync(process.env.PY ?? "python", ["../../e2e/seed_staff.py", WORK], {
    cwd: new URL("../apps/api/", import.meta.url), encoding: "utf8",
    env: { ...process.env, DATABASE_URL: "postgresql://e2e_owner@127.0.0.1:55436/e2e" },
  });
  if (r.status !== 0) throw new Error(`seed_staff: ${(r.stderr || r.stdout).slice(-300)}`);
  for (const [who, outOfScope] of [["coord", "Jos North"], ["legal", null], ["admin", null]]) {
    const PP = `${P}:${who}`;
    let b;
    try {
      b = accounts()[who].mfa ? await roomSignIn(who, who) : await firstSignIn(who);
    } catch (e) {
      check(PP, false, `sign-in: ${String(e.message).split("\n")[0]}`);
      continue;
    }
    current = b.page;
    await step(PP, "home", b.page, async () => {
      await b.page.goto(`${BASE}/room`);
      await b.page.waitForLoadState("networkidle");
      await shot(b.page, `${PP.replace(":", "-")}-home`);
      note(PP, `lands on ${new URL(b.page.url()).pathname}: ${(await seen(b.page)).headings.join(" / ")}`);
    });
    if (who === "coord") {
      await step(PP, "coordinator sees Mikang incidents and arrivals", b.page, async () => {
        const inc = await b.page.evaluate(async (d) => (await fetch(`/api/v1/incidents?day=${d}&show=all`)).json(), st.dayId);
        note(PP, `incidents on the TEST day in scope: ${inc.total ?? JSON.stringify(inc).slice(0, 120)}`);
        const ch = await b.page.evaluate(async (e) => (await fetch(`/api/v1/check-ins/summary?election=${e}`)).json(), st.electionId);
        note(PP, `check-ins summary in scope: ${JSON.stringify(ch).slice(0, 200)}`);
      });
    }
    if (who === "coord") {
      await step(PP, "coordinator cannot edit figures (spec 8.21)", b.page, async () => {
        await b.page.goto(`${BASE}/room/flags?election=${st.electionId}`);
        await b.page.waitForLoadState("networkidle");
        const links = await b.page.getByRole("link", { name: /^Edit/ }).count();
        check(PP, links === 0, `review queue shows the coordinator no Edit link (${links})`);
        const r = await b.page.evaluate(async ([code, e]) => {
          const d = await (await fetch(`/api/v1/polling-units/${code}?election=${e}`)).json();
          const res = d.elections?.find((x) => x.id === e)?.result;
          if (!res) return { none: true };
          const post = await fetch(`/api/v1/results/${res.id}/room-correction`, {
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ idempotency_key: crypto.randomUUID(), version_id: res.current_version.id,
              fields: res.current_version.figures.fields,
              parties: Object.fromEntries(res.current_version.figures.parties.map((x) => [x.code, x.votes])),
              sn: null, reason: "Walk: a coordinator tries to edit" }) });
          return { canEdit: res.can?.edit, status: post.status };
        }, [AGENTS[0][2], st.electionId]);
        if (r.none) return note(PP, "no result at the first agent's unit to try editing");
        check(PP, r.canEdit === false, `PU page offers the coordinator no Edit (can.edit ${r.canEdit})`);
        check(PP, r.status === 403, `the API refuses the coordinator's edit (${r.status})`);
      });
    }
    await step(PP, "queue line (admins only)", b.page, async () => queueLineWalk(PP, b.page, who === "admin"));
    if (who === "legal") {
      await step(PP, "legal: election picker on the INEC comparison and the legal desk", b.page, async () => {
        const days = await b.page.evaluate(async () => (await fetch("/api/v1/results/days")).status);
        check(PP, days === 200, `GET /results/days answers ${days} for the legal team`);
        // The legal team's INEC page is the line-by-line /room/inec (spec 8.7); the area-by-area
        // /room/inec-comparison is not theirs and sends them to the legal desk.
        for (const path of ["/room/inec", "/room/legal"]) {
          await b.page.goto(`${BASE}${path}?election=${st.electionId}&day=${st.dayId}`);
          await b.page.waitForLoadState("networkidle");
          await b.page.waitForTimeout(1500);
          await shot(b.page, `staff-legal${path.replace(/\W+/g, "-")}-picker`);
          const s = await seen(b.page, { text: 4000 });
          check(PP, new URL(b.page.url()).pathname === path, `${path}: stays on ${path} (was ${new URL(b.page.url()).pathname})`);
          check(PP, !/Not allowed/i.test(`${s.alerts.join(" ")} ${s.text}`), `${path}: no "Not allowed"`);
          const day = await b.page.getByLabel("Election day").evaluate((e) => e.selectedOptions[0]?.text ?? "", { timeout: 10_000 }).catch(() => "");
          check(PP, /TEST Walk Day/.test(day), `${path}: the election picker shows the TEST Walk day (${day || "no picker"})`);
        }
        await b.page.goto(`${BASE}/room/inec-comparison?election=${st.electionId}`);
        await b.page.waitForURL(/\/room\/legal/, { timeout: 15_000 }).catch(() => {});
        check(PP, new URL(b.page.url()).pathname === "/room/legal", `/room/inec-comparison is not the legal team's: it opens ${new URL(b.page.url()).pathname}`);
      });
    }
    await tour(PP, b.page, b.problems, { outOfScope });
    await within(20_000, "closing the browser", b.ctx.close()).catch(() => {});
  }
}

// --- exec -------------------------------------------------------------------------------------------

/** Picks the first option of a select whose text matches ``re``. */
async function pickOption(page, label, re) {
  const select = page.getByLabel(label, { exact: true });
  await select.locator("option").nth(1).waitFor({ state: "attached", timeout: 20_000 });
  const value = await select.evaluate((el, src) => {
    const r = new RegExp(src, "i");
    return [...el.options].find((o) => o.value && r.test(o.text))?.value ?? "";
  }, re.source);
  if (!value) throw new Error(`no option ${re} in ${label}`);
  await select.selectOption(value);
}

/** An executive's sign-in: the first time, their own password, then the authenticator. */
async function execSignIn(key) {
  const acc = accounts();
  if (acc[key]?.mfa) return roomSignIn(key, key);
  const b = await browser(key);
  const { page } = b;
  await page.goto(`${BASE}/room/login`);
  await page.getByLabel(/email/i).fill(acc[key].email);
  await page.getByLabel(/^password/i).fill(acc[key].password);
  await page.getByRole("button", { name: /continue/i }).click();
  const own = `Walk-${key}-${Date.now()}-pass`;
  await page.getByLabel("New password").fill(own);
  await page.getByLabel("Type it again").fill(own);
  await page.getByRole("button", { name: /save and continue/i }).click();
  await page.getByText(/type a setup key/i).click();
  const raw = (await seenRaw(page)).text;
  acc[key].password = own;
  acc[key].mfa = (raw.match(/\b(?:[A-Z2-7]{4}\s){3,}[A-Z2-7]{1,4}\b/) || [])[0]?.replace(/\s+/g, "");
  saveAccounts(acc);
  await page.getByLabel(/6-digit code/i).fill(totp(acc[key].mfa));
  await page.getByRole("button", { name: /finish and sign in/i }).click();
  await page.waitForURL(/\/room(?!\/login)/);
  return b;
}

async function executive() {
  const P = "exec";
  const st = state();
  const a = accounts();
  const email = "walk.exec@example.org";
  // 0. The super admin adds a TEST Senate election to the TEST day (Plateau only) and sets "our
  //    party" (PDP) on it and the TEST Walk Governorship, through the API.
  {
    const sup = await roomSignIn("super", "super");
    current = sup.page;
    await step(P, "TEST Walk Senate on the TEST day; our party PDP", sup.page, async () => {
      const r = await sup.page.evaluate(async (gov) => {
        const days = await (await fetch("/api/v1/election-days")).json();
        const day = days.find((d) => d.elections.some((e) => e.name === gov));
        const out = { day: Boolean(day) };
        if (!day) return out;
        let sen = day.elections.find((e) => e.name === "TEST Walk Senate");
        if (!sen) {
          const res = await fetch(`/api/v1/election-days/${day.id}/elections`, { method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ type: "senate", name: "TEST Walk Senate", states: ["31"], request_id: crypto.randomUUID() }) });
          out.added = res.status;
          const after = res.ok ? await res.json() : day;
          sen = after.elections.find((e) => e.name === "TEST Walk Senate");
        }
        const g = day.elections.find((e) => e.name === gov);
        out.gov = g?.id;
        out.party = [];
        for (const e of [g, sen].filter(Boolean)) {
          out.party.push((await fetch(`/api/v1/elections/${e.id}/our-party`, { method: "PUT", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ our_party: "PDP" }) })).status);
        }
        out.sen = Boolean(sen);
        return out;
      }, ELECTION);
      check(P, r.day && r.sen, `the TEST day has a TEST Walk Senate (${r.added ?? "already there"})`);
      check(P, r.party?.length === 2 && r.party.every((x) => x === 200), `our party set on both (${(r.party ?? []).join(", ")})`);
      const acc = accounts();
      acc.walkGovId = r.gov;
      saveAccounts(acc);
    });
    await within(20_000, "closing the browser", sup.ctx.close()).catch(() => {});
  }

  // 1. A super admin adds the executive on the Staff screen: the TEST election, Mikang LGA.
  if (!a.exec?.password) {
    const sup = await roomSignIn("super", "super");
    current = sup.page;
    await step(P, "super admin adds an executive on the Staff screen", sup.page, async () => {
      const page = sup.page;
      await page.goto(`${BASE}/room/staff`);
      await page.getByRole("button", { name: "Add an account" }).click();
      const dlg = page.getByRole("dialog");
      await dlg.getByLabel("Full name").fill("TEST Walk Executive");
      await dlg.getByLabel("Email").fill(email);
      await dlg.getByRole("radio", { name: /^Executive/ }).check();
      await dlg.getByRole("radio", { name: "One election and one area", exact: true }).check();
      await pickOption(dlg, "Election", new RegExp(ELECTION));
      await dlg.getByRole("radio", { name: "One LGA", exact: true }).check();
      await pickOption(dlg, "LGA", /MIKANG/);
      await shot(page, "exec-01-add");
      await dlg.getByRole("button", { name: "Add account" }).click();
      await dlg.getByText("Account added").waitFor({ timeout: 20_000 });
      const added = await visible(page);
      check(P, /Executive/.test(added) && /MIKANG/i.test(added), "the new account is an executive for Mikang");
      await dlg.getByRole("button", { name: "Show" }).click();
      const shown = await dlg.locator("[data-temporary-password=shown]").innerText();
      const acc = accounts();
      acc.exec = { email, password: shown.trim() };
      saveAccounts(acc);
      await dlg.getByRole("button", { name: "Done" }).click();
    });
    await within(20_000, "closing the browser", sup.ctx.close()).catch(() => {});
  }

  // 2. The executive's first sign-in: own password, then the authenticator.
  let b;
  try {
    b = await execSignIn("exec");
  } catch (e) {
    check(P, false, `sign-in: ${String(e.message).split("\n")[0]}`);
    return;
  }
  const page = b.page;
  current = page;

  // 3. Only the executive pages; the figures say what they are; no people.
  await page.setViewportSize({ width: 390, height: 844 });
  await step(P, "candidate view: only page, labelled figures, no names or phones", page, async () => {
    await page.goto(`${BASE}/room/overview`);
    await page.waitForURL(/\/room\/executive/, { timeout: 15_000 });
    check(P, new URL(page.url()).pathname === "/room/executive", `/room/overview sends the executive to ${new URL(page.url()).pathname}`);
    const phone = page.locator("[data-layout=phone]");
    await phone.getByText(/\d+ \/ \d+ units/).first().waitFor({ timeout: 20_000 });
    await page.waitForTimeout(1500);
    await shot(page, "exec-02-lga-phone");
    const t = await visible(page);
    check(P, /Party-agent reported, approved by the situation room\. Not official\. Only INEC's declaration is final\./.test(t), "the figures note is on the page");
    check(P, /Counted/.test(t) && /Awaiting approval/.test(t) && /INEC differs/.test(t), "Counted, Awaiting approval and INEC differs tiles");
    check(P, /Mikang/i.test(t), "the view is limited to Mikang");
    check(P, !/TEST Walk Agent|TEST Walk Ward Agent|\+234|0700000|0803000/.test(t), "no agent names or phone numbers on the page");
    const api = await page.evaluate(async () => {
      const out = {};
      for (const p of ["/api/v1/elections", "/api/v1/incidents", "/api/v1/agents", "/api/v1/results/summary", "/api/v1/exec/leadership"]) out[p] = (await fetch(p)).status;
      out.feed = JSON.stringify(await (await fetch("/api/v1/exec/incidents")).json());
      out.dash = JSON.stringify(await (await fetch("/api/v1/exec/dashboard")).json());
      return out;
    });
    check(P, ["/api/v1/elections", "/api/v1/incidents", "/api/v1/agents", "/api/v1/results/summary"].every((p) => api[p] === 403 || api[p] === 404),
      `room APIs refuse the executive (${["/api/v1/elections", "/api/v1/incidents", "/api/v1/agents"].map((p) => api[p]).join(", ")})`);
    check(P, api["/api/v1/exec/leadership"] === 403, `party leadership refuses a race-limited executive (${api["/api/v1/exec/leadership"]})`);
    check(P, !/TEST Walk Agent|\+234|0700000|"(full_name|phone|pin|name)":/.test(api.feed + api.dash), "the /exec answers carry no names or phones");
  });

  // 4. A new incident shows within 15 seconds, marked New.
  await step(P, "a new incident shows within 15 s, marked New", page, async () => {
    const ag = await agentSignIn("TEST Walk Agent One", "exec-agent");
    const sent = await ag.page.evaluate(async () => {
      const r = await fetch("/api/v1/me/incidents", {
        method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ idempotency_key: crypto.randomUUID(), kind: "report", reported_at: new Date().toISOString(),
          photos: 0, place_code: null, category: "violence", severity: "serious", description: "Walk incident: crowd at the executive check" }),
      });
      return r.status;
    });
    check(P, sent === 201 || sent === 200, `agent reports an incident (${sent})`);
    const t0 = Date.now();
    const item = page.locator("[data-layout=phone] [data-incident-row][data-new=true]").first();
    const ok = await item.waitFor({ timeout: 15_000 }).then(() => true, () => false);
    check(P, ok, `the new incident appeared marked New after ${((Date.now() - t0) / 1000).toFixed(1)} s`);
    const first = await page.locator("[data-layout=phone] [data-incident-row]").first().innerText().catch(() => "");
    check(P, /Violence/i.test(first) && /New/.test(first), "newest first");
    await shot(page, "exec-03-new-incident");
    await within(20_000, "closing the browser", ag.ctx.close()).catch(() => {});
  });
  await within(20_000, "closing the browser", b.ctx.close()).catch(() => {});

  // 5. A Senate-district executive (TEST Walk Senate, Plateau South) at 390 px: their race, an
  //    incident photo through the audited link, 403 for another race.
  if (!accounts().execSen?.password) {
    const sup = await roomSignIn("super", "super");
    current = sup.page;
    await step(P, "super admin adds a Senate-district executive on the Staff screen", sup.page, async () => {
      const page = sup.page;
      await page.goto(`${BASE}/room/staff`);
      await page.getByRole("button", { name: "Add an account" }).click();
      const dlg = page.getByRole("dialog");
      await dlg.getByLabel("Full name").fill("TEST Walk Executive Senate");
      await dlg.getByLabel("Email").fill("walk.exec.sen@example.org");
      await dlg.getByRole("radio", { name: /^Executive/ }).check();
      await dlg.getByRole("radio", { name: "One election and one area", exact: true }).check();
      await pickOption(dlg, "Election", /TEST Walk Senate/);
      await dlg.getByRole("radio", { name: "A Senate district", exact: true }).check();
      await pickOption(dlg, "State", /PLATEAU/);
      await pickOption(dlg, "Senate district", /SOUTH/);
      await shot(page, "exec-05-add-senate");
      await dlg.getByRole("button", { name: "Add account" }).click();
      await dlg.getByText("Account added").waitFor({ timeout: 20_000 });
      check(P, /PLATEAU SOUTH|Plateau South/i.test(await visible(page)), "the new account follows Plateau South");
      await dlg.getByRole("button", { name: "Show" }).click();
      const shown = await dlg.locator("[data-temporary-password=shown]").innerText();
      const acc = accounts();
      acc.execSen = { email: "walk.exec.sen@example.org", password: shown.trim() };
      saveAccounts(acc);
      await dlg.getByRole("button", { name: "Done" }).click();
    });
    await within(20_000, "closing the browser", sup.ctx.close()).catch(() => {});
  }
  let sen;
  try {
    sen = await execSignIn("execSen");
  } catch (e) {
    check(P, false, `Senate executive sign-in: ${String(e.message).split("\n")[0]}`);
    return;
  }
  current = sen.page;
  {
    const page = sen.page;
    await page.setViewportSize({ width: 390, height: 844 });
    await step(P, "Senate executive at 390 px: their race", page, async () => {
      await page.goto(`${BASE}/room/executive`);
      const phone = page.locator("[data-layout=phone]");
      await phone.getByText(/\d+ \/ \d+ units/).first().waitFor({ timeout: 20_000 });
      await page.waitForTimeout(1500);
      await shot(page, "exec-06-race-390");
      const t = await visible(page);
      const data = await page.evaluate(async () => (await fetch("/api/v1/exec/dashboard")).json());
      check(P, data.races?.length === 1 && /Plateau South/i.test(data.view?.race?.area_name ?? ""), `one race, Plateau South (${(data.races ?? []).map((r) => r.area_name).join(", ")})`);
      check(P, data.view?.our_party === "PDP" && Boolean(data.view?.lead), "our party (PDP, set per election) and the lead");
      check(P, /Plateau South/i.test(t) && /TEST/.test(t), "the page names the race and says TEST");
      check(P, (await page.getByRole("combobox").count()) === 0, "no race switcher for one race");
      check(P, /Local governments|Wards/.test(t) || (await phone.getByRole("tab", { name: /Areas/ }).count()) > 0, "areas one level down");
      check(P, /The trend starts after the first approved results|Lead over the evening/i.test(t), "the lead-over-time card");
      await page.setViewportSize({ width: 1440, height: 900 });
      await page.waitForTimeout(1000);
      await shot(page, "exec-07-race-1440");
      await page.setViewportSize({ width: 390, height: 844 });
    });
    await step(P, "Senate executive opens an incident photo (audited link)", page, async () => {
      const tab = page.locator("[data-layout=phone]").getByRole("tab", { name: /Incidents/ });
      if (await tab.count()) await tab.click();
      const withPhoto = page.locator("[data-layout=phone] [data-incident-row]").filter({ has: page.getByText("Photo", { exact: true }) });
      if (!(await withPhoto.count())) return note(P, "no incident with a photo in Plateau South to open");
      await withPhoto.first().click();
      await page.waitForURL(/\/room\/executive\/incidents\//, { timeout: 15_000 });
      const img = page.locator("img[alt^='Incident photo']");
      await img.waitFor({ timeout: 20_000 });
      const src = await img.getAttribute("src");
      check(P, /dev-storage|\/api\/v1\//.test(src ?? ""), "the photo opens through a signed link");
      const t = await visible(page);
      check(P, /Photo 1 \/ \d+/.test(t), "Photo 1 / N");
      check(P, /What the room has done/.test(t) && /Reported by our agent/.test(t), "the room's timeline");
      check(P, /Photo links close after 5 minutes and every view is recorded\. The reporting agent's name and phone are not shown\./.test(t), "the photo footer");
      check(P, !/TEST Walk Agent|\+234|0700000|0803000/.test(t), "no agent names or phones");
      await shot(page, "exec-08-incident-390");
      await page.setViewportSize({ width: 1440, height: 900 });
      await page.waitForTimeout(800);
      await shot(page, "exec-09-incident-1440");
      await page.setViewportSize({ width: 390, height: 844 });
    });
    await step(P, "Senate executive: 403 for another race", page, async () => {
      const r = await page.evaluate(async () => {
        const mine = (await (await fetch("/api/v1/exec/dashboard")).json()).view?.race;
        const out = {};
        out.other = (await fetch(`/api/v1/exec/dashboard?election=${mine.election_id}&area=00000000-0000-0000-0000-000000000000`)).status;
        out.leadership = (await fetch("/api/v1/exec/leadership")).status;
        return out;
      });
      check(P, r.other === 403, `another area of the race is refused (${r.other})`);
      check(P, r.leadership === 403, `party leadership is refused (${r.leadership})`);
    });
    await step(P, "Senate executive: 403 for the TEST Walk Governorship", page, async () => {
      const gov = accounts().walkGovId;
      if (!gov) return note(P, "TEST Walk Governorship id not known");
      const status = await page.evaluate(async (id) => (await fetch(`/api/v1/exec/dashboard?election=${id}`)).status, gov);
      check(P, status === 403, `another election's race is refused (${status})`);
      const page403 = await page.evaluate(async (id) => (await fetch(`/api/v1/exec/incidents?election=${id}`)).status, gov);
      check(P, page403 === 403, `another election's incidents are refused (${page403})`);
    });
    await within(20_000, "closing the browser", sen.ctx.close()).catch(() => {});
  }

  // 6. An "everything" executive: the TEST day in progress, labelled TEST, and party leadership.
  if (!accounts().execAll?.password) {
    const sup = await roomSignIn("super", "super");
    await step(P, "super admin adds an executive who sees everything", sup.page, async () => {
      const r = await sup.page.evaluate(async () => {
        const res = await fetch("/api/v1/users", { method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ role: "executive", full_name: "TEST Walk Executive All", email: "walk.exec.all@example.org" }) });
        return { status: res.status, body: await res.json() };
      });
      check(P, r.status === 201 && r.body.area === "All elections and areas", `everything executive added (${r.status})`);
      const acc = accounts();
      acc.execAll = { email: "walk.exec.all@example.org", password: r.body.temporary_password };
      saveAccounts(acc);
    });
    await within(20_000, "closing the browser", sup.ctx.close()).catch(() => {});
  }
  let all;
  try {
    all = await execSignIn("execAll");
  } catch (e) {
    check(P, false, `everything executive sign-in: ${String(e.message).split("\n")[0]}`);
    return;
  }
  current = all.page;
  await step(P, "everything executive: party leadership, TEST labelled", all.page, async () => {
    const page = all.page;
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(`${BASE}/room/executive/leadership`);
    await page.getByText(/Ahead in \d+ of \d+ race/).first().waitFor({ timeout: 20_000 });
    await page.waitForTimeout(1500);
    await shot(page, "exec-10-leadership-390");
    const data = await page.evaluate(async () => (await fetch("/api/v1/exec/leadership")).json());
    const names = (data.groups ?? []).map((g) => g.election_name);
    check(P, names.includes(ELECTION) && names.includes("TEST Walk Senate"), `the TEST day's races are listed (${names.join(", ") || "none"})`);
    check(P, data.includes_test === true && /^TEST · Ahead in \d+ of \d+ race/.test(data.headline), `the headline says TEST (${data.headline})`);
    const t = await visible(page);
    check(P, /Too close to call/.test(t) && /Behind/.test(t) && /Critical incidents open/.test(t), "the four tiles");
    check(P, /Every race/.test(t), "every race, grouped");
    check(P, !/TEST Walk Agent|\+234|0700000|0803000/.test(t) && !/"(full_name|phone|pin|name)":/.test(JSON.stringify(data)), "no names or phones");
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.waitForTimeout(1000);
    await shot(page, "exec-11-leadership-1440");
    // A row opens that race's candidate view.
    const row = page.getByRole("link", { name: /Plateau South/ }).first();
    await row.click();
    await page.waitForURL(/\/room\/executive\?election=/, { timeout: 15_000 });
    await page.locator("[data-layout=desk]").getByText(/\d+ \/ \d+/).first().waitFor({ timeout: 20_000 });
    await page.waitForTimeout(1000);
    await shot(page, "exec-12-race-desk-everything");
    check(P, /Plateau South/i.test(await visible(page)), "a leadership row opens that race");
  });
  await within(20_000, "closing the browser", all.ctx.close()).catch(() => {});
}

// --- live -------------------------------------------------------------------------------------------

const LIVE_HOST = "live.walk.test"; // LIVE_HOSTS in stack.sh

/** A request to the web server as the live host would get it (a browser cannot set Host). */
async function asLiveHost(path) {
  const http = await import("node:http");
  const u = new URL(BASE);
  return new Promise((resolve, reject) => {
    const req = http.request({ host: u.hostname, port: u.port, path, headers: { Host: LIVE_HOST } }, (res) => {
      let body = "";
      res.on("data", (c) => (body += c));
      res.on("end", () => resolve({ status: res.statusCode, body }));
    });
    req.on("error", reject);
    req.end();
  });
}

/** What on the page is wider than the screen (a phone must never have to scroll sideways). */
async function overflows(page) {
  return page.evaluate(() => {
    const out = [];
    if (document.documentElement.scrollWidth > window.innerWidth + 1) out.push("the page");
    for (const t of document.querySelectorAll("main table")) {
      if (t.scrollWidth > t.parentElement.clientWidth + 1) out.push(`a table (${t.querySelector("th")?.textContent?.trim() ?? "?"})`);
    }
    return out;
  });
}

/** Nothing personal on a public page or in its data: no phone numbers, PINs, photo links, user ids or emails. */
function personal(text) {
  const found = [];
  if (/(?:\+?234|\b0)[789][01]\d{8}\b/.test(text)) found.push("a phone number");
  if (/\bPIN\b/.test(text)) found.push("PIN");
  if (/dev-storage|photos\/|r2\.cloudflarestorage/i.test(text)) found.push("a photo link");
  if (/"(user_id|agent_id|phone|email|photo_id|submitted_by|reviewed_by)/i.test(text)) found.push("a personal field");
  if (/[\w.]+@[\w-]+\.[\w.]+/.test(text)) found.push("an email address");
  return found;
}

/** Publishing only queues the build: wait (up to 90 s) until the room no longer says "Preparing its pages". */
async function untilPrepared(page, electionId) {
  const started = Date.now();
  let status = "";
  while (Date.now() - started < 90_000) {
    status = await page.evaluate(async (eid) => {
      const days = await (await fetch("/api/v1/election-days")).json();
      return days.flatMap((d) => d.elections).find((e) => e.id === eid)?.live_status ?? "";
    }, electionId);
    if (status && !/Preparing its pages/.test(status)) return { ok: true, seconds: Math.round((Date.now() - started) / 1000) };
    await page.waitForTimeout(1000);
  }
  return { ok: false, status };
}

async function live() {
  const P = "live";
  const st = state();
  const { ctx, page, problems } = await roomSignIn("super", "super");
  current = page;
  let presidentialId = null;

  await step(P, "TEST election: no switch, and the API refuses", page, async () => {
    await page.goto(`${BASE}/room/elections`);
    await page.getByRole("button", { name: "New election day" }).waitFor();
    await pickDay(page, new RegExp(DAY_NAME));
    await page.getByText(ELECTION).first().waitFor({ timeout: 15_000 });
    await shot(page, "live-room-test-election");
    const t = await visible(page);
    check(P, /TEST election: never shown on the live site/.test(t), "Elections shows the TEST election's live status in words");
    check(P, (await page.getByLabel("Publish on the live site").count()) === 0, "no live-site switch on a TEST election");
    const r = await page.evaluate(async (id) => {
      const res = await fetch(`/api/v1/elections/${id}/live`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ published: true }) });
      return { status: res.status, body: await res.text() };
    }, st.electionId);
    check(P, r.status === 409 && /TEST election can never be published/.test(r.body), `the API refuses to publish the TEST election (${r.status})`);
  });

  await step(P, "publish Presidential 2027 (a real seed election)", page, async () => {
    await pickDay(page, /^Presidential/);
    await page.getByRole("tab", { name: /Presidential/ }).first().click().catch(() => {});
    const box = page.getByLabel("Publish on the live site");
    await box.waitFor({ timeout: 15_000 });
    check(P, /Not published on the live site/.test(await visible(page)), "before: \"Not published on the live site.\"");
    const before = problems.length;
    await box.click(); // the box follows the server: it changes after the reload, not on the click
    await page.getByText(/is on the live site\./).waitFor({ timeout: 60_000 });
    const asked = problems.slice(before).find((x) => x.startsWith("dialog"));
    check(P, Boolean(asked && /Publish “Presidential/.test(asked)), `a confirm names the election (${asked ? asked.slice(0, 90) : "no dialog"})`);
    await shot(page, "live-room-published");
    check(P, /Published on the live site since/.test(await visible(page)), "after: \"Published on the live site since …\"");
    const days = await page.evaluate(async () => (await fetch("/api/v1/election-days")).json());
    presidentialId = days.flatMap((d) => d.elections).find((e) => e.live_published_at)?.id ?? null;
    check(P, Boolean(presidentialId), "the election list says which election is published");
    if (presidentialId) {
      const ready = await untilPrepared(page, presidentialId);
      check(P, ready.ok, ready.ok ? `its pages were prepared by the worker within ${ready.seconds} s (publishing only queues the build)` : `still preparing after 90 s: ${ready.status}`);
    }
  });

  // A signed-out visitor, desk then phone.
  let unitPath = null;
  for (const phone of [false, true]) {
    const who = phone ? "live-phone" : "live-desk";
    const v = await browser(who, { phone });
    current = v.page;
    const vp = v.page;
    const tag = phone ? "phone" : "desk";
    const apiBodies = [];
    vp.on("response", async (r) => {
      if (r.url().includes("/api/v1/live/")) apiBodies.push(await r.text().catch(() => ""));
    });
    await step(P, `${tag}: every level`, vp, async () => {
      await vp.goto(`${BASE}/live`);
      await vp.getByRole("heading", { name: "INEC beside party agents" }).waitFor({ timeout: 20_000 });
      // An election whose map has one area at the top opens on it (the walk's map: one zone).
      check(P, /^\/live\/\d{4}-\d{2}-\d{2}\/presidential(\/|$)/.test(new URL(vp.url()).pathname), `${tag}: /live opens the published election (${new URL(vp.url()).pathname})`);
      let t = await visible(vp);
      check(P, /Figures reported by party agents, not official results\./.test(t) && /Only INEC's declaration is final/.test(t), `${tag}: the notice is on the page`);
      check(P, /INEC on IReV/.test(t) && /Party agents, checked/.test(t) && /Updated \d{2}:\d{2} WAT/.test(t), `${tag}: progress bars and "Updated HH:MM WAT"`);
      const counts = await vp.evaluate(() => {
        const label = document.querySelector('[role="img"][aria-label*="polling units:"]')?.getAttribute("aria-label") ?? "";
        const n = (s) => Number(s.replace(/,/g, ""));
        const m = label.match(/^([\d,]+) polling units: ([\d,]+) match, ([\d,]+) differs, ([\d,]+) waiting for inec, ([\d,]+) inec only, ([\d,]+) not in yet/);
        return m ? { total: n(m[1]), parts: m.slice(2).map(n) } : null;
      });
      check(P, Boolean(counts) && counts.parts.reduce((a, b) => a + b, 0) === counts.total, `${tag}: the five statuses add up (${counts ? `${counts.parts.join("+")} = ${counts.total}` : "no summary"})`);
      await shot(vp, `live-${tag}-1-country`);
      const wide = [];
      const fits = async (where) => { for (const w of await overflows(vp)) wide.push(`${w} on ${where}`); };
      await fits("the country page");
      // Down one level at a time to a ward (the first row each time, A to Z).
      for (let depth = 2; depth < 8 && !(await vp.getByText("Ward totals").count()); depth++) {
        await vp.getByRole("button", { name: "A–Z" }).click();
        const row = vp.locator("tbody th a").first();
        const name = (await row.textContent()).trim();
        await row.click();
        await vp.getByRole("heading", { level: 1, name }).waitFor({ timeout: 15_000 });
        await shot(vp, `live-${tag}-${depth}-${new URL(vp.url()).pathname.split("/").slice(-2, -1)[0]}`);
        await fits(`the ${new URL(vp.url()).pathname.split("/").slice(-2, -1)[0]} page`);
      }
      t = await visible(vp);
      check(P, /Ward totals/.test(t) && /Polling units/.test(t), `${tag}: the ward page (${new URL(vp.url()).pathname.split("/").slice(-2).join("/")})`);
      await vp.getByRole("button", { name: /^Differs/ }).click();
      await vp.getByRole("button", { name: /^All/ }).first().click();
      const card = vp.locator("main ul li a").first();
      await card.click();
      await vp.getByText("Party agents' sheet checked").waitFor({ timeout: 15_000 });
      unitPath = new URL(vp.url()).pathname;
      t = await visible(vp);
      check(P, /INEC · total valid/.test(t) && /Party agents · total valid/.test(t) && /Total valid/.test(t), `${tag}: the unit page (${unitPath.split("/").pop()})`);
      await shot(vp, `live-${tag}-6-unit`);
      await fits("the unit page");
      check(P, wide.length === 0, `${tag}: every page fits the screen, no sideways scrolling${wide.length ? `: ${wide.join("; ")}` : ""}`);
      await vp.goBack();
      await vp.getByText("Ward totals").waitFor({ timeout: 15_000 });
      check(P, true, `${tag}: back goes to the ward`);
      // Nothing personal on any page or in its data.
      const all = `${await vp.content()}\n${apiBodies.join("\n")}`;
      const bad = personal(all);
      check(P, bad.length === 0, `${tag}: nothing personal on the pages or in their data${bad.length ? `: ${bad.join(", ")}` : ""}`);
      const cookies = await v.ctx.cookies();
      check(P, cookies.length === 0, `${tag}: the live site sets no cookie (${cookies.length})`);
      const r = await vp.evaluate(async () => {
        const res = await fetch("/api/v1/live/index");
        return { cc: res.headers.get("cache-control"), etag: res.headers.get("etag"), cookie: res.headers.get("set-cookie") };
      });
      check(P, r.cc === "public, no-cache" && Boolean(r.etag) && !r.cookie, `${tag}: public data may be kept but is checked on every load (${r.cc}, ETag ${r.etag ? "set" : "missing"})`);
    });
    for (const x of v.problems) note(P, `${tag} visitor: ${x}`);
    await within(20_000, "closing the browser", v.ctx.close()).catch(() => {});
  }

  await step(P, "sign-in page: See live results", page, async () => {
    const v = await browser("live-signin");
    await v.page.goto(`${BASE}/`);
    const link = v.page.getByRole("link", { name: /See live results/ });
    await link.waitFor({ timeout: 15_000 });
    const href = await link.getAttribute("href");
    const target = await link.getAttribute("target");
    check(P, href === "/live" && target === "_blank", `the sign-in page links to the live site in a new tab (${href}, ${target})`);
    const [tab] = await Promise.all([v.ctx.waitForEvent("page"), link.click()]);
    await tab.getByRole("heading", { name: "INEC beside party agents" }).waitFor({ timeout: 20_000 });
    check(P, true, "the link opens the live site");
    await shot(v.page, "live-signin-link");
    await within(20_000, "closing the browser", v.ctx.close()).catch(() => {});
  });

  await step(P, "the live host serves only the live site", page, async () => {
    const want = [
      ["/", 200], [`/${unitPath ? unitPath.replace(/^\/live\//, "") : ""}`, 200], ["/api/v1/live/index", 200],
      ["/room/login", 404], ["/agent/login", 404], ["/room/overview", 404], ["/wall", 404],
      ["/api/v1/health", 404], ["/api/v1/auth/me", 404], ["/live", 404],
    ];
    const got = [];
    for (const [path, status] of want) {
      const r = await asLiveHost(path);
      got.push(`${path} ${r.status}`);
      check(P, r.status === status, `live host: ${path} answers ${r.status} (want ${status})`);
    }
    const home = await asLiveHost("/");
    const html = home.body.replace(/<script[\s\S]*?<\/script>/g, "");
    check(P, /<title>Voteneering Live<\/title>/.test(html) && /Loading the latest figures/.test(html) && !/Choose how you work/.test(html),
      "live host: the front page is the live site, not the sign-in page");
  });

  await step(P, "another day published: the band links to it", page, async () => {
    const put = (id, published) => page.evaluate(async ([eid, on]) => {
      const res = await fetch(`/api/v1/elections/${eid}/live`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ published: on }) });
      return res.status;
    }, [id, published]);
    const days = await page.evaluate(async () => (await fetch("/api/v1/election-days")).json());
    const gov = days.filter((d) => !d.is_test).flatMap((d) => d.elections).find((e) => e.type === "governorship" && !e.is_test);
    check(P, Boolean(gov), "the seed has a real Governorship 2027 on the other day");
    if (!gov) return;
    check(P, (await put(gov.id, true)) === 200, "Governorship 2027 published too");
    const govReady = await untilPrepared(page, gov.id);
    check(P, govReady.ok, govReady.ok ? `its pages prepared within ${govReady.seconds} s` : `Governorship still preparing after 90 s: ${govReady.status}`);
    const v = await browser("live-desk");
    try {
      await v.page.goto(`${BASE}/live`);
      await v.page.getByRole("heading", { name: "INEC beside party agents" }).waitFor({ timeout: 20_000 });
      const also = v.page.getByRole("link", { name: /^Governorship & State House of Assembly · \d{1,2} [A-Z][a-z]{2}$/ });
      await also.waitFor({ timeout: 15_000 });
      check(P, /Also:/.test(await visible(v.page)), `the band says "Also: ${(await also.textContent()).trim()}"`);
      await shot(v.page, "live-also-link");
      await also.click();
      await v.page.waitForURL(/\/live\/\d{4}-\d{2}-\d{2}\/governorship/, { timeout: 15_000 });
      await v.page.getByRole("heading", { name: "INEC beside party agents" }).waitFor({ timeout: 20_000 });
      check(P, true, `the link opens the other day's election (${new URL(v.page.url()).pathname})`);
      const back = v.page.getByRole("link", { name: /^Presidential & National Assembly · \d{1,2} [A-Z][a-z]{2}$/ });
      await back.waitFor({ timeout: 15_000 });
      check(P, true, `and its band links back ("${(await back.textContent()).trim()}")`);
    } finally {
      await within(20_000, "closing the browser", v.ctx.close()).catch(() => {});
    }
    check(P, (await put(gov.id, false)) === 200, "Governorship 2027 switched off again");
    const v2 = await browser("live-desk");
    try {
      await v2.page.goto(`${BASE}/live`);
      await v2.page.getByRole("heading", { name: "INEC beside party agents" }).waitFor({ timeout: 20_000 });
      check(P, !/Also:/.test(await visible(v2.page)), "with nothing published on the other day, no Also link");
    } finally {
      await within(20_000, "closing the browser", v2.ctx.close()).catch(() => {});
    }
  });

  await step(P, "switch off: hidden at once", page, async () => {
    // Visitors have the unit's page open (and its data in their browser cache) when it is switched off.
    const visitors = [];
    try {
    for (const phone of [false, true]) {
      const v = await browser(phone ? "live-phone" : "live-desk", { phone });
      await v.page.goto(`${BASE}${unitPath ?? "/live"}`);
      await v.page.getByText("Party agents' sheet checked").waitFor({ timeout: 20_000 });
      visitors.push([phone ? "phone" : "desk", v]);
    }
    await page.goto(`${BASE}/room/elections`);
    await page.getByRole("button", { name: "New election day" }).waitFor();
    await pickDay(page, /^Presidential/);
    const box = page.getByLabel("Publish on the live site");
    await box.waitFor({ timeout: 15_000 });
    await box.click();
    await page.getByText(/is off the live site\./).waitFor({ timeout: 30_000 });
    const offAt = Date.now();
    const said = await page.getByText("Not published on the live site.").first().waitFor({ timeout: 15_000 }).then(() => true, () => false);
    check(P, said, "Elections says it is not published");
    for (const [tag, v] of visitors) {
      const t0 = Date.now();
      await v.page.reload();
      // At once: the page's own load time only, never a cache's lifetime.
      const ok = await v.page.getByText("Figures start here when publishing opens.").waitFor({ timeout: 8_000 }).then(() => true, () => false);
      const t = await visible(v.page);
      check(P, ok && /Not published yet/.test(t) && !/INEC beside party agents/.test(t),
        `${tag}: reloaded ${Math.round((t0 - offAt) / 1000)} s after switching off, the unit's page says Not published yet (${ok ? `${Date.now() - t0} ms` : "still showing figures"})`);
      await shot(v.page, `live-${tag}-7-not-published`);
    }
    } finally {
      // Closed even when a check stops the step, or the walk never ends.
      for (const [, v] of visitors) await v.ctx.close().catch(() => {});
    }
    const r = await page.evaluate(async (path) => (await fetch(path)).status, `/api/v1/live/pages/${(unitPath ?? "").replace(/^\/live\//, "")}`);
    check(P, r === 404, `its data is gone at once (${r})`);
  });
  for (const x of problems) if (!x.startsWith("dialog")) note(P, `room: ${x}`);
  await within(20_000, "closing the browser", ctx.close()).catch(() => {});
}

const PHASES = { setup, agent, ward, room, staff, exec: executive, live };
const chosen = process.argv.slice(2).length ? process.argv.slice(2) : Object.keys(PHASES);
for (const p of chosen) {
  console.log(`== ${p}`);
  try {
    await PHASES[p]();
  } catch (e) {
    check(p, false, `stopped: ${String(e.message).split("\n").slice(0, 3).join(" / ")}`);
    if (current) {
      await shot(current, `${p}-stopped`).catch(() => {});
      const s = await seen(current, { text: 1200 }).catch(() => null);
      if (s) console.log(mask(JSON.stringify({ url: s.url, alerts: s.alerts, fields: s.fields, text: s.text.slice(-900) })));
    }
  }
}
writeFileSync(`${WORK}/findings.json`, JSON.stringify(findings, null, 1));
