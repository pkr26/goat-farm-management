/**
 * ui-bug-06 independent tester: SortableTableHead's new `disabled` /
 * `disabledReasonId` props, beyond the implementer's two cases.
 *
 * - A stood-down header that is re-enabled shows the caller's direction again
 *   (the Animals page keeps a chosen sort while it is suspended).
 * - No dangling aria-describedby: a disabled head with no reason id, and an
 *   enabled head that was handed one, carry none.
 * - The <th>'s own props (scope, className, data-*) still reach it while
 *   disabled, and the button stays in the tab order.
 * - Enter and Space reach onSort only while enabled.
 */

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { SortableTableHead, type SortDirection } from "@/components/ui/table";

function Head({
  direction,
  disabled,
  reasonId,
  onSort,
}: {
  direction: SortDirection | null;
  disabled?: boolean;
  reasonId?: string;
  onSort: (column: string) => void;
}) {
  return (
    <>
      <p id="reason">Filter by pen first.</p>
      <table>
        <thead>
          <tr>
            <SortableTableHead
              column="weight"
              label="Weight"
              direction={direction}
              onSort={onSort}
              disabled={disabled}
              disabledReasonId={reasonId}
              scope="col"
              className="text-right"
              data-testid="weight-head"
            />
          </tr>
        </thead>
      </table>
    </>
  );
}

describe("SortableTableHead disabled (ui-bug-06 independent)", () => {
  it("shows the caller's direction again once re-enabled", () => {
    const onSort = vi.fn();
    const view = render(<Head direction="desc" disabled reasonId="reason" onSort={onSort} />);
    const head = screen.getByTestId("weight-head");
    expect(head).toHaveAttribute("aria-sort", "none");
    expect(head.querySelector("svg")).toHaveClass("lucide-arrow-down-up");

    view.rerender(<Head direction="desc" disabled={false} reasonId="reason" onSort={onSort} />);
    expect(head).toHaveAttribute("aria-sort", "descending");
    expect(head.querySelector("svg")).toHaveClass("lucide-arrow-down");
    const button = screen.getByRole("button", { name: "Weight" });
    expect(button).not.toHaveAttribute("aria-disabled");
    expect(button).not.toHaveAttribute("aria-describedby");
  });

  it("points at no reason it was not given", () => {
    render(<Head direction={null} disabled onSort={() => undefined} />);
    const button = screen.getByRole("button", { name: "Weight" });
    expect(button).toHaveAttribute("aria-disabled", "true");
    expect(button).not.toHaveAttribute("aria-describedby");
  });

  it("keeps the th's own props and the tab stop while disabled", async () => {
    render(<Head direction="asc" disabled reasonId="reason" onSort={() => undefined} />);
    const head = screen.getByTestId("weight-head");
    expect(head.tagName).toBe("TH");
    expect(head).toHaveAttribute("scope", "col");
    expect(head).toHaveClass("text-right");

    const user = userEvent.setup();
    await user.tab();
    expect(screen.getByRole("button", { name: "Weight" })).toHaveFocus();
    expect(screen.getByRole("button", { name: "Weight" })).toHaveAccessibleDescription(
      "Filter by pen first.",
    );
  });

  it("answers Enter and Space only while enabled", async () => {
    const onSort = vi.fn();
    const user = userEvent.setup();
    const view = render(<Head direction={null} disabled reasonId="reason" onSort={onSort} />);
    await user.tab();
    await user.keyboard("{Enter}");
    await user.keyboard(" ");
    expect(onSort).not.toHaveBeenCalled();

    view.rerender(<Head direction={null} disabled={false} onSort={onSort} />);
    screen.getByRole("button", { name: "Weight" }).focus();
    await user.keyboard("{Enter}");
    await user.keyboard(" ");
    expect(onSort).toHaveBeenCalledTimes(2);
    expect(onSort).toHaveBeenNthCalledWith(1, "weight");
    expect(onSort).toHaveBeenNthCalledWith(2, "weight");
  });
});
