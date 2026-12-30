/**
 * The medicine register's client helpers (medicine-register).
 *
 * The server owns every rule (backend/app/models/medicine_reference.py and
 * services/medicines.py): the hold, the refusals, the cautions and the doses
 * come back from POST /api/health/events/medicine-check. This module names
 * what it returns (the substance, class and rule labels, a caution's
 * sentence), mirrors the few rules the form needs before the check answers
 * (which programme a record is filed under, which goats keep a medicine that
 * gives it, when 'No medicine was given' applies; a backend test holds the
 * mirrors to the reference), and keeps the record form's answers bound to
 * the question each one answered (repair I23): an answer whose inputs change
 * lapses and is asked again, and is never sent once it no longer applies.
 *
 * medicine-fu-01 (pa-22, pa-27): the prescription facts of an antibiotic, a
 * pain and fever medicine or a tick fever medicine (the prescription's
 * number or date, a reserve antibiotic's culture result or the vet's written
 * reason) are plain values, sent only while the ready check asks for them;
 * 'Already given without this paperwork' is stamped (W) and sent only while
 * a needed fact is empty; the tick question of a pen's or batch's acaricide
 * treatment (the answer and the 5 marked goats' counts) is stamped (T) over
 * the treatment, not over the goats written, so leaving one goat out drops
 * only her row. The limits (how many goats, the largest count, the recheck
 * window) come from the check, never from constants here.
 */

import type {
  MedicineCautionOut,
  MedicineCheckOut,
  MedicineDoseOut,
  MedicineNoteOut,
  PrescriptionAskOut,
  TickCheckAskOut,
} from "@/api/generated/models";
import { DOSED_ON_MAX_LAG_DAYS } from "@/lib/backend-caps";
import { daysBetween } from "@/lib/format";
import type { MessageKey } from "@/lib/i18n/en";

type TFn = (key: MessageKey, params?: Record<string, string | number>) => string;

/** The record types that dose (a hold, cautions, a product from the list). */
export const DOSING_EVENT_TYPES = ["TREATMENT", "DEWORMING", "VITAMIN"] as const;
/** The record types the medicine check reads (an exam never doses). */
export const MEDICINE_CHECK_TYPES = [...DOSING_EVENT_TYPES, "FOOTBATH", "VACCINE"] as const;

/** Each crew procedure's step count (medicine-fu-01): the catalog holds
 *  exactly these steps (health.medicine.procedure.step1..13, P2;
 *  health.medicine.acaricide.step1..11, P5; tickCheck.procedure.step1..5,
 *  P8; health.medicine.prohibited.step1..4, P4), and docs/field-workflows.md
 *  repeats them word for word (a backend test holds both). */
export const MEDICINE_PROCEDURE_STEPS = 13;
export const ACARICIDE_PROCEDURE_STEPS = 11;
export const TICK_RECHECK_PROCEDURE_STEPS = 5;
export const PROHIBITED_PROCEDURE_STEPS = 4;

/** The tick recount's bounds (TickRecheckIn: 1 to 5 goats, each 0 to 999
 *  live adult ticks; medicine_reference TICK_CHECK_GOATS, TICK_COUNT_MAX). */
export const TICK_RECHECK_MAX_GOATS = 5;
export const TICK_RECOUNT_MAX = 999;

/** A procedure's steps in order, from the catalog. */
export function procedureSteps(t: TFn, prefix: string, count: number): string[] {
  return Array.from({ length: count }, (_, index) => t(`${prefix}.step${index + 1}` as MessageKey));
}

/** Whether a record type picks products from the farm's list, and of which kind. */
export function productKindFor(type: string): "MEDICINE" | "VACCINE" | null {
  if ((DOSING_EVENT_TYPES as readonly string[]).includes(type)) return "MEDICINE";
  if (type === "VACCINE") return "VACCINE";
  return null;
}

/** The reference's substance codes (models/medicine_reference.SUBSTANCES). */
export const SUBSTANCE_CODES = [
  "fenbendazole", "albendazole", "triclabendazole", "levamisole", "tetramisole", "ivermectin",
  "moxidectin", "doramectin", "eprinomectin", "abamectin", "closantel", "rafoxanide",
  "oxyclozanide", "niclosamide", "toltrazuril", "amprolium", "cypermethrin", "deltamethrin",
  "flumethrin", "fenvalerate", "permethrin", "amitraz", "fipronil", "chlorpyrifos", "coumaphos",
  "diazinon", "dichlorvos", "malathion", "phoxim", "trichlorfon", "fenthion", "propetamphos",
  "ethion", "oxytetracycline", "tylosin", "enrofloxacin", "ceftiofur", "penicillin", "amoxicillin",
  "ampicillin", "cloxacillin", "doxycycline", "chlortetracycline", "tetracycline", "florfenicol",
  "lincomycin", "tilmicosin", "tulathromycin", "aminoglycoside", "sulphonamide", "quinolone",
  "cephalosporin", "cefalexin", "clavulanate", "sulbactam", "tazobactam", "meloxicam", "flunixin",
  "buparvaquone", "diminazene", "imidocarb", "nitrofuran", "nitroimidazole", "glycopeptide",
  "chloramphenicol", "colistin", "streptomycin", "dihydrostreptomycin", "sulphamethoxazole",
  "carbadox", "ureidopenicillin", "ceftaroline", "carbapenem", "monobactam", "lipopeptide",
  "oxazolidinone", "fidaxomicin", "plazomicin", "glycylcycline", "antiviral", "nitazoxanide",
  "diclofenac", "aceclofenac", "ketoprofen", "nimesulide",
] as const;
export type SubstanceCode = (typeof SUBSTANCE_CODES)[number];

const SUBSTANCE_KEY: Record<SubstanceCode, MessageKey> = Object.fromEntries(
  SUBSTANCE_CODES.map((code) => [code, `medicine.substance.${code}` as MessageKey]),
) as Record<SubstanceCode, MessageKey>;

function isSubstance(code: string): code is SubstanceCode {
  return (SUBSTANCE_CODES as readonly string[]).includes(code);
}

/** A substance's name; an unknown code (a newer server) shows as sent. */
export function substanceLabel(t: TFn, code: string): string {
  return isSubstance(code) ? t(SUBSTANCE_KEY[code]) : code;
}

export function substanceList(t: TFn, codes: readonly string[]): string {
  return codes.map((code) => substanceLabel(t, code)).join(", ");
}

/** 1% w/v is 1 g in 100 ml, 10 mg in each ml (medicine_reference
 * PERCENT_W_V_MG_PER_ML): the label's percentage beside a strength typed or
 * stored in mg per ml, so a 3 typed for "3% w/v" reads 0.3% w/v. */
export const PERCENT_W_V_MG_PER_ML = 10;

/** A strength in mg per ml as the label's % w/v ("30" is "3"), or null when
 * the text is not a positive number. */
export function percentWv(mgPerMl: number | string | null | undefined): string | null {
  const value = typeof mgPerMl === "string" ? (mgPerMl.trim() === "" ? Number.NaN : Number(mgPerMl)) : mgPerMl;
  if (value === null || value === undefined || !Number.isFinite(value) || value <= 0) return null;
  return String(Number((value / PERCENT_W_V_MG_PER_ML).toFixed(4)));
}

const RULES = ["LABEL", "TABLE", "OFF_LABEL", "DEFAULT", "UNREGISTERED", "UNNAMED", "PROHIBITED_GIVEN"] as const;

/** A hold's basis (medicine_reference.WITHDRAWAL_RULES). */
export function ruleLabel(t: TFn, rule: string | null | undefined): string {
  return rule && (RULES as readonly string[]).includes(rule)
    ? t(`medicine.rule.${rule}` as MessageKey)
    : "";
}

