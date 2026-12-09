/**
 * The toast scope of one draft entry (ui-bug-02-fu), for a dialog that
 * records a NEW row each time a save goes through: a money entry, a purchase
 * batch, a delivery of feed stock, a feed mix.
 *
 * A toast `scope` names the action a toast reports on (lib/toast.ts): a
 * success of scope S closes every open error of scope S. On these dialogs the
 * action is the entry being typed, not the dialog. A retry of the entry the
 * dialog still holds, even after a field was fixed, is the same save, so its
 * success closes the failure. An entry typed into a blank dialog is a
 * different save. Once the dialog started over, the failed entry left the
 * screen, and its error toast is the only sign left that it was never
 * recorded, so another entry's success must not close it: the ledger would be
 * short a feed bill, or a batch of bought animals would have no records, no
 * quarantine duties and no vaccination round, and nothing on screen would say
 * so.
 *
 * Use one per dialog. Call `renew()` wherever the dialog blanks its form for a
 * new entry (opening a dialog that resets on open, or after a save that
 * resets it), and read `current()` when a save STARTS, so a save that
 * finishes after the dialog started over still settles its own entry's
 * failure. Each scope is `<action>:draft:<n>` and is never handed out twice
 * in a page load. One Toaster serves every route, so a page opened again
 * starts new drafts too and cannot settle a failure left by its earlier
 * visit.
 *
 * This lives outside lib/toast.ts on purpose: many tests replace that module
 * with a bare `{ toast }` mock, and a page importing anything else from it
 * would fail to render under those mocks.
 */

import { useMemo, useRef } from "react";

/** The drafts handed out in this page load. */
let drafts = 0;

export interface DraftScope {
  /** The scope of the entry the dialog holds now. Read it when a save starts. */
  current: () => string;
  /** Starts a new entry: the next save reports on a scope no toast has used. */
  renew: () => void;
}

/** A per-entry toast scope for a dialog that records a new row on every save. */
export function useDraftScope(action: string): DraftScope {
  const draft = useRef<{ action: string; scope: string } | null>(null);
  return useMemo(() => {
    const start = (): string => {
      drafts += 1;
      const scope = `${action}:draft:${drafts}`;
      draft.current = { action, scope };
      return scope;
    };
    return {
      // A dialog that now records for another action (another feed item)
      // starts a new entry.
      current: () => (draft.current?.action === action ? draft.current.scope : start()),
      renew: () => {
        start();
      },
    };
  }, [action]);
}
