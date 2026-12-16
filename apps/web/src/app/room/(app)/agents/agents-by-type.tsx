"use client";

import { useSearchParams } from "next/navigation";
import { parseAgentType } from "@/lib/collation/collation";
import { AgentsView } from "./agents-view";
import { AgentTypeTabs, CoalitionAgentsView } from "./coalition-agents-view";

/**
 * The Agents screen: three agent types as tabs (?type=). Polling unit is the
 * default and shows the existing screen, unchanged; ward and local government
 * coalition agents have their own lists.
 */
export function AgentsByType() {
  const type = parseAgentType(useSearchParams().get("type"));
  return (
    <>
      <AgentTypeTabs current={type} />
      {type === "polling_unit" ? <AgentsView /> : <CoalitionAgentsView key={type} level={type} />}
    </>
  );
}