const CLASSES = [
  "BENZIMIDAZOLE", "IMIDAZOTHIAZOLE", "MACROCYCLIC_LACTONE", "SALICYLANILIDE", "COCCIDIOSTAT",
  "PYRETHROID", "ORGANOPHOSPHATE", "FORMAMIDINE", "ANTIBIOTIC", "NSAID", "TICK_FEVER",
  "BETA_LACTAMASE_INHIBITOR", "PHENYLPYRAZOLE", "PROHIBITED",
] as const;

export function classLabel(t: TFn, code: string): string {
  return (CLASSES as readonly string[]).includes(code) ? t(`medicine.class.${code}` as MessageKey) : code;
}

/** Substances that are one drug in a goat's dose
 *  (medicine_reference.SAME_DRUG_GROUPS): tetramisole is levamisole, so a
 *  goat given both had levamisole twice. A backend test holds it to the
 *  reference. */
export const SAME_DRUG_GROUPS: readonly (readonly string[])[] = [["levamisole", "tetramisole"]];

/** The acknowledgement key of one caution: `${kind}:${animal_id ?? "*"}`. */
export function cautionKey(caution: Pick<MedicineCautionOut, "kind" | "animal_id">): string {
  return `${caution.kind}:${caution.animal_id ?? "*"}`;
}

function param(caution: { params?: Record<string, string | number> }, name: string): string {
  const value = caution.params?.[name];
  return value === undefined ? "" : String(value);
}

function codesOf(joined: string): string[] {
  return joined.split(",").filter(Boolean);
}

/** A product caution's drugs: every code in ``substances`` when there are
 *  more than one, else its ``substance`` (medicine-fu-01). */
function cautionDrugs(t: TFn, caution: { params?: Record<string, string | number> }): string {
  const many = codesOf(param(caution, "substances"));
  return substanceList(t, many.length > 0 ? many : codesOf(param(caution, "substance")));
}

/** The worker's sentence for a caution the check returned. */
export function cautionText(t: TFn, caution: MedicineCautionOut, festivalDate: (iso: string) => string): string {
  switch (caution.kind) {
    case "SALICYLANILIDE_REPEAT": {
      // repair (round 3): a course recorded once is a dose on each of its
      // days, so a closantel-type drug for more than one day repeats itself.
      const day = param(caution, "date");
      const days = param(caution, "course_days");
      if (day) return t("health.medicine.caution.salicylanilideRepeat", { date: festivalDate(day) });
      return days
        ? t("health.medicine.caution.salicylanilideCourse", { days })
        : t("health.medicine.caution.salicylanilideTwice");
    }
    case "CLOSANTEL_YEARLY_LIMIT":
      return t("health.medicine.caution.closantelYearlyLimit", { count: param(caution, "count") });
    case "ALBENDAZOLE_FEMALE":
      return t("health.medicine.caution.albendazoleFemale");
    case "LEVAMISOLE_LATE_PREGNANCY": {
      // The gestation day is the course's last dose day's (repair, round 3).
      const day = param(caution, "gestation_day");
      if (!day) return t("health.medicine.caution.levamisoleLateBucket");
      return param(caution, "course_days")
        ? t("health.medicine.caution.levamisoleLateCourse", { day })
        : t("health.medicine.caution.levamisoleLatePregnancy", { day });
    }
    case "LEVAMISOLE_WITH_ORGANOPHOSPHATE":
      return t("health.medicine.caution.levamisoleWithOrganophosphate");
    case "ORGANOPHOSPHATE":
      // medicine-fu-01: every organophosphate the record gives, in every
      // tick state (the farm never uses one).
      return t("health.medicine.caution.organophosphate", { drugs: cautionDrugs(t, caution) });
    case "NON_PYRETHROID_ACARICIDE":
      // medicine-fu-01 (OD-7): in the AMITRAZ state (``farm_drug``) the
      // farm's tick drug is amitraz, so the sentence never says pyrethroids
      // only; the server sends none in the VET state.
      return t(
        param(caution, "farm_drug") === "AMITRAZ"
          ? "health.medicine.caution.nonPyrethroidAmitraz"
          : "health.medicine.caution.nonPyrethroid",
        { drugs: cautionDrugs(t, caution) },
      );
    case "ACARICIDE_FAILED": {
      // medicine-fu-01: ticks survived this drug's class on this farm; the
      // sentence names each failure and the farm's next drug.
      const failures = param(caution, "failures")
        .split(",")
        .filter(Boolean)
        .map((item) => {
          const [code = "", on = ""] = item.split(":");
          return t("health.medicine.caution.tickFailure", {
            drug: substanceLabel(t, code),
            date: on ? festivalDate(on) : "",
          });
        })
        .join(", ");
      const next = param(caution, "next");
      return t(
        next === "PYRETHROID"
          ? "health.medicine.caution.acaricideFailedPyrethroid"
          : next === "VET"
            ? "health.medicine.caution.acaricideFailedVet"
            : "health.medicine.caution.acaricideFailed",
        { failures },
      );
    }
    case "IMIDOCARB_SAME_DAY":
      return t("health.medicine.caution.imidocarbSameDay", {
        drugs: substanceList(t, codesOf(param(caution, "with"))),
      });
    case "TICK_FEVER_PREGNANCY": {
      // quarantine-v2 round B, repair 4: no gestation day for a doe the
      // arrival check saw late in pregnancy.
      const day = param(caution, "gestation_day");
      const drug = substanceLabel(t, param(caution, "substance"));
      return day === ""
        ? t("health.medicine.caution.tickFeverLateLook", { drug })
        : t("health.medicine.caution.tickFeverPregnancy", { day, drug });
    }
    case "GOAT_FATAL":
      return t("health.medicine.caution.goatFatal", { drugs: cautionDrugs(t, caution) });
    case "DOUBLE_DOSE": {
      // repair (round 5): one drug twice for this goat, from two of the
      // medicines picked for her, or levamisole on a day another record
      // already gave it (``earlier``, with that record's ``date``).
      const all = param(caution, "substances").split(",").filter(Boolean);
      const earlier = param(caution, "earlier").split(",").filter(Boolean);
      const day = param(caution, "date");
      if (!day) return t("health.medicine.caution.doubleDose", { drugs: substanceList(t, all) });
      const again = earlier.length > 0 ? earlier : all;
      const sentence = t("health.medicine.caution.doubleDoseDay", {
        drugs: substanceList(t, again),
        date: festivalDate(day),
      });
      const twice = all.filter((code) => !again.includes(code));
      return twice.length > 0
        ? `${sentence} ${t("health.medicine.caution.doubleDose", { drugs: substanceList(t, twice) })}`
        : sentence;
    }
    case "BAKRID_WITHDRAWAL": {
      // repair (I20): the hold that reaches Bakrid is the date typed in
      // 'Withdrawal until', not the medicine's own rule. medicine-fu-01
      // (pa-22 part 1): a drench may be swapped for one with a shorter hold;
      // an antibiotic never is (the first-line drug, as the vet prescribed);
      // any other medicine gets the neutral sentence.
      const medicine = param(caution, "medicine");
      return t(
        param(caution, "hold") === "typed"
          ? "health.medicine.caution.bakridTypedHold"
          : medicine === "ANTIBIOTIC"
            ? "health.medicine.caution.bakridAntibiotic"
            : medicine === "DRENCH"
              ? "health.medicine.caution.bakridDrench"
              : "health.medicine.caution.bakridWithdrawal",
        { date: festivalDate(param(caution, "festival")) },
      );
    }
    default:
      return caution.kind;
  }
}

/** The substances a caution is about (left out by 'Gave the rest'). A
 *  DOUBLE_DOSE names its drugs in its params (with the rest of each one's
 *  SAME_DRUG_GROUPS group: leaving out every medicine that gives it). */
