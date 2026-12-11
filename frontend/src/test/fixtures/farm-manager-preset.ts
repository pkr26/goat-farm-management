/**
 * The MANAGER preset as backend/app/permissions.py seeds it since ui-bug-01
 * (UI decisions 2 and 3): every daily operation, no Plan (simulation.view),
 * no Money (finance.view), no team admin. Tests that render a page as a
 * Farm Manager import it instead of copying the list.
 */
export const FARM_MANAGER_PRESET: readonly string[] = [
  "dashboard.view",
  "animals.view",
  "animals.create",
  "animals.move",
  "animals.weight",
  "animals.status",
  "buckets.view",
  "breeding.view",
  "breeding.manage",
  "kidding.view",
  "kidding.manage",
  "health.view",
  "health.manage",
  "purchases.view",
  "purchases.manage",
  "feeding.view",
  "feeding.manage",
  "feeding.rations",
  "tasks.view",
  "tasks.view_all",
  "tasks.create",
  "tasks.complete",
  "tasks.verify",
  "reports.view",
];

/** What the owner's Give back on the Team page re-adds. */
export const PLAN_AND_MONEY: readonly string[] = ["finance.view", "simulation.view"];
