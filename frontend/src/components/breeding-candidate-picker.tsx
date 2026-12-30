"use client";

import { breedingCandidatesApiBreedingCandidatesGet } from "@/api/generated/endpoints";
import type {
  BreedingCandidateOut,
  BreedingCandidatesApiBreedingCandidatesGetKind,
} from "@/api/generated/models";
import {
  RemotePicker,
  type RemotePickerLoadArgs,
  type RemotePickerOption,
  type RemotePickerPage,
} from "@/components/remote-picker";
import { enumLabel } from "@/lib/enum-labels";
import { farmVocabulary } from "@/lib/farm-vocabulary";
import { formatDate } from "@/lib/format";
import { useLanguage, type Language, type TFn } from "@/lib/i18n";

/** A picked candidate. `departedOn` is set only for a buck listed for a
 *  backdated service who has since left the herd (sold, culled or died):
 *  only services dated before that day can be recorded for him. A doe picked
 *  for a pregnancy from an off-farm or unrecorded service (breeding-01,
 *  kind "pregnancy_record") carries her purchase date, pen and birth date
 *  (breeding-fu-01: how old she was on the estimate); a herd sire of record
 *  (kind "herd_sire_of_record") his tag and birth date, so the dialog can
 *  tell when a moved estimate falls outside his time in the herd. */
export type BreedingCandidateOption = RemotePickerOption & {
  departedOn?: string;
  purchaseDate?: string | null;
  currentBucket?: string | null;
  tagNumber?: string;
  effectiveDob?: string | null;
  looksLatePregnant?: boolean;
};

/** The departure date a picked option carries, or null for an animal still in
 *  the herd. The option travels through RemotePicker as a plain
 *  RemotePickerOption, so the field is read back by shape. */
export function departedOnOf(option: RemotePickerOption | null | undefined): string | null {
  if (!option || !("departedOn" in option)) return null;
  return typeof option.departedOn === "string" ? option.departedOn : null;
}

/** The purchase date and pen a pregnancy-record option carries (breeding-01),
 *  read back by shape like departedOnOf; nulls when the option has none. */
export function pregnancyFactsOf(option: RemotePickerOption | null | undefined): {
  purchaseDate: string | null;
  currentBucket: string | null;
  effectiveDob: string | null;
} {
  const purchaseDate =
    option && "purchaseDate" in option && typeof option.purchaseDate === "string"
      ? option.purchaseDate
      : null;
  const currentBucket =
    option && "currentBucket" in option && typeof option.currentBucket === "string"
      ? option.currentBucket
      : null;
  return { purchaseDate, currentBucket, effectiveDob: effectiveDobOf(option) };
}

/** The birth date (recorded, else estimated) an option carries, or null. */
export function effectiveDobOf(option: RemotePickerOption | null | undefined): string | null {
  if (!option || !("effectiveDob" in option)) return null;
  return typeof option.effectiveDob === "string" ? option.effectiveDob : null;
}

/** Whether the vet's arrival look 'late in pregnancy' still stands for her
 *  (quarantine-v2 round B, repair 5). */
export function looksLatePregnantOf(option: RemotePickerOption | null | undefined): boolean {
  return Boolean(option && "looksLatePregnant" in option && option.looksLatePregnant === true);
}

/** The tag an option carries (its label also holds the name and age). */
export function tagNumberOf(option: RemotePickerOption | null | undefined): string | null {
  if (!option || !("tagNumber" in option)) return null;
  return typeof option.tagNumber === "string" ? option.tagNumber : null;
}

interface BreedingCandidatePickerProps {
  id: string;
  kind: BreedingCandidatesApiBreedingCandidatesGetKind;
  /** The service date the candidates are judged on (GET ?as_of). Omitted:
   *  the farm's today. Age and weight are checked on it, and for a buck his
   *  herd status too, so a buck sold or dead since can be picked for an
   *  earlier service. */
  asOf?: string;
  value: string;
  onValueChange: (value: string) => void;
  /** Lifted so the chosen label survives this component unmounting — the
   *  enclosing dialog keeps the form value but destroys picker state. */
  onOptionChange?: (option: RemotePickerOption) => void;
  selectedOption?: RemotePickerOption | null;
  placeholder: string;
  dialogTitle: string;
  disabled?: boolean;
  "aria-invalid"?: boolean;
  "aria-describedby"?: string;
}

/** breeding-fu-01: a herd sire of record's row says when he was sold, died
 *  or was culled, or, still in the herd, which pen he is in. */
function sireStatusSuffix(candidate: BreedingCandidateOut, t: TFn, language: Language): string {
  const departedOn = candidate.departed_on ?? null;
  if (candidate.status && candidate.status !== "ACTIVE" && departedOn) {
    return t("picker.candidates.sireLeft", {
      status: enumLabel("status", candidate.status, language),
      date: formatDate(departedOn, language),
    });
  }
  const pen = candidate.current_bucket
    ? ` · ${enumLabel("bucket", candidate.current_bucket, language)}`
    : "";
  return `${pen}${t("picker.candidates.sireInHerd")}`;
}