export function cautionSubstances(
  kind: string,
  params?: Record<string, string | number> | null,
): readonly string[] {
  switch (kind) {
    case "DOUBLE_DOSE": {
      const named = String(params?.substances ?? "")
        .split(",")
        .filter(Boolean);
      // (``earlier``'s drugs are among ``substances``.)
      return [
        ...new Set(named.flatMap((code) => SAME_DRUG_GROUPS.find((group) => group.includes(code)) ?? [code])),
      ];
    }
    case "SALICYLANILIDE_REPEAT":
      return ["closantel", "rafoxanide", "oxyclozanide", "niclosamide"];
    case "CLOSANTEL_YEARLY_LIMIT":
      return ["closantel"];
    case "ALBENDAZOLE_FEMALE":
      return ["albendazole"];
    case "LEVAMISOLE_LATE_PREGNANCY":
    case "LEVAMISOLE_WITH_ORGANOPHOSPHATE":
      return ["levamisole", "tetramisole"];
    case "IMIDOCARB_SAME_DAY":
      // medicine-fu-01: this row's own partners of imidocarb (levamisole,
      // tetramisole or an organophosphate); with none here ('leave' absent)
      // the caution can only be answered 'Given anyway' or by leaving her out.
      return String(params?.leave ?? "")
        .split(",")
        .filter(Boolean);
    case "TICK_FEVER_PREGNANCY":
      return params?.substance ? [String(params.substance)] : [];
    default:
      return [];
  }
}

/** Whether a caution is one drug twice inside this record (repair, round
 *  5): two of the goat's medicines give it, with no earlier dose and no
 *  course behind it (a DOUBLE_DOSE or SALICYLANILIDE_REPEAT with neither a
 *  date nor course days). She was given one of them, so the answer keeps one
 *  and leaves the others out. */
export function doubledInRecord(caution: Pick<MedicineCautionOut, "kind" | "params">): boolean {
  if (caution.kind !== "DOUBLE_DOSE" && caution.kind !== "SALICYLANILIDE_REPEAT") return false;
  return caution.params?.date === undefined && caution.params?.course_days === undefined;
}

/** quarantine-v2 round B, repair 7: the goats of the record somebody left out of
 * this very treatment, shown as a warning of its own. */
export function leftOutText(t: TFn, note: MedicineNoteOut, formatDate: (iso: string) => string): string {
  const params = note.params ?? {};
  const tag = String(params.tag ?? note.animal_id ?? "");
  const reason = String(params.reason ?? "");
  return typeof params.again_on === "string"
    ? t("quarantine.leaveOut.putOff", { tag, reason, date: formatDate(params.again_on) })
    : t("quarantine.leaveOut.formNote", { tag, reason, date: formatDate(String(params.on ?? "")) });
}

export function noteText(t: TFn, note: MedicineNoteOut): string {
  if (note.kind === "SALE_STOCK_PAIR") return t("health.medicine.note.saleStockPair");
  if (note.kind === "SINGLE_DRENCH_GROUP") return t("health.medicine.note.singleDrenchGroup");
  return note.kind;
}

function number(value: number | null | undefined): string {
  return value === null || value === undefined ? "" : String(Number(value.toFixed(3)));
}

/** One dose line of the check. */
export function doseText(t: TFn, line: MedicineDoseOut, formatDate: (iso: string) => string): string {
  const substance = line.substance ? substanceLabel(t, line.substance) : "";
  switch (line.note) {
    case "WEIGH_FIRST":
      return t("health.medicine.dose.weighFirst", { substance });
    case "BY_LABEL":
      return t("health.medicine.dose.byLabel");
    case "FROM_LIST":
      return t("health.medicine.dose.fromList");
    case "NO_ALBENDAZOLE":
      return t("health.medicine.dose.noAlbendazole");
    case "DOUBLE_DOSE":
      // repair (round 5): another medicine picked for the goat gives it.
      return t("health.medicine.dose.doubleDose", { substance });
    case "GIVEN_EARLIER":
      // repair (round 5): another record already gave it on this dose day.
      return t("health.medicine.dose.givenEarlier", { substance });
    case "NO_STRENGTH":
      return t("health.medicine.dose.mgOnly", { substance, mg: number(line.mg) });
    default:
      break;
  }
  const weighed = line.weight_date ? formatDate(line.weight_date) : "";
  const text =
    line.band_kg !== null && line.band_kg !== undefined
      ? t("health.medicine.dose.band", {
          substance,
          ml: number(line.ml),
          mg: number(line.mg),
          band: number(line.band_kg),
          weight: number(line.weight_kg),
          date: weighed,
        })
      : t("health.medicine.dose.own", {
          substance,
          ml: number(line.ml),
          mg: number(line.mg),
          weight: number(line.weight_kg),
          date: weighed,
        });
  // quarantine-v2 round B, repair 1 (R1-m10): where the dosing weight came
  // from (the arrival check, a weighing, the batch average estimate).
  const source = weightSourceKey(line.weight_source);
  return source === null ? text : t("health.doseWeight.withSource", { line: text, source: t(source) });
}

const WEIGHT_SOURCE_KEYS: Readonly<Record<string, MessageKey>> = {
  ARRIVAL_CHECK: "health.doseWeight.source.ARRIVAL_CHECK",
  WEIGHED: "health.doseWeight.source.WEIGHED",
  BATCH_ESTIMATE: "health.doseWeight.source.BATCH_ESTIMATE",
  ENTRY: "health.doseWeight.source.ENTRY",
};

function weightSourceKey(source: string | null | undefined): MessageKey | null {
  return typeof source === "string" && Object.hasOwn(WEIGHT_SOURCE_KEYS, source)
    ? WEIGHT_SOURCE_KEYS[source]
    : null;
}

/** The medicine answers a record form keeps between checks. Each answer
 * carries the stamp of the question it answered (repair I23): the product
 * kind of the picks, the medicine check's body for the vet's authority, and
 * the inputs each other answer depends on. */
export interface MedicineChoices {
  productIds: number[];
  /** The product kind the picks were made for ("" with no pick). */
  productKind: "" | "MEDICINE" | "VACCINE";
  courseDays: string;
  authority: string;
  /** medicineRuleKey of the check body the authority answered. */
  authorityFor: string;
  prohibitedGiven: boolean;
  prohibitedFor: string;
  noMedicine: boolean;
  alternatives: string[];
  alternativesFor: string;
  /** "" unanswered; "record": on the record's date; "today". */
  doseDay: "" | "record" | "today";
  doseDayFor: string;
  /** cautionKey -> 'Given anyway'. */
  acknowledged: string[];
  acknowledgedFor: string;
  /** animal id -> product ids left out ('Gave the rest'). Never lapses
   *  during the dialog: read only for picked products and written goats. */
  omitted: Record<number, number[]>;
  /** Animals left out of the record ('Not given: leave out'). */
  leftOut: number[];
  /** animal id -> the substances her mark named when she was left out, for
   *  the note after the save (her cautions leave the check with her). */
  leftOutMarks: Record<number, string[]>;
  leftOutFor: string;
  /** medicine-fu-01: the prescription's number or date, as typed. A plain
   *  value (one prescription covers the handling): sent only while the
   *  ready check asks for the paperwork. */
  prescriptionRef: string;
  /** A reserve antibiotic's justification: a lab culture result or the
   *  vet's written reason, and its text. Plain values, sent only while the
   *  ready check names a reserve antibiotic. */
  justificationKind: "" | JustificationKind;
  justification: string;
  /** 'Already given without this paperwork' (stamp W): sent only while a
   *  needed fact is empty. */
  prescriptionMissing: boolean;
  prescriptionMissingFor: string;
  /** The tick question's answer (stamp T) and, for COUNTED, the marked
   *  goats in order (a goat not chosen yet is null; the count as typed). */
  tickAnswer: "" | TickAnswer;
  tickRows: TickRow[];
  tickFor: string;
}

/** A reserve antibiotic's justification kinds (medicine_reference
 *  JUSTIFICATION_KINDS). */
export const JUSTIFICATION_KINDS = ["CULTURE", "VET_REASON"] as const;
export type JustificationKind = (typeof JUSTIFICATION_KINDS)[number];

