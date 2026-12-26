/**
 * duties-10 independent tests (fe-worker-offline-8) of the saved-duties
 * panel's rules, against a model written from the plan and the shell's
 * documented behaviour rather than from the module:
 *
 * - every saved duty the header counts (waiting to send, needing review) is
 *   listed, in the order it was saved; only the accepted history is capped,
 *   to its newest 20 unless the worker asked for all;
 * - the panel opens by itself when a saved duty comes to need review that
 *   was not needing review at the previous read; the worker may close it;
 *   it never closes by itself while it has something to show; it starts
 *   closed for each worker and farm, and after it had nothing to show;
 *   closing it goes back to the newest 20 accepted receipts.
 *
 * Long seeded runs compare the module with that model step by step.
 */

import { describe, expect, it } from "vitest";

import type { WorkerOperation } from "@/lib/worker-outbox";

import {
  allAcceptedWorkerReceiptsPanel,
  closedWorkerReceiptsPanel,
  toggledWorkerReceiptsPanel,
  workerReceiptsList,
  workerReceiptsPanelFor,
  type WorkerReceiptsPanel,
} from "./worker-receipts";

type State = WorkerOperation["state"];

function record(sequence: number, state: State, scope = "7:3"): WorkerOperation {
  const [actorScope = "7", farmScope = "3"] = scope.split(":");
  return {
    id: `op-${scope}-${sequence}`, path: `/api/tasks/${1000 + sequence}/complete`, method: "POST", body: null,
    idempotencyKey: `key-${sequence}`, queuedAt: Date.UTC(2026, 11, 14) + sequence * 60_000, sequence, state,
    actorScope, farmScope,
    ...(state === "review" ? { reason: sequence % 2 === 0 ? "offline-untrusted" : "conflict" } : {}),
  };
}

/** A small deterministic generator (a 32-bit LCG), so every run is the same. */
function generator(seed: number) {
  let state = seed >>> 0;
  return (bound: number): number => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    return state % bound;
  };
}

const STATES: readonly State[] = ["pending", "review", "sent"];

/** A random outbox read: up to `max` records in sequence order, of mixed
 * states, as readWorkerOutbox returns them. */
function randomRecords(next: (bound: number) => number, max: number, scope = "7:3"): WorkerOperation[] {
  const count = next(max + 1);
  const records: WorkerOperation[] = [];
  let sequence = 0;
  for (let index = 0; index < count; index++) {
    sequence += 1 + next(3);
    records.push(record(sequence, STATES[next(STATES.length)]!, scope));
  }
  return records;
}

const ids = (records: readonly WorkerOperation[]) => records.map((item) => item.id);

