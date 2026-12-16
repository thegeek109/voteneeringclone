import { cn } from "@/lib/cn";
import { splitPuCodes } from "@/lib/format/pu-code";

/** A PU code, never broken across lines ("19-21-01-012", not "19-21-" / "01-012"). */
export function PuCode({ code, className }: { code: string; className?: string }) {
  return <span className={cn("whitespace-nowrap font-mono font-semibold", className)}>{code}</span>;
}

/** Text from the server with PU codes in it: each code kept on one line, the rest wraps as usual. */
export function WithPuCodes({ text }: { text: string }) {
  return (
    <>
      {splitPuCodes(text).map((p, i) =>
        p.code ? (
          <span key={i} className="whitespace-nowrap">
            {p.text}
          </span>
        ) : (
          p.text
        ),
      )}
    </>
  );
}
