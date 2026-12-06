/**
 * ui-bug-02-fu: a save surface names the action its toasts report on with an
 * app-only `scope` option (lib/toast.ts), so a failure closes once the same
 * save goes through. Tests that mock `@/lib/toast` and check what a toast
 * said match the options with this: `scoped("feeding:entry")` matches
 * `{ scope: "feeding:entry" }` and `{ scope: "feeding:entry:12" }`, never
 * `{ scope: "feeding:entryX" }` or a call with no scope.
 */

import { expect } from "vitest";

export function scoped(prefix: string): { scope: unknown } {
  const escaped = prefix.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return { scope: expect.stringMatching(new RegExp(`^${escaped}(:|$)`)) };
}
