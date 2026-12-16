"use client";

import { useId } from "react";
import MAP from "@/data/nigeria-states.json";
import { cn } from "@/lib/cn";
import {
  areaStatus,
  fmt,
  mapCell,
  metricPct,
  metricWords,
  rampLabels,
  sortBehind,
  type AreaRow,
  type Metric,
} from "@/lib/situation/situation";

type Shape = { d: string; cx: number; cy: number };
const SHAPES = (MAP as { w: number; h: number; s: Record<string, Shape> }).s;
const VIEW = `0 0 ${(MAP as { w: number }).w} ${(MAP as { h: number }).h}`;

// States big enough on the map for their name (the rest are named in the list and to screen readers).
const LABELLED = new Set([
  "Kebbi", "Niger", "Kwara", "Ogun", "Oyo", "Borno", "Adamawa", "Taraba", "Benue", "Sokoto", "Zamfara", "Yobe",
  "Katsina", "Jigawa", "Ondo", "Delta", "Rivers", "Edo", "Bauchi", "Plateau", "Kogi", "Kaduna", "Kano",
]);

const STEP_FILL = ["fill-sr-step-0", "fill-sr-step-1", "fill-sr-step-2", "fill-sr-step-3", "fill-sr-step-4"];
const STEP_INK = ["fill-sr-step-ink-0", "fill-sr-step-ink-1", "fill-sr-step-ink-2", "fill-sr-step-ink-3", "fill-sr-step-ink-4"];
const STEP_STROKE = ["stroke-sr-step-0", "stroke-sr-step-1", "stroke-sr-step-2", "stroke-sr-step-3", "stroke-sr-step-4"];
const STEP_BG = ["bg-sr-step-0", "bg-sr-step-1", "bg-sr-step-2", "bg-sr-step-3", "bg-sr-step-4"];

export function MapKey({ metric, className }: { metric: Metric; className?: string }) {
  return (
    <ul aria-label="Map key" className={cn("m-0 flex list-none flex-wrap items-center gap-x-3 gap-y-1 p-0 text-xs text-sr-stage-muted", className)}>
      {rampLabels(metric).map((label, i) => (
        <li key={label} className="flex items-center gap-1.5">
          <span aria-hidden="true" className={cn("size-3.5 rounded-[3px]", STEP_BG[i])} />
          {label}
        </li>
      ))}
      <li className="flex items-center gap-1.5">
        <span aria-hidden="true" className="size-3.5 rounded-[3px] border border-sr-off-line bg-sr-off" />
        Not voting
      </li>
      <li className="flex items-center gap-1.5">
        <span aria-hidden="true" className="size-3.5 rounded-full border-2 border-sr-accent" />
        Behind the national rate
      </li>
    </ul>
  );
}

/** The real Nigeria map, one shape per state, coloured by the metric. Every
 * state is a button (Tab, Enter or Space); "View as list" shows the same
 * states as a table. */
export function NigeriaMap({
  rows,
  metric,
  selected,
  onSelect,
  asList,
  only,
  className,
  big = false,
  fill = false,
}: {
  rows: AreaRow[];
  metric: Metric;
  selected: string | null;
  onSelect?: (name: string) => void;
  asList: boolean;
  /** One state alone (a State page): its outline fills the stage. */
  only?: string;
  className?: string;
  big?: boolean;
  /** Fill the height it is given (the wall screen); otherwise at most 640 px tall. */
  fill?: boolean;
}) {
  const byName = new Map(rows.map((r) => [r.name, r]));
  const captionId = useId();
  if (asList) return <StateList rows={rows} metric={metric} selected={selected} onSelect={onSelect} />;

  const names = only ? [only] : Object.keys(SHAPES);
  const view = only && SHAPES[only] ? boxOf(SHAPES[only].d) : VIEW;
  const fontSize = big ? 17 : 14;
  return (
    <figure className={cn("m-0", className)}>
      <svg
        viewBox={view}
        role="group"
        aria-labelledby={captionId}
        className={fill ? "block h-full w-full" : "block h-auto max-h-[640px] w-full"}
      >
        {names.map((name) => {
          const shape = SHAPES[name];
          if (!shape) return null;
          const cell = mapCell(byName.get(name), name, metric);
          const fill = cell.step == null ? "fill-sr-off" : STEP_FILL[cell.step];
          const pick = onSelect ? () => onSelect(name) : undefined;
          return (
            <path
              key={name}
              d={shape.d}
              className={cn(fill, "stroke-sr-stage outline-none focus-visible:stroke-sr-accent", onSelect && "cursor-pointer")}
              strokeWidth={only ? 3 : 1.4}
              strokeLinejoin="round"
              role={onSelect ? "button" : "img"}
              tabIndex={onSelect ? 0 : undefined}
              aria-label={cell.text}
              aria-pressed={onSelect ? selected === name : undefined}
              onClick={pick}
              onKeyDown={
                pick
                  ? (e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        pick();
                      }
                    }
                  : undefined
              }
            />
          );
        })}
        {selected && SHAPES[selected] && !only ? (
          <path d={SHAPES[selected].d} fill="none" className="stroke-sr-accent" strokeWidth={3.5} strokeLinejoin="round" pointerEvents="none" />
        ) : null}
        {/* Rings first, then every label on top with a halo in its state's colour, so a ring never covers a name. */}
        {!only
          ? names.map((name) => {
              const shape = SHAPES[name];
              return byName.get(name)?.behind ? (
                <circle key={`r-${name}`} cx={shape.cx} cy={shape.cy} r={big ? 24 : 20} fill="none" className="stroke-sr-accent" strokeWidth={3} pointerEvents="none" aria-hidden="true" />
              ) : null;
            })
          : null}
        {!only
          ? names.map((name) => {
              if (!LABELLED.has(name)) return null;
              const shape = SHAPES[name];
              const cell = mapCell(byName.get(name), name, metric);
              return (
                <text
                  key={`l-${name}`}
                  x={shape.cx}
                  y={shape.cy}
                  textAnchor="middle"
                  dominantBaseline="central"
                  fontSize={fontSize}
                  fontWeight={700}
                  paintOrder="stroke"
                  strokeWidth={big ? 5 : 4}
                  strokeLinejoin="round"
                  pointerEvents="none"
                  aria-hidden="true"
                  className={cell.step == null ? "fill-sr-off-ink stroke-sr-off" : cn(STEP_INK[cell.step], STEP_STROKE[cell.step])}
                >
                  {name}
                </text>
              );
            })
          : null}
      </svg>
      <figcaption id={captionId} className="sr-only">
        Map of {only ?? "Nigeria by state"}, coloured by the share {metricWords(metric)}. Agent-reported.
      </figcaption>
    </figure>
  );
}