/** The tick question's answers (medicine_reference TICK_CHECK_ANSWERS). */
export const TICK_ANSWERS = ["COUNTED", "NOT_COUNTED", "NO_TICKS", "TEST_DIP"] as const;
export type TickAnswer = (typeof TICK_ANSWERS)[number];

/** One marked goat's row on the record form. */
export interface TickRow {
  animalId: number | null;
  ticks: string;
}

export const NO_MEDICINE_CHOICES: MedicineChoices = {
  productIds: [],
  productKind: "",
  courseDays: "",
  authority: "",
  authorityFor: "",
  prohibitedGiven: false,
  prohibitedFor: "",
  noMedicine: false,
  alternatives: [],
  alternativesFor: "",
  doseDay: "",
  doseDayFor: "",
  acknowledged: [],
  acknowledgedFor: "",
  omitted: {},
  leftOut: [],
  leftOutMarks: {},
  leftOutFor: "",
  prescriptionRef: "",
  justificationKind: "",
  justification: "",
  prescriptionMissing: false,
  prescriptionMissingFor: "",
  tickAnswer: "",
  tickRows: [],
  tickFor: "",
};

/** The omitted_products pairs of the choices, for the record's animals. */
export function omittedPairs(
  choices: MedicineChoices,
  animalIds: readonly number[],
): { animal_id: number; product_id: number }[] {
  const written = new Set(animalIds);
  return Object.entries(choices.omitted).flatMap(([animal, products]) =>
    written.has(Number(animal))
      ? products
          .filter((product) => choices.productIds.includes(product))
          .map((product) => ({ animal_id: Number(animal), product_id: product }))
      : [],
  );
}

/** The acknowledgements of the choices, as the write takes them. */
export function acknowledgements(choices: MedicineChoices): { kind: string; animal_id: number | null }[] {
  return choices.acknowledged.map((key) => {
    const [kind, animal] = key.split(":");
    return { kind: kind ?? "", animal_id: animal === "*" || animal === undefined ? null : Number(animal) };
  });
}

// ---------------------------------------------------------------------------
// The programme rules the form mirrors (backend/app/models/medicine_reference
// programme_classes, programme_givers and coccidiosis_target;
// services/health._normalize). tests/test_medicine_register_repair.py holds
// these tables and constants to the reference.
// ---------------------------------------------------------------------------

/** Each substance's classes (medicine_reference.SUBSTANCES), one line a code. */
export const SUBSTANCE_CLASSES: Readonly<Record<SubstanceCode, readonly string[]>> = {
  fenbendazole: ["BENZIMIDAZOLE"],
  albendazole: ["BENZIMIDAZOLE"],
  triclabendazole: ["BENZIMIDAZOLE"],
  levamisole: ["IMIDAZOTHIAZOLE"],
  tetramisole: ["IMIDAZOTHIAZOLE"],
  ivermectin: ["MACROCYCLIC_LACTONE"],
  moxidectin: ["MACROCYCLIC_LACTONE"],
  doramectin: ["MACROCYCLIC_LACTONE"],
  eprinomectin: ["MACROCYCLIC_LACTONE"],
  abamectin: ["MACROCYCLIC_LACTONE"],
  closantel: ["SALICYLANILIDE"],
  rafoxanide: ["SALICYLANILIDE"],
  oxyclozanide: ["SALICYLANILIDE"],
  niclosamide: ["SALICYLANILIDE"],
  toltrazuril: ["COCCIDIOSTAT"],
  amprolium: ["COCCIDIOSTAT"],
  cypermethrin: ["PYRETHROID"],
  deltamethrin: ["PYRETHROID"],
  flumethrin: ["PYRETHROID"],
  fenvalerate: ["PYRETHROID"],
  permethrin: ["PYRETHROID"],
  amitraz: ["FORMAMIDINE"],
  fipronil: ["PHENYLPYRAZOLE"],
  chlorpyrifos: ["ORGANOPHOSPHATE"],
  coumaphos: ["ORGANOPHOSPHATE"],
  diazinon: ["ORGANOPHOSPHATE"],
  dichlorvos: ["ORGANOPHOSPHATE"],
  malathion: ["ORGANOPHOSPHATE"],
  phoxim: ["ORGANOPHOSPHATE"],
  trichlorfon: ["ORGANOPHOSPHATE"],
  fenthion: ["ORGANOPHOSPHATE"],
  propetamphos: ["ORGANOPHOSPHATE"],
  ethion: ["ORGANOPHOSPHATE"],
  oxytetracycline: ["ANTIBIOTIC"],
  tylosin: ["ANTIBIOTIC"],
  enrofloxacin: ["ANTIBIOTIC"],
  ceftiofur: ["ANTIBIOTIC"],
  penicillin: ["ANTIBIOTIC"],
  amoxicillin: ["ANTIBIOTIC"],
  ampicillin: ["ANTIBIOTIC"],
  cloxacillin: ["ANTIBIOTIC"],
  doxycycline: ["ANTIBIOTIC"],
  chlortetracycline: ["ANTIBIOTIC"],
  tetracycline: ["ANTIBIOTIC"],
  florfenicol: ["ANTIBIOTIC"],
  lincomycin: ["ANTIBIOTIC"],
  tilmicosin: ["ANTIBIOTIC"],
  tulathromycin: ["ANTIBIOTIC"],
  aminoglycoside: ["ANTIBIOTIC"],
  sulphonamide: ["ANTIBIOTIC"],
  quinolone: ["ANTIBIOTIC"],
  cephalosporin: ["ANTIBIOTIC"],
  cefalexin: ["ANTIBIOTIC"],
  clavulanate: ["BETA_LACTAMASE_INHIBITOR"],
  sulbactam: ["BETA_LACTAMASE_INHIBITOR"],
  tazobactam: ["BETA_LACTAMASE_INHIBITOR"],
  meloxicam: ["NSAID"],
  flunixin: ["NSAID"],
  buparvaquone: ["TICK_FEVER"],
  diminazene: ["TICK_FEVER"],
  imidocarb: ["TICK_FEVER"],
  nitrofuran: ["PROHIBITED"],
  nitroimidazole: ["PROHIBITED"],
  glycopeptide: ["PROHIBITED"],
  chloramphenicol: ["PROHIBITED"],
  colistin: ["PROHIBITED"],
  streptomycin: ["PROHIBITED"],
  dihydrostreptomycin: ["PROHIBITED"],
  sulphamethoxazole: ["PROHIBITED"],
  carbadox: ["PROHIBITED"],
  ureidopenicillin: ["PROHIBITED"],
  ceftaroline: ["PROHIBITED"],
  carbapenem: ["PROHIBITED"],
  monobactam: ["PROHIBITED"],
  lipopeptide: ["PROHIBITED"],
  oxazolidinone: ["PROHIBITED"],
  fidaxomicin: ["PROHIBITED"],
  plazomicin: ["PROHIBITED"],
  glycylcycline: ["PROHIBITED"],
  antiviral: ["PROHIBITED"],
  nitazoxanide: ["PROHIBITED"],
  diclofenac: ["PROHIBITED"],
  aceclofenac: ["PROHIBITED"],
  ketoprofen: ["PROHIBITED"],
  nimesulide: ["PROHIBITED"],
};

/** A product's classes: what the server sent, and what its substances are
 *  (the server derives them from the substances, so a product listed with
 *  no classes still reads as its ingredients). */
export function classesOf(product: {
  classes?: readonly string[] | null;
  substances?: readonly string[] | null;
}): string[] {
  const found = new Set(product.classes ?? []);
  for (const code of product.substances ?? []) {
    if (isSubstance(code)) for (const cls of SUBSTANCE_CLASSES[code]) found.add(cls);
  }
  return [...found];
}

/** A deworming record gives a dewormer (any drench group); the anti-coccidial
 *  drench a coccidiostat (medicine_reference.programme_classes). */
