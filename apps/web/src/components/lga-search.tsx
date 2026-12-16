"use client";

import { useEffect, useId, useState } from "react";
import { api, ApiError } from "@/lib/api/client";
import type { Area } from "@/lib/api/types";
import { areaSearchReady, AREA_SEARCH_LIMIT, lgaLabel, lgaSearchPath } from "@/lib/areas/search";
import { areaName } from "@/lib/format/area";

/**
 * Choose an LGA by typing part of its name or its state's (nationally 774,
 * so never one long dropdown). The API keeps a coordinator to their own area.
 */
export function LgaSearch({
  value,
  onChange,
  label = "LGA",
}: {
  value: Area | null;
  onChange: (lga: Area | null) => void;
  label?: string;
}) {
  const id = useId();
  const [text, setText] = useState("");
  const [found, setFound] = useState<{ q: string; items: Area[] } | null>(null);
  const [error, setError] = useState<string | null>(null);

  const q = text.trim();
  useEffect(() => {
    if (value || !areaSearchReady(q)) return;
    let stale = false;
    const t = setTimeout(() => {
      api<Area[]>(lgaSearchPath(q)).then(
        (items) => {
          if (stale) return;
          setFound({ q, items });
          setError(null);
        },
        (e: unknown) => !stale && setError(e instanceof ApiError ? e.message : String(e)),
      );
    }, 200);
    return () => {
      stale = true;
      clearTimeout(t);
    };
  }, [q, value]);

  if (value) {
    return (
      <div className="flex min-w-[200px] flex-1 flex-col gap-1.5 text-[13px] font-bold text-ink-muted">
        <span id={`${id}-label`}>{label}</span>
        <div className="flex min-h-11 items-center gap-3 rounded-xl border-[1.5px] border-line bg-surface px-3">
          <span aria-labelledby={`${id}-label`} className="mr-auto text-[15px] font-semibold text-ink">
            {lgaLabel(value, areaName)}
          </span>
          <button
            type="button"
            onClick={() => {
              setText("");
              setFound(null);
              onChange(null);
            }}
            className="min-h-11 text-sm font-bold text-brand"
          >
            Change
          </button>
        </div>
      </div>
    );
  }

  const items = found && found.q === q && areaSearchReady(q) ? found.items : null;
  return (
    <div className="flex min-w-[200px] flex-1 flex-col gap-1.5 text-[13px] font-bold text-ink-muted">
      <label htmlFor={`${id}-q`}>{label}</label>
      <input
        id={`${id}-q`}
        type="search"
        role="combobox"
        aria-expanded={!!items}
        aria-controls={`${id}-list`}
        aria-autocomplete="list"
        autoComplete="off"
        placeholder="Type an LGA or state"
        value={text}
        onChange={(e) => setText(e.target.value)}
        className="min-h-11 rounded-xl border-[1.5px] border-line bg-surface px-3 text-[15px] font-semibold text-ink"
      />
      {error ? <p className="m-0 font-semibold text-alert-fg">Could not search: {error}</p> : null}
      {items ? (
        items.length === 0 ? (
          <p className="m-0 font-semibold">No LGA or state matches “{q}”.</p>
        ) : (
          <ul
            id={`${id}-list`}
            role="listbox"
            aria-label={`LGAs matching ${q}`}
            className="m-0 flex max-h-72 list-none flex-col overflow-y-auto rounded-xl border border-line bg-surface p-1"
          >
            {items.map((l) => (
              <li key={l.id} role="option" aria-selected={false}>
                <button
                  type="button"
                  onClick={() => onChange(l)}
                  className="flex min-h-11 w-full items-center justify-between gap-3 rounded-lg px-3 text-left text-[15px] font-semibold text-ink hover:bg-surface-sunken"
                >
                  <span>{lgaLabel(l, areaName)}</span>
                  <span className="font-mono text-xs text-ink-muted">{l.polling_units.toLocaleString("en-US")} PUs</span>
                </button>
              </li>
            ))}
            {items.length >= AREA_SEARCH_LIMIT ? (
              <li className="px-3 py-2 text-xs font-semibold">Showing the first {AREA_SEARCH_LIMIT}: type more to narrow it.</li>
            ) : null}
          </ul>
        )
      ) : (
        <p className="m-0 text-xs font-semibold">Type at least 2 letters.</p>
      )}
    </div>
  );
}
