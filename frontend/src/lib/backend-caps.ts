/**
 * Mirrors of backend sanity caps used by form validation.
 *
 * Single module so the duplicated literals cannot drift silently; the
 * parity test asserts these against shared/openapi.json (the generated
 * contract), which CI already keeps in lockstep with the backend.
 */

// models.MAX_ANIMAL_TAG_LENGTH (animals tag, kid tags).
export const MAX_ANIMAL_TAG_LENGTH = 50;
// models.MAX_TASK_TITLE_LENGTH.
export const MAX_TASK_TITLE_LENGTH = 200;
// models.MAX_RECUR_DAYS (task recurrence).
export const MAX_RECUR_DAYS = 3650;
// models.MAX_AGE_MONTHS (purchase average age).
export const MAX_AGE_MONTHS = 240;
// models.MAX_BATCH_COUNT (animals per purchase batch).
export const MAX_BATCH_COUNT = 1000;
// schemas.purchases.MAX_TRANSPORT_HOURS (market-to-farm journey ceiling,
// mirroring the ck_purchase_batches_transport_hours CHECK 0–240).
export const MAX_TRANSPORT_HOURS = 240;
// models.MAX_WITHDRAWAL_DAYS (health event withdrawal window).
export const MAX_WITHDRAWAL_DAYS = 730;
// schemas.common.MAX_FREE_TEXT_LENGTH (notes fields).
export const MAX_FREE_TEXT_LENGTH = 4000;
// simulation.assumptions.MAX_WEIGHT_KG: the WeightKg ceiling on every live
// weight in a simulation document, and the cap on the adult buck's floor
// (male_yearling_weight_kg, planning-17).
export const MAX_SIMULATION_WEIGHT_KG = 1000;
// medicine-register (models/medicine_reference): a course's longest length,
// the products one handling links, and how many days after a record's date its
// doses may be given (HealthEventIn.course_days, product_ids, dosed_on).
export const MAX_COURSE_DAYS = 30;
export const MAX_PRODUCTS_PER_RECORD = 4;
export const DOSED_ON_MAX_LAG_DAYS = 30;
