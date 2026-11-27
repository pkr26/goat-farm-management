/**
 * hfu-02 independent verification: the duty title of the catch-up round a
 * purchase batch's release issues (quarantine_release_catch_up_round).
 *
 * Written from the spec: the English catalog text renders exactly the
 * backend's English title, the Telugu text is the spec's, the components go
 * through the programme glossary, the batch number is inline (no protocol
 * "[Batch #N]" prefix, even though title_args carry batch_id), and the
 * server-owned bookkeeping args (source rounds, age gate) never leak.
 */

import { describe, expect, it } from "vitest";

import { resolveTaskTitle } from "@/lib/task-title";

function catchUp(batchId: number, components: string[]) {
  return {
    title:
      `Catch-up after quarantine (batch #${batchId}): ${components.join(", ")} — the herd had this ` +
      "vaccine while the batch was in quarantine; listed animals only",
    title_key: "quarantine_release_catch_up_round",
    title_args: {
      batch_id: batchId,
      components,
      min_age_months: 4,
      source_task_ids: [981, 1043],
      due_date: "2026-06-03",
    },
    purchase_batch_id: null,
  };
}

describe("quarantine catch-up round title, independent (hfu-02)", () => {
  it.each([[["CCPP"]], [["Haemorrhagic Septicaemia (HS)"]], [["CCPP", "Haemorrhagic Septicaemia (HS)"]]])(
    "renders the backend's English title from the catalog for %j",
    (components) => {
      const task = catchUp(37, components);
      expect(resolveTaskTitle(task, "en")).toBe(task.title);
    },
  );

  it("renders the spec's Telugu title with the glossary's HS name", () => {
    expect(resolveTaskTitle(catchUp(7, ["Haemorrhagic Septicaemia (HS)"]), "te")).toBe(
      "క్వారంటైన్ తర్వాత మిగిలిన టీకా (బ్యాచ్ #7): గొంతువాపు (HS) — బ్యాచ్ క్వారంటైన్‌లో ఉన్నప్పుడు మందకు ఈ టీకా వేశారు; లిస్టులోని మేకలకు మాత్రమే",
    );
  });

  it("lists two components in the Telugu title in the server's order", () => {
    const rendered = resolveTaskTitle(catchUp(12, ["CCPP", "Haemorrhagic Septicaemia (HS)"]), "te");
    expect(rendered).toContain("(బ్యాచ్ #12): CCPP, గొంతువాపు (HS) — ");
    expect(rendered).not.toContain("Haemorrhagic");
  });

  it("takes no protocol batch prefix and leaks no bookkeeping arg", () => {
    for (const language of ["en", "te"] as const) {
      const rendered = resolveTaskTitle(catchUp(12, ["CCPP"]), language);
      expect(rendered.startsWith("[")).toBe(false);
      expect(rendered).not.toMatch(/981|1043|\{[a-z_]+\}/);
      expect(rendered.match(/#12/g)).toHaveLength(1);
    }
  });
});
