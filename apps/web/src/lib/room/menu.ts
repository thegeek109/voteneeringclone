/**
 * The situation room's side menu: which groups and items each role sees.
 * Only screens that exist are listed. Coordinators see no Admin group; the
 * legal team sees only the legal desk, incidents (read only), the INEC
 * comparison and evidence; executives only their dashboard.
 * The API enforces all of this on every request; the menu only reflects it.
 *
 * No "@/" imports: the Node test runner loads this file directly.
 */

export type MenuRole = "coordinator" | "admin" | "super_admin" | "legal" | "executive";

export type MenuIcon =
  | "overview"
  | "results"
  | "review"
  | "agents"
  | "incidents"
  | "escalations"
  | "evidence"
  | "inec"
  | "setup"
  | "elections"
  | "staff"
  | "demo";

export interface MenuItem {
  id: string;
  label: string;
  href: string;
  icon: MenuIcon;
  /** Shows a count (open "act now" escalations). */
  badge?: "act_now" | "danger";
  /** Other pages this item stands for (the earlier INEC page under the new one). */
  also?: string[];
}

export interface MenuGroup {
  name: string;
  items: MenuItem[];
}

export function menuFor(role: MenuRole, opts: { demo?: boolean } = {}): MenuGroup[] {
  if (role === "executive") {
    // Executives see one page: the executive dashboard (spec 8.24).
    return [{ name: "Executive", items: [{ id: "executive", label: "My race", href: "/room/executive", icon: "overview" }] }];
  }
  if (role === "legal") {
    return [
      {
        name: "Legal",
        items: [
          { id: "legal", label: "Legal desk", href: "/room/legal", icon: "escalations", badge: "act_now" },
          { id: "incidents", label: "Incidents", href: "/room/incidents", icon: "incidents", badge: "danger" },
          { id: "inec", label: "INEC comparison", href: "/room/inec", icon: "inec" },
          { id: "evidence", label: "Evidence", href: "/room/evidence", icon: "evidence" },
        ],
      },
    ];
  }
  const groups: MenuGroup[] = [
    {
      name: "Monitor",
      items: [
        { id: "overview", label: "Overview", href: "/room/overview", icon: "overview" },
        { id: "results", label: "Results", href: "/room/results", icon: "results" },
        { id: "ward-results", label: "Ward results", href: "/room/ward-results", icon: "results" },
        { id: "lga-results", label: "Local government results", href: "/room/lga-results", icon: "results" },
        { id: "review", label: "Review queue", href: "/room/flags", icon: "review" },
        { id: "wrong-uploads", label: "Wrong uploads", href: "/room/wrong-uploads", icon: "review" },
      ],
    },
    {
      name: "Field",
      items: [
        { id: "agents", label: "Agents", href: "/room/agents", icon: "agents" },
        { id: "incidents", label: "Incidents", href: "/room/incidents", icon: "incidents", badge: "danger" },
      ],
    },
    {
      name: "Records",
      items: [
        { id: "escalations", label: "Escalations", href: "/room/legal", icon: "escalations", badge: "act_now" },
        { id: "evidence", label: "Evidence", href: "/room/evidence", icon: "evidence" },
        { id: "inec", label: "INEC comparison", href: "/room/inec-comparison", icon: "inec", also: ["/room/inec"] },
      ],
    },
  ];
  if (role === "admin" || role === "super_admin") {
    groups.push({
      name: "Admin",
      items: [
        { id: "setup", label: "Setup", href: "/room/setup?tab=pus", icon: "setup" },
        { id: "elections", label: "Elections", href: "/room/elections", icon: "elections" },
        { id: "staff", label: "Staff", href: "/room/staff", icon: "staff" },
      ],
    });
  }
  if (opts.demo) {
    // Demo builds only (never a real deployment).
    groups.push({ name: "Demo", items: [{ id: "demo", label: "More screens (demo)", href: "/demo", icon: "demo" }] });
  }
  return groups;
}

/** The item for this page: the longest matching path, then the Setup tab. */
export function currentItem(groups: MenuGroup[], pathname: string, search = ""): string | null {
  void search;
  let best: { id: string; score: number } | null = null;
  for (const item of groups.flatMap((g) => g.items)) {
    for (const path of [item.href.split("?")[0], ...(item.also ?? [])]) {
      if (!(pathname === path || pathname.startsWith(`${path}/`))) continue;
      if (!best || path.length > best.score) best = { id: item.id, score: path.length };
    }
  }
  return best?.id ?? null;
}

/** Short badge text for a count, or null to show none. */
export function badgeText(count: number | null | undefined): string | null {
  if (!count || count <= 0) return null;
  return count > 99 ? "99+" : String(count);
}
