/**
 * Telugu core-term glossary (frontend-03): the one farm word for each core
 * thing the crew acts on. glossary.test.ts holds every Telugu catalog value and
 * enum label to these entries, and the tests that pin Telugu screens build
 * their expected text from them, so this file is the only place a core word
 * is chosen.
 *
 * Every word here awaits the owner's native-speaker review (UI decision 8).
 */

/**
 * Pen (the app's "bucket"): దొడ్డి, plural దొడ్లు, with the case forms the
 * catalog uses.
 *
 * PROVISIONAL until the owner's 15-minute crew word test (UI decision 8). If
 * దొడ్డి fails, or reads as 'toilet', the fallback is కొట్టం / కొట్టాలు:
 *
 *   one: "కొట్టం", in: "కొట్టంలో", into: "కొట్టంలోకి", to: "కొట్టానికి",
 *   many: "కొట్టాలు", ofMany: "కొట్టాల", inMany: "కొట్టాల్లో",
 *   toMany: "కొట్టాలకు", onMany: "కొట్టాలపై"
 *
 * To swap, replace this entry's values with those, then search-and-replace
 * each old form with its new one in te.ts, longest form first (దొడ్డిలోకి,
 * then దొడ్డిలో, దొడ్డికి, దొడ్లలో, దొడ్లకు and దొడ్లపై, then దొడ్డి, దొడ్లు
 * and దొడ్ల), and the same in the BUCKET_MOVE label in enum-labels.ts.
 * glossary.test.ts then fails on any value still carrying the old word, and
 * on any pen word written in a form this entry does not list.
 */
export const TE_PEN = {
  /** A pen, and the bare noun in compounds: మొత్తం దొడ్డి, దొడ్డి మార్పు. */
  one: "దొడ్డి",
  /** In the pen. */
  in: "దొడ్డిలో",
  /** Into the pen. */
  into: "దొడ్డిలోకి",
  /** To the pen. */
  to: "దొడ్డికి",
  /** Pens: the nav label and the page title. */
  many: "దొడ్లు",
  /** Of the pens: దొడ్ల వారీ మంద. */
  ofMany: "దొడ్ల",
  /** In the pens. */
  inMany: "దొడ్లలో",
  /** To the pens. */
  toMany: "దొడ్లకు",
  /** On the pens. */
  onMany: "దొడ్లపై",
} as const;

/** Renderings of the pen that mean something else: a dung heap (పెంట), a
 * pail (బకెట్) and a writing pen (పెన్). glossary.test.ts matches పెన్ only as
 * a word of its own, so ఓపెన్ (open) and పెన్సిలిన్ (penicillin) stay. */
export const TE_PEN_REJECTED = ["పెంట", "బకెట్", "పెన్"] as const;

/** The other core words. Each `word` is what the catalog writes; `rejected`
 * lists the renderings it replaced. */
export const TE_CORE_TERMS = {
  /** Herd. మందం is 'thickness' (and మందాన్ని its object form). */
  herd: { word: "మంద", rejected: ["మందం", "మందాన్ని"] },
  /** Heat (oestrus): ఎద, as in ఎదకు రావడం. తప్తు is not a farm word. */
  heat: { word: "ఎద", rejected: ["తప్తు"] },
  /** Medicine withdrawal (the sale hold): not the bank loanword. */
  withdrawal: { word: "మందు అవశేష కాలం", rejected: ["విత్‌డ్రాయల్"] },
  /** Duty, plural పనులు (UI decision 8): not విధి / విధులు, not టాస్క్. */
  duty: {
    word: "పని",
    many: "పనులు",
    /** Of the duties: పనుల సంఖ్య, పనుల షెడ్యూల్. */
    oblique: "పనుల",
    rejected: ["విధి", "విధులు", "టాస్క్"],
  },
  /** Dipping (the navel in iodine, a goat in an acaricide bath). */
  dip: { word: "ముంచ", rejected: ["డిప్"] },
  /**
   * Deworming (te-fu-02): the drench, the dose and the round, plural
   * నులిపురుగుల మందులు. పురుగుల మందు alone is everyday Telugu for insecticide,
   * and the crew also sprays Butox, so it is never the dewormer; the health
   * pages' నులిపురుగు మందులు became this one form. te-fu-03: the insecticide
   * word is rejected in each spelling (పురుగు మందు, పురుగుమందు, పురుగులమందు),
   * as glossary.test.ts bans it.
   *
   * PROVISIONAL until the crew word test (UI decision 8). If the crew says
   * the `alternative`, replace `word` with it and every value that carries
   * the old word in te.ts, and both DEWORMING labels in enum-labels.ts;
   * glossary.test.ts then fails on any value left behind.
   */
  deworm: {
    word: "నులిపురుగుల మందు",
    alternative: "నట్టల మందు",
    rejected: ["పురుగుల మందు", "పురుగు మందు", "పురుగుమందు", "పురుగులమందు"],
  },
  /** ఫారం means the farm only. */
  farm: { word: "ఫారం" },
  /** A form is never a noun on screen: the generic action that opens one. */
  recordDetails: { word: "వివరాలు నమోదు చేయండి" },
} as const;
