/**
 * ui-bug-08: RemotePicker's "action" appearance, the Kidding page header's
 * "Record kidding". It is a plain action button that opens the picker and
 * hands each choice to the caller: it always reads its label, never the
 * chosen option, and has none of a form field's chevron, muted placeholder or
 * value description. The default "field" appearance is unchanged.
 */

import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { type ComponentProps, useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { RemotePicker } from "@/components/remote-picker";
import { createTestQueryClient } from "@/test/render";

type PickerProps = ComponentProps<typeof RemotePicker>;

const OPTIONS = [
  { value: "45", label: "G-045", description: "Expected 20 Jan 2027 · Day 105" },
  { value: "11", label: "G-011", description: "Expected 16 Nov 2026 · Day 170" },
];

function props(overrides: Partial<PickerProps> = {}): PickerProps {
  return {
    id: "record-picker",
    appearance: "action",
    icon: <svg data-testid="action-icon" aria-hidden="true" />,
    value: "",
    onValueChange: () => undefined,
    placeholder: "Record kidding",
    dialogTitle: "Which doe kidded?",
    searchLabel: "Search animals",
    sourcePath: "/api/kidding/pregnancies",
    cacheKey: ["action-test"],
    loadPage: async () => ({ options: OPTIONS, total: OPTIONS.length, nextOffset: OPTIONS.length }),
    ...overrides,
  };
}

function renderPicker(overrides: Partial<PickerProps> = {}) {
  const picker = props(overrides);
  function Tree() {
    // A caller that stores the choice still sees the action read its label.
    const [value, setValue] = useState(picker.value);
    return (
      <QueryClientProvider client={createTestQueryClient()}>
        <RemotePicker
          {...picker}
          value={value}
          onValueChange={(next) => {
            setValue(next);
            picker.onValueChange(next);
          }}
        />
      </QueryClientProvider>
    );
  }
  return render(<Tree />);
}

describe("RemotePicker action appearance (ui-bug-08)", () => {
  it("is a labelled action button that opens the picker", () => {
    const { container } = renderPicker();
    const button = screen.getByRole("button", { name: "Record kidding" });
    expect(button).toHaveAttribute("aria-haspopup", "dialog");
    expect(button).toHaveAttribute("aria-expanded", "false");
    expect(button).not.toHaveAttribute("aria-describedby");
    expect(within(button).getByTestId("action-icon")).toBeInTheDocument();
    expect(container.querySelector(".lucide-chevrons-up-down")).toBeNull();
    expect(container.querySelector(".text-muted-foreground")).toBeNull();
  });

  it("hands the choice to the caller and keeps reading its label", async () => {
    const user = userEvent.setup();
    const onValueChange = vi.fn();
    renderPicker({ onValueChange });
    await user.click(screen.getByRole("button", { name: "Record kidding" }));
    const dialog = await screen.findByRole("dialog", { name: "Which doe kidded?" });
    await user.click(await within(dialog).findByRole("option", { name: /G-045/ }));

    expect(onValueChange).toHaveBeenCalledWith("45");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(screen.getByRole("button", { name: "Record kidding" })).toHaveTextContent(
      /^Record kidding$/,
    );
  });

  it("leaves the default field appearance as it was", () => {
    renderPicker({ appearance: undefined, icon: undefined, placeholder: "Pick a doe" });
    const button = screen.getByRole("button", { name: "Pick a doe" });
    expect(button).toHaveAttribute("aria-describedby", "record-picker-picker-value");
    expect(document.getElementById("record-picker-picker-value")).toHaveClass(
      "text-muted-foreground",
    );
    expect(button.querySelector(".lucide-chevrons-up-down")).not.toBeNull();
  });
});
