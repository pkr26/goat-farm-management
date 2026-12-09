/**
 * Who sired a breeding record, as the breeding register shows it
 * (breeding-09, fe-livestock-7).
 *
 * Not every record names a herd buck. buck_id is NULL for an AI / AI_SEXED
 * service, where the sire is the semen buck named on the straw (when it was
 * written down), and breeding-01's pregnancy from an off-farm service keeps
 * method NATURAL with no herd buck (breeding-fu-02: an off-farm buck, or a
 * farm buck sold before go-live). Only a herd buck has a profile to link;
 * everything else is plain text, so no record reads "Buck #null" or links
 * /animals/null.
 */

import type { BreedingRecordOut } from "@/api/generated/models";
import { enumLabel } from "@/lib/enum-labels";
import type { Language, TFn } from "@/lib/i18n";

export type SireKind = "herd" | "semen" | "offFarm";

export interface SireDisplay {
  kind: SireKind;
  /** The register's sire text: the herd buck's tag, the semen buck's name,
   * or what the record cannot name. */
  label: string;
  /** The herd buck's profile; null when the sire is not a herd animal. */
  href: string | null;
  /** The method chip for a non-natural service ("AI", "AI (sexed)"). */
  methodLabel: string | null;
}

export type SireFields = Pick<
  BreedingRecordOut,
  "buck_id" | "buck_tag" | "method" | "semen_sire_name"
> &
  Partial<Pick<BreedingRecordOut, "external_sire_note" | "external_sire_breed">>;

/** The semen buck's recorded name, or null when none (or only blanks) was kept. */
export function semenSireName(record: Pick<BreedingRecordOut, "semen_sire_name">): string | null {
  return record.semen_sire_name?.trim() || null;
}

export function sireDisplay(record: SireFields, t: TFn, language: Language): SireDisplay {
  const methodLabel = record.method === "NATURAL" ? null : enumLabel("method", record.method, language);
  if (record.buck_id !== null) {
    return {
      kind: "herd",
      label: record.buck_tag ?? `${t("breeding.noun.maleCap")} #${record.buck_id}`,
      href: `/animals/${record.buck_id}`,
      methodLabel,
    };
  }
  if (methodLabel !== null) {
    return {
      kind: "semen",
      label:
        semenSireName(record) ??
        t("breeding.sire.semenNotRecorded", { noun: t("breeding.noun.male") }),
      href: null,
      methodLabel,
    };
  }
  // breeding-01: what the farm knows about an off-farm buck (the seller's
  // buck, a neighbour's) is free text the owner or manager typed.
  // breeding-fu-02: the same choice covers a farm buck the app has no record
  // of (sold before go-live), so a named one is "not in records", which is
  // true of both; with no note the record still says only "off-farm".
  const note = record.external_sire_note?.trim() || null;
  const breed = record.external_sire_breed?.trim() || null;
  const named = note
    ? t("breeding.sire.notInRecords", { noun: t("breeding.noun.maleCap"), note })
    : t("breeding.sire.offFarm", { noun: t("breeding.noun.male") });
  return {
    kind: "offFarm",
    label: breed ? `${named} · ${breed}` : named,
    href: null,
    methodLabel: null,
  };
}
