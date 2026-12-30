"use client";

/**
 * The record form's medicine panel (medicine-register): what the server's
 * medicine check (POST /api/health/events/medicine-check) says the record
 * would apply, shown before anyone doses, and the answers the save waits for.
 *
 * - the sale hold and its basis (the label, the goat table, the off-label
 *   rule, a typed name not on the list, a record naming no medicine), and the
 *   goats whose hold differs;
 * - a banned drug (refused unless it was already given), free-text
 *   alternatives ("Which was given?"), the dose day of a backdated record;
 * - each goat's cautions, answered by leaving the drug out for her, leaving
 *   her out, or 'Given anyway'; information notes;
 * - each goat's dose with its weighing and dilution notes, and once for each
 *   product the strength its ml were worked out from, to check against the
 *   bottle's label (round-4 repair); the drench pairs,
 *   the toltrazuril manure heap, the acaricide procedure and test dip, an FMD
 *   vaccine's carcass-blemish caution, and the crew procedures, each written
 *   once in the catalog.
 *
 * The panel never decides a rule: medicineBlocking says which answers are
 * still missing, and the save waits only for those, never for a check that is
 * loading or failed (the server checks again on the write), except the dose
 * day, whose one owner is doseDayState (lib/medicines). Every answer that
 * stands keeps its control on screen in every state of the check (loading,
 * failed, answered), so the crew can always see and undo it (repair I25).
 *
 * What the check answered (each goat's dose and the strength it is worked
 * out from, the hold and its rows, the marks and cautions, the pairs, notes,
 * manure heap, acaricide steps and FMD caution, the course the hold counts)
 * is shown only while ``status`` is "ready": the answer for the record
 * exactly as it stands (round-6 repair). While the check loads the panel says
 * so ("Checking the medicine…") and shows none of an earlier answer, and a
 * failed check shows its failed line; a dose line always names a medicine
 * picked now.
 *
 * medicine-fu-01 (pa-22, pa-27): from a ready check, the vet's prescription
 * (its number or date; the prescribing vet is the form's 'Vet'), a reserve
 * antibiotic's culture result or written reason, 'Already given without this
 * paperwork', a pen acaricide treatment's tick question with the counts of
 * the goats with the most ticks, the farm's tick drug and the tick fever
 * handling note. The escape and a tick answer, once given, keep their control
 * on screen in every state of the check (repair I25).
 */

import { AlertTriangle, Ban, Bug, FileText, Info, Pill } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import type { MedicineCheckOut, MedicineCautionOut } from "@/api/generated/models";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { formatDate } from "@/lib/format";
import { useT, type TFn } from "@/lib/i18n";
import type { MessageKey } from "@/lib/i18n/en";
import { DOSED_ON_MAX_LAG_DAYS, MAX_COURSE_DAYS } from "@/lib/backend-caps";
import {
  ACARICIDE_PROCEDURE_STEPS,
  JUSTIFICATION_KINDS,
  MEDICINE_PROCEDURE_STEPS,
  TICK_ANSWERS,
  cautionKey,
  cautionSubstances,
  cautionText,
  classesOf,
  doseDayState,
  doseText,
  doubledInRecord,
  leftOutText,
  noteText,
  percentWv,
  prescriptionGaps,
  procedureSteps,
  ruleLabel,
  substanceLabel,
  substanceList,
  tickMarked,
  type MedicineChoices,
  type TickRow,
} from "@/lib/medicines";

export interface PanelProduct {
  id: number;
  name: string;
  substances: readonly string[];
  /** Each ingredient's strength in mg per ml as the farm's list holds it
   *  (MedicineProductOut.ingredients): the one a dose line's ml is worked
   *  out from, named above the doses (round-4 repair). */
  strengths?: Readonly<Record<string, number | null>>;
}

export interface PanelAnimal {
  id: number;
  tag: string;
}

/** The drugs a goat's mark names among those the record gives (all of the
 *  mark's drugs when the record's products do not say). */
function markedSubstances(marked: readonly string[], given: readonly string[]): string[] {
  const named = marked.filter((code) => given.includes(code));
  return named.length > 0 ? named : [...marked];
}

function steps(t: TFn, prefix: string, count: number): string[] {
  return procedureSteps(t, prefix, count);
}

/** The answers the save still waits for (decided items only). ``doseDay``
 * false leaves the dose day out (the record form asks doseDayState, the
 * question's one owner); by default a failed check still waits for a
 * backdated dosing record's dose day, and an answered one for dose_day_matters.
 * medicine-fu-01: an answered check also waits for the prescription's facts
 * (``vetName``: the form's 'Vet'; a reserve antibiotic's justification) or
 * the escape, never on a banned drug already given (it is MISSING by
 * itself); a written reason never stands where only a culture result will
 * do; and a pen acaricide treatment waits for its tick answer and, for
 * COUNTED, a count for each of the goats the check asks for. */
export function medicineBlocking(
  check: MedicineCheckOut | undefined,
  choices: MedicineChoices,
  {
    checkFailed,
    backdatedDosing,
    doseDay = true,
    vetName = "",
  }: { checkFailed: boolean; backdatedDosing: boolean; doseDay?: boolean; vetName?: string },
): boolean {
  if (checkFailed) return doseDay && backdatedDosing && choices.doseDay === "";
  if (check === undefined || !check.applies) return false;
  if ((check.prohibited ?? []).length > 0 && !choices.prohibitedGiven) return true;
  for (const group of check.alternatives ?? []) {
    if (!group.some((code) => choices.alternatives.includes(code))) return true;
  }
  if (doseDay && check.dose_day_matters && choices.doseDay === "") return true;
  if (check.below_rule && choices.authority.trim() === "") return true;
  const rx = check.prescription;
  if (rx) {
    if ((rx.reserve ?? []).length > 0 && rx.culture_only && choices.justificationKind === "VET_REASON") {
      return true;
    }
    if (!choices.prohibitedGiven && !choices.prescriptionMissing && prescriptionGaps(rx, choices, vetName)) {
      return true;
    }
  }
  const tick = check.tick_check;
  if (tick?.asked) {
    if (choices.tickAnswer === "") return true;
    if (choices.tickAnswer === "COUNTED" && tickMarked(choices.tickRows, tick).length < tick.count_goats) {
      return true;
    }
  }
  const acked = new Set(choices.acknowledged);
  return (check.cautions ?? []).some((caution) => !acked.has(cautionKey(caution)));
}