function StateList({
  rows,
  metric,
  selected,
  onSelect,
}: {
  rows: AreaRow[];
  metric: Metric;
  selected: string | null;
  onSelect?: (name: string) => void;
}) {
  const sorted = sortBehind(rows, metric);
  return (
    <div className="max-h-[640px] overflow-auto rounded-lg border border-sr-stage-line">
      <table className="w-full border-collapse text-sm text-sr-stage-ink">
        <caption className="sr-only">States, furthest behind first. Agent-reported.</caption>
        <thead className="sticky top-0 bg-sr-stage">
          <tr className="text-left text-xs text-sr-stage-muted">
            <th scope="col" className="px-3 py-2 font-bold">State</th>
            <th scope="col" className="px-3 py-2 text-right font-bold">Units</th>
            <th scope="col" className="px-3 py-2 text-right font-bold">{metric === "arrived" ? "Agents arrived" : "Results in"}</th>
            <th scope="col" className="px-3 py-2 font-bold">Status</th>
          </tr>
        </thead>
        <tbody>
          {sorted.map((r) => {
            const st = areaStatus(r, metric);
            const voting = r.votes_here && r.counts.polling_units > 0;
            return (
              <tr key={r.code} className={cn("border-t border-sr-stage-line", selected === r.name && "bg-sr-stage-track")}>
                <th scope="row" className="px-3 py-1.5 text-left font-bold">
                  {onSelect ? (
                    <button
                      type="button"
                      onClick={() => onSelect(r.name)}
                      aria-pressed={selected === r.name}
                      className="min-h-11 text-left font-bold text-sr-stage-ink underline-offset-2 hover:underline"
                    >
                      {r.name}
                    </button>
                  ) : (
                    r.name
                  )}
                </th>
                <td className="px-3 py-1.5 text-right font-mono">{voting ? fmt(r.counts.polling_units) : "—"}</td>
                <td className="px-3 py-1.5 text-right font-mono">{voting ? `${Math.round(metricPct(r.counts, metric))}%` : "—"}</td>
                <td className="px-3 py-1.5">
                  <span className={cn("font-bold", st.tone === "warn" && "text-sr-warn", st.tone === "ok" && "text-sr-step-3")}>{st.label}</span>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/** The bounding box of one outline, with a margin, as a viewBox. */
function boxOf(d: string): string {
  const nums = d.match(/-?\d+(\.\d+)?/g)?.map(Number) ?? [];
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (let i = 0; i + 1 < nums.length; i += 2) {
    x0 = Math.min(x0, nums[i]);
    x1 = Math.max(x1, nums[i]);
    y0 = Math.min(y0, nums[i + 1]);
    y1 = Math.max(y1, nums[i + 1]);
  }
  const m = Math.max(x1 - x0, y1 - y0) * 0.06;
  return `${(x0 - m).toFixed(1)} ${(y0 - m).toFixed(1)} ${(x1 - x0 + 2 * m).toFixed(1)} ${(y1 - y0 + 2 * m).toFixed(1)}`;
}

export function hasShape(name: string): boolean {
  return Boolean(SHAPES[name]);
}
