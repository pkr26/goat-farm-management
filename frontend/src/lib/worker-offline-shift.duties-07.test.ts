/**
 * duties-07: the saved shift carries the verifier's note of a sent-back duty
 * (sentBackNote). A snapshot without it (a duty never sent back, or one saved
 * by an older build) stays valid; a note that is not text is a damaged
 * snapshot and fails closed like every other field.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";

import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { readOfflineShift, saveOfflineShift, type OfflineShift } from "@/lib/worker-offline-shift";

const device = vi.hoisted(() => ({ snapshot: null as unknown }));
vi.mock("@/lib/worker-outbox", () => ({
  writeWorkerSnapshot: vi.fn(async (_key: string, value: unknown, assertCurrent?: () => void) => {
    assertCurrent?.();
    device.snapshot = structuredClone(value);
  }),
  readWorkerSnapshot: vi.fn(async () => device.snapshot),
  deleteWorkerSnapshot: vi.fn(async () => { device.snapshot = null; }),
}));

const NOTE = "Trough still dirty – scrub and refill";
const input = {
  actorScope: "7", farmScope: "3", workerName: "Lakshmi", farmName: "Farm",
  tasks: [
    { id: 1, title: "Clean water troughs", dueDate: "2026-12-16", canComplete: true, canSkip: true, sentBackNote: NOTE },
    { id: 2, title: "Sweep the kidding pen", dueDate: "2026-12-16", canComplete: true, canSkip: true },
  ],
};

beforeEach(() => {
  sessionStorage.clear();
  device.snapshot = null;
  setAccessToken("worker-token", 7);
  setCurrentFarmId("3");
});

describe("the saved shift's sent-back note (duties-07)", () => {
  it("keeps the note of a sent-back duty and none for a fresh one", async () => {
    await saveOfflineShift(input);
    const shift = await readOfflineShift();
    expect(shift?.tasks[0]).toMatchObject({ id: 1, sentBackNote: NOTE });
    expect(shift?.tasks[1]?.sentBackNote).toBeUndefined();
  });

  it("accepts a snapshot saved before the note existed", async () => {
    await saveOfflineShift({
      ...input,
      tasks: [{ id: 3, title: "Feed the bucks", dueDate: "2026-12-16", canComplete: true, canSkip: false }],
    });
    expect(await readOfflineShift()).toMatchObject({ tasks: [{ id: 3, title: "Feed the bucks" }] });
  });

  it.each([
    ["a number", 42], ["null", null], ["an object", { text: NOTE }], ["a list", [NOTE]], ["true", true],
  ])("rejects a damaged snapshot whose note is %s", async (_case, value) => {
    await saveOfflineShift(input);
    const task = (device.snapshot as OfflineShift).tasks[0];
    (task as unknown as Record<string, unknown>).sentBackNote = value;
    expect(await readOfflineShift()).toBeNull();
  });
});