export const DEWORMING_PROGRAMME_CLASSES = [
  "BENZIMIDAZOLE",
  "IMIDAZOTHIAZOLE",
  "MACROCYCLIC_LACTONE",
  "SALICYLANILIDE",
] as const;
export const ANTI_COCCIDIAL_PROGRAMME_CLASSES = ["COCCIDIOSTAT"] as const;
/** The anti-coccidial TREATMENT programme (services/medicines.ANTI_COCCIDIAL_TEMPLATE). */
export const ANTI_COCCIDIAL_PROGRAMME = "Anti-coccidial drench";
/** The words that make a treatment a coccidiosis treatment
 *  (medicine_reference.coccidiosis_target): a letter run holding a stem, or
 *  the te glossary's stem in Telugu script. */
export const COCCIDIOSIS_STEMS = ["coccid", "eimeri"] as const;
export const COCCIDIOSIS_TELUGU_STEMS = ["కాక్సిడ"] as const;

/** A programme name as the dose readers compare it (services/health._normalize). */
export function normalizeProgrammeName(name: string | null | undefined): string {
  return (name ?? "").toLowerCase().replace(/\+/g, " + ").split(/\s+/).filter(Boolean).join(" ");
}

export function isAntiCoccidialProgramme(name: string | null | undefined): boolean {
  const key = normalizeProgrammeName(name);
  return key !== "" && key === normalizeProgrammeName(ANTI_COCCIDIAL_PROGRAMME);
}

/** Whether a treatment's schedule name names a TREATMENT programme (the
 *  drench, or one of ``names`` the farm's programme list holds). */
export function isTreatmentProgramme(name: string | null | undefined, names: readonly string[]): boolean {
  const key = normalizeProgrammeName(name);
  return key !== "" && [ANTI_COCCIDIAL_PROGRAMME, ...names].some((item) => normalizeProgrammeName(item) === key);
}

export function coccidiosisTarget(text: string | null | undefined): boolean {
  if (!text) return false;
  if (COCCIDIOSIS_TELUGU_STEMS.some((stem) => text.includes(stem))) return true;
  const words = text.toLowerCase().match(/[a-z]+/g) ?? [];
  return words.some((word) => COCCIDIOSIS_STEMS.some((stem) => word.includes(stem)));
}

/** The classes a record of ``type`` filed under ``templateName`` must give
 *  one of (none: no programme). */
export function programmeClassesFor(type: string, templateName: string | null | undefined): readonly string[] {
  if (type === "DEWORMING") return DEWORMING_PROGRAMME_CLASSES;
  if (type === "TREATMENT" && isAntiCoccidialProgramme(templateName)) return ANTI_COCCIDIAL_PROGRAMME_CLASSES;
  return [];
}

/** The picked products that may give the programme: those of its classes;
 *  only when none is, those with no ingredient the reference knows. null:
 *  the record has no programme. */
export function programmeGiverIds(
  products: readonly { id: number; classes?: readonly string[] | null; substances?: readonly string[] | null }[],
  classes: readonly string[],
): number[] | null {
  if (classes.length === 0) return null;
  const givers = products
    .filter((product) => classesOf(product).some((cls) => classes.includes(cls)))
    .map((product) => product.id);
  if (givers.length > 0) return givers;
  return products.filter((product) => (product.substances ?? []).length === 0).map((product) => product.id);
}

// ---------------------------------------------------------------------------
// Answers bound to their questions (repair I23-I25)
// ---------------------------------------------------------------------------

/** What the record form's medicine answers answer: the form's fields. */
export interface MedicineQuestion {
  type: string;
  scope: "animal" | "bucket" | "batch";
  /** The record's date ("" is today). */
  recordDate: string;
  today: string;
  productName: string;
  diseaseTarget: string;
  /** The typed 'Withdrawal until' date ("" none). */
  withdrawalUntil: string;
  /** "Given before this animal was bought" ticked and offered. */
  sellerDose: boolean;
  /** The schedule name under Advanced (a programme, or free text). */
  templateName: string;
  /** The farm's TREATMENT programmes by name. */
  treatmentProgrammeNames: readonly string[];
  /** The goat of a one-goat record, or a pen or batch's reviewed goats
   *  before any is left out (writtenAnimalIds takes the leave-outs off). */
  animalIds: readonly number[];
  /** medicine-fu-01: the pen of a pen record ("" none) and the batch of a
   *  batch record (null none): the tick question's treatment. */
  bucket?: string;
  purchaseBatchId?: number | null;
  /** The form's 'Vet' as typed: a prescription fact. */
  vetName?: string;
}

/** The goats the record writes: the reviewed goats less those left out. */
export function writtenAnimalIds(choices: MedicineChoices, q: MedicineQuestion): number[] {
  if (q.scope === "animal") return [...q.animalIds];
  return q.animalIds.filter((id) => !choices.leftOut.includes(id));
}

/** The question an answer's type part reads: the record types that take the
 *  same medicines share one (a deworming changed to a treatment keeps its
 *  picks and their answers); a vaccination, a footbath and an exam each are
 *  their own. */
function typeClass(type: string): string {
  return productKindFor(type) ?? type;
}

function stamp(...parts: unknown[]): string {
  return JSON.stringify(parts);
}

function sortedIds(ids: readonly number[]): number[] {
  return [...ids].sort((a, b) => a - b);
}

/** The day the record's doses were given, as the write reads it: today when
 *  'Today' is answered for a backdated record within DOSED_ON_MAX_LAG_DAYS,
 *  else the record's date ("" is today). */
function doseDayOf(q: MedicineQuestion, choices: Pick<MedicineChoices, "doseDay" | "prohibitedGiven">): string {
  const backdated = q.recordDate !== "" && q.recordDate < q.today;
  const todayAllowed = backdated && daysBetween(q.recordDate, q.today) <= DOSED_ON_MAX_LAG_DAYS;
  const exempt = q.sellerDose || choices.prohibitedGiven;
  return choices.doseDay === "today" && backdated && todayAllowed && !exempt ? q.today : q.recordDate || q.today;
}

/** The stamps of each answer's question. */
export function medicineStamps(q: MedicineQuestion, choices: MedicineChoices) {
  const picks = sortedIds(choices.productIds);
  return {
    prohibited: stamp(
      "P",
      typeClass(q.type),
      q.scope,
      sortedIds(writtenAnimalIds(choices, q)),
      picks,
      q.productName,
      q.diseaseTarget,
    ),
    alternatives: stamp("A", typeClass(q.type), q.productName),
    doseDay: stamp("D", q.recordDate),
    acknowledged: stamp("K", typeClass(q.type), picks, q.productName, q.recordDate),
    leftOut: stamp("L", typeClass(q.type), picks, q.productName, q.diseaseTarget),
    // medicine-fu-01: the escape answers for these medicines and goats.
    prescriptionMissing: stamp(
      "W",
      typeClass(q.type),
      picks,
      q.productName,
      sortedIds(writtenAnimalIds(choices, q)),
    ),
    // The tick question answers for this treatment (its pen or batch, its
    // medicines and the day they were given), never for the goats written:
    // leaving a goat out drops only her row.
    tick: stamp(
      "T",
      typeClass(q.type),
      q.scope,
      q.scope === "bucket" ? (q.bucket ?? "") : "",
      q.scope === "batch" ? (q.purchaseBatchId ?? null) : null,
      picks,
      q.productName,
      doseDayOf(q, choices),
    ),
  };
}

/** Pen or batch TREATMENT, DEWORMING and VITAMIN records with 2 or more
 *  picks may leave a goat out of one medicine; never a vaccination (its
 *  credit is shared by every row) or a footbath. */
export function omissionsAllowed(q: Pick<MedicineQuestion, "scope" | "type">, pickCount: number): boolean {
  return q.scope !== "animal" && (DOSING_EVENT_TYPES as readonly string[]).includes(q.type) && pickCount >= 2;
}

/** 'No medicine was given' is offered on a treatment naming no medicine, no
 *  hold date and no course, filed under no TREATMENT programme and naming no
 *  coccidiosis in its target or schedule name (the server's I19). */