function candidateOption(
  candidate: BreedingCandidateOut,
  kind: BreedingCandidatesApiBreedingCandidatesGetKind,
  cullSuffix: string,
  departedSuffix: (date: string) => string,
  sireSuffix: (candidate: BreedingCandidateOut) => string,
): BreedingCandidateOption {
  const name = candidate.name ? ` · ${candidate.name}` : "";
  const age = candidate.age_months !== null ? ` — ${candidate.age_months} mo` : "";
  const weight =
    kind === "doe" && candidate.latest_weight_kg !== null
      ? `${age ? ", " : " — "}${candidate.latest_weight_kg.toFixed(1)} kg`
      : "";
  // Cull-flagged does are servable by the owner only — the flag must be visible at pick
  // time so a non-owner manager skips her instead of filling the form into a guaranteed
  // 409. The suffix resolves through the i18n catalog so the "owner only" warning is
  // not English-only for Telugu managers.
  const cull = kind === "doe" && candidate.cull_candidate ? cullSuffix : "";
  // A buck listed for a backdated service who has left the herd since: the
  // label says so (it stays on the closed trigger too), and the option keeps
  // the date so the form can drop him if the service date moves past it.
  if (kind === "pregnancy_record") {
    // breeding-01: the dialog needs her purchase date (who may record it)
    // and her pen (a doe in quarantine stays there until her batch's release).
    return {
      value: String(candidate.id),
      label: `${candidate.tag_number}${name}${age}`,
      purchaseDate: candidate.purchase_date ?? null,
      currentBucket: candidate.current_bucket ?? null,
      effectiveDob: candidate.effective_dob ?? null,
      looksLatePregnant: candidate.looks_late_pregnant === true,
    };
  }
  if (kind === "herd_sire_of_record") {
    // breeding-fu-01: any male in the herd on the estimated service date,
    // with his pen and whether he is still in the herd or when he left.
    return {
      value: String(candidate.id),
      label: `${candidate.tag_number}${name}${age}${sireSuffix(candidate)}`,
      tagNumber: candidate.tag_number,
      effectiveDob: candidate.effective_dob ?? null,
      ...(candidate.departed_on ? { departedOn: candidate.departed_on } : {}),
    };
  }
  const departedOn = candidate.departed_on ?? null;
  if (departedOn) {
    return {
      value: String(candidate.id),
      label: `${candidate.tag_number}${name}${age}${weight}${cull}${departedSuffix(departedOn)}`,
      departedOn,
    };
  }
  return {
    value: String(candidate.id),
    label: `${candidate.tag_number}${name}${age}${weight}${cull}`,
  };
}

/** Least-privilege selector backed by breeding.manage-scoped candidates. */
export function BreedingCandidatePicker({
  id,
  kind,
  asOf,
  value,
  onValueChange,
  onOptionChange,
  selectedOption,
  placeholder,
  dialogTitle,
  disabled,
  "aria-invalid": ariaInvalid,
  "aria-describedby": ariaDescribedBy,
}: BreedingCandidatePickerProps) {
  // One language for the catalog text and the date inside it.
  const { t, language } = useLanguage();
  // Species nouns keep the goat vocabulary in one place.
  const vocabulary = farmVocabulary;
  const kindNoun =
    kind === "buck" || kind === "herd_sire_of_record"
      ? `${vocabulary.maleAdult}s`
      : vocabulary.femaleAdultPlural;
  async function loadPage({
    query,
    offset,
    limit,
    signal,
  }: RemotePickerLoadArgs): Promise<RemotePickerPage> {
    const response = await breedingCandidatesApiBreedingCandidatesGet(
      { kind, q: query || undefined, limit, offset, ...(asOf ? { as_of: asOf } : {}) },
      { signal },
    );
    if (response.status !== 200) throw new Error("Could not load breeding candidates.");
    return {
      options: response.data.candidates.map((candidate) =>
        candidateOption(
          candidate,
          kind,
          t("picker.candidates.cullSuffix"),
          (date) => t("picker.candidates.departedSuffix", { date: formatDate(date, language) }),
          (row) => sireStatusSuffix(row, t, language),
        ),
      ),
      total: response.data.total,
      nextOffset: offset + response.data.candidates.length,
    };
  }

  return (
    <RemotePicker
      id={id}
      value={value}
      onValueChange={onValueChange}
      onOptionChange={onOptionChange}
      selectedOption={selectedOption}
      placeholder={placeholder}
      dialogTitle={dialogTitle}
      dialogDescription={t("picker.candidates.description")}
      searchLabel={t("picker.candidates.searchLabel")}
      searchPlaceholder={t("picker.candidates.searchPlaceholder")}
      searchMaxLength={60}
      emptyMessage={t("picker.candidates.emptyMessage", { kind: kindNoun })}
      noEligibleYetMessage={t("picker.candidates.noEligibleYet")}
      sourcePath="/api/breeding/candidates"
      // Each service date is its own candidate set.
      cacheKey={asOf ? ["breeding-candidate-picker", kind, asOf] : ["breeding-candidate-picker", kind]}
      loadPage={loadPage}
      disabled={disabled}
      aria-invalid={ariaInvalid}
      aria-describedby={ariaDescribedBy}
    />
  );
}