/** Whether a goat keeping ``kept`` of the record's products still gets a
 *  medicine, and one that gives the record's programme (``giverIds``: null
 *  when it has none). */
function keepsAGiver(kept: readonly number[], giverIds: readonly number[] | null): boolean {
  return kept.length > 0 && (giverIds === null || kept.some((id) => giverIds.includes(id)));
}

/** Once for each product and drug whose dose lines show ml: the product's
 *  strength on the farm's list, which the server works every such ml out
 *  from (it shows the mg only for a strength the product's own label line
 *  contradicts), with its % w/v, so the crew checks the bottle's label says
 *  the same before dosing (round-4 repair: a strength typed wrong would
 *  scale every ml shown). */
function DoseStrengths({
  t,
  check,
  products,
}: {
  t: TFn;
  check: MedicineCheckOut;
  products: readonly PanelProduct[];
}) {
  const byId = new Map(products.map((product) => [product.id, product]));
  const lines = new Map<string, { product: PanelProduct; substance: string; mgPerMl: number }>();
  for (const line of check.doses ?? []) {
    if (line.ml == null || line.product_id == null || !line.substance) continue;
    const product = byId.get(line.product_id);
    const mgPerMl = product?.strengths?.[line.substance];
    if (product === undefined || mgPerMl == null) continue;
    const key = `${line.product_id}:${line.substance}`;
    if (!lines.has(key)) lines.set(key, { product, substance: line.substance, mgPerMl });
  }
  if (lines.size === 0) return null;
  return (
    <div className="space-y-0.5 text-xs font-medium" data-testid="medicine-dose-strengths">
      {[...lines.values()].map(({ product, substance, mgPerMl }) => (
        <p key={`${product.id}-${substance}`} data-testid={`medicine-dose-strength-${product.id}`}>
          {t("health.medicine.dose.strength", {
            product: product.name,
            mg: String(Number(mgPerMl.toFixed(3))),
            substance: substanceLabel(t, substance),
            percent: percentWv(mgPerMl) ?? "",
          })}
        </p>
      ))}
    </div>
  );
}