export function noMedicineOffered(
  q: MedicineQuestion,
  current: Pick<MedicineChoices, "productIds" | "courseDays">,
): boolean {
  return (
    q.type === "TREATMENT" &&
    current.productIds.length === 0 &&
    q.productName.trim() === "" &&
    q.withdrawalUntil === "" &&
    (current.courseDays === "" || current.courseDays === "1") &&
    !isTreatmentProgramme(q.templateName, q.treatmentProgrammeNames) &&
    !coccidiosisTarget(q.diseaseTarget) &&
    !coccidiosisTarget(q.templateName)
  );
}

/** A linked duty whose set is a purchase batch's: it keeps its exact set (no
 *  leave-out; the goat is recorded on her own first). */
export function isLinkedBatchDuty(task: { purchase_batch_id?: number | null } | null | undefined): boolean {
  return task !== null && task !== undefined && task.purchase_batch_id !== null && task.purchase_batch_id !== undefined;
}

function stableValue(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(stableValue);
  if (value !== null && typeof value === "object") {
    return Object.fromEntries(
      Object.keys(value as Record<string, unknown>)
        .sort()
        .map((key) => [key, stableValue((value as Record<string, unknown>)[key])]),
    );
  }
  return value;
}

/** The medicine check body's stable key (null: no check). The vet's
 *  authority is stamped with it: any input of the rule it lowers changes it. */
export function medicineRuleKey(body: object | null): string | null {
  return body === null ? null : JSON.stringify(stableValue(body));
}

function sameIds(a: readonly number[], b: readonly number[]): boolean {
  return a.length === b.length && a.every((id, index) => id === b[index]);
}

function sameStrings(a: readonly string[], b: readonly string[]): boolean {
  return a.length === b.length && a.every((item, index) => item === b[index]);
}

function sameOmitted(a: Record<number, number[]>, b: Record<number, number[]>): boolean {
  const keys = Object.keys(a);
  return (
    keys.length === Object.keys(b).length &&
    keys.every((key) => {
      const other = b[Number(key)];
      return other !== undefined && sameIds(a[Number(key)] ?? [], other);
    })
  );
}

/** The omission pairs a record of these picks and goats reads. */
function visibleOmitted(
  omitted: Record<number, number[]>,
  q: MedicineQuestion,
  productIds: readonly number[],
  written: readonly number[],
): Record<number, number[]> {
  if (!omissionsAllowed(q, productIds.length)) return {};
  const out: Record<number, number[]> = {};
  for (const [animal, products] of Object.entries(omitted)) {
    const id = Number(animal);
    if (!written.includes(id)) continue;
    const kept = products.filter((product) => productIds.includes(product));
    if (kept.length > 0) out[id] = kept;
  }
  return out;
}

/** The answers whose question changed, cleared (with their stamps): the picks
 *  of another product kind, a goat left out for other picks, text or target,
 *  'It was already given' for another record, alternatives for another text,
 *  the dose day of another date, 'Given anyway' for other picks, text or
 *  date, the vet's authority for another check body (``ruleKey``; undefined
 *  skips it), and 'No medicine was given' once it is not offered. Omissions
 *  and the course are never cleared here (they are held back while they do
 *  not apply). Returns ``stored`` itself when nothing lapses. */
function lapsed(stored: MedicineChoices, q: MedicineQuestion, ruleKey: string | null | undefined): MedicineChoices {
  const kind = productKindFor(q.type);
  const picksLapse = stored.productIds.length > 0 && (kind === null || stored.productKind !== kind);
  const productIds = picksLapse ? [] : stored.productIds;
  const base = { ...stored, productIds };
  const stamps = medicineStamps(q, base);
  const leftOutLapse = stored.leftOut.length > 0 && stored.leftOutFor !== stamps.leftOut;
  const withLeftOut = leftOutLapse ? { ...base, leftOut: [] as number[] } : base;
  const after = medicineStamps(q, withLeftOut);
  const prohibitedLapse = stored.prohibitedGiven && stored.prohibitedFor !== after.prohibited;
  const alternativesLapse = stored.alternatives.length > 0 && stored.alternativesFor !== after.alternatives;
  const doseDayLapse = stored.doseDay !== "" && stored.doseDayFor !== after.doseDay;
  const acknowledgedLapse = stored.acknowledged.length > 0 && stored.acknowledgedFor !== after.acknowledged;
  const authorityLapse = ruleKey !== undefined && stored.authority !== "" && stored.authorityFor !== (ruleKey ?? "");
  const courseDays = (DOSING_EVENT_TYPES as readonly string[]).includes(q.type) ? stored.courseDays : "";
  const noMedicineLapse = stored.noMedicine && !noMedicineOffered(q, { productIds, courseDays });
  const missingLapse = stored.prescriptionMissing && stored.prescriptionMissingFor !== after.prescriptionMissing;
  const tickLapse =
    (stored.tickAnswer !== "" || stored.tickRows.length > 0) && stored.tickFor !== after.tick;
  if (
    !picksLapse &&
    !leftOutLapse &&
    !prohibitedLapse &&
    !alternativesLapse &&
    !doseDayLapse &&
    !acknowledgedLapse &&
    !authorityLapse &&
    !noMedicineLapse &&
    !missingLapse &&
    !tickLapse
  ) {
    return stored;
  }
  return {
    ...stored,
    ...(picksLapse ? { productIds: [], productKind: "" as const } : {}),
    ...(leftOutLapse ? { leftOut: [], leftOutMarks: {}, leftOutFor: "" } : {}),
    ...(prohibitedLapse ? { prohibitedGiven: false, prohibitedFor: "" } : {}),
    ...(alternativesLapse ? { alternatives: [], alternativesFor: "" } : {}),
    ...(doseDayLapse ? { doseDay: "" as const, doseDayFor: "" } : {}),
    ...(acknowledgedLapse ? { acknowledged: [], acknowledgedFor: "" } : {}),
    ...(authorityLapse ? { authority: "", authorityFor: "" } : {}),
    ...(noMedicineLapse ? { noMedicine: false } : {}),
    ...(missingLapse ? { prescriptionMissing: false, prescriptionMissingFor: "" } : {}),
    ...(tickLapse ? { tickAnswer: "" as const, tickRows: [], tickFor: "" } : {}),
  };
}

/** The lapses committed to state: what the commit effect stores (never the
 *  omissions or the course, which are only held back). ``stored`` itself
 *  when nothing lapses, so the effect cannot loop. */
export function committedMedicineChoices(
  stored: MedicineChoices,
  q: MedicineQuestion,
  ruleKey: string | null | undefined,
): MedicineChoices {
  return lapsed(stored, q, ruleKey);
}

/** The answers that apply to the form as it stands (what the panel shows and
 *  both request bodies send): the lapsed answers gone, the omissions only for
 *  picked products and written goats of a record that allows them, and the
 *  course only on a dosing record. ``stored`` itself when nothing differs. */
export function currentMedicineChoices(
  stored: MedicineChoices,
  q: MedicineQuestion,
  ruleKey: string | null | undefined,
): MedicineChoices {
  const live = lapsed(stored, q, ruleKey);
  const written = writtenAnimalIds(live, q);
  const omitted = visibleOmitted(live.omitted, q, live.productIds, written);
  const courseDays = (DOSING_EVENT_TYPES as readonly string[]).includes(q.type) ? live.courseDays : "";
  // medicine-fu-01: a marked goat left out of the record drops her row only.
  const tickRows = live.tickRows.filter((row) => row.animalId === null || written.includes(row.animalId));
  if (
    sameOmitted(omitted, live.omitted) &&
    courseDays === live.courseDays &&
    tickRows.length === live.tickRows.length
  ) {
    return live;
  }
  return { ...live, omitted, courseDays, tickRows };
}

