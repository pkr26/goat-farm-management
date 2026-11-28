/**
 * The grouped feed reminder (feeding-05): one FEED_REORDER duty per farm for
 * the Farm Manager, titled by how many ingredients are below their alert
 * level. The backend keeps it in step with the stock and closes it by itself
 * (DONE, no completing user, a `system_note` in its title_args) once nothing
 * is low.
 *
 * Its rows link to the stock page filtered to the low items. That link is a
 * client affordance, not the duty's `action_url`: the duty still closes with
 * Done or Skip, never through a form.
 */

export const FEED_REORDER_CATEGORY = "FEED_REORDER";

/** The stock page showing only the items below their alert level. */
export const LOW_STOCK_PATH = "/feeding/inventory?low=1";

/** Query flag the stock page reads (`?low=1`). */
export const LOW_STOCK_PARAM = "low";

export interface FeedReorderDutyShape {
  category: string;
  status: string;
  completed_by_id?: number | null;
  title_args?: Record<string, unknown> | null;
}

export function isFeedReorderDuty(task: Pick<FeedReorderDutyShape, "category">): boolean {
  return task.category === FEED_REORDER_CATEGORY;
}

/** Closed by the app because stock went back above every alert level. */
export function closedByStockRecovery(task: FeedReorderDutyShape): boolean {
  return (
    isFeedReorderDuty(task) &&
    task.status === "DONE" &&
    (task.completed_by_id ?? null) === null &&
    typeof task.title_args?.system_note === "string"
  );
}
