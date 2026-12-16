import { cn } from "@/lib/cn";

/**
 * The Voteneering mark: a shield with a gold tick. On light backgrounds the
 * shield is navy with a cream inner line; on navy it is white with a navy
 * inner line. The same paths make the favicon and the app icons.
 */
export function VoteneeringMark({
  onNavy = false,
  size = 38,
  label = "Voteneering",
  animate = false,
  className,
}: {
  onNavy?: boolean;
  /** Width in px; the height follows the 38 x 44 shape. */
  size?: number;
  /** Accessible name; pass "" when text beside it already says Voteneering. */
  label?: string;
  /** Draw the tick once (the sign-in page). Off with reduced motion. */
  animate?: boolean;
  className?: string;
}) {
  const shield = onNavy ? "#FFFFFF" : "#0C2D52";
  const inner = onNavy ? "#0C2D52" : "#FBFAF7";
  return (
    <svg
      width={size}
      height={Math.round((size * 44) / 38)}
      viewBox="0 0 38 44"
      className={cn("flex-none", className)}
      {...(label ? { role: "img", "aria-label": label } : { "aria-hidden": true })}
    >
      <path d="M19 2 L35 8 V21 C35 32 28 39 19 42 C10 39 3 32 3 21 V8 Z" fill={shield} />
      <path
        d="M19 6.5 L31 11 V21 C31 29.5 25.8 35 19 37.6 C12.2 35 7 29.5 7 21 V11 Z"
        fill="none"
        stroke={inner}
        strokeWidth="1.6"
      />
      <path
        d="M11 22 L17 28 L33 9"
        fill="none"
        stroke="#F2B532"
        strokeWidth="5"
        strokeLinecap="round"
        strokeLinejoin="round"
        className={animate ? "vn-draw" : undefined}
      />
    </svg>
  );
}

/** The mark with "VOTENEERING" over a letter-spaced "CONSULT LTD". */
export function VoteneeringLogo({
  onNavy = false,
  size = "md",
  animate = false,
}: {
  onNavy?: boolean;
  size?: "sm" | "md";
  animate?: boolean;
}) {
  const sm = size === "sm";
  return (
    <span className="flex items-center gap-2.5">
      <VoteneeringMark onNavy={onNavy} size={sm ? 30 : 38} label="" animate={animate} />
      <span className="flex flex-col leading-none">
        <span
          className={cn(
            "font-display font-black! tracking-[0.01em]!",
            sm ? "text-[17px]" : "text-[21px]",
            onNavy ? "text-on-navy" : "text-navy-700",
          )}
        >
          VOTENEERING
        </span>
        <span
          className={cn(
            "mt-1 font-bold tracking-[0.42em]",
            sm ? "text-[8px]" : "text-[9.5px]",
            onNavy ? "text-on-navy-muted" : "text-ink-muted",
          )}
        >
          CONSULT LTD
        </span>
      </span>
    </span>
  );
}

/** The thin gold line across the top of every screen. */
export function GoldLine({ className }: { className?: string }) {
  return <div aria-hidden="true" className={cn("h-[3px] flex-none bg-gold", className)} />;
}