/** A setter's choices merged back into state: only the omission pairs the
 *  view showed are replaced (every other stored pair is kept, so an untick
 *  and re-tick, or a pick changed at one-goat scope, never erases one), and
 *  a course held back off the dosing types comes back unless it was edited.
 *  ``view`` is what the panel showed (currentMedicineChoices). */
export function fromView(
  stored: MedicineChoices,
  view: MedicineChoices,
  next: MedicineChoices,
  q: MedicineQuestion,
): MedicineChoices {
  const written = writtenAnimalIds(view, q);
  const allowed = omissionsAllowed(q, view.productIds.length);
  const shown = (animal: number, product: number) =>
    allowed && written.includes(animal) && view.productIds.includes(product);
  const omitted: Record<number, number[]> = {};
  for (const [animal, products] of Object.entries(stored.omitted)) {
    const kept = products.filter((product) => !shown(Number(animal), product));
    if (kept.length > 0) omitted[Number(animal)] = kept;
  }
  for (const [animal, products] of Object.entries(next.omitted)) {
    const id = Number(animal);
    const added = products.filter((product) => shown(id, product));
    if (added.length > 0) omitted[id] = [...new Set([...(omitted[id] ?? []), ...added])];
  }
  return {
    ...next,
    omitted,
    courseDays: next.courseDays === view.courseDays ? stored.courseDays : next.courseDays,
  };
}

/** ``next`` with each answer that changed from what the panel showed
 * (``view``, currentMedicineChoices) stamped with the question it now
 * answers; an unchanged answer keeps its stamp, so a pick, a text or a date
 * changed afterwards makes it lapse. ``ruleKey`` is the medicine check body's
 * key the vet's authority answers. */
export function stampMedicineChoices(
  next: MedicineChoices,
  view: MedicineChoices,
  q: MedicineQuestion,
  ruleKey: string | null,
): MedicineChoices {
  const stamps = medicineStamps(q, next);
  const kind = productKindFor(q.type);
  return {
    ...next,
    productKind:
      next.productIds.length === 0
        ? ""
        : sameIds(next.productIds, view.productIds) && view.productKind !== ""
          ? view.productKind
          : (kind ?? ""),
    authorityFor:
      next.authority === ""
        ? ""
        : next.authority === view.authority && view.authorityFor !== ""
          ? view.authorityFor
          : (ruleKey ?? ""),
    prohibitedFor: !next.prohibitedGiven
      ? ""
      : view.prohibitedGiven && view.prohibitedFor !== ""
        ? view.prohibitedFor
        : stamps.prohibited,
    alternativesFor:
      next.alternatives.length === 0
        ? ""
        : sameStrings(next.alternatives, view.alternatives) && view.alternativesFor !== ""
          ? view.alternativesFor
          : stamps.alternatives,
    doseDayFor:
      next.doseDay === ""
        ? ""
        : next.doseDay === view.doseDay && view.doseDayFor !== ""
          ? view.doseDayFor
          : stamps.doseDay,
    acknowledgedFor:
      next.acknowledged.length === 0
        ? ""
        : sameStrings(next.acknowledged, view.acknowledged) && view.acknowledgedFor !== ""
          ? view.acknowledgedFor
          : stamps.acknowledged,
    leftOutFor:
      next.leftOut.length === 0
        ? ""
        : sameIds(next.leftOut, view.leftOut) && view.leftOutFor !== ""
          ? view.leftOutFor
          : stamps.leftOut,
    prescriptionMissingFor: !next.prescriptionMissing
      ? ""
      : view.prescriptionMissing && view.prescriptionMissingFor !== ""
        ? view.prescriptionMissingFor
        : stamps.prescriptionMissing,
    tickFor:
      next.tickAnswer === "" && next.tickRows.length === 0
        ? ""
        : next.tickAnswer === view.tickAnswer && sameTickRows(next.tickRows, view.tickRows) && view.tickFor !== ""
          ? view.tickFor
          : stamps.tick,
  };
}

function sameTickRows(a: readonly TickRow[], b: readonly TickRow[]): boolean {
  return a.length === b.length && a.every((row, index) => row.animalId === b[index]?.animalId && row.ticks === b[index]?.ticks);
}

/** The last 200 answer's alternatives and banned names, each kept with the
 *  stamp of the question it answered: the panel shows them while an answer
 *  to them stands, even when the next check fails. */
export interface RememberedCheck {
  alternatives: { stamp: string; groups: string[][] } | null;
  prohibited: { stamp: string; names: string[] } | null;
}

export const NO_REMEMBERED_CHECK: RememberedCheck = { alternatives: null, prohibited: null };

export function rememberCheck(
  previous: RememberedCheck,
  check: MedicineCheckOut | undefined,
  q: MedicineQuestion,
  current: MedicineChoices,
): RememberedCheck {
  if (check === undefined || !check.applies) return previous;
  const stamps = medicineStamps(q, current);
  const groups = (check.alternatives ?? []).map((group) => [...group]);
  const names = [...(check.prohibited ?? [])];
  const alternatives = groups.length > 0 ? { stamp: stamps.alternatives, groups } : previous.alternatives;
  const prohibited = names.length > 0 ? { stamp: stamps.prohibited, names } : previous.prohibited;
  const same =
    alternatives === previous.alternatives ||
    (alternatives !== null &&
      previous.alternatives !== null &&
      alternatives.stamp === previous.alternatives.stamp &&
      JSON.stringify(alternatives.groups) === JSON.stringify(previous.alternatives.groups));
  const sameBanned =
    prohibited === previous.prohibited ||
    (prohibited !== null &&
      previous.prohibited !== null &&
      prohibited.stamp === previous.prohibited.stamp &&
      sameStrings(prohibited.names, previous.prohibited.names));
  return same && sameBanned ? previous : { alternatives, prohibited };
}

/** The remembered groups and names for the question on screen (none when
 *  they answered another). */
export function rememberedFor(
  remembered: RememberedCheck,
  q: MedicineQuestion,
  current: MedicineChoices,
): { alternatives: string[][]; prohibited: string[] } {
  const stamps = medicineStamps(q, current);
  return {
    alternatives:
      remembered.alternatives !== null && remembered.alternatives.stamp === stamps.alternatives
        ? remembered.alternatives.groups
        : [],
    prohibited:
      remembered.prohibited !== null && remembered.prohibited.stamp === stamps.prohibited
        ? remembered.prohibited.names
        : [],
  };
}

/** The dose-day question (repair I24, its one owner): a record dated before
 *  today, of a type the medicine check reads, is asked when the doses were
 *  given wherever the date may move a medicine fact. A seller's dose and a
 *  banned drug already given are exempt (never asked, never sent).
 *
 * - likely: a dosing record (unless 'No medicine was given'), or a
 *   vaccination with vaccines picked; may: likely, any vaccination, or a
 *   footbath naming a product or a date;
 * - while the check is unsettled the question is asked when likely, and the
 *   save waits when may; once settled, asked and waited for exactly when the
 *   check says the dose day matters; after a failure, when likely, or for a
 *   vaccination or footbath with a typed name;
 * - an answer stays shown while it stands; 'Today' is offered only within
 *   DOSED_ON_MAX_LAG_DAYS of the record's date. */
