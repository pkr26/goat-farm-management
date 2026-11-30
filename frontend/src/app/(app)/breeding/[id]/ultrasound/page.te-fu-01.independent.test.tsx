/**
 * te-fu-01 independent verification (round 1): the ultrasound redirect shim
 * a worker's duty link opens names the breeding record with the catalog's
 * words (సంతానోత్పత్తి నమోదు), not the transliterated బ్రీడింగ్ రికార్డ్.
 */

import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";

import BreedingUltrasoundRedirect from "./page";

const replaceMock = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: replaceMock, prefetch: vi.fn() }),
  usePathname: () => "/breeding/12/ultrasound",
  useSearchParams: () => new URLSearchParams("returnTo=/worker"),
  useParams: () => ({ id: "12" }),
}));

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
  replaceMock.mockReset();
});

describe("ultrasound redirect copy in Telugu (te-fu-01)", () => {
  it("says సంతానోత్పత్తి నమోదు and still forwards to the breeding page", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    render(
      <LanguageProvider>
        <BreedingUltrasoundRedirect />
      </LanguageProvider>,
    );
    expect(
      await screen.findByText("ఈ సంతానోత్పత్తి నమోదు కోసం అల్ట్రాసౌండ్ తనిఖీ తెరుచుకుంటోంది…"),
    ).toBeInTheDocument();
    expect(document.body.textContent).not.toContain("రికార్డ్");
    expect(document.body.textContent).not.toContain("బ్రీడింగ్");
    expect(replaceMock).toHaveBeenCalledWith("/breeding?returnTo=%2Fworker&ultrasound_id=12");
  });
});
