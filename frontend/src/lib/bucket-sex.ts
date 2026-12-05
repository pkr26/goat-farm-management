/** Sex each bucket is reserved for, mirroring backend/app/schemas/animals.py
 * and services/animals.py bucket_transition_error (and the
 * ck_animals_bucket_sex CHECK). Buckets absent here take both.
 * Shared by the herd list's create dialog and the profile's move dialog —
 * both enums (AnimalCreateInCurrentBucket, MoveInToBucket) carry these same
 * wire values. Pinned to the backend by bucket-sex.test.ts.
 *
 * FOUNDATION (animals-01 / UI decision 7) is the doelings' pen: the server
 * refuses a male's new entry, but the CHECK does not carry it yet, because
 * males released there before release by sex stay until the owner moves
 * them on to Male kids or Breeding. */
export const BUCKET_REQUIRED_SEX: Record<string, string> = {
  FOUNDATION: "F",
  MALE_KIDS: "M",
  FEMALE_KIDS: "F",
  PREGNANCY_EARLY: "F",
  PREGNANCY_LATE: "F",
  DELIVERY: "F",
  RESTING: "F",
};

export const bucketAllowsSex = (bucket: string, sex: string) =>
  (BUCKET_REQUIRED_SEX[bucket] ?? sex) === sex;