export function doseDayState(args: {
  type: string;
  recordDate: string;
  today: string;
  exempt: boolean;
  choices: Pick<MedicineChoices, "doseDay" | "noMedicine" | "productIds">;
  typedName: string;
  typedDate: string;
  status: "loading" | "error" | "ready";
  check: MedicineCheckOut | undefined;
}): { asked: boolean; blocks: boolean; todayAllowed: boolean } {
  const backdated = args.recordDate !== "" && args.recordDate < args.today;
  const todayAllowed = backdated && daysBetween(args.recordDate, args.today) <= DOSED_ON_MAX_LAG_DAYS;
  if (!backdated || args.exempt || !(MEDICINE_CHECK_TYPES as readonly string[]).includes(args.type)) {
    return { asked: false, blocks: false, todayAllowed };
  }
  const dosing = (DOSING_EVENT_TYPES as readonly string[]).includes(args.type);
  const likely =
    (dosing && !args.choices.noMedicine) || (args.type === "VACCINE" && args.choices.productIds.length > 0);
  const may =
    likely ||
    args.type === "VACCINE" ||
    (args.type === "FOOTBATH" && (args.typedName.trim() !== "" || args.typedDate !== ""));
  let asked: boolean;
  let waits: boolean;
  if (args.status === "error") {
    asked =
      likely || ((args.type === "VACCINE" || args.type === "FOOTBATH") && args.typedName.trim() !== "");
    waits = asked;
  } else if (args.status === "ready" && args.check !== undefined) {
    asked = Boolean(args.check.applies && args.check.dose_day_matters);
    waits = asked;
  } else {
    asked = likely;
    waits = may;
  }
  const answered = args.choices.doseDay !== "";
  return { asked: asked || answered, blocks: waits && !answered, todayAllowed };
}

/** A count as typed, or null when it is not a whole number from ``min`` to
 *  ``max``. */
export function tickCount(text: string, min: number, max: number): number | null {
  const value = text.trim();
  if (!/^\d{1,4}$/.test(value)) return null;
  const count = Number(value);
  return count >= min && count <= max ? count : null;
}

/** The marked goats a COUNTED answer sends (medicine-fu-01, R15): rows naming
 *  a goat the ready check lists as eligible, each once, with a count of 1 to
 *  the check's largest, at most the check's number of goats. */
export function tickMarked(
  rows: readonly TickRow[],
  ask: Pick<TickCheckAskOut, "eligible_animal_ids" | "max_ticks" | "count_goats">,
): { animal_id: number; ticks: number }[] {
  const eligible = new Set(ask.eligible_animal_ids ?? []);
  const seen = new Set<number>();
  const marked: { animal_id: number; ticks: number }[] = [];
  for (const row of rows) {
    if (row.animalId === null || seen.has(row.animalId) || !eligible.has(row.animalId)) continue;
    const ticks = tickCount(row.ticks, 1, ask.max_ticks);
    if (ticks === null) continue;
    seen.add(row.animalId);
    marked.push({ animal_id: row.animalId, ticks });
  }
  return marked.slice(0, ask.count_goats);
}

/** Whether a reserve antibiotic's justification as answered is one the
 *  write takes: a kind and its text, and only a culture result when the
 *  check says only one will do. */
export function justificationComplete(
  ask: Pick<PrescriptionAskOut, "culture_only">,
  choices: Pick<MedicineChoices, "justificationKind" | "justification">,
): boolean {
  return (
    choices.justificationKind !== "" &&
    choices.justification.trim() !== "" &&
    (!ask.culture_only || choices.justificationKind === "CULTURE")
  );
}

/** Whether a fact the ready check's prescription ask needs is still empty:
 *  the vet's name, the prescription's number or date, or a reserve
 *  antibiotic's justification (medicine-fu-01, R3-R5). */
export function prescriptionGaps(
  ask: Pick<PrescriptionAskOut, "reserve" | "culture_only">,
  choices: Pick<MedicineChoices, "prescriptionRef" | "justificationKind" | "justification">,
  vetName: string,
): boolean {
  if (vetName.trim() === "" || choices.prescriptionRef.trim() === "") return true;
  return (ask.reserve ?? []).length > 0 && !justificationComplete(ask, choices);
}

/** The medicine fields of the medicine check's body (``mode`` "check") and of
 *  the write's ("write"), from the answers that apply: one builder, so both
 *  send the same answers; new fields only when used. medicine-fu-01: the
 *  write sends the prescription facts and the tick answer only while the
 *  ready check (``check``) asks for them, and the escape only while a needed
 *  fact is empty (the check never takes them). */
export function medicineRequestFields(
  q: MedicineQuestion,
  current: MedicineChoices,
  mode: "check" | "write",
  check?: Pick<MedicineCheckOut, "prescription" | "tick_check"> | null,
): Record<string, unknown> {
  const kind = productKindFor(q.type);
  const dosing = (DOSING_EVENT_TYPES as readonly string[]).includes(q.type);
  // An exam gives nothing: no hold to lower, no caution, no banned drug.
  const checked = (MEDICINE_CHECK_TYPES as readonly string[]).includes(q.type);
  const picks = kind !== null && current.productIds.length > 0;
  const written = writtenAnimalIds(current, q);
  const pairs =
    q.scope === "animal"
      ? []
      : Object.entries(current.omitted).flatMap(([animal, products]) =>
          written.includes(Number(animal))
            ? products
                .filter((product) => current.productIds.includes(product))
                .map((product) => ({ animal_id: Number(animal), product_id: product }))
            : [],
        );
  const exempt = q.sellerDose || current.prohibitedGiven;
  const backdated = q.recordDate !== "" && q.recordDate < q.today;
  const todayAllowed = backdated && daysBetween(q.recordDate, q.today) <= DOSED_ON_MAX_LAG_DAYS;
  return {
    ...(picks ? (mode === "write" ? { product_ids: [...current.productIds], product_name: null } : { product_ids: [...current.productIds] }) : {}),
    ...(dosing && current.courseDays ? { course_days: Number(current.courseDays) } : {}),
    ...(mode === "write" && checked && current.authority.trim()
      ? { withdrawal_authority: current.authority.trim() }
      : {}),
    ...(mode === "write" && checked && current.acknowledged.length > 0
      ? { medicine_cautions_acknowledged: acknowledgements(current) }
      : {}),
    ...(checked && current.prohibitedGiven ? { prohibited_already_given: true } : {}),
    ...(current.doseDay === "today" && backdated && todayAllowed && !exempt && checked
      ? { dosed_on: q.today }
      : {}),
    ...(current.noMedicine && q.type === "TREATMENT" ? { no_medicine_given: true } : {}),
    ...(pairs.length > 0 ? { omitted_products: pairs } : {}),
    ...(current.alternatives.length > 0 && !picks ? { alternatives_given: [...current.alternatives] } : {}),
    ...(mode === "write" && checked ? prescriptionFields(q, current, check?.prescription ?? null) : {}),
    ...(mode === "write" ? tickFields(q, current, written, check?.tick_check ?? null) : {}),
  };
}

/** The write's prescription facts, while the ready check asks for them. */
function prescriptionFields(
  q: MedicineQuestion,
  current: MedicineChoices,
  ask: PrescriptionAskOut | null,
): Record<string, unknown> {
  if (ask === null || q.sellerDose) return {};
  const ref = current.prescriptionRef.trim();
  const reserve = (ask.reserve ?? []).length > 0;
  return {
    ...(ref ? { prescription_ref: ref } : {}),
    ...(reserve && justificationComplete(ask, current)
      ? {
          reserve_justification_kind: current.justificationKind,
          reserve_justification: current.justification.trim(),
        }
      : {}),
    // A banned drug already given is MISSING by itself: the escape is never
    // sent with it, nor once every needed fact is given.
    ...(current.prescriptionMissing && !current.prohibitedGiven && prescriptionGaps(ask, current, q.vetName ?? "")
      ? { prescription_missing: true }
      : {}),
  };
}

/** The write's tick answer, while the ready check asks the question. */
function tickFields(
  q: MedicineQuestion,
  current: MedicineChoices,
  written: readonly number[],
  ask: TickCheckAskOut | null,
): Record<string, unknown> {
  if (
    ask === null ||
    !ask.asked ||
    current.tickAnswer === "" ||
    q.type !== "TREATMENT" ||
    q.scope === "animal" ||
    q.sellerDose ||
    current.prohibitedGiven
  ) {
    return {};
  }
  const rows = current.tickRows.filter((row) => row.animalId !== null && written.includes(row.animalId));
  return {
    tick_check: {
      answer: current.tickAnswer,
      marked: current.tickAnswer === "COUNTED" ? tickMarked(rows, ask) : [],
    },
  };
}
