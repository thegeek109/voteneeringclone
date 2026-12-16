"use client";

/**
 * Which election the Overview and Results screens show (?election=<id>), and
 * the list it is picked from. While GET /elections does
 * not exist yet (404) the sample elections are used, and then every figure on
 * the page comes from the sample too: the API is never asked about a sample
 * election.
 */
import { fixtureElections, type StaffElection } from "../election-day/fixture";
import { pickElection } from "./elections";
import { usePolled, type Polled } from "./use-summary";

export interface RoomElection {
  list: Polled<StaffElection[]>;
  selected: StaffElection | null;
  /** The list has loaded or failed: the summary can be asked for. */
  ready: boolean;
  /** The list is the built-in sample. */
  sample: boolean;
}

export function useRoomElection(requested: string | null): RoomElection {
  const list = usePolled<StaffElection[]>("/elections", () => fixtureElections(), 0);
  return {
    list,
    selected: pickElection(list.data ?? [], requested),
    ready: list.data !== null || list.error !== null,
    sample: list.sample,
  };
}