describe("duties-10 independent: what the panel lists", () => {
  it("lists every saved duty the header counts, oldest first, and caps only the accepted receipts, over 400 seeded outboxes", () => {
    const next = generator(20261216);
    for (let run = 0; run < 400; run++) {
      const records = randomRecords(next, 60);
      const before = JSON.stringify(records);
      for (const showAll of [false, true]) {
        const list = workerReceiptsList(records, showAll);
        const counted = records.filter((item) => item.state === "pending" || item.state === "review");
        const sent = records.filter((item) => item.state === "sent");
        // The finding's rule: what the header counts is always on the list.
        expect(ids(list.needsAction), `run ${run}`).toEqual(ids(counted));
        expect(list.acceptedTotal, `run ${run}`).toBe(sent.length);
        const shown = showAll ? sent : sent.slice(-20);
        expect(ids(list.accepted), `run ${run}`).toEqual(ids(shown).reverse());
        // Nothing listed twice, nothing invented.
        const listed = [...ids(list.needsAction), ...ids(list.accepted)];
        expect(new Set(listed).size).toBe(listed.length);
        for (const id of listed) expect(ids(records)).toContain(id);
      }
      // The outbox's own array is never reordered or changed.
      expect(JSON.stringify(records)).toBe(before);
    }
  });

  it("at the cap's edges: 0, 1, 20, 21 and 100 accepted receipts", () => {
    for (const [count, shown] of [[0, 0], [1, 1], [20, 20], [21, 20], [100, 20]] as const) {
      const records = [record(1, "review"), ...Array.from({ length: count }, (_, index) => record(2 + index, "sent"))];
      const list = workerReceiptsList(records, false);
      expect(list.accepted, `${count}`).toHaveLength(shown);
      expect(list.acceptedTotal, `${count}`).toBe(count);
      if (count > 0) expect(list.accepted[0]!.sequence, `${count}`).toBe(count + 1);
      expect(ids(list.needsAction)).toEqual([records[0]!.id]);
      expect(workerReceiptsList(records, true).accepted, `${count}`).toHaveLength(count);
    }
  });

  it("a full outbox of 100 saved duties needing action under 500 accepted receipts lists all 100", () => {
    const records: WorkerOperation[] = [];
    for (let sequence = 1; sequence <= 600; sequence++) {
      records.push(record(sequence, sequence <= 100 ? (sequence % 3 === 0 ? "pending" : "review") : "sent"));
    }
    const list = workerReceiptsList(records, false);
    expect(list.needsAction).toHaveLength(100);
    expect(ids(list.needsAction)).toEqual(ids(records.slice(0, 100)));
    expect(list.accepted).toHaveLength(20);
    expect(list.accepted[0]!.sequence).toBe(600);
    expect(list.acceptedTotal).toBe(500);
  });
});

/** The panel as the plan and the shell's comments describe it. */
type Model = { scopeKey: string; open: boolean; showAll: boolean; underReview: ReadonlySet<string> };

function modelClosed(scopeKey: string): Model {
  return { scopeKey, open: false, showAll: false, underReview: new Set() };
}

function modelRead(model: Model, scopeKey: string, records: readonly WorkerOperation[]): Model {
  const base = model.scopeKey === scopeKey && records.length > 0 ? model : modelClosed(scopeKey);
  const underReview = new Set(records.filter((item) => item.state === "review").map((item) => item.id));
  const cameToNeedReview = [...underReview].some((id) => !base.underReview.has(id));
  return { ...base, open: base.open || cameToNeedReview, underReview };
}

function modelTap(model: Model, open: boolean): Model {
  return { ...model, open, showAll: open ? model.showAll : false };
}

