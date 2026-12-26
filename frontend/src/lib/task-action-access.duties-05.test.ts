/**
 * duties-05: taskRequiresForm reads the server's requires_form flag (the
 * rule POST /api/tasks/{id}/complete refuses by), and a duty with a form link
 * counts as a form duty even in an answer without the flag: the server builds
 * a link only for a duty it refuses to close bare.
 */

import { describe, expect, it } from "vitest";

import { taskRequiresForm } from "@/lib/task-action-access";

describe("taskRequiresForm", () => {
  it.each([
    [{ requires_form: true, action_url: "/health/new?task_id=1" }, true],
    // A generated kidding duty that lost its link: only the flag knows.
    [{ requires_form: true, action_url: null }, true],
    [{ requires_form: false, action_url: null }, false],
    // An answer from before the flag existed.
    [{ action_url: "/kidding/new?breeding_id=4" }, true],
    [{ action_url: null }, false],
    [{}, false],
    // A link always means the form: never trust a contradicting flag.
    [{ requires_form: false, action_url: "/breeding/9/ultrasound" }, true],
    [{ requires_form: false, action_url: "" }, false],
  ] as const)("%j -> %s", (task, expected) => {
    expect(taskRequiresForm(task)).toBe(expected);
  });
});
