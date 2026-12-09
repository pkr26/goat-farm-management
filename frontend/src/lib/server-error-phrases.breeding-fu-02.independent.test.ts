/**
 * breeding-fu-02, independent checks (tester round 1): the quarantine
 * refusals' mapping beyond the implementer's cases, and the cluster's
 * catalog sentences exactly as the spec gives them in en and te.
 *
 * - AWAITS_QUARANTINE_RELEASE names the release whatever the detail says
 *   (a reworded server sentence still reads right), on the web and on the
 *   tablet.
 * - The skip detail without its reason reaches the tablet in Telugu, never
 *   as "Not saved — tell the manager".
 * - The "no release pending" shape captures a purchase batch's B<batch>-NN
 *   tag and a tag with spaces, and a trailing full stop or another ending is
 *   no match.
 * - Every new or changed string of the cluster is in the native-review
 *   packet.
 */

import { describe, expect, it } from "vitest";

import { translate, type MessageKey } from "@/lib/i18n";
import { NATIVE_REVIEW_EXTRA_KEYS, NATIVE_REVIEW_FLAGS } from "@/lib/i18n/review-packet";
import {
  QUARANTINE_NO_RELEASE_PATTERN,
  mapServerError,
  mapWorkerServerError,
} from "@/lib/server-error-phrases";

function inLanguage(language: "en" | "te") {
  return (key: MessageKey, vars?: Record<string, string | number>) =>
    translate(language, key, vars);
}

const AWAITS_EN =
  "This doe is waiting for her batch's quarantine release; complete the release first.";
const AWAITS_TE =
  "ఈ మేక తన బ్యాచ్ క్వారంటైన్ విడుదల కోసం వేచి ఉంది; ముందు విడుదల పని పూర్తి చేయండి.";
const SKIP_DETAIL =
  "This duty moves the dam and her kids on after their quarantine release; complete it once they are released";

function noRelease(tag: string, ending: "pregnancy" | "kidding"): string {
  return ending === "pregnancy"
    ? `${tag} is in quarantine with no purchase-batch release pending — move her out of quarantine first, then record the pregnancy`
    : `${tag} is in quarantine with no purchase-batch release pending — move her out of quarantine before recording the kidding`;
}

describe("quarantine refusals, independent checks (breeding-fu-02)", () => {
  it("names the release for the reason whatever the detail says", () => {
    const context = { reason: "AWAITS_QUARANTINE_RELEASE", params: null };
    const detail = "Some future wording of the same refusal";
    expect(mapServerError(inLanguage("en"), detail, 409, "LIFECYCLE_CONFLICT", context)).toBe(
      AWAITS_EN,
    );
    expect(mapServerError(inLanguage("te"), detail, 409, "LIFECYCLE_CONFLICT", context)).toBe(
      AWAITS_TE,
    );
    expect(mapWorkerServerError(inLanguage("en"), detail, 409, "LIFECYCLE_CONFLICT", context)).toBe(
      AWAITS_EN,
    );
  });

  it("gives the tablet the Telugu sentence for the skip detail without its reason", () => {
    const mapped = mapWorkerServerError(inLanguage("te"), SKIP_DETAIL, 409, "LIFECYCLE_CONFLICT");
    expect(mapped).toBe(AWAITS_TE);
    expect(mapped).not.toBe(translate("te", "worker.unknownError", { code: "E409" }));
  });

  it.each([
    ["B12-03", "pregnancy"],
    ["B7-11", "kidding"],
    ["Lakshmi 2", "pregnancy"],
  ] as const)("captures the tag %s in the no-release refusal (%s)", (tag, ending) => {
    const detail = noRelease(tag, ending);
    expect(QUARANTINE_NO_RELEASE_PATTERN.exec(detail)?.[1]).toBe(tag);
    const te = mapWorkerServerError(inLanguage("te"), detail, 409, "LIFECYCLE_CONFLICT");
    expect(te).toBe(translate("te", "serverErrors.quarantineNoRelease", { tag }));
    expect(te.startsWith(tag)).toBe(true);
    expect(mapServerError(inLanguage("en"), detail, 409, "LIFECYCLE_CONFLICT")).toBe(
      `${tag} is in the quarantine pen with no batch release pending. She must be moved out of quarantine before this can be recorded.`,
    );
  });

  it("does not take a near-miss for the no-release refusal", () => {
    expect(QUARANTINE_NO_RELEASE_PATTERN.test(`${noRelease("B12-03", "kidding")}.`)).toBe(false);
    expect(
      QUARANTINE_NO_RELEASE_PATTERN.test(
        "B12-03 is in quarantine with no purchase-batch release pending — sell her",
      ),
    ).toBe(false);
    // An unknown reason falls back to the phrases and the family sentence.
    expect(
      mapServerError(inLanguage("en"), "Task is not pending", 409, "LIFECYCLE_CONFLICT", {
        reason: "SOMETHING_NEW",
      }),
    ).toBe(translate("en", "serverErrors.taskNotPending"));
  });
});

