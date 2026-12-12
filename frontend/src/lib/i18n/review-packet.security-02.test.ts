/**
 * security-02: the native-review packet carries every Telugu string the
 * cluster added (the tablet's roster failures, the manager link, the setup's
 * enrolment notice and the Team page's tablets card), each flagged with what
 * the reviewer must check, before te-fu-03's tail. The roster's one-tap
 * "Change farm" and its confirm left the catalog with the path they named.
 * review-packet.test.ts checks the whole committed file.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import en, { type MessageKey } from "./en";
import { NATIVE_REVIEW_EXTRA_KEYS, NATIVE_REVIEW_FLAGS, REVIEW_PACKET_PATH } from "./review-packet";
import te from "./te";

const EN = en as Readonly<Record<string, string>>;
const TE = te as Readonly<Partial<Record<string, string>>>;

const NEW_KEYS: readonly MessageKey[] = [
  "worker.roster.rateLimited",
  "worker.roster.rateLimited_one",
  "worker.roster.offlineSaved",
  "worker.roster.offlineNone",
  "worker.manageTablet",
  "worker.manageTablet.description",
  "worker.manageTablet.refused",
  "worker.manageTablet.failed",
  "worker.setup.enrollFailed",
  "team.tablets.title",
  "team.tablets.description",
  "team.tablets.empty",
  "team.tablets.loadFailed",
  "team.tablets.name",
  "team.tablets.thisDevice",
  "team.tablets.setUpBy",
  "team.tablets.lastUsed",
  "team.tablets.notUsedYet",
  "team.tablets.revoke",
  "team.tablets.revokeTitle",
  "team.tablets.revokeBody",
  "team.tablets.revokeConfirm",
  "team.tablets.revoked",
];

describe("the security-02 rows of the packet", () => {
  it("enters each new string once, before te-fu-03's tail", () => {
    const tail = NATIVE_REVIEW_EXTRA_KEYS.indexOf("team.notifications.class.kidding_watch");
    expect(tail).toBeGreaterThan(-1);
    for (const key of NEW_KEYS) {
      expect(NATIVE_REVIEW_EXTRA_KEYS.filter((extra) => extra === key), key).toHaveLength(1);
      expect(NATIVE_REVIEW_EXTRA_KEYS.indexOf(key), key).toBeLessThan(tail);
      expect(TE[key], key).toBeTruthy();
      expect(TE[key], key).not.toBe(EN[key]);
    }
  });

  it("flags each one as new in security-02, with its watch words still in the Telugu", () => {
    for (const key of NEW_KEYS) {
      const flags = NATIVE_REVIEW_FLAGS.filter(
        (flag) => flag.key === key && flag.note.includes("New in security-02"),
      );
      expect(flags, key).toHaveLength(1);
      expect(flags[0]!.watch, key).toBeTruthy();
      expect(TE[key], key).toContain(flags[0]!.watch);
    }
  });

  it("uses the spec's exact Telugu for the four roster and link lines", () => {
    expect(TE["worker.manageTablet"]).toBe("మేనేజర్: ఈ టాబ్లెట్‌ను మరో ఫారానికి సెటప్ చేయండి");
    expect(TE["worker.roster.rateLimited"]).toBe("చాలా ప్రయత్నాలు — {minutes} నిమిషాలు ఆగండి.");
    expect(TE["worker.roster.offlineSaved"]).toBe("సిగ్నల్ లేదు — సేవ్ చేసిన పేర్లు చూపిస్తున్నాం.");
    expect(TE["worker.roster.offlineNone"]).toBe(
      "సిగ్నల్ లేదు — టాబ్లెట్‌కు సిగ్నల్ వచ్చాక పేర్లు వస్తాయి.",
    );
    expect(EN["worker.manageTablet"]).toBe("Manager: set this tablet up for another farm");
    expect(EN["worker.roster.rateLimited"]).toBe("Too many tries — wait {minutes} minutes.");
    expect(EN["worker.roster.offlineSaved"]).toBe("No signal — showing saved names.");
    expect(EN["worker.roster.offlineNone"]).toBe(
      "No signal — names will load when the tablet is back online.",
    );
  });

  it("never names the revoke with the Cancel button's word, and quotes the tablet's own button", () => {
    expect(TE["team.tablets.revoke"]).not.toContain(TE["common.cancel"]);
    expect(TE["team.tablets.revokeConfirm"]).not.toContain(TE["common.cancel"]);
    expect(TE["team.tablets.empty"]).toContain(TE["worker.setup.title"]);
    expect(EN["team.tablets.empty"]).toContain(EN["worker.setup.title"]);
  });

  it("drops the one-tap Change farm strings with the path they named", () => {
    for (const key of [
      "worker.login.backToFarms",
      "worker.login.unpinTitle",
      "worker.login.unpinBody",
      "worker.login.unpinConfirm",
    ]) {
      expect(EN[key], key).toBeUndefined();
      expect(TE[key], key).toBeUndefined();
    }
  });

  it("puts the rows in the committed packet", () => {
    const packet = readFileSync(
      join(import.meta.dirname, "..", "..", "..", "..", REVIEW_PACKET_PATH),
      "utf8",
    );
    for (const key of NEW_KEYS) {
      expect(packet, key).toContain(`| \`${key}\` |`);
    }
  });
});
