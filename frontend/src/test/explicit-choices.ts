/**
 * breeding-04 (UI-024): the health and kidding forms pre-select nothing a
 * worker might save unread. Tests written against the old defaults (type
 * Vaccination; two Female, Alive kids with a Normal birth) choose those
 * values explicitly through these helpers, so each keeps asserting what it
 * asserted before.
 */

import { screen, within } from "@testing-library/react";
import type userEvent from "@testing-library/user-event";

import { enumLabel } from "@/lib/enum-labels";
import { translate } from "@/lib/i18n";

type User = ReturnType<typeof userEvent.setup>;

async function pick(user: User, trigger: HTMLElement, name: string | RegExp): Promise<void> {
  await user.click(trigger);
  await user.click(await screen.findByRole("option", { name }));
}

/** Choose the health record's type ("Vaccination" was the old default). */
export async function chooseEventType(
  user: User,
  dialog: HTMLElement,
  label: string | RegExp = "Vaccination",
  fieldLabel: string = "Type",
): Promise<void> {
  await pick(user, within(dialog).getByLabelText(fieldLabel), label);
}

/** The same choice on a Telugu screen: టీకా (Vaccination) under రకం (Type). */
export async function chooseEventTypeTelugu(
  user: User,
  dialog: HTMLElement,
  type: "VACCINE" | "DEWORMING" | "TREATMENT" = "VACCINE",
): Promise<void> {
  await chooseEventType(
    user,
    dialog,
    enumLabel("eventType", type, "te"),
    translate("te", "health.form.typeLabel"),
  );
}

export interface KidChoice {
  sex?: "Female" | "Male";
  status?: "Alive" | "Stillborn" | "Died";
}

/** Choose the kidding's ease and each listed kid's sex and status (the old
 * defaults: Normal, and Female / Alive for every kid). */
export async function chooseKiddingAnswers(
  user: User,
  dialog: HTMLElement,
  { ease = "Normal", kids = [] }: { ease?: string | null; kids?: KidChoice[] } = {},
): Promise<void> {
  if (ease !== null) await pick(user, within(dialog).getByLabelText("Ease"), ease);
  const sexTriggers = within(dialog).getAllByLabelText(/^Kid \d+ sex$/);
  for (const [index, trigger] of sexTriggers.entries()) {
    await pick(user, trigger, kids[index]?.sex ?? "Female");
  }
  const statusTriggers = within(dialog).getAllByLabelText(/^Kid \d+ status$/);
  for (const [index, trigger] of statusTriggers.entries()) {
    await pick(user, trigger, kids[index]?.status ?? "Alive");
  }
}