export function MedicinePanel({
  check,
  status,
  scope,
  eventType,
  recordDate,
  today,
  animals,
  products,
  linkedBatchDuty,
  offerNoMedicine,
  choices,
  onChange,
  sellerDose = false,
  omissionsAllowed,
  giverIds = null,
  typedName = "",
  typedDate = "",
  targetTyped = false,
  failureReason = null,
  rememberedAlternatives = [],
  rememberedProhibited = [],
  vetName = "",
}: {
  check: MedicineCheckOut | undefined;
  status: "loading" | "error" | "ready";
  scope: "animal" | "bucket" | "batch";
  eventType: string;
  /** The record's date ("" is today). */
  recordDate: string;
  today: string;
  animals: readonly PanelAnimal[];
  products: readonly PanelProduct[];
  /** A linked quarantine batch duty keeps its exact set: no leave-out. */
  linkedBatchDuty: boolean;
  /** A treatment naming no medicine: offer 'No medicine was given'. */
  offerNoMedicine: boolean;
  choices: MedicineChoices;
  onChange: (next: MedicineChoices) => void;
  /** A seller's dose: no dose day (lib/medicines doseDayState). */
  sellerDose?: boolean;
  /** Whether a goat may be left out of one product (lib/medicines
   *  omissionsAllowed); default: any pen or batch record. */
  omissionsAllowed?: boolean;
  /** The picked products that give the record's programme (null: none). */
  giverIds?: readonly number[] | null;
  /** The typed product name and 'Withdrawal until' date, for the dose day
   *  after a failed check. */
  typedName?: string;
  typedDate?: string;
  /** A disease target is typed (its words may read as a banned drug). */
  targetTyped?: boolean;
  /** The check's refusal in words (a 422), shown with the failed line. */
  failureReason?: string | null;
  /** The last answer's alternatives and banned names for this question,
   *  shown while an answer to them stands and the check is not ready. */
  rememberedAlternatives?: readonly (readonly string[])[];
  rememberedProhibited?: readonly string[];
  /** medicine-fu-01: the form's 'Vet' as typed (the prescribing vet). */
  vetName?: string;
}) {
  const t = useT();
  const date = (iso: string) => formatDate(iso);
  const tags = new Map(animals.map((animal) => [animal.id, animal.tag]));
  const dosing = ["TREATMENT", "DEWORMING", "VITAMIN"].includes(eventType);
  const set = (patch: Partial<MedicineChoices>) => onChange({ ...choices, ...patch });
  // The products-given editor's selection, for its bulk leave-out.
  const [selectedGoats, setSelectedGoats] = useState<number[]>([]);
  // Until the crew edits 'Days given', it shows the course the hold counts.
  const [courseTouched, setCourseTouched] = useState(false);

  const loading = status === "loading";
  const failed = status === "error";
  // Round-6 repair: an answer is read only once it is the check's answer for
  // the record as it stands; while the check loads or after it failed none
  // of an earlier answer is shown (no ml, strength, hold, mark or caution).
  const ready = status === "ready" && check !== undefined && check.applies;
  const leftOutNotes = ready ? (check.notes ?? []).filter((note) => note.kind === "LEFT_OUT") : [];
  const otherNotes = ready ? (check.notes ?? []).filter((note) => note.kind !== "LEFT_OUT") : [];
  const pickedIds = new Set(products.map((product) => product.id));
  // A dose line always names a medicine picked now (or none, for a name
  // typed in the box): never another medicine's ml.
  const doseLines = ready
    ? (check.doses ?? []).filter((line) => line.product_id == null || pickedIds.has(line.product_id))
    : [];
  const picked = choices.productIds.length > 0;
  const omissions = omissionsAllowed ?? scope !== "animal";
  const doseDay = doseDayState({
    type: eventType,
    recordDate,
    today,
    exempt: sellerDose || choices.prohibitedGiven,
    choices,
    typedName,
    typedDate,
    status,
    check,
  });
  const prohibitedNames = ready && (check.prohibited ?? []).length > 0 ? check.prohibited ?? [] : [];
  const bannedNames = prohibitedNames.length > 0 ? prohibitedNames : choices.prohibitedGiven ? rememberedProhibited : [];
  const bannedShown = prohibitedNames.length > 0 || (choices.prohibitedGiven && bannedNames.length > 0);
  const alternativeGroups =
    ready && (check.alternatives ?? []).length > 0
      ? check.alternatives ?? []
      : choices.alternatives.length > 0
        ? rememberedAlternatives
        : [];
  const authorityShown = (ready && Boolean(check.below_rule)) || choices.authority !== "";
  const omittedFor = (animalId: number) => choices.omitted[animalId] ?? [];
  const keptFor = (animalId: number) =>
    products.map((product) => product.id).filter((id) => !omittedFor(animalId).includes(id));
  const anyOmission = Object.values(choices.omitted).some((ids) => ids.length > 0);
  const editorShown =
    animals.length > 0 && ((omissions && products.length > 1) || anyOmission);
  const unticking = (animalId: number, productId: number) =>
    keptFor(animalId).filter((id) => id !== productId);
  const lastBoxDisabled = editorShown && animals.some((animal) =>
    keptFor(animal.id).some((id) => !keepsAGiver(unticking(animal.id, id), giverIds)),
  );

  function toggleAck(caution: MedicineCautionOut, checked: boolean) {
    const key = cautionKey(caution);
    const next = new Set(choices.acknowledged);
    if (checked) next.add(key);
    else next.delete(key);
    set({ acknowledged: [...next] });
  }

  function omit(animalId: number, productIds: readonly number[], checked: boolean) {
    const current = new Set(choices.omitted[animalId] ?? []);
    for (const id of productIds) {
      if (checked) current.add(id);
      else current.delete(id);
    }
    const omitted = { ...choices.omitted };
    if (current.size > 0) omitted[animalId] = [...current];
    else delete omitted[animalId];
    set({ omitted });
  }

  /** repair (round 5): she was given ``keep`` of the ``carrying`` products
   *  that give one drug twice: the others are left out for her. */
  function keepOnly(animalId: number, keep: number, carrying: readonly number[]) {
    const current = new Set(choices.omitted[animalId] ?? []);
    for (const id of carrying) {
      if (id === keep) current.delete(id);
      else current.add(id);
    }
    set({ omitted: { ...choices.omitted, [animalId]: [...current] } });
  }

  function leaveOut(animalId: number, marked: readonly string[]) {
    const next = new Set(choices.leftOut);
    next.add(animalId);
    set({
      leftOut: [...next],
      leftOutMarks: { ...choices.leftOutMarks, [animalId]: [...marked] },
    });
  }

  function omitForSelected(productId: number) {
    const omitted = { ...choices.omitted };
    for (const animalId of selectedGoats) {
      omitted[animalId] = [...new Set([...(omitted[animalId] ?? []), productId])];
    }
    set({ omitted });
    setSelectedGoats([]);
  }

  const cautions = ready ? check.cautions ?? [] : [];
  const productCautions = cautions.filter((caution) => caution.animal_id == null);
  const goatCautions = cautions.filter((caution) => caution.animal_id != null);

  // medicine-fu-01: the paperwork and the tick question, from a ready check
  // only; the escape and a tick answer, once given, keep their controls.
  const rx = ready ? (check.prescription ?? null) : null;
  const reserve = rx?.reserve ?? [];
  const missingShown = (rx !== null && !choices.prohibitedGiven) || choices.prescriptionMissing;
  const tickAsk = ready ? (check.tick_check ?? null) : null;
  const tickAsked = tickAsk !== null && tickAsk.asked;
  const tickShown = tickAsk !== null || choices.tickAnswer !== "";
  const tickDrug = ready ? (check.tick_drug ?? null) : null;
  const tickFever = ready && classesOf({ substances: check.substances ?? [] }).includes("TICK_FEVER");
  const tickCount = tickAsked ? tickAsk.count_goats : 0;
  const tickRows: TickRow[] = Array.from(
    { length: tickCount },
    (_, index) => choices.tickRows[index] ?? { animalId: null, ticks: "" },
  );
  const eligibleGoats = tickAsked
    ? (tickAsk.eligible_animal_ids ?? []).map((id) => ({ id, tag: tags.get(id) ?? String(id) }))
    : [];
  const ineligibleTags = (why: string) =>
    (tickAsk?.ineligible ?? [])
      .filter((item) => item.why === why)
      .map((item) => tags.get(item.animal_id) ?? String(item.animal_id));

  function setTickRow(index: number, patch: Partial<TickRow>) {
    const rows = tickRows.map((row, at) => (at === index ? { ...row, ...patch } : row));
    set({ tickRows: rows });
  }

  // P2 step 10: the form fills 'Vet's authority' from the prescription when
  // an earlier date is typed and the authority is empty (the crew checks it).
  // Once for each answer that asks for it: a cleared authority stays clear.
  const authorityAsked = ready && Boolean(check.below_rule);
  const prefilledFor = useRef<MedicineCheckOut | null>(null);
  function prefillAuthority(ref: string) {
    if (!authorityAsked || choices.authority !== "") return;
    if (vetName.trim() === "" || ref.trim() === "") return;
    prefilledFor.current = check ?? null;
    set({ authority: `${vetName.trim()}, ${ref.trim()}` });
  }
  useEffect(() => {
    if (!authorityAsked || prefilledFor.current === check) return;
    if (choices.authority !== "" || vetName.trim() === "" || choices.prescriptionRef.trim() === "") return;
    prefilledFor.current = check ?? null;
    onChange({ ...choices, authority: `${vetName.trim()}, ${choices.prescriptionRef.trim()}` });
    // Once per answer that asks for the authority (the check object).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [authorityAsked, check]);

  return (
    <section
      className="space-y-3 rounded-md border border-border p-3 text-sm"
      data-testid="medicine-panel"
      aria-label={t("health.medicine.title")}
    >
      <p className="flex items-center gap-2 font-medium">
        <Pill className="size-4 text-primary" aria-hidden="true" />
        {t("health.medicine.title")}
      </p>
      {loading ? (
        <p className="text-sm text-muted-foreground" data-testid="medicine-check-loading">
          {t("health.medicine.loading")}
        </p>
      ) : null}
      {failed && failureReason ? (
        <p className="text-xs text-destructive" data-testid="medicine-check-reason" data-tone="destructive">
          {t("health.medicine.failedReason", { reason: failureReason })}
        </p>
      ) : failed ? (
        <p className="text-xs text-muted-foreground" data-testid="medicine-check-failed">
          {t("health.medicine.failed")}
        </p>
      ) : null}

      {bannedShown ? (
        <div
          className="space-y-2 rounded-md border border-destructive/40 bg-destructive/5 p-2"
          data-testid="medicine-prohibited"
          data-tone="destructive"
        >
          <p className="flex items-center gap-2 font-medium text-destructive">
            <Ban className="size-4" aria-hidden="true" />
            {t("health.medicine.prohibitedTitle", { names: substanceList(t, bannedNames) })}
          </p>
          <ol className="list-decimal space-y-1 pl-5 text-xs">
            {(picked ? [1, 2, 4] : [1, 2, 3, 4]).map((n) => {
              const step = t(`health.medicine.prohibited.step${n}` as MessageKey);
              return <li key={step}>{step}</li>;
            })}
          </ol>
          {targetTyped || picked ? (
            <p className="text-xs" data-testid="medicine-prohibited-misread">
              {t("health.medicine.prohibitedMisread")}
            </p>
          ) : null}
          {picked ? (
            // A record of picked medicines cannot hold a banned drug: the
            // tick would be refused (a banned drug already given is recorded
            // on its own record by its typed name).
            <p className="text-xs" data-testid="medicine-prohibited-own-record">
              {t("health.medicine.prohibitedOwnRecord")}
            </p>
          ) : (
            <div className="flex items-start gap-2">
              <Checkbox
                id="medicine-prohibited-given"
                data-testid="medicine-prohibited-given"
                checked={choices.prohibitedGiven}
                onCheckedChange={(checked) => set({ prohibitedGiven: checked === true })}
              />
              <Label htmlFor="medicine-prohibited-given" className="font-normal">
                {t("health.medicine.prohibitedGiven")}
              </Label>
            </div>
          )}
        </div>
      ) : null}

      {alternativeGroups.length > 0 ? (
        <fieldset className="space-y-1" data-testid="medicine-alternatives">
          <legend className="font-medium">{t("health.medicine.alternativesTitle")}</legend>
          {alternativeGroups.map((group) => (
            <div key={group.join("|")} className="flex flex-wrap gap-x-4 gap-y-1">
              {group.map((code) => {
                const id = `medicine-alternative-${code}`;
                return (
                  <div key={code} className="flex items-center gap-2">
                    <Checkbox
                      id={id}
                      data-testid={id}
                      checked={choices.alternatives.includes(code)}
                      onCheckedChange={(checked) =>
                        set({
                          alternatives:
                            checked === true
                              ? [...choices.alternatives, code]
                              : choices.alternatives.filter((item) => item !== code),
                        })
                      }
                    />
                    <Label htmlFor={id} className="font-normal">
                      {substanceLabel(t, code)}
                    </Label>
                  </div>
                );
              })}
            </div>
          ))}
        </fieldset>
      ) : null}

      {ready ? (
        <div className="space-y-1" data-testid="medicine-hold">
          {check.effective_until ? (
            <p className="font-medium" data-tone="warning">
              {t("health.medicine.holdUntil", { date: date(check.effective_until) })}
            </p>
          ) : (
            <p className="text-muted-foreground">{t("health.medicine.noHold")}</p>
          )}
          {check.withdrawal ? (
            <p className="text-xs text-muted-foreground" data-testid="medicine-hold-basis">
              {t("health.medicine.holdBasis", {
                days: check.withdrawal.days,
                basis: ruleLabel(t, check.withdrawal.rule),
              })}
            </p>
          ) : null}
          {check.anti_coccidial_unknown ? (
            <p className="text-xs">
              {t("health.medicine.antiCoccidialUnknown", { days: check.withdrawal?.days ?? 0 })}
            </p>
          ) : check.withdrawal?.rule === "UNREGISTERED" && (check.archived_matches ?? []).length === 0 ? (
            <p className="text-xs" data-testid="medicine-unregistered">
              {t("health.medicine.unregistered", { days: check.withdrawal.days })}
            </p>
          ) : check.withdrawal?.rule === "UNNAMED" ? (
            <p className="text-xs" data-testid="medicine-unnamed">
              {/* The tick is named only where it is offered (a plain treatment). */}
              {t(offerNoMedicine ? "health.medicine.unnamed" : "health.medicine.unnamedNoTick", {
                days: check.withdrawal.days,
              })}
            </p>
          ) : null}
          {(check.archived_matches ?? []).map((product) => (
            <p key={product.id} className="text-xs" data-testid={`medicine-archived-${product.id}`}>
              {check.withdrawal
                ? t("health.medicine.archivedMatch", { name: product.name })
                : t("health.medicine.archivedMatchNoHold", { name: product.name })}
            </p>
          ))}
          {(check.rows ?? []).length > 0 ? (
            <div className="text-xs">
              <p className="font-medium">{t("health.medicine.rowsTitle")}</p>
              <ul className="list-disc pl-5">
                {(check.rows ?? []).map((row) => (
                  <li key={row.animal_id}>
                    {row.until
                      ? t("health.medicine.row", {
                          tag: tags.get(row.animal_id) ?? String(row.animal_id),
                          date: date(row.until),
                        })
                      : t("health.medicine.rowNoHold", {
                          tag: tags.get(row.animal_id) ?? String(row.animal_id),
                        })}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </div>
      ) : null}

      {rx !== null || missingShown ? (
        <div
          className="space-y-2 rounded-md border border-amber-300 bg-amber-50 p-2 dark:border-amber-700 dark:bg-amber-950"
          data-testid="medicine-prescription"
          data-tone="warning"
        >
          {rx !== null ? (
            <>
              <p className="flex items-center gap-2 font-medium">
                <FileText className="size-4 text-amber-700 dark:text-amber-300" aria-hidden="true" />
                {t("health.medicine.prescriptionTitle", { drugs: substanceList(t, rx.substances) })}
              </p>
              <p className="text-xs text-muted-foreground" data-testid="medicine-prescription-hint">
                {t("health.medicine.procedure.step2")}
              </p>
              {vetName.trim() === "" ? (
                <p className="text-xs font-medium" data-testid="medicine-prescription-vet">
                  {t("health.medicine.prescriptionVet")}
                </p>
              ) : null}
              <div className="space-y-1">
                <Label htmlFor="medicine-prescription-ref">{t("health.medicine.prescriptionRef")}</Label>
                <Input
                  id="medicine-prescription-ref"
                  data-testid="medicine-prescription-ref"
                  maxLength={120}
                  value={choices.prescriptionRef}
                  onChange={(event) => set({ prescriptionRef: event.target.value })}
                  onBlur={(event) => prefillAuthority(event.target.value)}
                />
              </div>
              {choices.prohibitedGiven ? (
                <p className="text-xs" data-testid="medicine-prescription-prohibited">
                  {t("health.medicine.prescriptionProhibited")}
                </p>
              ) : null}
              {reserve.length > 0 ? (
                <fieldset className="space-y-1" data-testid="medicine-reserve">
                  <legend className="font-medium">
                    {t("health.medicine.reserveTitle", { drugs: substanceList(t, reserve) })}
                  </legend>
                  <p className="text-xs text-muted-foreground" data-testid="medicine-reserve-hint">
                    {t("health.medicine.procedure.step3")}
                  </p>
                  {rx.culture_only ? (
                    <p className="text-xs font-medium" data-testid="medicine-culture-only">
                      {t(
                        rx.culture_reason === "BAKRID_LOT"
                          ? "health.medicine.cultureOnly.BAKRID_LOT"
                          : "health.medicine.cultureOnly.CATEGORY_A",
                      )}
                    </p>
                  ) : null}
                  <div className="flex flex-wrap gap-2">
                    {JUSTIFICATION_KINDS.map((kind) => (
                      <Button
                        key={kind}
                        type="button"
                        size="sm"
                        variant={choices.justificationKind === kind ? "default" : "outline"}
                        aria-pressed={choices.justificationKind === kind}
                        data-testid={`medicine-justification-${kind}`}
                        disabled={kind === "VET_REASON" && rx.culture_only}
                        onClick={() => set({ justificationKind: kind })}
                      >
                        {t(`health.medicine.justification.${kind}`)}
                      </Button>
                    ))}
                  </div>
                  <Label htmlFor="medicine-justification">{t("health.medicine.justificationText")}</Label>
                  <Input
                    id="medicine-justification"
                    data-testid="medicine-justification"
                    maxLength={255}
                    value={choices.justification}
                    onChange={(event) => set({ justification: event.target.value })}
                  />
                </fieldset>
              ) : null}
            </>
          ) : null}
          {missingShown ? (
            <div className="flex items-start gap-2">
              <Checkbox
                id="medicine-prescription-missing"
                data-testid="medicine-prescription-missing"
                checked={choices.prescriptionMissing}
                onCheckedChange={(checked) => set({ prescriptionMissing: checked === true })}
              />
              <div>
                <Label htmlFor="medicine-prescription-missing" className="font-normal">
                  {t("health.medicine.prescriptionMissing")}
                </Label>
                <p className="text-xs text-muted-foreground">{t("health.medicine.prescriptionMissingHint")}</p>
              </div>
            </div>
          ) : null}
        </div>
      ) : null}

      {offerNoMedicine ? (
        <div className="flex items-start gap-2">
          <Checkbox
            id="medicine-no-medicine"
            data-testid="medicine-no-medicine"
            checked={choices.noMedicine}
            onCheckedChange={(checked) => set({ noMedicine: checked === true })}
          />
          <div>
            <Label htmlFor="medicine-no-medicine" className="font-normal">
              {t("health.medicine.noMedicine")}
            </Label>
            <p className="text-xs text-muted-foreground">{t("health.medicine.noMedicineHint")}</p>
          </div>
        </div>
      ) : null}

      {dosing && !choices.noMedicine ? (
        <div className="space-y-1">
          <Label htmlFor="medicine-course-days">{t("health.medicine.courseDays")}</Label>
          <Input
            id="medicine-course-days"
            data-testid="medicine-course-days"
            inputMode="numeric"
            className="w-24"
            // An unanswered box shows the course the hold counts (amprolium's
            // daily 5, else 1): the server's default, sent only when changed.
            value={
              choices.courseDays !== "" || courseTouched
                ? choices.courseDays
                : ready && check.withdrawal && check.withdrawal.course_days > 1
                  ? String(check.withdrawal.course_days)
                  : ""
            }
            onChange={(event) => {
              setCourseTouched(true);
              const value = event.target.value.replace(/[^0-9]/g, "").slice(0, 2);
              if (value === "" || Number(value) <= MAX_COURSE_DAYS) set({ courseDays: value });
            }}
          />
          <p className="text-xs text-muted-foreground">
            {ready && (check.substances ?? []).includes("amprolium")
              ? t("health.medicine.amproliumHint")
              : t("health.medicine.courseDaysHint")}
          </p>
        </div>
      ) : null}

      {authorityShown ? (
        <div className="space-y-1" data-testid="medicine-authority">
          <Label htmlFor="medicine-authority-input">{t("health.medicine.authority")}</Label>
          <Input
            id="medicine-authority-input"
            data-testid="medicine-authority-input"
            maxLength={120}
            value={choices.authority}
            onChange={(event) => set({ authority: event.target.value })}
          />
          <p className="text-xs text-muted-foreground">
            {t("health.medicine.authorityHint", {
              date: ready && check.withdrawal?.until ? date(check.withdrawal.until) : "",
            })}
          </p>
        </div>
      ) : null}

      {doseDay.asked ? (
        <fieldset className="space-y-1" data-testid="medicine-dose-day">
          <legend className="font-medium">{t("health.medicine.doseDayTitle")}</legend>
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              size="sm"
              variant={choices.doseDay === "record" ? "default" : "outline"}
              aria-pressed={choices.doseDay === "record"}
              data-testid="medicine-dose-day-record"
              onClick={() => set({ doseDay: "record" })}
            >
              {t("health.medicine.doseDayOn", { date: date(recordDate) })}
            </Button>
            {doseDay.todayAllowed ? (
              <Button
                type="button"
                size="sm"
                variant={choices.doseDay === "today" ? "default" : "outline"}
                aria-pressed={choices.doseDay === "today"}
                data-testid="medicine-dose-day-today"
                onClick={() => set({ doseDay: "today" })}
              >
                {t("health.medicine.doseDayToday")}
              </Button>
            ) : null}
          </div>
          {doseDay.todayAllowed ? (
            <p className="text-xs text-muted-foreground">{t("health.medicine.doseDayHint")}</p>
          ) : (
            <p className="text-xs text-muted-foreground" data-testid="medicine-dose-day-too-late">
              {t("health.medicine.doseDayTooLate", { days: DOSED_ON_MAX_LAG_DAYS })}
            </p>
          )}
        </fieldset>
      ) : null}

      {cautions.length > 0 ? (
        <div className="space-y-2" data-testid="medicine-cautions">
          <p className="flex items-center gap-2 font-medium">
            <AlertTriangle className="size-4 text-amber-600 dark:text-amber-400" aria-hidden="true" />
            {t("health.medicine.cautionsTitle")}
          </p>
          {productCautions.map((caution) => (
            <div
              key={cautionKey(caution)}
              className="space-y-1 rounded-md bg-amber-50 p-2 dark:bg-amber-950"
              data-tone="warning"
              data-testid={`medicine-caution-${caution.kind}`}
            >
              <p className="text-xs font-medium">{t("health.medicine.everyGoat")}</p>
              <p className="text-xs">{cautionText(t, caution, date)}</p>
              <AckBox caution={caution} choices={choices} onToggle={toggleAck} />
            </div>
          ))}
          {goatCautions.map((caution) => {
            const animalId = caution.animal_id as number;
            const substances = cautionSubstances(caution.kind, caution.params);
            const carrying = products.filter((product) =>
              product.substances.some((code) => substances.includes(code)),
            );
            const remaining = products.filter((product) => !carrying.includes(product));
            // Left out of the drug her mark names, she still gets a medicine,
            // and on a programme record one that gives it.
            const kept = keptFor(animalId).filter(
              (id) => !carrying.some((product) => product.id === id),
            );
            const canOmit =
              scope !== "animal" &&
              omissions &&
              carrying.length > 0 &&
              remaining.length > 0 &&
              keepsAGiver(kept, giverIds);
            // repair (round 5): two of her medicines give the drug and no
            // earlier dose or course does: she got one of them, so each
            // 'Gave only' keeps one and leaves the others out (never all of
            // them, which would record no dose of a drug she was given).
            const keepOne =
              scope !== "animal" && omissions && carrying.length > 1 && doubledInRecord(caution)
                ? carrying.filter((product) =>
                    keepsAGiver(
                      keptFor(animalId).filter(
                        (id) => id === product.id || !carrying.some((other) => other.id === id),
                      ),
                      giverIds,
                    ),
                  )
                : [];
            const tag = caution.animal_tag ?? tags.get(animalId) ?? String(animalId);
            return (
              <div
                key={cautionKey(caution)}
                className="space-y-1 rounded-md bg-amber-50 p-2 dark:bg-amber-950"
                data-tone="warning"
                data-testid={`medicine-caution-${caution.kind}-${animalId}`}
              >
                <p className="text-xs font-medium">{tag}</p>
                <p className="text-xs">{cautionText(t, caution, date)}</p>
                <div className="flex flex-wrap gap-2">
                  {keepOne.map((product) => (
                    <Button
                      key={product.id}
                      type="button"
                      size="sm"
                      variant="outline"
                      data-testid={`medicine-keep-${animalId}-${product.id}`}
                      onClick={() =>
                        keepOnly(
                          animalId,
                          product.id,
                          carrying.map((other) => other.id),
                        )
                      }
                    >
                      {t("health.medicine.choice.keepOnly", { drug: product.name })}
                    </Button>
                  ))}
                  {canOmit ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      data-testid={`medicine-omit-${animalId}`}
                      onClick={() =>
                        omit(
                          animalId,
                          carrying.map((product) => product.id),
                          true,
                        )
                      }
                    >
                      {t("health.medicine.choice.omit", {
                        drug: carrying.map((product) => product.name).join(", "),
                      })}
                    </Button>
                  ) : null}
                  {scope !== "animal" && !linkedBatchDuty ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      data-testid={`medicine-leave-out-${animalId}`}
                      onClick={() =>
                        leaveOut(
                          animalId,
                          markedSubstances(
                            substances,
                            carrying.flatMap((product) => product.substances),
                          ),
                        )
                      }
                    >
                      {t("health.medicine.choice.leaveOut")}
                    </Button>
                  ) : null}
                  {linkedBatchDuty ? (
                    <span className="text-xs text-muted-foreground">
                      {t("health.medicine.choice.ownFirst")}
                    </span>
                  ) : null}
                </div>
                <AckBox caution={caution} choices={choices} onToggle={toggleAck} />
              </div>
            );
          })}
          {goatCautions.length > 1 ? (
            <Button
              type="button"
              size="sm"
              variant="outline"
              data-testid="medicine-ack-all"
              onClick={() =>
                set({
                  acknowledged: [
                    ...new Set([...choices.acknowledged, ...goatCautions.map(cautionKey)]),
                  ],
                })
              }
            >
              {t("health.medicine.choice.tickAll")}
            </Button>
          ) : null}
          <details className="text-xs">
            <summary className="cursor-pointer">{t("health.medicine.cautionProcedureTitle")}</summary>
            <ol className="list-decimal space-y-1 pl-5">
              {steps(t, "health.medicine.cautionProcedure", 4).map((step) => (
                <li key={step}>{step}</li>
              ))}
            </ol>
          </details>
        </div>
      ) : null}

      {eventType === "VACCINE" && scope !== "animal" && products.length > 1 ? (
        <p className="text-xs" data-testid="medicine-vaccine-every-goat">
          {t("health.medicine.vaccineEveryGoat")}
        </p>
      ) : null}

      {editorShown ? (
        <details className="text-xs" data-testid="medicine-given-editor" open={anyOmission || undefined}>
          <summary className="cursor-pointer">{t("health.medicine.givenEditor")}</summary>
          <ul className="mt-1 space-y-1">
            {animals
              .filter((animal) => !choices.leftOut.includes(animal.id))
              .map((animal) => (
                <li key={animal.id} className="flex flex-wrap items-center gap-3">
                  <span className="flex w-28 items-center gap-1 font-medium">
                    <Checkbox
                      aria-label={animal.tag}
                      data-testid={`medicine-select-${animal.id}`}
                      checked={selectedGoats.includes(animal.id)}
                      onCheckedChange={(checked) =>
                        setSelectedGoats(
                          checked === true
                            ? [...selectedGoats, animal.id]
                            : selectedGoats.filter((id) => id !== animal.id),
                        )
                      }
                    />
                    {animal.tag}
                  </span>
                  {products.map((product) => {
                    const id = `medicine-given-${animal.id}-${product.id}`;
                    const omitted = omittedFor(animal.id).includes(product.id);
                    // A goat keeps at least one medicine here, and on a
                    // programme record one that gives it.
                    const locked = !omitted && !keepsAGiver(unticking(animal.id, product.id), giverIds);
                    return (
                      <span key={product.id} className="flex items-center gap-1">
                        <Checkbox
                          id={id}
                          data-testid={id}
                          checked={!omitted}
                          disabled={locked}
                          onCheckedChange={(checked) => omit(animal.id, [product.id], checked !== true)}
                        />
                        <Label htmlFor={id} className="font-normal">
                          {product.name}
                        </Label>
                      </span>
                    );
                  })}
                  {!linkedBatchDuty ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      data-testid={`medicine-given-leave-out-${animal.id}`}
                      aria-label={`${animal.tag}: ${t("health.medicine.choice.leaveOut")}`}
                      onClick={() => leaveOut(animal.id, [])}
                    >
                      {t("health.medicine.choice.leaveOut")}
                    </Button>
                  ) : null}
                </li>
              ))}
          </ul>
          {lastBoxDisabled ? (
            <p className="mt-1 text-muted-foreground" data-testid="medicine-given-last-product">
              {t("health.medicine.givenEditorLastProduct")}
            </p>
          ) : null}
          {selectedGoats.length > 0 ? (
            <div className="mt-2 flex flex-wrap gap-2">
              {products.map((product) => (
                <Button
                  key={product.id}
                  type="button"
                  size="sm"
                  variant="outline"
                  data-testid={`medicine-omit-selected-${product.id}`}
                  disabled={selectedGoats.some(
                    (animalId) =>
                      !omittedFor(animalId).includes(product.id) &&
                      !keepsAGiver(unticking(animalId, product.id), giverIds),
                  )}
                  onClick={() => omitForSelected(product.id)}
                >
                  {t("health.medicine.givenEditorLeaveOut", { drug: product.name })}
                </Button>
              ))}
            </div>
          ) : null}
        </details>
      ) : null}

      {ready ? <DoseStrengths t={t} check={check} products={products} /> : null}

      {doseLines.length > 0 ? (
        <ul className="space-y-0.5 text-xs" data-testid="medicine-doses">
          {doseLines.map((line, index) => (
            <li key={`${line.animal_id}-${line.product_id ?? "x"}-${line.substance ?? index}`}>
              {animals.length > 1 ? `${tags.get(line.animal_id) ?? line.animal_id}: ` : ""}
              {doseText(t, line, date)}
              {line.dilute ? ` ${t("health.medicine.dose.dilute")}` : ""}
            </li>
          ))}
        </ul>
      ) : null}

      {ready && (check.pairs ?? []).length > 0 ? (
        <div className="space-y-1 text-xs" data-testid="medicine-pairs">
          <p className="font-medium">{t("health.medicine.pairsTitle")}</p>
          {(check.pairs ?? []).map((pair) => (
            <p key={pair.pair}>
              {t(pair.pair === "SALE_STOCK_OR_KID" ? "health.medicine.pair.saleStock" : "health.medicine.pair.other", {
                tags: pair.animal_ids.map((id) => tags.get(id) ?? String(id)).join(", "),
              })}
            </p>
          ))}
          <p className="text-muted-foreground">{t("health.medicine.scoursNote")}</p>
        </div>
      ) : null}

      {leftOutNotes.length > 0 ? (
        // quarantine-v2 round B, repair 7 (R58, R59, R61): whatever form she is
        // recorded on, a goat somebody left out of this treatment is said so.
        <ul
          className="space-y-0.5 rounded border border-warning/50 bg-warning-tint px-2 py-1.5 text-sm font-medium text-warning-tint-foreground dark:border-warning/40"
          role="note"
          data-testid="medicine-left-out"
          data-tone="warning"
        >
          {leftOutNotes.map((note) => (
            <li key={note.animal_id ?? "*"}>{leftOutText(t, note, formatDate)}</li>
          ))}
        </ul>
      ) : null}

      {ready && otherNotes.length > 0 ? (
        <ul className="space-y-0.5 text-xs" data-testid="medicine-notes">
          {otherNotes.map((note) => (
            <li key={`${note.kind}-${note.animal_id ?? "*"}`} className="flex items-start gap-1">
              <Info className="mt-0.5 size-3 shrink-0" aria-hidden="true" />
              <span>
                {note.animal_id != null ? `${tags.get(note.animal_id) ?? note.animal_id}: ` : ""}
                {noteText(t, note)}
              </span>
            </li>
          ))}
        </ul>
      ) : null}

      {ready && check.manure_heap_until ? (
        <div className="space-y-1 text-xs" data-testid="medicine-manure">
          <p className="font-medium">
            {t("health.medicine.manure", { date: date(check.manure_heap_until) })}
          </p>
          <ol className="list-decimal space-y-1 pl-5">
            {steps(t, "health.medicine.manure", 3).map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ol>
        </div>
      ) : null}

      {tickShown ? (
        <fieldset
          className="space-y-2 rounded-md border border-border p-2"
          data-testid="medicine-tick-check"
        >
          <legend className="flex items-center gap-2 px-1 font-medium">
            <Bug className="size-4 text-primary" aria-hidden="true" />
            {t("health.medicine.tick.title")}
          </legend>
          {tickAsk?.reason === "LATE" ? (
            <p className="text-xs" data-testid="medicine-tick-late" data-tone="warning">
              {t("health.medicine.tick.late", {
                date: date(tickAsk.treated_on),
                from: date(tickAsk.recheck_from),
                to: date(tickAsk.recheck_to),
              })}
            </p>
          ) : tickAsk?.reason === "SAME_TREATMENT" ? (
            <p className="text-xs" data-testid="medicine-tick-same-treatment">
              {t("health.medicine.tick.sameTreatment")}
            </p>
          ) : tickAsk?.reason === "SPOT_ONLY_PEN" ? (
            <p className="text-xs" data-testid="medicine-tick-spot-only">
              {t("health.medicine.tick.spotOnly")}
            </p>
          ) : (
            <>
              <p className="text-xs text-muted-foreground" data-testid="medicine-tick-hint">
                {t("health.medicine.acaricide.step5")}
              </p>
              <p className="text-sm">{t("health.medicine.tick.question")}</p>
              <div className="flex flex-wrap gap-2">
                {TICK_ANSWERS.map((answer) => (
                  <Button
                    key={answer}
                    type="button"
                    size="sm"
                    variant={choices.tickAnswer === answer ? "default" : "outline"}
                    aria-pressed={choices.tickAnswer === answer}
                    data-testid={`medicine-tick-answer-${answer}`}
                    disabled={answer === "COUNTED" && tickAsked && tickCount === 0}
                    onClick={() => set({ tickAnswer: answer })}
                  >
                    {t(`health.medicine.tick.answer.${answer}`)}
                  </Button>
                ))}
              </div>
              {choices.tickAnswer === "COUNTED" && tickAsked ? (
                <div className="space-y-2" data-testid="medicine-tick-rows">
                  <p className="text-xs font-medium">{t("health.medicine.tick.rows", { count: tickCount })}</p>
                  {tickRows.map((row, index) => {
                    const n = index + 1;
                    const taken = new Set(
                      tickRows
                        .filter((other, at) => at !== index && other.animalId !== null)
                        .map((other) => other.animalId as number),
                    );
                    const options = eligibleGoats.filter((goat) => !taken.has(goat.id));
                    return (
                      <div key={n} className="flex flex-wrap items-end gap-2">
                        <div className="space-y-1">
                          <Label htmlFor={`medicine-tick-goat-${n}`}>{t("health.medicine.tick.goat", { n })}</Label>
                          <Select
                            value={row.animalId === null ? "" : String(row.animalId)}
                            items={options.map((goat) => ({ value: String(goat.id), label: goat.tag }))}
                            onValueChange={(value) => setTickRow(index, { animalId: value ? Number(value) : null })}
                          >
                            <SelectTrigger
                              id={`medicine-tick-goat-${n}`}
                              data-testid={`medicine-tick-goat-${n}`}
                              className="w-36"
                            >
                              <SelectValue placeholder={t("health.medicine.tick.pickGoat")} />
                            </SelectTrigger>
                            <SelectContent>
                              {options.map((goat) => (
                                <SelectItem key={goat.id} value={String(goat.id)}>
                                  {goat.tag}
                                </SelectItem>
                              ))}
                            </SelectContent>
                          </Select>
                        </div>
                        <div className="space-y-1">
                          <Label htmlFor={`medicine-tick-count-${n}`}>{t("health.medicine.tick.count", { n })}</Label>
                          <Input
                            id={`medicine-tick-count-${n}`}
                            data-testid={`medicine-tick-count-${n}`}
                            inputMode="numeric"
                            className="w-24"
                            value={row.ticks}
                            onChange={(event) =>
                              setTickRow(index, { ticks: event.target.value.replace(/[^0-9]/g, "").slice(0, 4) })
                            }
                          />
                        </div>
                      </div>
                    );
                  })}
                  <p className="text-xs text-muted-foreground">
                    {t("health.medicine.tick.countHint", { max: tickAsk.max_ticks })}
                  </p>
                </div>
              ) : null}
              {tickAsked && ineligibleTags("LATE_PREGNANT").length > 0 ? (
                <p className="text-xs" data-testid="medicine-tick-ineligible-LATE_PREGNANT">
                  {t("health.medicine.tick.ineligible.LATE_PREGNANT", {
                    tags: ineligibleTags("LATE_PREGNANT").join(", "),
                  })}
                </p>
              ) : null}
              {tickAsked && ineligibleTags("RECENTLY_TREATED").length > 0 ? (
                <p className="text-xs" data-testid="medicine-tick-ineligible-RECENTLY_TREATED">
                  {t("health.medicine.tick.ineligible.RECENTLY_TREATED", {
                    tags: ineligibleTags("RECENTLY_TREATED").join(", "),
                  })}
                </p>
              ) : null}
              {tickAsked && (choices.tickAnswer === "COUNTED" || choices.tickAnswer === "NOT_COUNTED") ? (
                <p className="text-xs" data-testid="medicine-tick-recheck">
                  {t("health.medicine.tick.recheck", {
                    from: date(tickAsk.recheck_from),
                    to: date(tickAsk.recheck_to),
                  })}
                </p>
              ) : null}
            </>
          )}
        </fieldset>
      ) : null}

      {ready && check.acaricide ? (
        <div className="space-y-1 text-xs" data-testid="medicine-acaricide">
          <p className="font-medium">{t("health.medicine.acaricideTitle")}</p>
          {tickDrug !== null ? (
            <p className="font-medium" data-testid="medicine-tick-drug" data-tone="info">
              {t(`health.medicine.tickDrug.${tickDrug.drug}`)}
            </p>
          ) : null}
          {check.test_dip ? <p data-testid="medicine-test-dip">{t("health.medicine.testDip")}</p> : null}
          <ol className="list-decimal space-y-1 pl-5">
            {steps(t, "health.medicine.acaricide", ACARICIDE_PROCEDURE_STEPS).map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ol>
        </div>
      ) : null}

      {tickFever ? (
        <p className="text-xs" data-tone="warning" data-testid="medicine-tick-fever-note">
          {t("health.medicine.tickFeverNote")}
        </p>
      ) : null}

      {ready && check.fmd_blemish_caution_until ? (
        <p className="text-xs" data-tone="warning" data-testid="medicine-fmd">
          {t("health.medicine.fmd", { date: date(check.fmd_blemish_caution_until) })}
        </p>
      ) : null}

      {dosing ? (
        <details className="text-xs">
          <summary className="cursor-pointer">{t("health.medicine.procedureTitle")}</summary>
          <ol className="list-decimal space-y-1 pl-5">
            {steps(t, "health.medicine.procedure", MEDICINE_PROCEDURE_STEPS).map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ol>
        </details>
      ) : null}
    </section>
  );
}

function AckBox({
  caution,
  choices,
  onToggle,
}: {
  caution: MedicineCautionOut;
  choices: MedicineChoices;
  onToggle: (caution: MedicineCautionOut, checked: boolean) => void;
}) {
  const t = useT();
  const id = `medicine-ack-${caution.kind}-${caution.animal_id ?? "all"}`;
  return (
    <div className="flex items-center gap-2">
      <Checkbox
        id={id}
        data-testid={id}
        checked={choices.acknowledged.includes(cautionKey(caution))}
        onCheckedChange={(checked) => onToggle(caution, checked === true)}
      />
      <Label htmlFor={id} className="text-xs font-normal">
        {/* A typed 'Withdrawal until' that keeps him from Bakrid is kept, not
            given anyway. */}
        {caution.kind === "BAKRID_WITHDRAWAL" && caution.params?.hold === "typed"
          ? t("health.medicine.choice.keepDate")
          : t("health.medicine.choice.givenAnyway")}
      </Label>
    </div>
  );
}