describe("duties-10 independent: when the panel opens and closes", () => {
  it("follows the model over 3,000 seeded reads and taps, two workers and two farms, and settles in one step every time", () => {
    const next = generator(4821);
    const scopes = ["7:3", "8:3", "7:4"];
    let scope = "7:3";
    let panel: WorkerReceiptsPanel = closedWorkerReceiptsPanel(scope);
    let model = modelClosed(scope);
    // Saved duties per worker and farm, changing a little at each read, as
    // a tablet's outbox does (a new save, a send, a refusal, a dismissal).
    const outboxes = new Map<string, WorkerOperation[]>(scopes.map((key) => [key, []]));
    let sequence = 0;
    // How often the run met each rule, so a quiet generator cannot pass it.
    const seen = { openedByRead: 0, keptClosed: 0, reset: 0, closedByTap: 0, showAll: 0 };
    for (let step = 0; step < 3000; step++) {
      const roll = next(20);
      if (roll === 0) scope = scopes[next(scopes.length)]!;
      const outbox = outboxes.get(scope)!;
      const change = next(6);
      if (change === 0) outbox.push(record(++sequence, STATES[next(3)]!, scope));
      else if (change === 1 && outbox.length > 0) outbox.splice(next(outbox.length), 1);
      else if (change === 2 && outbox.length > 0) {
        const index = next(outbox.length);
        outbox[index] = { ...outbox[index]!, state: STATES[next(3)]! };
      } else if (change === 3 && next(10) === 0) outbox.length = 0;
      const records = [...outbox];

      const adjusted = workerReceiptsPanelFor(panel, scope, records);
      const was = model;
      model = modelRead(model, scope, records);
      if (!was.open && model.open) seen.openedByRead++;
      if (!was.open && !model.open && records.some((item) => item.state === "review")) seen.keptClosed++;
      if (was.scopeKey !== scope || (records.length === 0 && was.underReview.size + Number(was.open) > 0)) seen.reset++;
      expect(workerReceiptsPanelFor(adjusted, scope, records), `step ${step}`).toBe(adjusted);
      expect({ scopeKey: adjusted.scopeKey, open: adjusted.open, showAll: adjusted.showAllAccepted }, `step ${step}`)
        .toEqual({ scopeKey: model.scopeKey, open: model.open, showAll: model.showAll });
      panel = adjusted;

      // The worker's taps, only on a panel that is drawn.
      if (records.length > 0) {
        const tap = next(8);
        if (tap === 0) {
          const open = !panel.open;
          if (!open) seen.closedByTap++;
          panel = toggledWorkerReceiptsPanel(panel, scope, open);
          model = modelTap(model, open);
        } else if (tap === 1 && panel.open) {
          seen.showAll++;
          panel = allAcceptedWorkerReceiptsPanel(panel, scope);
          model = { ...model, showAll: true };
        }
        expect({ open: panel.open, showAll: panel.showAllAccepted }, `step ${step} tap`)
          .toEqual({ open: model.open, showAll: model.showAll });
      }
    }
    for (const [rule, count] of Object.entries(seen)) expect(count, rule).toBeGreaterThan(20);
  });

  it("a review that stays under review never reopens a panel the worker closed, however often it is read", () => {
    const records = [record(1, "review"), record(2, "sent")];
    let panel = workerReceiptsPanelFor(closedWorkerReceiptsPanel("7:3"), "7:3", records);
    expect(panel.open).toBe(true);
    panel = toggledWorkerReceiptsPanel(panel, "7:3", false);
    for (let read = 0; read < 50; read++) {
      // Fresh arrays and fresh record objects each read, as IndexedDB gives.
      const again = records.map((item) => ({ ...item }));
      if (read % 5 === 0) again.push(record(100 + read, "sent"));
      const adjusted = workerReceiptsPanelFor(panel, "7:3", again);
      expect(adjusted.open, `read ${read}`).toBe(false);
      panel = adjusted;
    }
  });

  it("two saved duties coming to need review at once open it once, and dealing with one of them changes nothing", () => {
    const closed = closedWorkerReceiptsPanel("7:3");
    const both = workerReceiptsPanelFor(closed, "7:3", [record(1, "review"), record(2, "review"), record(3, "sent")]);
    expect(both.open).toBe(true);
    const shut = toggledWorkerReceiptsPanel(both, "7:3", false);
    // The first is dismissed: the second is the same review as before.
    const one = workerReceiptsPanelFor(shut, "7:3", [record(2, "review"), record(3, "sent")]);
    expect(one.open).toBe(false);
    expect(workerReceiptsPanelFor(one, "7:3", [record(2, "review"), record(3, "sent")])).toBe(one);
  });

  it("a tap or a Show all meant for another worker's panel changes nothing, and a later read keeps the worker's Show all", () => {
    const records = [record(1, "sent")];
    const mine = workerReceiptsPanelFor(closedWorkerReceiptsPanel("7:3"), "7:3", records);
    expect(toggledWorkerReceiptsPanel(mine, "8:3", true)).toBe(mine);
    expect(allAcceptedWorkerReceiptsPanel(mine, "8:3")).toBe(mine);
    const opened = toggledWorkerReceiptsPanel(mine, "7:3", true);
    const all = allAcceptedWorkerReceiptsPanel(opened, "7:3");
    expect(workerReceiptsPanelFor(all, "7:3", [...records, record(2, "sent")])).toBe(all);
  });
});