describe("breeding-fu-02 catalog sentences (spec STRINGS)", () => {
  const maleEn = translate("en", "breeding.noun.male");
  const maleTe = translate("te", "breeding.noun.male");

  it.each<[MessageKey, Record<string, string | number>, string, string]>([
    [
      "breeding.form.dateAsOfOld",
      { days: 200 },
      "For a date more than 200 days ago the lists show today's animals; a buck who has left cannot be picked.",
      "200 రోజుల కంటే పాత తేదీకి లిస్టుల్లో ఈ రోజు ఉన్న మేకలే కనిపిస్తాయి; మంద నుండి వెళ్లిపోయిన మేకపోతును ఎంచుకోలేరు.",
    ],
    [
      "kidding.validation.dateAfterWindowEstimated",
      { date: "1 Jan 2027", days: 200 },
      "Kidding date cannot be after 1 Jan 2027: 200 days after the pregnancy was confirmed, or today.",
      "ఈత తేదీ 1 Jan 2027 తర్వాత ఉండకూడదు: గర్భం నిర్ధారించిన 200 రోజులు, లేదా ఈ రోజు.",
    ],
    [
      "breeding.pregnancy.preview.ekdPassed",
      { date: "1 Jan 2027" },
      "Her expected kidding date (1 Jan 2027) has passed; the kidding-due duty shows as overdue.",
      "దీని అంచనా ఈత తేదీ (1 Jan 2027) దాటిపోయింది; ఈత పని గడువు మీరినట్టు కనిపిస్తుంది.",
    ],
    ["serverErrors.awaitsQuarantineRelease", {}, AWAITS_EN, AWAITS_TE],
  ])("%s reads as the spec gives it", (key, vars, en, te) => {
    expect(translate("en", key, vars)).toBe(en);
    expect(translate("te", key, vars)).toBe(te);
  });

  it("names the buck in the picker title, the sire choice and the register", () => {
    expect(
      translate("en", "breeding.form.chooseMaleTitleOnDate", { noun: maleEn, date: "1 Jan 2027" }),
    ).toBe("Choose a buck for a service on 1 Jan 2027");
    expect(
      translate("te", "breeding.form.chooseMaleTitleOnDate", { noun: maleTe, date: "1 Jan 2027" }),
    ).toMatch(/^1 Jan 2027 ?న జతకు ఒక మగ మేకను ఎంచుకోండి$/);
    expect(translate("en", "breeding.pregnancy.sireOffFarm", { noun: maleEn })).toBe(
      "An off-farm buck, or one not in the app",
    );
    expect(translate("te", "breeding.pregnancy.sireOffFarm", { noun: maleTe })).toBe(
      "బయటి మగ మేక, లేదా యాప్‌లో లేనిది",
    );
    expect(
      translate("en", "breeding.sire.notInRecords", {
        noun: translate("en", "breeding.noun.maleCap"),
        note: "Raju",
      }),
    ).toBe("Buck not in records: Raju");
    expect(
      translate("te", "breeding.sire.notInRecords", {
        noun: translate("te", "breeding.noun.maleCap"),
        note: "Raju",
      }),
    ).toBe("రికార్డుల్లో లేని మగ మేక: Raju");
  });

  it("puts every new or changed Telugu string in the native-review packet", () => {
    const packet = new Set<string>([
      ...NATIVE_REVIEW_EXTRA_KEYS,
      ...NATIVE_REVIEW_FLAGS.map((flag) => flag.key),
    ]);
    for (const key of [
      "breeding.form.dateAsOfOld",
      "breeding.form.chooseMaleTitleOnDate",
      "breeding.pregnancy.sireOffFarm",
      "breeding.sire.notInRecords",
      "kidding.validation.dateAfterWindowEstimated",
      "breeding.pregnancy.preview.ekdPassed",
      "serverErrors.awaitsQuarantineRelease",
      "serverErrors.quarantineNoRelease",
    ]) {
      expect(packet.has(key), key).toBe(true);
    }
  });
});
