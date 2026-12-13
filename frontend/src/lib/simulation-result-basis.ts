import type { SimulationAssumptions, ViabilityMetrics } from "@/api/generated/models";
import type { MessageKey, TFn } from "@/lib/i18n";

/** Optional keys whose explicit null the server reads differently from an
 * absent key (backend/tests/test_planning_15_independent.py
 * PRESENCE_SENSITIVE). An absent sales.festival_months_anchor (a document
 * older than the key) lets the server infer whether the festival list is the
 * Bakrid calendar; null says the list is the user's own (planning-01). */
const PRESENCE_SENSITIVE_KEYS: ReadonlySet<string> = new Set(["sales.festival_months_anchor"]);

/** Keys sorted, and keys whose value is null or undefined dropped at every
 * depth. Every nullable assumption defaults to None on the server, so an
 * absent key and an explicit null are the same input: the server's echo
 * spells them as null while the editor often leaves them out. A change from
 * a real value to null still changes the identity, because the value itself
 * leaves it. Array elements keep their positions, and an empty list stays a
 * value (an explicit "none"), not an absence. The null of a presence-
 * sensitive key stays in the identity. */
function canonical(value: unknown, path = ""): unknown {
  if (Array.isArray(value)) return value.map((item) => canonical(item, `${path}[]`));
  if (value !== null && typeof value === "object") {
    return Object.fromEntries(Object.entries(value)
      .filter(([key, item]) => item !== undefined &&
        (item !== null || PRESENCE_SENSITIVE_KEYS.has(path ? `${path}.${key}` : key)))
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([key, item]) => [key, canonical(item, path ? `${path}.${key}` : key)]));
  }
  return value;
}

/** Compare complete execution snapshots independent of object property order
 * and of how an absent optional value is spelled. */
export function assumptionsIdentity(assumptions: SimulationAssumptions): string {
  return JSON.stringify(canonical({ ...assumptions, events: assumptions.events ?? [] }));
}

/** Old results remain readable; explicit ambiguous/unproven values are withheld. */
export function assessedIrr(metrics: ViabilityMetrics): number | null {
  return metrics.irr_status && metrics.irr_status !== "unique" ? null : metrics.irr;
}

const IRR_LABELS: Record<string, MessageKey> = {
  unique: "simulation.irr.unique", multiple_roots: "simulation.irr.multiple_roots",
  no_root: "simulation.irr.no_root", indeterminate: "simulation.irr.indeterminate",
  not_assessed: "simulation.irr.not_assessed",
};
const NLM_LABELS: Record<string, MessageKey> = {
  ineligible: "simulation.nlm.ineligible", unsupported_unit: "simulation.nlm.unsupported_unit",
  eligible_cost_unknown: "simulation.nlm.eligible_cost_unknown", estimate_only: "simulation.nlm.estimate_only",
  approved_unscheduled: "simulation.nlm.approved_unscheduled", approved_scheduled: "simulation.nlm.approved_scheduled",
  not_assessed: "simulation.nlm.not_assessed",
};
export function irrStatusLabel(status: string | undefined, t: TFn): string {
  return t(IRR_LABELS[status ?? "not_assessed"] ?? "simulation.irr.not_assessed");
}
export function nlmStatusLabel(status: string | undefined, t: TFn): string {
  return t(NLM_LABELS[status ?? "not_assessed"] ?? "simulation.nlm.not_assessed");
}
