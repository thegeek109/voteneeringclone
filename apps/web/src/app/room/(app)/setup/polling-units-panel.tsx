"use client";

import { useState } from "react";
import { Button, Notice } from "@/components/ui";
import { ApiError, upload } from "@/lib/api/client";
import type { PollingUnitImport } from "@/lib/api/types";
import { formatCount } from "@/lib/format/number";
import { FileButton, RowErrors, StatChips } from "./import-report";

const COLUMNS: Array<[string, string, string]> = [
  ["LGA", "lga_name", "Required"],
  ["Ward", "ward_name", "Required"],
  ["PU code", "pu_code", "Required"],
  ["PU name", "pu_name", "Required"],
  ["Registered voters", "registered_voters or reg_voters", "Needed"],
  ["Latitude", "latitude or lat", "Optional"],
  ["Longitude", "longitude or lng", "Optional"],
];

/** Upload → check (dry run) → "Import the good rows". */
export function PollingUnitsPanel({ onImported }: { onImported: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [check, setCheck] = useState<PollingUnitImport | null>(null);
  const [done, setDone] = useState<PollingUnitImport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function choose(f: File) {
    setFile(f);
    setCheck(null);
    setDone(null);
    setError(null);
    setBusy(true);
    try {
      setCheck(await upload<PollingUnitImport>("/polling-units/import?dry_run=true", f));
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function importGood() {
    if (!file) return;
    setError(null);
    setBusy(true);
    try {
      const result = await upload<PollingUnitImport>("/polling-units/import?dry_run=false", file);
      setDone(result);
      setCheck(null);
      onImported();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  const report = check ?? done;
  const good = report ? report.created + report.updated + report.unchanged : 0;

  return (
    <section className="flex flex-wrap items-start gap-6">
      <div className="min-w-0 flex-[3_1_560px] overflow-hidden rounded-[14px] border border-line bg-surface">
        <div className="flex flex-wrap items-center gap-3 px-5 pb-3 pt-[18px]">
          <div className="mr-auto flex flex-col gap-0.5">
            <h2 className="text-lg font-extrabold">Polling units</h2>
            <span className="font-mono text-[13px] text-ink-muted">
              {file ? `${file.name}${report ? ` · ${formatCount(report.rows)} rows` : ""}` : "No file chosen"}
            </span>
          </div>
          <FileButton
            label={file ? "Choose another file" : "Choose CSV file"}
            disabled={busy}
            onFile={(f) => void choose(f)}
          />
        </div>

        <div className="flex flex-col gap-3 px-5 pb-4">
          {busy ? (
            <p role="status" className="text-sm text-ink-muted">
              {check ? "Importing…" : "Checking the file…"}
            </p>
          ) : null}
          {error ? <Notice tone="error">{error}</Notice> : null}
          {done ? (
            <Notice tone="ok">
              <strong>Imported.</strong> {formatCount(done.created)} new,{" "}
              {formatCount(done.updated)} changed, {formatCount(done.unchanged)} unchanged.
              {done.rows_with_errors > 0
                ? ` ${formatCount(done.rows_with_errors)} rows were left out; fix them in the file and import it again.`
                : ""}
            </Notice>
          ) : null}
          {report ? (
            <>
              <StatChips
                stats={[
                  { n: good, label: check ? "ready to import" : "imported", tone: "ok" },
                  { n: report.rows_with_errors, label: "need attention", tone: report.rows_with_errors ? "warning" : "plain" },
                  { n: report.lgas_created, label: "new LGAs", tone: "plain" },
                  { n: report.wards_created, label: "new wards", tone: "plain" },
                ]}
              />
              <p className="text-[13px] text-ink-muted">
                {formatCount(report.created)} new · {formatCount(report.updated)} changed ·{" "}
                {formatCount(report.unchanged)} unchanged
                {report.not_in_file > 0
                  ? ` · ${formatCount(report.not_in_file)} polling units we already hold are not in this file; they are kept.`
                  : ""}
              </p>
            </>
          ) : null}
        </div>

        {report ? <RowErrors errors={report.errors} total={report.error_count} /> : null}

        {check ? (
          <div className="flex flex-wrap items-center gap-2.5 border-t border-line px-5 pb-5 pt-4">
            <Button onClick={() => void importGood()} disabled={busy || good === 0}>
              Import the good rows
            </Button>
            <span className="text-[13px] text-ink-muted">
              Rows with problems are left out until you fix them. Nothing is deleted.
            </span>
          </div>
        ) : null}
      </div>

      <aside className="flex flex-[1_1_340px] flex-col rounded-[14px] border border-line bg-surface">
        <h2 className="px-5 pb-2.5 pt-[18px] text-lg font-extrabold">Columns we read</h2>
        {COLUMNS.map(([field, col, req]) => (
          <div key={field} className="flex items-center gap-2.5 border-t border-line-soft px-5 py-2.5">
            <span className="flex-1 text-sm font-semibold">{field}</span>
            <span className="rounded-lg border border-line bg-surface-sunken px-2.5 py-1 font-mono text-[13px]">
              {col}
            </span>
            <span className="w-16 text-right text-xs text-ink-muted">{req}</span>
          </div>
        ))}
        <p className="border-t border-line px-5 pb-[18px] pt-3.5 text-[13px] leading-snug text-ink-muted">
          Polling-unit codes are read as text, so <span className="font-mono">31-12-02-006</span>{" "}
          keeps its zeros (<span className="font-mono">031-12-02-006</span> is read as the same code). A code like <span className="font-mono">31-12-2-6</span> (what a
          spreadsheet does to codes) is refused, not guessed. Latitude and longitude are optional;
          they only help the check-in distance.
        </p>
      </aside>
    </section>
  );
}
