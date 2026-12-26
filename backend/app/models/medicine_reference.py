"""The medicine register's reference values (medicine-register).

The owner's research register of 18 December 2026 decided how every medicine
record holds a goat from sale, which drugs are refused, how drenches are dosed
and which combinations are cautioned (docs/clinical-decisions-2026-12.md:
CAL-BAKRID B-D, CAL-DEWORMING, LITTER-CHECKS, Q18, H07-VALUES, CAL-ECTOPARASITE,
Q14 and CAL-FMD). This module is the one place those values live. It is pure:
no database access and no import from the services, so the models (CHECK lists,
the ``health_events.substances`` default), the services (the record route, the
medicine check, the product list), the schemas and the docs tests all read the
same values.

Substances are recognised in free text (a product name, its label's
composition line, a disease target) by rule D (``recognized_substances``):
the text is lower-cased and read as runs of letters and runs of digits. An
alias is found where it joins runs only across marks inside one written word
("Pen-Strep", "Pen/Strep", "Co-trimoxazole480"), or where it joins whole
words across a space, starting a word (or right after a dose-form prefix such
as "inj") and ending one (or right before a formulation suffix such as "la",
"ds" or a plural "s"): "Pen Strep", "Co trimoxazole DS". So the words of a
disease target never run together into a drug's name ("open strep wound" is
no "penstrep", "E. coli stinking" no "colistin"). ``chunk_aliases`` are read
only inside one written word ("Strep-Pen", never "strep pen 2"), and
``word_aliases`` only as a whole letter run, or one followed by a formulation
suffix ("SeptranDS"), so "methionine" never reads as the organophosphate
ethion and "butox" is found only as its own word. A refused class's name
stems are read inside one written word: "nidazol", "nifur" and "nitrofur"
anywhere in it, as chunk aliases ("Satranidazole 300 mg" names a
nitroimidazole, "Nifuroxazide" a nitrofuran), and ``suffix_stems``, whose
letters also occur inside ordinary words, only where they end it
(``suffix_stem_in_runs``: "Telavancin" names a glycopeptide, "advancing"
does not).

Where the register does not settle a point this module takes its most
conservative reading, stated where it is applied (each is a research
follow-up on the sign-off page):

- a class member the register does not name is refused like the members it
  names: every nitrofuran, nitroimidazole and glycopeptide below, and any
  generic name carrying its class's name stem ("nidazol", "nifur" or
  "nitrofur" in a written word, or a word ending "vancin" or "planin");
  co-trimoxazole and sulpha-trimethoprim are read as sulphamethoxazole;
  other sulphonamides stay allowed;
- a route the goat table does not list takes the substance's longest listed
  value as a floor, plus the off-label term when the label gives no goat value
  (``product_withdrawal``); closantel's 56 days hold for any form;
- a typed product name that is not on the farm's list holds at least
  ``UNREGISTERED_MIN_WITHDRAWAL_DAYS`` (the owner signs this floor off);
- a dosing record that names no product holds ``DEFAULT_MEAT_WITHDRAWAL_DAYS``,
  unless it is a treatment that gave no medicine; a coccidiosis treatment that
  names no coccidiostat holds the longest coccidiostat value and starts the
  marked manure heap, because it may have been toltrazuril;
- tetramisole is cautioned like levamisole and has no table value of its own;
- a course recorded once (its 'Days given', or amprolium's standard course)
  is a dose of each of the record's medicines on each of its days, since the
  record cannot say which was given when: each goat's cautions judge every
  one of those days (``course_dose_days``), so a closantel course is that
  many closantel doses and levamisole's gestation is read on its last day;
- a deworming record must give a dewormer and the anti-coccidial drench a
  coccidiostat (``programme_classes``): a product, archived name or part of
  free text the reference cannot read may be that drug, so only a record
  whose every named source is known and of another class is refused;
- a goat's doses are counted per source (round-5 repair): two of her
  products, or two parts of a typed text, holding one drug are that drug
  twice (``doubled_drugs``; tetramisole is levamisole, ``SAME_DRUG_GROUPS``),
  cautioned and never dosed twice on the dose lines; levamisole given on a
  day she already had it on another record is a second dose that day (its
  12 mg/kg is a hard maximum); a repeated benzimidazole or macrocyclic
  lactone across records is not, as the register's Q18 rationale says their
  margins are wide;
- a bolus, tablet, capsule, powder, granules or paste (``solid_dose_form``)
  takes no strength in mg per ml, and a drug dosed never above the dose
  shown takes its label's highest stated figure (a salt's over its base's),
  so the ml shown is never above either reading.

medicine-fu-01 (principles audit of 22 December 2026, pa-22 parts 1-4 and
pa-27 parts 2 and 8; owner decisions OD-7 and OD-16):

- every antibiotic carries its EMA AMEG category (``Substance.importance``:
  A avoid, B restrict, C caution, D prudence); a row's category follows its
  combination (``row_importance``: an aminopenicillin with a beta-lactamase
  inhibitor is C, a third- or fourth-generation cephalosporin with one is
  A), and a category B row needs a culture result or the vet's written
  reason (services/medicines.prescription_needs);
- an antibiotic, a pain and fever medicine (NSAID), a tick fever medicine
  and a banned drug recorded as already given need the prescribing vet and
  the prescription's reference (``PAPERWORK_SUBSTANCES``);
- India's animal-use antimicrobial and NSAID bans are refused like the
  register's FSSAI list (``INDIA_ANIMAL_USE_BANS``, appended after
  ``FSSAI_REFUSED_CODES``, the register's transcription);
- goat withdrawals from the labels of the acaricides and tick fever
  medicines, and the research floors for aminoglycosides and tilmicosin, are
  floors (``GOAT_WITHDRAWAL_FLOOR_DAYS``), never goat-table values: they can
  only raise a hold, so a product whose label gives goats no value keeps the
  off-label term;
- a pen's acaricide treatment counts five goats' ticks before treating, and
  a recheck five to seven days later decides whether the drug worked
  (``tick_verdict``); a recorded failure moves the farm's tick drug from the
  pyrethroids to amitraz, then to the drug the vet names (``farm_tick_drug``);
- the Bakrid caution is worded by the medicine (``bakrid_medicine_kind``):
  a drench may be swapped for one with a shorter hold, an antibiotic never.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal
from typing import Literal

from .constants import MAX_WITHDRAWAL_DAYS
from .species import GOAT_PROFILE

# ---------------------------------------------------------------------------
# Classes (the substance reference's class tags)
# ---------------------------------------------------------------------------
BENZIMIDAZOLE = "BENZIMIDAZOLE"
IMIDAZOTHIAZOLE = "IMIDAZOTHIAZOLE"
MACROCYCLIC_LACTONE = "MACROCYCLIC_LACTONE"
SALICYLANILIDE = "SALICYLANILIDE"
COCCIDIOSTAT = "COCCIDIOSTAT"
PYRETHROID = "PYRETHROID"
ORGANOPHOSPHATE = "ORGANOPHOSPHATE"
FORMAMIDINE = "FORMAMIDINE"
ANTIBIOTIC = "ANTIBIOTIC"
NSAID = "NSAID"
# medicine-fu-01 (pa-27 part 8): the tick fever (theileriosis, babesiosis,
# anaplasmosis) medicines DAHD's treatment guidelines name: buparvaquone,
# diminazene and imidocarb, given by the blood smear or PCR result.
TICK_FEVER = "TICK_FEVER"
# medicine-fu-01 (pa-22 part 2): clavulanate, sulbactam and tazobactam change
# their partner's AMEG category (row_importance), and give no hold of their
# own beyond the record's.
BETA_LACTAMASE_INHIBITOR = "BETA_LACTAMASE_INHIBITOR"
# medicine-fu-01: fipronil, an acaricide DAHD lists for ticks; not the farm's
# tick drug in any state.
PHENYLPYRAZOLE = "PHENYLPYRAZOLE"
# Register CAL-BAKRID C: refused for a food animal (FSSAI 2024, colistin 2019),
# and (medicine-fu-01) India's animal-use bans of 2006-2025.
PROHIBITED = "PROHIBITED"

# The classes in their stated order: the medicine-register classes, then the
# three medicine-fu-01 added, and PROHIBITED always last (the Medicines page
# and lib/medicines.ts CLASSES list them in this order).
SUBSTANCE_CLASSES: tuple[str, ...] = (
    BENZIMIDAZOLE,
    IMIDAZOTHIAZOLE,
    MACROCYCLIC_LACTONE,
    SALICYLANILIDE,
    COCCIDIOSTAT,
    PYRETHROID,
    ORGANOPHOSPHATE,
    FORMAMIDINE,
    ANTIBIOTIC,
    NSAID,
    TICK_FEVER,
    BETA_LACTAMASE_INHIBITOR,
    PHENYLPYRAZOLE,
    PROHIBITED,
)
# EMA AMEG categories (EMA/CVMP/CHMP/682198/2017, the 2019 categorisation):
# A "Avoid" (not authorised for food animals in the EU), B "Restrict" (the
# critically important antibiotics: only when no category C or D antibiotic
# could be clinically effective, based on susceptibility testing wherever
# possible), C "Caution" and D "Prudence".
AmegCategory = Literal["A", "B", "C", "D"]
_AMEG_ORDER: Mapping[str, int] = {"D": 0, "C": 1, "B": 2, "A": 3}


@dataclass(frozen=True)
class Substance:
    """One active ingredient the register names.

    ``code`` is stored verbatim (``health_events.substances``,
    ``medicine_product_substances.substance``). ``aliases`` are matched by
    rule D (``alias_in_runs``: the code is always one); ``chunk_aliases``
    only inside one written word; ``word_aliases`` only as a whole letter
    run (``word_in_runs``); ``suffix_stems`` only at the end of a written
    word (``suffix_stem_in_runs``).
    """

    code: str
    classes: tuple[str, ...]
    aliases: tuple[str, ...] = ()
    word_aliases: tuple[str, ...] = ()
    # The code itself only as a whole word ("ethion", never inside
    # "methionine").
    word_only: bool = False
    # Read only inside one written word, never across a space: "Strep-Pen"
    # names streptomycin, "strep pen 2" (a strep case in pen 2) does not.
    # Also a refused class's name stem that occurs in no ordinary word
    # ("nidazol": satranidazole, carnidazole; "nifur": nifuroxazide).
    chunk_aliases: tuple[str, ...] = ()
    # A refused class's name stem whose letters also occur inside ordinary
    # words ("-vancin" in "advancing", "-planin" in "planing"): read only
    # where it ends a written word (telavancin, ramoplanin). Register
    # CAL-BAKRID C refuses the whole class, not only the members it names.
    suffix_stems: tuple[str, ...] = ()
    # medicine-fu-01: an antibiotic's EMA AMEG category (A avoid, B restrict,
    # C caution, D prudence); None for every other substance. A row's
    # category follows its combination (row_importance).
    importance: AmegCategory | None = None

    @property
    def substring_aliases(self) -> tuple[str, ...]:
        return () if self.word_only else (self.code, *self.aliases)

    @property
    def whole_words(self) -> tuple[str, ...]:
        return (*self.word_aliases, *((self.code,) if self.word_only else ()))


# The aliases: register-sourced (vetalben, valbazen, panacur, fasinex,
# triclaben, ivectin, clomecvet, solantel, toltranil, tikkil, tylmasin,
# gyroflox) and well-known Indian trade names (furoxone, furacin, flagyl,
# metrogyl, chloromycetin, septran, bactrim, dicrysticin, streptopen,
# streptopenicillin, penstrep, ivomec, neomec, dectomax, baycox, butox,
# tylan), and the reversed pen-strep spellings read only inside one written
# word (streppen, streppenicillin, penicillinstrep); the refused classes'
# members named without a stem (nitrovin, nihydrazone, furazolium,
# furazidin, nidroxyzone, nimorazole, delamanid, pretomanid, ristocetin),
# colistimethate, and the classes' name stems (nidazol, nifur and nitrofur
# inside a word; -vancin and -planin at its end): an owner review item.
SUBSTANCES: tuple[Substance, ...] = (
    # Benzimidazoles (white drenches).
    Substance("fenbendazole", (BENZIMIDAZOLE,), ("panacur",)),
    Substance("albendazole", (BENZIMIDAZOLE,), ("vetalben", "valbazen")),
    Substance("triclabendazole", (BENZIMIDAZOLE,), ("fasinex", "triclaben")),
    # Imidazothiazoles (clear drenches). Tetramisole is the racemate:
    # cautioned like levamisole, no table value of its own.
    Substance("levamisole", (IMIDAZOTHIAZOLE,)),
    Substance("tetramisole", (IMIDAZOTHIAZOLE,)),
    # Macrocyclic lactones.
    Substance(
        "ivermectin", (MACROCYCLIC_LACTONE,), ("ivomec", "ivectin", "clomecvet"), ("neomec",)
    ),
    Substance("moxidectin", (MACROCYCLIC_LACTONE,)),
    Substance("doramectin", (MACROCYCLIC_LACTONE,), ("dectomax",)),
    Substance("eprinomectin", (MACROCYCLIC_LACTONE,)),
    Substance("abamectin", (MACROCYCLIC_LACTONE,)),
    # Salicylanilides (register Q18: MSD names closantel, rafoxanide and
    # niclosamide, EMA oxyclozanide).
    Substance("closantel", (SALICYLANILIDE,), ("solantel", "clomecvet")),
    Substance("rafoxanide", (SALICYLANILIDE,)),
    Substance("oxyclozanide", (SALICYLANILIDE,)),
    Substance("niclosamide", (SALICYLANILIDE,)),
    # Coccidiostats (LITTER-CHECKS).
    Substance("toltrazuril", (COCCIDIOSTAT,), ("baycox", "toltranil")),
    Substance("amprolium", (COCCIDIOSTAT,)),
    # Pyrethroids: the farm's first tick drug (CAL-ECTOPARASITE), until a
    # tick recheck records that ticks survived one (medicine-fu-01, OD-7:
    # farm_tick_drug). Fenvalerate is among DAHD's common acaricides;
    # permethrin is read as a whole word only ("Cypermethrin" holds its
    # letters).
    Substance("cypermethrin", (PYRETHROID,), (), ("tikkil",)),
    Substance("deltamethrin", (PYRETHROID,), (), ("butox",)),
    Substance("flumethrin", (PYRETHROID,)),
    Substance("fenvalerate", (PYRETHROID,)),
    Substance("permethrin", (PYRETHROID,), word_only=True),
    # Formamidine acaricide: the farm's tick drug once ticks survived a
    # pyrethroid here (OD-7), by its label; cautioned while the pyrethroids
    # still work.
    Substance("amitraz", (FORMAMIDINE,)),
    # Phenylpyrazole acaricide (DAHD: fipronil for ticks): never the farm's
    # tick drug, cautioned.
    Substance("fipronil", (PHENYLPYRAZOLE,)),
    # Organophosphates: not used (levamisole toxicity rises with them, MSD).
    Substance("chlorpyrifos", (ORGANOPHOSPHATE,)),
    Substance("coumaphos", (ORGANOPHOSPHATE,)),
    Substance("diazinon", (ORGANOPHOSPHATE,)),
    Substance("dichlorvos", (ORGANOPHOSPHATE,)),
    Substance("malathion", (ORGANOPHOSPHATE,)),
    Substance("phoxim", (ORGANOPHOSPHATE,)),
    Substance("trichlorfon", (ORGANOPHOSPHATE,)),
    Substance("fenthion", (ORGANOPHOSPHATE,)),
    Substance("propetamphos", (ORGANOPHOSPHATE,)),
    # A whole word only: "methionine" is not ethion.
    Substance("ethion", (ORGANOPHOSPHATE,), word_only=True),
    # Antibiotics and NSAIDs with goat-table values (CAL-BAKRID B), each
    # antibiotic with its EMA AMEG category (medicine-fu-01, pa-22 part 2).
    Substance("oxytetracycline", (ANTIBIOTIC,), word_aliases=("terramycin",), importance="D"),
    Substance("tylosin", (ANTIBIOTIC,), ("tylmasin",), ("tylan",), importance="C"),
    Substance("enrofloxacin", (ANTIBIOTIC,), ("gyroflox",), importance="B"),
    # A third-generation cephalosporin (AMEG B; A with an inhibitor).
    Substance("ceftiofur", (ANTIBIOTIC,), importance="B"),
    Substance("penicillin", (ANTIBIOTIC,), importance="D"),
    # medicine-fu-01: the antibiotics of DAHD's Standard Veterinary Treatment
    # Guidelines (2025, Annexure 7) and the common Indian quinolones,
    # cephalosporins, aminoglycosides, sulphonamides and tetracyclines, with
    # no goat-table value: the register's "other antibiotics without a goat
    # label 28" (and a floor for aminoglycosides and tilmicosin). The group
    # codes (aminoglycoside, sulphonamide, quinolone, cephalosporin, cefalexin)
    # carry their members' names as aliases: an owner review item, like every
    # alias list. Aminopenicillins and anti-staphylococcal penicillins are D,
    # C with a beta-lactamase inhibitor (row_importance).
    Substance("amoxicillin", (ANTIBIOTIC,), ("amoxycillin",), importance="D"),
    Substance("ampicillin", (ANTIBIOTIC,), importance="D"),
    Substance("cloxacillin", (ANTIBIOTIC,), importance="D"),
    Substance("doxycycline", (ANTIBIOTIC,), importance="D"),
    Substance("chlortetracycline", (ANTIBIOTIC,), importance="D"),
    # A whole word only: "Oxytetracycline" and "Chlortetracycline" hold its
    # letters.
    Substance("tetracycline", (ANTIBIOTIC,), word_only=True, importance="D"),
    # Amphenicols, lincosamides and macrolides: C.
    Substance("florfenicol", (ANTIBIOTIC,), importance="C"),
    Substance("lincomycin", (ANTIBIOTIC,), importance="C"),
    # Its label forbids goats: injected, it has killed goats (Micotil 300 UK
    # SPC); cautioned GOAT_FATAL (services/medicines) and floored at 105 days.
    Substance("tilmicosin", (ANTIBIOTIC,), importance="C"),
    Substance("tulathromycin", (ANTIBIOTIC,), importance="C"),
    # Aminoglycosides other than streptomycin and dihydrostreptomycin (FSSAI)
    # and plazomicin (S.O. 4338(E)), which are refused: C, floored at 548
    # days (FARAD: gentamicin residues in cattle kidney up to 18 months).
    Substance(
        "aminoglycoside",
        (ANTIBIOTIC,),
        ("gentamicin", "gentamycin", "amikacin", "neomycin", "kanamycin"),
        importance="C",
    ),
    # Sulphonamides other than sulphamethoxazole (FSSAI: co-trimoxazole and
    # sulpha-trimethoprim are refused as sulphamethoxazole), with
    # trimethoprim: D.
    Substance(
        "sulphonamide",
        (ANTIBIOTIC,),
        (
            "sulfonamide",
            "sulphadimidine",
            "sulfadimidine",
            "sulphadiazine",
            "sulfadiazine",
            "sulphadoxine",
            "sulfadoxine",
            "sulphadimethoxine",
            "sulfadimethoxine",
            "sulphamethazine",
            "sulfamethazine",
            "sulphamerazine",
            "sulfamerazine",
            "sulphaquinoxaline",
            "sulfaquinoxaline",
            "sulphaguanidine",
            "sulfaguanidine",
            "trimethoprim",
        ),
        importance="D",
    ),
    # Quinolones other than enrofloxacin: B. Ofloxacin is read as a whole
    # word only ("Enrofloxacin", "Levofloxacin" and "Danofloxacin" hold its
    # letters).
    Substance(
        "quinolone",
        (ANTIBIOTIC,),
        (
            "marbofloxacin",
            "ciprofloxacin",
            "norfloxacin",
            "levofloxacin",
            "danofloxacin",
            "pefloxacin",
            "moxifloxacin",
            "sparfloxacin",
            "difloxacin",
            "orbifloxacin",
            "pradofloxacin",
            "sarafloxacin",
            "gatifloxacin",
            "flumequine",
        ),
        ("ofloxacin",),
        importance="B",
    ),
    # Third- and fourth-generation cephalosporins other than ceftiofur: B (A
    # with a beta-lactamase inhibitor). Ceftaroline, ceftobiprole and
    # cefiderocol are refused (S.O. 4338(E)).
    Substance(
        "cephalosporin",
        (ANTIBIOTIC,),
        (
            "ceftriaxone",
            "cefotaxime",
            "cefoperazone",
            "cefquinome",
            "cefixime",
            "ceftazidime",
            "cefepime",
            "cefpodoxime",
            "ceftizoxime",
            "cefdinir",
            "cefovecin",
        ),
        importance="B",
    ),
    # First- and second-generation cephalosporins: C.
    Substance(
        "cefalexin",
        (ANTIBIOTIC,),
        ("cephalexin", "cefadroxil", "cefazolin", "cefuroxime"),
        importance="C",
    ),
    # Beta-lactamase inhibitors: no category of their own; they change their
    # partner's (row_importance).
    Substance("clavulanate", (BETA_LACTAMASE_INHIBITOR,), ("clavulanic",)),
    Substance("sulbactam", (BETA_LACTAMASE_INHIBITOR,)),
    Substance("tazobactam", (BETA_LACTAMASE_INHIBITOR,)),
    Substance("meloxicam", (NSAID,)),
    Substance("flunixin", (NSAID,)),
    # medicine-fu-01 (pa-27 part 8): the tick fever medicines, given only on
    # the vet's prescription by the blood smear or PCR result, each holding
    # its floor (GOAT_WITHDRAWAL_FLOOR_DAYS). Trade names are whole words.
    Substance("buparvaquone", (TICK_FEVER,), word_aliases=("butalex",)),
    Substance("diminazene", (TICK_FEVER,), ("diminazine",), ("berenil",)),
    Substance("imidocarb", (TICK_FEVER,), word_aliases=("imizol",)),
    # Refused for a food animal (CAL-BAKRID C), keyed as the register's
    # FSSAI list names them. The three classes are refused whole: a member
    # is read by its class's name stem, so a generic name the aliases do not
    # list is refused too, and the aliases add the trade names and the
    # members whose names carry no stem.
    Substance(
        "nitrofuran",
        (PROHIBITED,),
        (
            "furazolidone",
            "nitrofurazone",
            "nitrofurantoin",
            "furaltadone",
            "nifursol",
            "furoxone",
            "furacin",
            # Nitrofurans named without a stem.
            "nitrovin",
            "nihydrazone",
            "furazolium",
            "furazidin",
            "nidroxyzone",
        ),
        # "nifur-" is the INN stem of the 5-nitrofurans (nifuroxazide,
        # nifuratel, nifurtimox); "nitrofur-" begins nitrofural (nitrofurazone's
        # INN) and nitrofurantoin. Neither occurs in an ordinary word.
        chunk_aliases=("nifur", "nitrofur"),
    ),
    Substance(
        "nitroimidazole",
        (PROHIBITED,),
        (
            "metronidazole",
            "tinidazole",
            "ornidazole",
            "secnidazole",
            "dimetridazole",
            "ronidazole",
            "ipronidazole",
            "flagyl",
            "metrogyl",
            # Nitroimidazoles named without the stem.
            "nimorazole",
            "delamanid",
            "pretomanid",
        ),
        # "-nidazole" is the INN stem of the metronidazole derivatives
        # (satranidazole, carnidazole, benznidazole); "nidazol" also reads
        # "Metronidazol" and occurs in no ordinary word.
        chunk_aliases=("nidazol",),
    ),
    Substance(
        "glycopeptide",
        (PROHIBITED,),
        ("vancomycin", "avoparcin", "teicoplanin", "ristocetin"),
        # The INN stems "-vancin" (telavancin, dalbavancin, oritavancin) and
        # "-planin" (teicoplanin, ramoplanin).
        suffix_stems=("vancin", "planin"),
    ),
    Substance("chloramphenicol", (PROHIBITED,), ("chloromycetin",)),
    # Colistimethate: colistin's injectable form (the 2019 order bans colistin
    # "and its formulations").
    Substance("colistin", (PROHIBITED,), ("colistimethate",)),
    Substance(
        "streptomycin",
        (PROHIBITED,),
        ("dicrysticin", "streptopen", "streptopenicillin", "penstrep"),
        chunk_aliases=("streppen", "streppenicillin", "penicillinstrep"),
    ),
    Substance("dihydrostreptomycin", (PROHIBITED,)),
    Substance(
        "sulphamethoxazole",
        (PROHIBITED,),
        ("sulfamethoxazole", "cotrimoxazole", "sulphatrimethoprim", "sulfatrimethoprim"),
        ("septran", "bactrim"),
    ),
    Substance("carbadox", (PROHIBITED,)),
    # medicine-fu-01: India's animal-use bans, refused like the FSSAI list
    # (the register's FSSAI transcription predates or misses them; an owner
    # review item, like the aliases). Gazette of India S.O. 4338(E) of 23
    # September 2025 (sections 10A and 26A of the Drugs and Cosmetics Act
    # 1940) bans for animal use the antimicrobials of human medicine's last
    # resort: ureidopenicillins, ceftaroline and ceftobiprole, siderophore
    # cephalosporins, carbapenems and penems, monobactams, glycopeptides
    # (refused above), lipopeptides (read as daptomycin-type, as AMEG
    # category A means them; colistin is refused above), oxazolidinones,
    # fidaxomicin, plazomicin, glycylcyclines, eravacycline and omadacycline,
    # eighteen antivirals and nitazoxanide.
    Substance("ureidopenicillin", (PROHIBITED,), ("piperacillin", "azlocillin", "mezlocillin")),
    Substance("ceftaroline", (PROHIBITED,), ("ceftobiprole", "cefiderocol")),
    Substance(
        "carbapenem",
        (PROHIBITED,),
        (
            "meropenem",
            "imipenem",
            "ertapenem",
            "doripenem",
            "biapenem",
            "tebipenem",
            "panipenem",
            "faropenem",
            "sulopenem",
        ),
        # The INN stem "-penem" (carbapenems and penems), read only where it
        # ends a written word.
        suffix_stems=("penem",),
    ),
    Substance("monobactam", (PROHIBITED,), ("aztreonam", "carumonam", "tigemonam")),
    Substance("lipopeptide", (PROHIBITED,), ("daptomycin", "surotomycin")),
    Substance(
        "oxazolidinone",
        (PROHIBITED,),
        (
            "linezolid",
            "tedizolid",
            "contezolid",
            "sutezolid",
            "radezolid",
            "eperezolid",
            "posizolid",
        ),
        # The INN stem "-zolid", read only where it ends a written word
        # ("Furazolidone", a nitrofuran, holds its letters mid-word).
        suffix_stems=("zolid",),
    ),
    Substance("fidaxomicin", (PROHIBITED,)),
    Substance("plazomicin", (PROHIBITED,)),
    Substance("glycylcycline", (PROHIBITED,), ("tigecycline", "eravacycline", "omadacycline")),
    Substance(
        "antiviral",
        (PROHIBITED,),
        (
            "amantadine",
            "rimantadine",
            "baloxavir",
            "celgosivir",
            "favipiravir",
            "galidesivir",
            "lactimidomycin",
            "laninamivir",
            "methisazone",
            "metisazone",
            "molnupiravir",
            "oseltamivir",
            "peramivir",
            "ribavirin",
            "triazavirin",
            "umifenovir",
            "zanamivir",
        ),
    ),
    Substance("nitazoxanide", (PROHIBITED,), ("tizoxanide",)),
    # NSAIDs banned for animal use to protect India's vultures: diclofenac
    # (2006), ketoprofen and aceclofenac (S.O. 3448(E), 2023), nimesulide
    # (notified December 2024, in force January 2025).
    Substance("diclofenac", (PROHIBITED,)),
    Substance("aceclofenac", (PROHIBITED,)),
    Substance("ketoprofen", (PROHIBITED,)),
    Substance("nimesulide", (PROHIBITED,)),
)

SUBSTANCE_BY_CODE: Mapping[str, Substance] = {item.code: item for item in SUBSTANCES}
ALL_SUBSTANCES: tuple[str, ...] = tuple(item.code for item in SUBSTANCES)
# The register's FSSAI list (CAL-BAKRID C), as the register transcribes it
# (tests/test_signoff_answers_independent.FSSAI_PROHIBITED).
FSSAI_REFUSED_CODES: tuple[str, ...] = (
    "nitrofuran",
    "nitroimidazole",
    "glycopeptide",
    "chloramphenicol",
    "colistin",
    "streptomycin",
    "dihydrostreptomycin",
    "sulphamethoxazole",
    "carbadox",
)
# medicine-fu-01: India's animal-use bans, after the FSSAI codes (above).
INDIA_ANIMAL_USE_BANS: tuple[str, ...] = (
    "ureidopenicillin",
    "ceftaroline",
    "carbapenem",
    "monobactam",
    "lipopeptide",
    "oxazolidinone",
    "fidaxomicin",
    "plazomicin",
    "glycylcycline",
    "antiviral",
    "nitazoxanide",
    "diclofenac",
    "aceclofenac",
    "ketoprofen",
    "nimesulide",
)
PROHIBITED_FOOD_ANIMAL_SUBSTANCES: tuple[str, ...] = tuple(
    item.code for item in SUBSTANCES if PROHIBITED in item.classes
)
if (*FSSAI_REFUSED_CODES, *INDIA_ANIMAL_USE_BANS) != PROHIBITED_FOOD_ANIMAL_SUBSTANCES:
    raise RuntimeError("the refused list is the FSSAI codes followed by India's bans")
# What a product's ingredient list may hold: every substance but the refused.
RECORDABLE_SUBSTANCES: tuple[str, ...] = tuple(
    code for code in ALL_SUBSTANCES if code not in PROHIBITED_FOOD_ANIMAL_SUBSTANCES
)


def _of_class(name: str) -> tuple[str, ...]:
    return tuple(item.code for item in SUBSTANCES if name in item.classes)


BENZIMIDAZOLES = _of_class(BENZIMIDAZOLE)
IMIDAZOTHIAZOLES = _of_class(IMIDAZOTHIAZOLE)
MACROCYCLIC_LACTONES = _of_class(MACROCYCLIC_LACTONE)
SALICYLANILIDES = _of_class(SALICYLANILIDE)
COCCIDIOSTATS = _of_class(COCCIDIOSTAT)
PYRETHROIDS = _of_class(PYRETHROID)
ORGANOPHOSPHATES = _of_class(ORGANOPHOSPHATE)
FORMAMIDINES = _of_class(FORMAMIDINE)
PHENYLPYRAZOLES = _of_class(PHENYLPYRAZOLE)
# CAL-ECTOPARASITE: "synthetic pyrethroids only ... no organophosphates";
# amitraz (a formamidine) and fipronil (a phenylpyrazole) are not pyrethroids
# either. medicine-fu-01 (OD-7): the pyrethroids stay the farm's tick drug
# until a tick recheck records that ticks survived one; then amitraz by its
# label, then the drug the vet names (farm_tick_drug). Organophosphates are
# never the farm's (levamisole's toxicity rises with them).
NON_PYRETHROID_ACARICIDES: tuple[str, ...] = (*ORGANOPHOSPHATES, *FORMAMIDINES, *PHENYLPYRAZOLES)
ACARICIDES: tuple[str, ...] = (*PYRETHROIDS, *NON_PYRETHROID_ACARICIDES)
# The acaricide classes a tick check records, and a failure fails, whole.
ACARICIDE_CLASSES: tuple[str, ...] = (PYRETHROID, FORMAMIDINE, ORGANOPHOSPHATE, PHENYLPYRAZOLE)
# medicine-fu-01 (pa-22): the antibiotics, NSAIDs, tick fever medicines and
# beta-lactamase inhibitors.
ANTIBIOTICS = _of_class(ANTIBIOTIC)
NSAIDS = _of_class(NSAID)
TICK_FEVER_DRUGS = _of_class(TICK_FEVER)
BETA_LACTAMASE_INHIBITORS = _of_class(BETA_LACTAMASE_INHIBITOR)
# AMEG: an aminopenicillin with a beta-lactamase inhibitor is C, and a
# third- or fourth-generation cephalosporin with one is A.
AMINOPENICILLINS: tuple[str, ...] = ("amoxicillin", "ampicillin")
CEPHALOSPORINS_3RD_4TH: tuple[str, ...] = ("ceftiofur", "cephalosporin")
# The reserve antibiotics: AMEG category B (a row with one needs a culture
# result or the vet's written reason).
RESERVE_CODES: tuple[str, ...] = tuple(item.code for item in SUBSTANCES if item.importance == "B")
# The substances a record gives only on the vet's prescription (pa-22 part 3):
# every antibiotic, NSAID and tick fever medicine, and a banned drug recorded
# as already given (its prescription, when there was one, is kept).
PAPERWORK_SUBSTANCES: tuple[str, ...] = (
    *ANTIBIOTICS,
    *NSAIDS,
    *TICK_FEVER_DRUGS,
    *PROHIBITED_FOOD_ANIMAL_SUBSTANCES,
)


def importance_of(code: str) -> AmegCategory | None:
    """An antibiotic's EMA AMEG category (A-D); None for any other code."""
    item = SUBSTANCE_BY_CODE.get(code)
    return item.importance if item is not None else None


def row_importance(codes: Iterable[str]) -> AmegCategory | None:
    """The AMEG category of one goat's row: the most restrictive of its
    antibiotics (A over B over C over D), where a beta-lactamase inhibitor on
    the row makes an aminopenicillin C and ceftiofur or another third- or
    fourth-generation cephalosporin A (the AMEG categorisation's
    combinations). None when the row gives no antibiotic."""
    given = set(codes)
    inhibited = bool(given & set(BETA_LACTAMASE_INHIBITORS))
    worst: AmegCategory | None = None
    for code in given:
        category = importance_of(code)
        if category is None:
            continue
        if inhibited and code in AMINOPENICILLINS:
            category = "C"
        if inhibited and code in CEPHALOSPORINS_3RD_4TH:
            category = "A"
        if worst is None or _AMEG_ORDER[category] > _AMEG_ORDER[worst]:
            worst = category
    return worst


# The drench groups (CAL-DEWORMING: "two unrelated groups").
ANTHELMINTIC_CLASSES: tuple[str, ...] = (
    BENZIMIDAZOLE,
    IMIDAZOTHIAZOLE,
    MACROCYCLIC_LACTONE,
    SALICYLANILIDE,
)
# Given alone only for fluke or amphistome eggs (CAL-DEWORMING): no
# single-group note for them.
FLUKICIDE_ONLY_SUBSTANCES: tuple[str, ...] = ("triclabendazole", "oxyclozanide")
# Different substances that are one drug in a goat's dose: tetramisole is
# racemic levamisole (half of it is levamisole, the active isomer), so
# levamisole with tetramisole is levamisole twice (its 12 mg/kg is a hard
# maximum, CAL-DEWORMING). Each group is named by its first member.
SAME_DRUG_GROUPS: tuple[tuple[str, ...], ...] = (IMIDAZOTHIAZOLES,)
_DRUG_OF: Mapping[str, str] = {code: group[0] for group in SAME_DRUG_GROUPS for code in group}

# ---------------------------------------------------------------------------
# Record types
# ---------------------------------------------------------------------------
# Types that dose: their substances are stored, they hold the goat from sale,
# they are cautioned and refused.
DOSING_EVENT_TYPES: tuple[str, ...] = ("TREATMENT", "DEWORMING", "VITAMIN")
# A footbath stores only the substances its product text names, holds only
# for a recognised drug, and links no registered product.
RECOGNISED_ONLY_EVENT_TYPES: tuple[str, ...] = ("FOOTBATH",)
# An exam names a drug only as history ("after albendazole"): nothing at all.
NO_DOSE_EVENT_TYPES: tuple[str, ...] = ("EXAM", "FECAL_EXAM")
VACCINE_EVENT_TYPE = "VACCINE"
# The types whose rows may store substances (DB CHECK on no_medicine_given
# and the ORM default read the same tuples).
SUBSTANCE_EVENT_TYPES: tuple[str, ...] = (*DOSING_EVENT_TYPES, *RECOGNISED_ONLY_EVENT_TYPES)
# The types whose rows' holds are cautioned for the Bakrid lot (register
# CAL-BAKRID A): every type that gives something and can hold a goat from
# sale, whatever names its hold (an exam's typed date is an owner decision:
# not cautioned).
CAUTIONED_HOLD_EVENT_TYPES: tuple[str, ...] = (
    *DOSING_EVENT_TYPES,
    *RECOGNISED_ONLY_EVENT_TYPES,
    VACCINE_EVENT_TYPE,
)

# ---------------------------------------------------------------------------
# Routes and the goat meat withdrawal table
# ---------------------------------------------------------------------------
RouteClass = Literal["ORAL", "INJECTION", "TOPICAL"]
ROUTE_CLASSES: tuple[RouteClass, ...] = ("ORAL", "INJECTION", "TOPICAL")
_ROUTE_CLASS_OF: Mapping[str, RouteClass] = {
    "ORAL": "ORAL",
    "SC": "INJECTION",
    "IM": "INJECTION",
    "IV": "INJECTION",
    "TOPICAL": "TOPICAL",
}

# Register CAL-BAKRID B (the goat reference table, in days), merged with the
# parasites cluster's drench values (CAL-DEWORMING gap-fill: triclabendazole 84,
# oxyclozanide 28 and toltrazuril 116 replace 56, 14 and 42). Keyed
# (substance, route class); None is any form. Closantel's 56 carry no 1.5x
# margin (goats clear it about three times faster than sheep, Hennessy 1993).
MEDICINE_MEAT_WITHDRAWAL_DAYS: Mapping[tuple[str, RouteClass | None], int] = {
    ("oxytetracycline", None): 28,
    ("meloxicam", None): 28,
    ("flunixin", None): 28,
    # "ceftiofur, penicillin and other antibiotics without a goat label 28".
    ("ceftiofur", None): 28,
    ("penicillin", None): 28,
    ("closantel", None): 56,
    ("triclabendazole", None): 84,
    ("oxyclozanide", None): 28,
    ("toltrazuril", None): 116,
    ("amprolium", None): 28,
    # The goat-dose drench values (FARAD/Cornell goat chart; IIL labels).
    ("fenbendazole", "ORAL"): 16,
    ("albendazole", "ORAL"): 14,
    ("levamisole", "ORAL"): 4,
    ("ivermectin", "ORAL"): 14,
    ("moxidectin", "ORAL"): 17,
    ("ivermectin", "INJECTION"): 28,
    ("tylosin", "INJECTION"): 42,
    ("enrofloxacin", "INJECTION"): 14,
    ("cypermethrin", "TOPICAL"): 3,
}
# India's 28-day meat default when no withdrawal is validated (Drugs Rules
# 2012), and the EU off-label margin (Reg. 2019/6 Art. 115), rounded up.
DEFAULT_MEAT_WITHDRAWAL_DAYS = 28
OFF_LABEL_WITHDRAWAL_FACTOR = Decimal("1.5")
# OWNER SIGN-OFF: a typed product name not on the farm's list holds at least
# this long, raised by the longest table value of the substances it names (the
# label is unknown, so the register's "unknown 28"). 0 adopts the literal
# reading (the table value alone: typed fenbendazole 16, levamisole 4).
UNREGISTERED_MIN_WITHDRAWAL_DAYS = DEFAULT_MEAT_WITHDRAWAL_DAYS
# A banned drug recorded as already given holds the goat from any sale or cull
# for the longest withdrawal the app stores (research follow-up: whether such
# a goat leaves the herd for non-food disposal).
PROHIBITED_GIVEN_HOLD_DAYS = MAX_WITHDRAWAL_DAYS
# Labels state at most a year; the bound keeps every computed hold inside the
# 730-day ceiling (3 x 365 // 2 = 548, plus the dose-day lag and a course).
MAX_LABEL_WITHDRAWAL_DAYS = 365

# medicine-fu-01 (pa-27 part 8, and the research floors for aminoglycosides
# and tilmicosin): goat withdrawals from the labels, kept apart from the goat
# table. Each is one more candidate of a product's or a typed name's hold, so
# it can only raise one; it never makes a substance "tabled", so a product
# whose label gives goats no value keeps the off-label term
# (product_withdrawal): a cattle-only deltamethrin pour-on still holds
# max(28, 1.5 x its longest label), not 20. Keyed (substance, route class);
# None is any form. Off its route a floor holds at its longest value. The
# register's value for cypermethrin (3 days, the goat table) is unchanged;
# that it also holds pour-ons whose sheep labels say 8 days is a documented
# contradiction for the register's next revision. Flumethrin has no goat
# label: the off-label rule applies, and no floor.
GOAT_WITHDRAWAL_FLOOR_DAYS: Mapping[tuple[str, RouteClass | None], int] = {
    # Butox Vet (MSD Animal Health India), deltamethrin 1.25% for goats: 20.
    ("deltamethrin", "TOPICAL"): 20,
    # Ashitraz and the EU amitraz 12.5% labels for goats: 7 (stricter than
    # Extick's 1).
    ("amitraz", "TOPICAL"): 7,
    # Butalex: cattle 42 days, no goat value: 42 x 1.5 = 63.
    ("buparvaquone", "INJECTION"): 63,
    # Diminacin RTU for goats: 21.
    ("diminazene", "INJECTION"): 21,
    # Imizol: cattle 213 days, no goat value: 213 x 1.5 = 320 (beside a
    # 224-day liver residue).
    ("imidocarb", "INJECTION"): 320,
    # FARAD (via AVMA JAVMA News, 2001): gentamicin residues in cattle
    # kidney for up to 18 months.
    ("aminoglycoside", None): 548,
    # Micotil: cattle 70 days, no goat value: 70 x 1.5 = 105.
    ("tilmicosin", "INJECTION"): 105,
}
# Each floor's basis, as the sign-off page states it (its withdrawal-floors
# table is compared with these and GOAT_WITHDRAWAL_FLOOR_DAYS).
FLOOR_BASIS: Mapping[tuple[str, RouteClass | None], str] = {
    ("deltamethrin", "TOPICAL"): "Butox Vet goat label 20",
    ("amitraz", "TOPICAL"): "Ashitraz goat label 7 (stricter than Extick 1)",
    ("buparvaquone", "INJECTION"): "Butalex cattle 42 x 1.5",
    ("diminazene", "INJECTION"): "Diminacin RTU goat label 21",
    ("imidocarb", "INJECTION"): "Imizol cattle 213 x 1.5",
    ("aminoglycoside", None): "FARAD: gentamicin up to 18 months in cattle",
    ("tilmicosin", "INJECTION"): "Micotil cattle 70 x 1.5",
}
# medicine-fu-01 (pa-22 part 2; Batey et al. 2024: "Ceftiofur use cannot be
# justified to take advantage of NIL or very short WHP"): a reserve (AMEG A or
# B) antibiotic for a male of a Bakrid's lot needs a culture result when that
# Bakrid is this many days or fewer after the first dose day: the longest
# goat-table hold of a category C or D antibiotic (tylosin injection's 42, six
# weeks), the window in which a reserve drug's shorter hold could tempt.
RESERVE_BAKRID_WINDOW_DAYS = max(
    days
    for (code, _route), days in MEDICINE_MEAT_WITHDRAWAL_DAYS.items()
    if importance_of(code) in ("C", "D")
)

# ---------------------------------------------------------------------------
# Courses, the dose day and the toltrazuril manure heap
# ---------------------------------------------------------------------------
# A course is recorded once, on its first day: amprolium is given daily for 5
# days (LITTER-CHECKS); daily records send 1.
STANDARD_COURSE_DAYS: Mapping[str, int] = {"amprolium": 5}
MAX_COURSE_DAYS = 30
# Engineering bound: a set saved under an earlier treatment's date (hfu-10's
# "Use <date>") is dosed at most this many days after it.
DOSED_ON_MAX_LAG_DAYS = 30
MAX_PRODUCTS_PER_RECORD = 4
MAX_PRODUCT_INGREDIENTS = 8
MAX_PRODUCTS_PER_FARM = 500
MAX_STRENGTH_MG_PER_ML = Decimal("1000")
# LITTER-CHECKS: toltrazuril's metabolite persists in soil, so the treated
# kids' dung and bedding go to a separate marked heap until 42 days after the
# last dose (labelled reasoning: the label's sheep meat withdrawal), spread on
# any one plot at most once in 3 years (the Toltranil label).
TOLTRAZURIL_MANURE_SEPARATE_DAYS = 42
TOLTRAZURIL_MANURE_SAME_PLOT_YEARS = 3
# Toltrazuril only for kids up to 6 weeks and 20 kg (the Toltranil label for
# indoor lambs; LITTER-CHECKS). services/kidding states the same limits in the
# day-28 check's title (TOLTRAZURIL_MAX_AGE_DAYS, TOLTRAZURIL_MAX_WEIGHT_KG).
TOLTRAZURIL_KID_MAX_AGE_DAYS = 42
TOLTRAZURIL_KID_MAX_WEIGHT_KG = 20

# ---------------------------------------------------------------------------
# Cautions (register Q18, Q14, H07-VALUES, CAL-DEWORMING, CAL-ECTOPARASITE)
# ---------------------------------------------------------------------------
# Closantel is never within 21 days of another salicylanilide (any of them,
# a seller's dose included: the spacing is about safety, not credit), and at
# most 3 times a goat in any 365 days (the Solantel label).
SALICYLANILIDE_REPEAT_MIN_DAYS = 21
CLOSANTEL_MAX_DOSES_PER_GOAT_PER_YEAR = 3
CLOSANTEL_DOSE_WINDOW_DAYS = 365
# The farm rule: no albendazole for a female 6 months or older (fenbendazole
# is the farm's white drench; H07-VALUES), nor for one of unknown age, in an
# open pregnancy or in quarantine at any age (Q14).
NO_ALBENDAZOLE_FEMALES_FROM_MONTHS = 6
# No levamisole from gestation day 100 (Q14: anecdotal late-term abortions in
# goats), nor for a doe in these pens.
NO_LEVAMISOLE_FROM_GESTATION_DAY = 100
NO_LEVAMISOLE_BUCKETS: tuple[str, ...] = ("PREGNANCY_LATE", "DELIVERY")
# The 60-day FMD carcass-blemish caution at a meat sale (CAL-BAKRID D,
# CAL-FMD; IIL: vaccinate at least two months before slaughter).
FMD_BLEMISH_SALE_CAUTION_DAYS = 60
FMD_PROGRAMME = "FMD"
# Before dipping or spraying a whole pen, dip 5 to 10 of its goats the day
# before (ICAR-IVRI; CAL-ECTOPARASITE).
TEST_DIP_MIN_GOATS = 5
TEST_DIP_MAX_GOATS = 10

# ---------------------------------------------------------------------------
# Goat doses by mouth (CAL-DEWORMING, LITTER-CHECKS), mg per kg
# ---------------------------------------------------------------------------
GOAT_DRENCH_DOSE_MG_PER_KG: Mapping[str, Decimal] = {
    "fenbendazole": Decimal("10"),
    # A hard maximum: levamisole's safety index is 4-6.
    "levamisole": Decimal("12"),
    "ivermectin": Decimal("0.4"),
    "moxidectin": Decimal("0.4"),
    # No goat multiplier: the label dose, never above.
    "closantel": Decimal("10"),
    # Males and kids under 6 months only.
    "albendazole": Decimal("20"),
    # Fasciola eggs only.
    "triclabendazole": Decimal("12"),
    # Amphistome eggs only.
    "oxyclozanide": Decimal("15"),
}
COCCIDIOSTAT_DOSE_MG_PER_KG: Mapping[str, Decimal] = {
    # Once.
    "toltrazuril": Decimal("20"),
    # Daily for 5 days.
    "amprolium": Decimal("50"),
}
# Fenbendazole and ivermectin go by 5-kg weight bands dosed at the band's top
# weight (ml rounded up); levamisole and the salicylanilides by the goat's own
# weighed weight, never above (ml rounded down).
DRENCH_WEIGHT_BAND_KG = 5
DRENCH_BAND_SUBSTANCES: tuple[str, ...] = ("fenbendazole", "ivermectin")
NEVER_ABOVE_SUBSTANCES: tuple[str, ...] = ("levamisole", *SALICYLANILIDES)
# Levamisole and the salicylanilides are measured to a weight taken on the
# dose day (a goat in quarantine: its weighed arrival weight, Q14).
SAME_DAY_WEIGHT_SUBSTANCES: tuple[str, ...] = NEVER_ABOVE_SUBSTANCES
# health-08's young-kid rule: a kid under 2 months gets every drug by its own
# weighed weight, the exception to the band rule. Equal to the seeded
# Deworming programme's first_dose_age_months (a test ties them).
YOUNG_KID_OWN_WEIGHT_MAX_AGE_MONTHS = 2
# "Kids under 6 months": albendazole's age limit, and levamisole is diluted
# for them so the dose can be measured (the register gives no ratio).
KID_MAX_AGE_MONTHS = 6
# CAL-DEWORMING: "any goat due for sale within 8 weeks" gets the
# short-withdrawal pair. The app's only sale plan is the Bakrid lot.
ROUTINE_PAIR_SALE_WITHIN_DAYS = 56

RoutinePair = Literal["SALE_STOCK_OR_KID", "OTHER"]
ROUTINE_DRENCH_PAIRS: Mapping[RoutinePair, tuple[str, str]] = {
    "SALE_STOCK_OR_KID": ("fenbendazole", "levamisole"),
    "OTHER": ("fenbendazole", "closantel"),
}
# Where scours or dirty tails, not pale eyelids, are the problem: levamisole
# or ivermectin in place of closantel.
SCOURS_PAIR_ALTERNATIVES: tuple[str, str] = ("levamisole", "ivermectin")

# ---------------------------------------------------------------------------
# Withdrawal rules and caution kinds (stored vocabularies)
# ---------------------------------------------------------------------------
WithdrawalRuleName = Literal[
    "LABEL", "TABLE", "OFF_LABEL", "DEFAULT", "UNREGISTERED", "UNNAMED", "PROHIBITED_GIVEN"
]
WITHDRAWAL_RULES: tuple[WithdrawalRuleName, ...] = (
    "LABEL",
    "TABLE",
    "OFF_LABEL",
    "DEFAULT",
    "UNREGISTERED",
    "UNNAMED",
    "PROHIBITED_GIVEN",
)
# On a tie the basis shown is the first of these.
_RULE_PRECEDENCE: Mapping[str, int] = {rule: index for index, rule in enumerate(WITHDRAWAL_RULES)}

# The cautions a record can carry acknowledged (health_events.medicine_cautions).
ACKNOWLEDGEABLE_CAUTION_KINDS: tuple[str, ...] = (
    "SALICYLANILIDE_REPEAT",
    "CLOSANTEL_YEARLY_LIMIT",
    "ALBENDAZOLE_FEMALE",
    "LEVAMISOLE_LATE_PREGNANCY",
    "LEVAMISOLE_WITH_ORGANOPHOSPHATE",
    "ORGANOPHOSPHATE",
    "NON_PYRETHROID_ACARICIDE",
    "BAKRID_WITHDRAWAL",
    # Round-5 repair: one drug given twice to a goat in one handling (two of
    # the record's products or parts of its text give it), or levamisole on
    # a day she already had it (its 12 mg/kg is a hard maximum).
    "DOUBLE_DOSE",
    # medicine-fu-01 (OD-7): an acaricide whose class a tick recheck recorded
    # as failed on this farm (ticks survived it).
    "ACARICIDE_FAILED",
    # medicine-fu-01: imidocarb and levamisole (or tetramisole) or an
    # organophosphate on one dose day of a goat (both block the same nerve
    # enzyme: DAHD's guidelines name imidocarb a cholinesterase inhibitor).
    "IMIDOCARB_SAME_DAY",
    # medicine-fu-01: buparvaquone or imidocarb for a doe in an open pregnancy
    # (Butalex: not recommended during pregnancy).
    "TICK_FEVER_PREGNANCY",
    # medicine-fu-01: tilmicosin, whose label forbids goats (injected, it has
    # killed goats: Micotil 300 UK SPC).
    "GOAT_FATAL",
)
# Cautions about the product itself (acknowledged once, for every goat).
PRODUCT_CAUTION_KINDS: tuple[str, ...] = (
    "ORGANOPHOSPHATE",
    "NON_PYRETHROID_ACARICIDE",
    "ACARICIDE_FAILED",
    "GOAT_FATAL",
)
# medicine-fu-01: the drugs that block cholinesterase (IMIDOCARB_SAME_DAY), the
# tick fever medicines cautioned in pregnancy, and the drug fatal to goats.
CHOLINESTERASE_INHIBITORS: tuple[str, ...] = (*ORGANOPHOSPHATES, "imidocarb")
TICK_FEVER_PREGNANCY_DRUGS: tuple[str, ...] = ("buparvaquone", "imidocarb")
GOAT_FATAL_SUBSTANCES: tuple[str, ...] = ("tilmicosin",)
STORED_CAUTION_KINDS: tuple[str, ...] = (*ACKNOWLEDGEABLE_CAUTION_KINDS, "PROHIBITED_GIVEN")
# Information only: never stored, never a refusal.
INFORMATION_NOTE_KINDS: tuple[str, ...] = ("SALE_STOCK_PAIR", "SINGLE_DRENCH_GROUP")


# ---------------------------------------------------------------------------
# Recognition (rule D)
# ---------------------------------------------------------------------------
_RUN = re.compile(r"[a-z]+|[0-9]+")
# A formulation suffix glued to the end of a written word ("StrepLA",
# "SeptranDS", "ButoxVet", a plural "Streps"), and a dose-form prefix glued
# to its start ("InjPen Strep"): an owner review item.
FORMULATION_SUFFIXES: tuple[str, ...] = ("la", "ds", "sr", "vet", "forte", "inj", "plus", "s")
DOSE_FORM_PREFIXES: tuple[str, ...] = ("inj", "tab", "cap", "syp", "susp")


def text_runs(text: str | None) -> tuple[tuple[str, ...], tuple[bool, ...]]:
    """The text, lower-cased, as runs of letters and runs of digits, and for
    each gap between two runs whether it holds whitespace ("spaced"). Telugu
    script reads as no run: the crew picks a registered product instead."""
    lowered = (text or "").lower()
    runs: list[str] = []
    spaced: list[bool] = []
    end: int | None = None
    for match in _RUN.finditer(lowered):
        if end is not None:
            spaced.append(any(char.isspace() for char in lowered[end : match.start()]))
        runs.append(match.group())
        end = match.end()
    return tuple(runs), tuple(spaced)


def _run_of(starts: Sequence[int], position: int) -> int:
    """The index of the run holding ``position`` of the joined runs."""
    index = 0
    while index + 1 < len(starts) and starts[index + 1] <= position:
        index += 1
    return index


def alias_in_runs(
    alias: str,
    runs: Sequence[str],
    spaced: Sequence[bool],
    *,
    chunk_only: bool = False,
) -> bool:
    """Whether ``alias`` (letters) is named by a text read as ``runs`` and
    ``spaced`` (text_runs). It counts at an occurrence in the joined runs
    when either (i) no gap it crosses holds whitespace (inside one written
    word, marks such as '-', '/' or '.' joined: "Pen-Strep", "Co-
    trimoxazole480"), or (ii) it starts at its run's first letter, or right
    after a DOSE_FORM_PREFIX that begins the run, and ends at its run's last
    letter, or right before a FORMULATION_SUFFIX that ends the run ("Pen
    Strep", "Pen StrepLA", "InjPen Strep"). A ``chunk_only`` alias counts
    only by (i)."""
    joined = "".join(runs)
    starts: list[int] = []
    position = 0
    for run in runs:
        starts.append(position)
        position += len(run)
    found = joined.find(alias)
    while found != -1:
        stop = found + len(alias)
        first = _run_of(starts, found)
        last = _run_of(starts, stop - 1)
        if not any(spaced[first:last]):
            return True
        if not chunk_only:
            head = runs[first][: found - starts[first]]
            tail = runs[last][stop - starts[last] :]
            if (head == "" or head in DOSE_FORM_PREFIXES) and (
                tail == "" or tail in FORMULATION_SUFFIXES
            ):
                return True
        found = joined.find(alias, found + 1)
    return False


def word_in_runs(word: str, runs: Sequence[str]) -> bool:
    """Whether a letter run of the text is ``word``, or ``word`` followed by
    a FORMULATION_SUFFIX ("Septran", "SeptranDS", "Butox250")."""
    return any(
        run == word or (run.startswith(word) and run[len(word) :] in FORMULATION_SUFFIXES)
        for run in runs
        if run.isalpha()
    )


def suffix_stem_in_runs(stem: str, runs: Sequence[str], spaced: Sequence[bool]) -> bool:
    """Whether a refused class's suffix stem (letters, ``suffix_stems``) ends
    a written word of a text read as ``runs`` and ``spaced`` (text_runs).
    Like a chunk alias it counts only inside one written word (no gap it
    crosses holds whitespace), and only where it ends its run or comes right
    before a FORMULATION_SUFFIX that ends the run ("Telavancin",
    "Telavancin500", "Dalba-vancin", "RamoplaninDS"). So "advancing" holds no
    "-vancin" and "planing" no "-planin"."""
    joined = "".join(runs)
    starts: list[int] = []
    position = 0
    for run in runs:
        starts.append(position)
        position += len(run)
    found = joined.find(stem)
    while found != -1:
        stop = found + len(stem)
        first = _run_of(starts, found)
        last = _run_of(starts, stop - 1)
        tail = runs[last][stop - starts[last] :]
        if not any(spaced[first:last]) and (tail == "" or tail in FORMULATION_SUFFIXES):
            return True
        found = joined.find(stem, found + 1)
    return False


def text_words(text: str | None) -> frozenset[str]:
    """The text's letter runs (text_runs)."""
    runs, _spaced = text_runs(text)
    return frozenset(run for run in runs if run.isalpha())


def recognized_substances(*texts: str | None) -> tuple[str, ...]:
    """The substances any of ``texts`` names (rule D: alias_in_runs,
    word_in_runs and suffix_stem_in_runs), in the reference's order. Every
    reader of free text reads it this way: the refusal scan, the product
    register, the ORM default, the alternatives and the drench test."""
    found: set[str] = set()
    for text in texts:
        runs, spaced = text_runs(text)
        flat = "".join(runs)
        if not flat:
            continue
        for item in SUBSTANCES:
            if (
                any(
                    alias in flat and alias_in_runs(alias, runs, spaced)
                    for alias in item.substring_aliases
                )
                or any(
                    alias in flat and alias_in_runs(alias, runs, spaced, chunk_only=True)
                    for alias in item.chunk_aliases
                )
                or any(word_in_runs(word, runs) for word in item.whole_words)
                or any(
                    stem in flat and suffix_stem_in_runs(stem, runs, spaced)
                    for stem in item.suffix_stems
                )
            ):
                found.add(item.code)
    return tuple(code for code in ALL_SUBSTANCES if code in found)


# The words that make a treatment a coccidiosis treatment (LITTER-CHECKS):
# a letter run holding "coccid" (coccidiosis, coccidia, anticoccidial,
# coccidiostat, the misspelt coccidosis) or the parasite's genus "eimeri",
# or the te glossary's stem in Telugu script (కాక్సిడియోసిస్, కాక్సిడియా).
# "Streptococcal" and "staphylococci" hold neither.
COCCIDIOSIS_STEMS: tuple[str, ...] = ("coccid", "eimeri")
COCCIDIOSIS_TELUGU_STEMS: tuple[str, ...] = ("కాక్సిడ",)


def coccidiosis_target(text: str | None) -> bool:
    """Whether ``text`` (a disease target or a free-text schedule name) names
    coccidiosis (COCCIDIOSIS_STEMS, COCCIDIOSIS_TELUGU_STEMS)."""
    if not text:
        return False
    if any(stem in text for stem in COCCIDIOSIS_TELUGU_STEMS):
        return True
    return any(stem in word for word in text_words(text) for stem in COCCIDIOSIS_STEMS)


def classes_of(substances: Iterable[str]) -> frozenset[str]:
    return frozenset(
        cls
        for code in substances
        if code in SUBSTANCE_BY_CODE
        for cls in SUBSTANCE_BY_CODE[code].classes
    )


def prohibited_in(substances: Iterable[str]) -> tuple[str, ...]:
    chosen = set(substances)
    return tuple(code for code in PROHIBITED_FOOD_ANIMAL_SUBSTANCES if code in chosen)


def ordered(substances: Iterable[str]) -> tuple[str, ...]:
    """``substances`` without repeats, in the reference's order."""
    chosen = set(substances)
    return tuple(code for code in ALL_SUBSTANCES if code in chosen)


# ---------------------------------------------------------------------------
# Free-text alternatives (the v1 day-4 text "Albendazole/Closantel oral +
# Ivermectin SC" names two drugs of which one was given)
# ---------------------------------------------------------------------------
_PARTS = re.compile(r"[+,;&]|\b(?:and|with|then)\b")
_SEGMENTS = re.compile(r"/|\bor\b")


@dataclass(frozen=True)
class AlternativesReading:
    """A product text read for alternatives: the substances named outside any
    alternatives group (given), and each group's members."""

    given: tuple[str, ...]
    groups: tuple[tuple[str, ...], ...]


def read_alternatives(text: str | None) -> AlternativesReading:
    """Split ``text`` into parts at '+', ',', ';', '&' and the words 'and',
    'with', 'then', and each part into segments at '/' and the word 'or'. A
    part whose segments name two or more different substance sets is one
    alternatives group (the union of its segments' substances); every other
    part's substances are given."""
    given: set[str] = set()
    groups: list[tuple[str, ...]] = []
    for part in _PARTS.split((text or "").lower()):
        segment_sets = {
            frozenset(found)
            for found in (recognized_substances(segment) for segment in _SEGMENTS.split(part))
            if found
        }
        if len(segment_sets) >= 2:
            group = ordered(code for found in segment_sets for code in found)
            if group not in groups:
                groups.append(group)
        else:
            given.update(code for found in segment_sets for code in found)
    return AlternativesReading(ordered(given), tuple(groups))


def alternative_groups(text: str | None) -> tuple[tuple[str, ...], ...]:
    """The alternatives groups ``text`` names (read_alternatives)."""
    return read_alternatives(text).groups


def resolve_alternatives(
    reading: AlternativesReading, chosen: Sequence[str] | None
) -> tuple[str, ...]:
    """The substances stored for a text with alternatives: those given outside
    the groups, plus the chosen members. Choosing every member of a group
    means "not known" and stores all of them. Raises ValueError when a group
    has no chosen member or a chosen substance is in no group."""
    if not reading.groups:
        if chosen:
            raise ValueError("alternatives_given applies only to a product text with alternatives")
        return reading.given
    picked = set(chosen or ())
    members = {code for group in reading.groups for code in group}
    if picked - members:
        raise ValueError("alternatives_given names a medicine that is not one of the alternatives")
    for group in reading.groups:
        if not picked & set(group):
            raise ValueError("Say which of the alternatives was given")
    return ordered((*reading.given, *picked))


# ---------------------------------------------------------------------------
# The programme rule: what a record filed under a programme must give
# (CAL-DEWORMING, LITTER-CHECKS)
# ---------------------------------------------------------------------------
# A deworming record gives a dewormer (any drench group); the anti-coccidial
# drench a coccidiostat. Any other record has no programme to give.
DEWORMING_PROGRAMME_CLASSES: tuple[str, ...] = ANTHELMINTIC_CLASSES
ANTI_COCCIDIAL_PROGRAMME_CLASSES: tuple[str, ...] = (COCCIDIOSTAT,)
# A part of free text made only of figures and these units names no medicine
# ("Oxytetracycline, 5 ml"): it is no source that might give the programme.
DOSE_UNIT_WORDS: tuple[str, ...] = ("ml", "mg", "mcg", "g", "kg", "iu", "cc")


def programme_classes(event_type: str, *, anti_coccidial: bool) -> tuple[str, ...]:
    """The classes a record must give one of: a DEWORMING record's drench
    groups; a TREATMENT filed under the anti-coccidial drench
    (``anti_coccidial``), the coccidiostats; any other record none (a
    vaccination's credit is its vaccines' programmes, services/medicines)."""
    if event_type == "DEWORMING":
        return DEWORMING_PROGRAMME_CLASSES
    if event_type == "TREATMENT" and anti_coccidial:
        return ANTI_COCCIDIAL_PROGRAMME_CLASSES
    return ()


def programme_givers(
    product_substances: Mapping[int, Sequence[str]], classes: Sequence[str]
) -> frozenset[int]:
    """The registered products (id -> ingredients) that may give a programme
    of ``classes``: those with an ingredient of the classes; only when none
    has one, those with no ingredient the reference knows (unknown, so they
    may be the drug)."""
    wanted = set(classes)
    givers = frozenset(
        product_id
        for product_id, substances in product_substances.items()
        if classes_of(substances) & wanted
    )
    if givers:
        return givers
    return frozenset(
        product_id for product_id, substances in product_substances.items() if not substances
    )


def _names_something(part: str) -> bool:
    """A part of free text names something: a letter run that is not a
    dose unit (DOSE_UNIT_WORDS), or a word in another script (a name in
    Telugu the reference cannot read)."""
    return any(word not in DOSE_UNIT_WORDS for word in text_words(part)) or any(
        char.isalpha() and not char.isascii() for char in part
    )


def text_part_substances(
    text: str | None, chosen: Sequence[str] | None
) -> tuple[tuple[str, ...], ...]:
    """Each part of ``text`` (read_alternatives' parts) as the substances it
    gives: a part naming alternatives gives its ``chosen`` members, or every
    member when ``chosen`` is None (not answered yet); any other part what it
    names (none: a name the reference cannot read). A part naming nothing
    (blank, or figures and units) is left out."""
    picked = set(chosen) if chosen is not None else None
    parts: list[tuple[str, ...]] = []
    for part in _PARTS.split((text or "").lower()):
        if part is None or not _names_something(part):
            continue
        segment_sets = {
            frozenset(found)
            for found in (recognized_substances(segment) for segment in _SEGMENTS.split(part))
            if found
        }
        members = ordered(code for found in segment_sets for code in found)
        if len(segment_sets) >= 2 and picked is not None:
            parts.append(ordered(code for code in members if code in picked))
        else:
            parts.append(members)
    return tuple(parts)


def no_source_gives(sources: Sequence[Sequence[str]], classes: Sequence[str]) -> bool:
    """Whether a record whose named sources (each the substances one product,
    archived name or part of free text gives) are ``sources`` cannot give a
    programme of ``classes``: there is at least one source, and none holds a
    substance of the classes or names a drug the reference cannot read."""
    if not sources:
        return False
    wanted = set(classes)
    return not any(not source or classes_of(source) & wanted for source in sources)


# ---------------------------------------------------------------------------
# The withdrawal rule (register CAL-BAKRID B)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Withdrawal:
    """A meat withdrawal of ``days`` on ``rule``'s basis; ``source_substance``
    the table entry that set it, ``source_product_id`` the product (an
    archived product's hold read through its name)."""

    days: int
    rule: WithdrawalRuleName
    source_substance: str | None = None
    source_product_id: int | None = None


def route_class(route: str | None) -> RouteClass | None:
    """ORAL; INJECTION for SC, IM and IV; TOPICAL. INTRANASAL and an unknown
    route have none."""
    return _ROUTE_CLASS_OF.get(route or "")


def table_days(substance: str, route: RouteClass | None) -> int | None:
    """The goat table's value for ``substance`` given by ``route``: its
    any-form entry, else its entry for that route class."""
    anyform = MEDICINE_MEAT_WITHDRAWAL_DAYS.get((substance, None))
    if anyform is not None:
        return anyform
    if route is None:
        return None
    return MEDICINE_MEAT_WITHDRAWAL_DAYS.get((substance, route))


def longest_table_days(substance: str) -> int | None:
    """The longest goat-table value ``substance`` has for any route."""
    values = [
        days for (code, _route), days in MEDICINE_MEAT_WITHDRAWAL_DAYS.items() if code == substance
    ]
    return max(values) if values else None


def floor_days(substance: str, route: RouteClass | None) -> int | None:
    """``substance``'s goat withdrawal floor (GOAT_WITHDRAWAL_FLOOR_DAYS)
    given by ``route``: its any-form floor, else its floor for that route
    class, else (another route, or the route unknown) its longest floor.
    None when it has none."""
    values = {
        floor_route: days
        for (code, floor_route), days in GOAT_WITHDRAWAL_FLOOR_DAYS.items()
        if code == substance
    }
    if not values:
        return None
    if None in values:
        return values[None]
    if route is not None and route in values:
        return values[route]
    return max(values.values())


def off_label_days(longest_label_days: int | None) -> int:
    """max(28, ceil(1.5 x the label's longest meat withdrawal for any species));
    28 when the label gives none. Integer ceiling: (3L + 1) // 2."""
    if not longest_label_days:
        return DEFAULT_MEAT_WITHDRAWAL_DAYS
    return max(DEFAULT_MEAT_WITHDRAWAL_DAYS, (3 * longest_label_days + 1) // 2)


def _best(candidates: Iterable[Withdrawal]) -> Withdrawal | None:
    best: Withdrawal | None = None
    for item in candidates:
        if best is None or (item.days, -_RULE_PRECEDENCE[item.rule]) > (
            best.days,
            -_RULE_PRECEDENCE[best.rule],
        ):
            best = item
    return best


def product_withdrawal(
    *,
    kind: str,
    route: str | None,
    substances: Sequence[str],
    label_goat_days: int | None,
    label_longest_days: int | None,
    product_id: int | None = None,
) -> Withdrawal | None:
    """A registered product's meat withdrawal (register CAL-BAKRID B, D).

    A MEDICINE: the longest of the label's goat value and each ingredient's
    goat-table value for the product's route class. An ingredient listed only
    for other routes sets a floor of its longest value. Only when the label
    states no goat value AND some ingredient (or the product, with none) has
    no table value for this route is the off-label term added:
    max(28, ceil(1.5 x the label's longest value for any species)), 28 when
    the label gives none. Closantel's table value is never multiplied.
    medicine-fu-01: an ingredient's goat withdrawal floor
    (GOAT_WITHDRAWAL_FLOOR_DAYS, floor_days) is one more TABLE candidate; it
    never makes the ingredient tabled, so it only ever raises the hold. A
    VACCINE: its goat value above 0; with none and another species' value
    above 0, the off-label term; otherwise none (a clostridial nil holds
    nothing). A hold of 0 days is none.
    """
    if kind == "VACCINE":
        if label_goat_days is not None:
            if label_goat_days <= 0:
                return None
            return Withdrawal(label_goat_days, "LABEL", None, product_id)
        if label_longest_days:
            return Withdrawal(off_label_days(label_longest_days), "OFF_LABEL", None, product_id)
        return None
    cls = route_class(route)
    candidates: list[Withdrawal] = []
    if label_goat_days is not None:
        candidates.append(Withdrawal(label_goat_days, "LABEL", None, product_id))
    untabled = not substances
    for code in substances:
        days = table_days(code, cls)
        if days is None:
            untabled = True
            days = longest_table_days(code)
        if days is not None:
            candidates.append(Withdrawal(days, "TABLE", code, product_id))
        floor = floor_days(code, cls)
        if floor is not None:
            candidates.append(Withdrawal(floor, "TABLE", code, product_id))
    if label_goat_days is None and untabled:
        if label_longest_days:
            candidates.append(
                Withdrawal(off_label_days(label_longest_days), "OFF_LABEL", None, product_id)
            )
        else:
            candidates.append(Withdrawal(DEFAULT_MEAT_WITHDRAWAL_DAYS, "DEFAULT", None, product_id))
    best = _best(candidates)
    return best if best is not None and best.days > 0 else None


def unregistered_withdrawal(substances: Sequence[str], route: str | None) -> Withdrawal:
    """A typed product name that is not on the farm's list (OWNER SIGN-OFF):
    at least UNREGISTERED_MIN_WITHDRAWAL_DAYS, raised by the longest table
    value of the substances it names for the record's route class (a
    substance listed only for other routes, or any route when the route is
    unknown, by its longest value), and (medicine-fu-01) by each one's goat
    withdrawal floor (floor_days): typed imidocarb holds 320 days, typed
    gentamicin 548."""
    cls = route_class(route)
    candidates = [Withdrawal(UNREGISTERED_MIN_WITHDRAWAL_DAYS, "UNREGISTERED")]
    for code in substances:
        days = table_days(code, cls) if cls is not None else None
        if days is None:
            days = longest_table_days(code)
        if days is not None:
            candidates.append(Withdrawal(days, "UNREGISTERED", code))
        floor = floor_days(code, cls)
        if floor is not None:
            candidates.append(Withdrawal(floor, "UNREGISTERED", code))
    return _best(candidates) or candidates[0]


def unnamed_withdrawal(event_type: str, *, no_medicine_given: bool) -> Withdrawal | None:
    """A dosing record that names no product and no recognised drug: 28 days,
    unless it is a treatment that gave no medicine."""
    if event_type not in DOSING_EVENT_TYPES:
        return None
    if no_medicine_given and event_type == "TREATMENT":
        return None
    return Withdrawal(DEFAULT_MEAT_WITHDRAWAL_DAYS, "UNNAMED")


# The longest coccidiostat value (toltrazuril's 116): a coccidiosis treatment
# that names no coccidiostat may have been toltrazuril.
ANTI_COCCIDIAL_UNKNOWN_HOLD_DAYS = max(
    days for (code, _route), days in MEDICINE_MEAT_WITHDRAWAL_DAYS.items() if code in COCCIDIOSTATS
)
_LONGEST_COCCIDIOSTAT = max(COCCIDIOSTATS, key=lambda code: longest_table_days(code) or 0)


def anti_coccidial_floor(rule: WithdrawalRuleName) -> Withdrawal:
    """The hold of a coccidiosis treatment naming no coccidiostat."""
    return Withdrawal(ANTI_COCCIDIAL_UNKNOWN_HOLD_DAYS, rule, _LONGEST_COCCIDIOSTAT)


def needs_manure_heap(substances: Sequence[str], *, anti_coccidial_unknown: bool) -> bool:
    """Toltrazuril given, or a coccidiosis treatment that named no
    coccidiostat (it may have been toltrazuril)."""
    return "toltrazuril" in substances or anti_coccidial_unknown


def combined_withdrawal(parts: Iterable[Withdrawal | None]) -> Withdrawal | None:
    """The longest of a row's parts (its given products, its free text, the
    floors); on a tie the basis goes LABEL > TABLE > OFF_LABEL > DEFAULT."""
    return _best(part for part in parts if part is not None)


def record_withdrawal(
    parts: Iterable[Withdrawal | None], last_dose: date
) -> tuple[Withdrawal | None, date | None]:
    """The row's hold and its date: the last dose day + W."""
    best = combined_withdrawal(parts)
    if best is None:
        return None, None
    return best, last_dose + timedelta(days=best.days)


def default_course_days(substances: Iterable[str]) -> int:
    """A course's standard length (amprolium 5 days), else 1."""
    return max((STANDARD_COURSE_DAYS.get(code, 1) for code in substances), default=1)


def last_dose_day(record_date: date, dosed_on: date | None, course_days: int | None) -> date:
    """coalesce(dosed_on, date) + course_days - 1: the hold and the manure
    date count from it, and each goat's cautions judge every dose day up to
    it, never a course's first day alone (course_dose_days: the salicylanilide
    spacing, the closantel count, albendazole's age, levamisole's gestation
    and the same-day organophosphate check). The Bakrid lot's caution is
    judged from the first dose day, as the lot clause removes a male."""
    return (dosed_on or record_date) + timedelta(days=max(course_days or 1, 1) - 1)


def manure_heap_until(last_dose: date) -> date:
    return last_dose + timedelta(days=TOLTRAZURIL_MANURE_SEPARATE_DAYS)


# ---------------------------------------------------------------------------
# A product's strength, as its label states it
# ---------------------------------------------------------------------------
# The strength box takes mg of the ingredient in 1 ml, and a dose line's ml is
# the goat's mg divided by it. A label states a liquid's strength as a
# percentage ("Levamisole HCl 3% w/v") or per volume ("Each ml contains
# closantel 50 mg", "Albendazole 125 mg/5 ml"). 1% w/v is 1 g in 100 ml, so
# 10 mg in each ml: unit arithmetic, no clinical value. A percentage typed into
# the box as it stands would show ten times the dose, so a typed strength must
# agree with a figure the product's composition line states for that
# ingredient, or its name when the composition states none, whenever one is
# stated (strength_contradiction).
PERCENT_W_V_MG_PER_ML = Decimal("10")
# The mass and volume units a figure is written in, each in mg and ml. In each
# alternation a longer unit comes before the shorter one it begins with.
# (Round-5 audit, the round-4 class: the words spelled out, "milligrams",
# "grams", "millilitres", are read too.)
_MASS_MG: Mapping[str, Decimal] = {
    "micrograms": Decimal("0.001"),
    "microgram": Decimal("0.001"),
    "mcg": Decimal("0.001"),
    "µg": Decimal("0.001"),
    "μg": Decimal("0.001"),
    "ug": Decimal("0.001"),
    "milligrams": Decimal("1"),
    "milligram": Decimal("1"),
    "mg": Decimal("1"),
    "grams": Decimal("1000"),
    "gram": Decimal("1000"),
    "gms": Decimal("1000"),
    "gm": Decimal("1000"),
    "g": Decimal("1000"),
}
_VOLUME_ML: Mapping[str, Decimal] = {
    "millilitres": Decimal("1"),
    "millilitre": Decimal("1"),
    "milliliters": Decimal("1"),
    "milliliter": Decimal("1"),
    "ml": Decimal("1"),
    "cc": Decimal("1"),
    "ltr": Decimal("1000"),
    "litres": Decimal("1000"),
    "litre": Decimal("1000"),
    "liters": Decimal("1000"),
    "liter": Decimal("1000"),
    "l": Decimal("1000"),
}
# A written figure: at most 6 digits each side of the point (thousands may be
# written "1,000"), so every reading fits a Decimal's precision. A figure
# never starts inside another: after a digit, a digit and a point or comma
# ("2,5%" is not read as 5%, "2.5%" never as 5%), or a lone point (".3%" may
# be a decimal); after a row of dot leaders it does ("IP.....3% w/v", the
# round-5 audit).
_FIGURE = r"(?:\d{1,3}(?:,\d{3}){1,2}|\d{1,6})(?:\.\d{1,6})?"
_STARTS = r"(?<!\d)(?<!\d[.,])(?<![^.]\.)(?<!^\.)"
_MASS = "|".join(_MASS_MG)
_VOLUME = "|".join(_VOLUME_ML)
_STRENGTH_FIGURE = re.compile(
    # A mass per volume: "50 mg/ml", "2.5 g/100 ml", "125 mg in 5 ml",
    # "30 mg in each ml", "30 g per litre", with an abbreviation's full
    # stop ("30 mg./ml", "30 mg. per ml.").
    rf"{_STARTS}(?P<mpv>{_FIGURE})\s*(?P<mpv_mass>{_MASS})\.?\s*"
    rf"(?:/|\bper\b|\bin\b)(?:\s*each\b)?"
    # An injection's vehicle between them: "30 mg in water for injection
    # (IP, q.s. to) 1 ml".
    rf"(?:\s*water\s+for\s+injections?(?:\s+(?:i\.?\s*p|b\.?\s*p|u\.?\s*s\.?\s*p)\.?)?"
    rf"(?:\s+q\.?\s*s\.?)?(?:\s+to)?)?\s*"
    rf"(?P<mpv_volume>{_FIGURE})?\s*(?P<mpv_unit>{_VOLUME})\.?(?![a-z])"
    # A percentage of any kind: "3% w/v", "2.5%", "20% w/w", and the word
    # written out: "3 percent w/v", "3 per cent".
    rf"|{_STARTS}(?P<pct>{_FIGURE})\s*(?:%|percent(?![a-z])|per\s*cent(?![a-z]))"
    rf"(?:\s*(?P<pct_kind>[mvw]\s*/\s*[vw])(?![a-z]))?"
    # A per-volume heading for the masses after it: "Each 5 ml contains".
    rf"|(?<![a-z])(?:each|every|per)\s+(?P<ctx_volume>{_FIGURE})?\s*"
    rf"(?P<ctx_unit>{_VOLUME})(?![a-z])"
    # A mass, read only under such a heading; never a dose per body weight
    # ("10 mg/kg", "10 mg per kg") or a mass per gram.
    rf"|{_STARTS}(?P<mass>{_FIGURE})\s*(?P<mass_unit>{_MASS})(?![a-z/])(?!\s*(?:/|per\b))"
)
# Words that name an excipient, not an active ingredient, on a label line
# ("Methyl paraben 0.15% w/v", "Benzyl alcohol 1% w/v", "Sorbitol solution
# 70%"), read inside a written word ("methylparaben"). A figure after one is
# the excipient's, never the drug's: levamisole 1.5% with methyl paraben
# 0.15% must not let a 1.5 typed for "1.5%" pass as the paraben's figure. An
# owner review item, like the aliases.
EXCIPIENT_STEMS: tuple[str, ...] = (
    "paraben",
    "hydroxybenzoat",
    "benzoat",
    "benzyl",
    "alcohol",
    "ethanol",
    "sorbitol",
    "glycer",
    "propylene",
    "glycol",
    "sucrose",
    "sugar",
    "water",
    "preservativ",
    "colour",
    "color",
    "flavour",
    "flavor",
    "polysorbat",
    "povidon",
    "cellulos",
    "xanthan",
    "citric",
    "edta",
    "edetat",
    "bronopol",
    "chlorocresol",
    "phenol",
    "sulphit",
    "sulfit",
    "sorbat",
    "methicon",
    "excipient",
    "vehicle",
    "solvent",
)
# The parts of a label line, each read for the ingredient it names: split at
# '+', ',', ';', '&', ':', brackets, a full stop, the words 'and', 'with' and
# 'then' (never at a comma or point inside a figure: "1,000 mg", "2.5%"), and
# before each word naming an excipient.
_STRENGTH_PARTS = re.compile(
    r"[+;&:()\[\]]|,(?!\d)|\.(?!\d)|\b(?:and|with|then)\b"
    r"|(?<![a-z])(?=[a-z]*(?:" + "|".join(EXCIPIENT_STEMS) + r"))"
)
_THOUSANDTH = Decimal("0.001")
_HUNDREDTH = Decimal("0.01")


@dataclass(frozen=True)
class StatedStrength:
    """A strength a product's name or composition states for an ingredient:
    as written ("3% w/v", "125 mg/5 ml") and in mg per ml."""

    written: str
    mg_per_ml: Decimal


def format_strength(value: Decimal) -> str:
    """A strength in mg per ml as the refusal writes it: to 0.001, without
    trailing zeros ("30", "33.333", "0.8")."""
    return f"{value.quantize(_THOUSANDTH, rounding=ROUND_HALF_UP).normalize():f}"


def _number(figure: str) -> Decimal:
    return Decimal(figure.replace(",", ""))


def _per_ml(figure: str, mass: str, volume: str | None, unit: str) -> Decimal | None:
    millilitres = _number(volume or "1") * _VOLUME_ML[unit]
    if millilitres == 0:
        return None
    return _number(figure) * _MASS_MG[mass] / millilitres


def _per_volume_written(figure: str, mass: str, volume: str | None, unit: str) -> str:
    return f"{figure} {mass}/{volume} {unit}" if volume else f"{figure} {mass}/{unit}"


def strength_figures(text: str | None) -> tuple[tuple[int, StatedStrength], ...]:
    """Every strength figure ``text`` writes, with where it starts in the
    lower-cased text: a percentage of any kind (10 mg per ml for each 1%), a
    mass per volume, and a mass after a per-volume heading ("Each 5 ml
    contains albendazole 125 mg" is 25 mg per ml). A dose per body weight
    ("10 mg/kg"), a mass per gram and a mass with no volume (a "600 mg"
    bolus) state no strength in mg per ml; nor does a figure of 0."""
    lowered = (text or "").lower()
    figures: list[tuple[int, StatedStrength]] = []
    heading: tuple[str | None, str] | None = None
    for match in _STRENGTH_FIGURE.finditer(lowered):
        value: Decimal | None
        if match.group("mpv") is not None:
            figure, mass = match.group("mpv"), match.group("mpv_mass")
            volume, unit = match.group("mpv_volume"), match.group("mpv_unit")
            value = _per_ml(figure, mass, volume, unit)
            written = _per_volume_written(figure, mass, volume, unit)
        elif match.group("pct") is not None:
            figure = match.group("pct")
            kind = re.sub(r"\s+", "", match.group("pct_kind") or "")
            value = _number(figure) * PERCENT_W_V_MG_PER_ML
            written = f"{figure}% {kind}" if kind else f"{figure}%"
        elif match.group("ctx_unit") is not None:
            heading = (match.group("ctx_volume"), match.group("ctx_unit"))
            continue
        else:
            if heading is None:
                continue
            figure, mass = match.group("mass"), match.group("mass_unit")
            value = _per_ml(figure, mass, *heading)
            written = _per_volume_written(figure, mass, *heading)
        if value is not None and value > 0:
            figures.append((match.start(), StatedStrength(written, value)))
    return tuple(figures)


def _names_excipient(part: str) -> bool:
    return any(stem in word for word in text_words(part) for stem in EXCIPIENT_STEMS)


# Words of a label line that name no ingredient: units, pharmacopoeia marks,
# the salt, base or form of the active, and connectors. A part of the line
# made only of these (and words of up to three letters) and figures
# continues the ingredient named before it ("Levamisole HCl B.P. Vet, 3%
# w/v"); a part with any other word of four or more letters names an
# ingredient the reference does not know ("Cobalt sulphate 0.38% w/v"),
# whose figures are never the drug's (round-5 audit, the round-4 class: a
# co-ingredient's figure must not pass as the drug's strength). An owner
# review item, like the aliases and the excipient stems.
LABEL_FILLER_WORDS: tuple[str, ...] = (
    # Units and strength words.
    "gram",
    "grams",
    "milligram",
    "milligrams",
    "microgram",
    "micrograms",
    "millilitre",
    "millilitres",
    "milliliter",
    "milliliters",
    "litre",
    "litres",
    "liter",
    "liters",
    "percent",
    "cent",
    "strength",
    # Pharmacopoeia and grade marks.
    "pure",
    "purified",
    "micronised",
    "micronized",
    # The salt, base or hydrate the active is written as.
    "hydrochloride",
    "sodium",
    "potassium",
    "calcium",
    "dihydrate",
    "monohydrate",
    "trihydrate",
    "hydrate",
    "anhydrous",
    "base",
    "salt",
    "phosphate",
    "sulphate",
    "sulfate",
    "citrate",
    "tartrate",
    "mesylate",
    "maleate",
    "acetate",
    # Connectors.
    "each",
    "every",
    "contains",
    "contain",
    "containing",
    "composition",
    "equivalent",
    "equiv",
    "approx",
    "approximately",
    "than",
    "less",
    "more",
    "not",
    "from",
    "into",
    "only",
    # The product's form.
    "solution",
    "suspension",
    "oral",
    "drench",
    "liquid",
    "injection",
    "injectable",
    "syrup",
    "concentrate",
    "emulsion",
    "pour",
    "sterile",
    "aqueous",
    "veterinary",
    "use",
)


def _figure_of_the_next_excipient(
    lowered: str, separator: re.Match[str] | None, rest: Sequence[re.Match[str] | None]
) -> bool:
    """Whether a part's figures belong to the excipient named right after them
    in the same words ("with 0.5% w/v benzyl alcohol"): the part ends where
    the line splits before an excipient's word (no mark between them) and
    that next part names the excipient and no ingredient."""
    if separator is None or separator.end() != separator.start():
        return False
    following = rest[0] if rest else None
    end = following.start() if following is not None else len(lowered)
    nxt = lowered[separator.end() : end]
    return _names_excipient(nxt) and not recognized_substances(nxt)


def _names_unknown_ingredient(part: str) -> bool:
    """A part of a label line naming something the reference does not know:
    a word of four or more letters that is no LABEL_FILLER_WORDS."""
    return any(len(word) >= 4 and word not in LABEL_FILLER_WORDS for word in text_words(part))


def _part_owners(lowered: str) -> tuple[tuple[int, frozenset[str] | None], ...]:
    """Each part of a label line (_STRENGTH_PARTS) as where it starts and whose
    figures it holds: the ingredients it names; an excipient's (none) when it
    names an excipient and no ingredient; nobody's (none) when it names an
    ingredient the reference does not know after a part that named one
    (_names_unknown_ingredient: "Albendazole 2.5% w/v, Cobalt sulphate 0.38%
    w/v"); otherwise those of the part before it ("Levamisole HCl, 3% w/v"),
    or None when no part before it named anything (a line opening on its
    figures, or a brand the reference cannot read: "Fenzol 2.5%")."""
    owners: list[tuple[int, frozenset[str] | None]] = []
    carried: frozenset[str] | None = None
    start = 0
    separators = [*_STRENGTH_PARTS.finditer(lowered), None]
    for index, separator in enumerate(separators):
        end = separator.start() if separator is not None else len(lowered)
        part = lowered[start:end]
        named = frozenset(recognized_substances(part))
        if named:
            carried = named
        elif (
            _names_excipient(part)
            or (carried is not None and _names_unknown_ingredient(part))
            or _figure_of_the_next_excipient(lowered, separator, separators[index + 1 :])
        ):
            carried = frozenset()
        owners.append((start, carried))
        if separator is not None:
            start = separator.end()
    return tuple(owners)


def stated_strengths(
    texts: Iterable[str | None], substance: str, ingredients: Sequence[str]
) -> tuple[StatedStrength, ...]:
    """The strengths the first of ``texts`` (a product's composition line,
    then its name) to state one for ``substance``, one of the product's
    ticked ``ingredients``, states: the label's line wins, and the name counts
    only when the composition states none, so a name typed with another
    figure never widens what a strength may be. In a text, the figures in
    each part that names the ingredient, or that names nothing and follows a
    part naming it (_part_owners); when it is the only ingredient, also the
    figures before any part names something. Never an excipient's figure.
    Salt and base figures both count ("Levamisole HCl 3% w/v eq. to
    levamisole base 2.5% w/v"); one figure per strength (strength_contradiction
    takes only the highest for a drug dosed never above the dose shown)."""
    sole = set(ingredients) == {substance}
    for text in texts:
        lowered = (text or "").lower()
        figures = strength_figures(lowered)
        if not figures:
            continue
        owners = _part_owners(lowered)
        starts = [start for start, _owner in owners]
        kept: dict[str, StatedStrength] = {}
        for at, item in figures:
            _start, owner = owners[bisect_right(starts, at) - 1]
            if (owner is None and sole) or (owner is not None and substance in owner):
                kept.setdefault(format_strength(item.mg_per_ml), item)
        if kept:
            return tuple(kept.values())
    return ()


def strength_agrees(strength: Decimal, stated: Decimal) -> bool:
    """Whether a strength (stored to 0.001 mg per ml) is a stated figure, or
    that figure rounded to 0.01 ("100 mg/3 ml" is 33.333, typed 33.33)."""
    entered = strength.quantize(_THOUSANDTH, rounding=ROUND_HALF_UP)
    return entered in (
        stated.quantize(_THOUSANDTH, rounding=ROUND_HALF_UP),
        stated.quantize(_HUNDREDTH, rounding=ROUND_HALF_UP),
    )


def strength_contradiction(
    texts: Iterable[str | None],
    substance: str,
    ingredients: Sequence[str],
    strength: Decimal,
) -> tuple[StatedStrength, ...]:
    """The figures a product's composition (or, when it states none, its
    name: ``texts``, in that order) states for ``substance`` when none of them
    agrees with ``strength`` (mg per ml); () when one agrees or none is
    stated. The product register refuses a typed strength they contradict,
    and a dose line never works an ml out from one
    (services/medicines.dose_lines)."""
    stated = stated_strengths(texts, substance, ingredients)
    if substance in NEVER_ABOVE_SUBSTANCES and len(stated) > 1:
        # Round-5 audit (per-weight doses and their caps): levamisole and
        # the salicylanilides are dosed never above the dose shown, and a
        # label's salt and base figures cannot both be the strength the
        # goat's mg/kg is measured by. Only the highest makes the ml shown
        # never more than either reading gives (a base figure taken for
        # levamisole hydrochloride's would give about a fifth more).
        stated = (max(stated, key=lambda item: item.mg_per_ml),)
    if any(strength_agrees(strength, item.mg_per_ml) for item in stated):
        return ()
    return stated


# A solid or semi-solid dose form: its label states mg per bolus, tablet or
# capsule, or a powder's, granules' or paste's mg per gram, never mg per ml,
# so a strength typed for it is in another unit and a dose line in ml would
# be meaningless (round-5 repair, the round-4 class: a strength in the wrong
# unit). The words are read as whole words of the name or the composition
# line ("Albendazole 600 mg bolus", "Tab. Levamisole"); "w/w" and a mass per
# gram ("200 mg/g") also mark one. An owner review item, like the aliases.
SOLID_FORM_WORDS: tuple[str, ...] = (
    "bolus",
    "boluses",
    "tablet",
    "tablets",
    "tab",
    "tabs",
    "caplet",
    "caplets",
    "capsule",
    "capsules",
    "powder",
    "powders",
    "granule",
    "granules",
    "sachet",
    "sachets",
    "premix",
    "paste",
    "pastes",
    "lick",
    "pellet",
    "pellets",
)
_GRAM = r"(?:g|gm|gram|grams)(?![a-z])"
_PER_GRAM = re.compile(
    # "22% w/w"
    r"%\s*w\s*/\s*w(?![a-z])"
    # "200 mg/g", "2.5 g per 100 g", "500 mg in each gram"
    rf"|(?:{_MASS})\s*(?:/|\bper\b|\bin\b)\s*(?:each\s+)?(?:{_FIGURE}\s*)?{_GRAM}"
    # "Each gram contains", "per 100 g:"
    rf"|(?<![a-z])(?:each|every|per)\s+(?:{_FIGURE}\s*)?{_GRAM}"
)


def solid_dose_form(*texts: str | None) -> bool:
    """Whether a product's name or composition line says it is a solid or
    semi-solid dose form (SOLID_FORM_WORDS as a whole word, a w/w
    percentage or a mass per gram): its strength is never mg per ml."""
    for text in texts:
        lowered = (text or "").lower()
        if text_words(lowered) & set(SOLID_FORM_WORDS) or _PER_GRAM.search(lowered):
            return True
    return False


# ---------------------------------------------------------------------------
# Doses
# ---------------------------------------------------------------------------
DoseRounding = Literal["UP", "DOWN", "NEAREST"]
_TENTH = Decimal("0.1")


@dataclass(frozen=True)
class GoatDose:
    """One drug's dose for one goat. ``band_kg`` is the band's top weight when
    dosed by band; ``ml`` None when the product carries no strength."""

    substance: str
    mg_per_kg: Decimal
    basis_kg: Decimal
    band_kg: Decimal | None
    mg: Decimal
    ml: Decimal | None
    rounding: DoseRounding


def dose_rate(substance: str) -> Decimal | None:
    return GOAT_DRENCH_DOSE_MG_PER_KG.get(substance) or COCCIDIOSTAT_DOSE_MG_PER_KG.get(substance)


def gives_drench(event_type: str, substances: Iterable[str]) -> bool:
    """A record that counts as a drench for the drench-vaccine spacing
    (H08-GAP): every DEWORMING record, and a record of a type that stores
    substances giving a macrocyclic lactone (an ivermectin injection for
    mange, a doramectin pour-on). health_rounds.drench_record_clause is its
    SQL twin over the stored substances."""
    if event_type == "DEWORMING":
        return True
    return event_type in SUBSTANCE_EVENT_TYPES and bool(set(substances) & set(MACROCYCLIC_LACTONES))


def goat_dose(
    substance: str,
    mg_per_ml: Decimal | None,
    weight_kg: Decimal,
    *,
    own_weight_for_all: bool = False,
) -> GoatDose | None:
    """A by-mouth dose of ``substance`` for a goat of ``weight_kg``.

    Fenbendazole and ivermectin go by 5-kg bands at the band's top weight,
    ml rounded up; levamisole and the salicylanilides by the goat's own
    weight, ml rounded down (never above); every other drug by own weight to
    the nearest 0.1 ml. A kid under 2 months (``own_weight_for_all``) gets
    every drug by its own weight: ml rounded up for fenbendazole and
    ivermectin, down for levamisole and the salicylanilides.
    """
    rate = dose_rate(substance)
    if rate is None or weight_kg <= 0:
        return None
    band: Decimal | None = None
    basis = weight_kg
    if substance in DRENCH_BAND_SUBSTANCES:
        rounding: DoseRounding = "UP"
        if not own_weight_for_all:
            band = (weight_kg / DRENCH_WEIGHT_BAND_KG).to_integral_value(rounding=ROUND_CEILING) * (
                DRENCH_WEIGHT_BAND_KG
            )
            basis = band
    elif substance in NEVER_ABOVE_SUBSTANCES:
        rounding = "DOWN"
    else:
        rounding = "NEAREST"
    mg = rate * basis
    ml: Decimal | None = None
    if mg_per_ml is not None and mg_per_ml > 0:
        raw = mg / mg_per_ml
        ml = raw.quantize(
            _TENTH,
            rounding={"UP": ROUND_CEILING, "DOWN": ROUND_FLOOR, "NEAREST": ROUND_HALF_UP}[rounding],
        )
    return GoatDose(substance, rate, weight_kg, band, mg, ml, rounding)


def dose_weight_ok(
    substance: str,
    weight_date: date | None,
    dose_day: date,
    in_quarantine_since: date | None,
) -> bool:
    """Whether a weight dated ``weight_date`` may set ``substance``'s dose on
    ``dose_day``: levamisole and the salicylanilides need a weight from the
    dose day, or, for a goat in quarantine, from on or after its purchase
    date (Q14's weighed arrival weight); every other drug takes the latest
    weight on or before the dose day."""
    if weight_date is None or weight_date > dose_day:
        return False
    if substance not in SAME_DAY_WEIGHT_SUBSTANCES:
        return True
    if weight_date == dose_day:
        return True
    return in_quarantine_since is not None and weight_date >= in_quarantine_since


def needs_dilution(substance: str, age_months: int | None) -> bool:
    """Levamisole for a goat under 6 months is diluted so the dose can be
    measured with a graduated syringe."""
    return substance == "levamisole" and age_months is not None and age_months < KID_MAX_AGE_MONTHS


# ---------------------------------------------------------------------------
# Spacing, limits and pairs
# ---------------------------------------------------------------------------
def dose_span_gap(a: tuple[date, date], b: tuple[date, date]) -> int:
    """Days between two dose spans (first to last dose day), 0 when they meet
    or overlap."""
    return max(0, (b[0] - a[1]).days, (a[0] - b[1]).days)


def salicylanilide_conflicts(
    span: tuple[date, date], others: Iterable[tuple[date, date]]
) -> list[tuple[date, date]]:
    """The other salicylanilide dose spans less than 21 days from ``span``,
    in either order."""
    return [
        other for other in others if dose_span_gap(span, other) < SALICYLANILIDE_REPEAT_MIN_DAYS
    ]


def closantel_window_exceeded(dose_day: date, other_days: Iterable[date]) -> int | None:
    """The most closantel doses (distinct days) inside any 365-day window
    holding ``dose_day``, when it is more than 3; else None."""
    days = sorted({*other_days, dose_day})
    span = CLOSANTEL_DOSE_WINDOW_DAYS - 1
    most = 0
    for start in days:
        if not start <= dose_day <= start + timedelta(days=span):
            continue
        count = sum(1 for day in days if start <= day <= start + timedelta(days=span))
        most = max(most, count)
    return most if most > CLOSANTEL_MAX_DOSES_PER_GOAT_PER_YEAR else None


def course_dose_days(first: date, last: date) -> tuple[date, ...]:
    """Every dose day of a dose span, first to last: a course recorded once
    with 'Days given' is a dose on each of its days (I5), and every medicine
    of the record counts as given on each of them."""
    return tuple(first + timedelta(days=n) for n in range(max((last - first).days, 0) + 1))


def closantel_course_exceeded(dose_days: Iterable[date], other_days: Iterable[date]) -> int | None:
    """closantel_window_exceeded for a course: the most closantel doses
    (distinct days) inside any 365-day window holding one of the course's
    dose days, the course's own other days counted as doses, when it is more
    than 3; else None."""
    own = sorted(set(dose_days))
    every = {*other_days, *own}
    counts = [count for day in own if (count := closantel_window_exceeded(day, every)) is not None]
    return max(counts) if counts else None


def salicylanilide_course_repeats(substances: Iterable[str], first: date, last: date) -> bool:
    """A row giving a salicylanilide on more than one day of its course: its
    own doses, a day apart, are less than 21 days apart (Q18)."""
    return bool(set(substances) & set(SALICYLANILIDES)) and last > first


# ---------------------------------------------------------------------------
# One drug, one dose: a goat's doses are counted per source (round-5 repair)
# ---------------------------------------------------------------------------
# A goat's row is the doses its sources give: each registered product she
# was given, or (no product picked) each part of the free text
# (text_part_substances), is one dose of every drug it holds. Two sources
# holding one drug are that drug twice, never one dose of it: the dose
# lines show it once, and the cautions count both doses.
def drug_of(substance: str) -> str:
    """The drug a substance's dose is (SAME_DRUG_GROUPS): its group's first
    member (tetramisole is levamisole), or the substance itself."""
    return _DRUG_OF.get(substance, substance)


def drug_doses(sources: Iterable[Iterable[str]]) -> dict[str, int]:
    """How many doses of each drug (drug_of) a goat's row gives: one for
    each source holding it, and one for each member of a SAME_DRUG_GROUPS
    group a single source holds (levamisole with tetramisole in one product
    is levamisole twice)."""
    counts: dict[str, int] = {}
    for source in sources:
        for code in set(source):
            drug = drug_of(code)
            counts[drug] = counts.get(drug, 0) + 1
    return counts


def doubled_drugs(sources: Iterable[Iterable[str]]) -> tuple[str, ...]:
    """The drugs (drug_of) a goat's row gives more than once (drug_doses),
    in the reference's order."""
    return ordered(drug for drug, count in drug_doses(sources).items() if count > 1)


def salicylanilide_doses(sources: Iterable[Iterable[str]]) -> int:
    """How many salicylanilide doses a goat's row gives: each source's
    salicylanilides, summed. Two or more are given less than 21 days apart
    (Q18), whether they are two different ones or one from two products."""
    return sum(len(set(source) & set(SALICYLANILIDES)) for source in sources)


def routine_pair_for(
    *,
    under_two_months: bool,
    bucket: str | None,
    sex: str | None,
    weaning_check_pending: bool,
    in_bakrid_lot: bool,
    bakrid_days_away: int | None,
) -> RoutinePair | None:
    """The routine drench pair for one goat on the dose day (CAL-DEWORMING,
    LITTER-CHECKS); the first match wins:

    1. a kid under 2 months: fenbendazole + levamisole, each by its own weight;
    2. a kid whose litter's weaning parasite check is pending: the same;
    3. a goat in MALE_KIDS, or a male in RECOVERY: the same;
    4. a male of the Bakrid lot with Bakrid within 56 days: the same;
    5. a goat in QUARANTINE: none (its protocol's drench);
    6. every other goat: fenbendazole + closantel.
    """
    if under_two_months or weaning_check_pending:
        return "SALE_STOCK_OR_KID"
    if bucket == "MALE_KIDS" or (bucket == "RECOVERY" and sex == "M"):
        return "SALE_STOCK_OR_KID"
    if (
        in_bakrid_lot
        and bakrid_days_away is not None
        and 0 <= bakrid_days_away <= ROUTINE_PAIR_SALE_WITHIN_DAYS
    ):
        return "SALE_STOCK_OR_KID"
    if bucket == "QUARANTINE":
        return None
    return "OTHER"


def single_drench_group(event_type: str, substances: Sequence[str]) -> bool:
    """A DEWORMING record giving one drench group only (CAL-DEWORMING: two
    unrelated groups, never fenbendazole alone), except a fluke treatment of
    triclabendazole or oxyclozanide alone."""
    if event_type != "DEWORMING":
        return False
    anthelmintics = [code for code in substances if classes_of([code]) & set(ANTHELMINTIC_CLASSES)]
    if not anthelmintics:
        return False
    if set(anthelmintics) <= set(FLUKICIDE_ONLY_SUBSTANCES) and len(anthelmintics) == 1:
        return False
    return len(classes_of(anthelmintics) & set(ANTHELMINTIC_CLASSES)) == 1


def json_array_literal(values: Sequence[str]) -> str:
    """The JSONB array literal of ``values`` for a CHECK (no quoting needed:
    every code is [a-z_A-Z0-9]+, herd-round-deferrals-and-spacing's
    FAMACHA_4_5 included)."""
    for value in values:
        if not re.fullmatch(r"[A-Za-z0-9_]+", value):
            raise ValueError(f"not a vocabulary code: {value!r}")
    return "[" + ", ".join(f'"{value}"' for value in values) + "]"


# ---------------------------------------------------------------------------
# Prescriptions and the reserve rule (medicine-fu-01, pa-22 parts 2-4)
# ---------------------------------------------------------------------------
# A row that gives a paperwork substance stores how its prescription stands:
# PRESCRIBED (the vet's name and the prescription's reference, with a
# justification for a reserve antibiotic), MISSING (already given without
# that paperwork: saved with its hold, and the vet gets a review duty) or
# SELLER (a seller's dose recorded from the arrival card).
PrescriptionState = Literal["PRESCRIBED", "MISSING", "SELLER"]
PRESCRIPTION_STATES: tuple[PrescriptionState, ...] = ("PRESCRIBED", "MISSING", "SELLER")
# A reserve antibiotic's justification: a lab culture result (with the lab and
# its report reference) or the vet's written reason (AMEG B: "based on
# antimicrobial susceptibility testing, wherever possible").
JustificationKind = Literal["CULTURE", "VET_REASON"]
JUSTIFICATION_KINDS: tuple[JustificationKind, ...] = ("CULTURE", "VET_REASON")
# Why only a culture result will do: a category A combination, or a reserve
# drug for a male of a Bakrid's lot within RESERVE_BAKRID_WINDOW_DAYS of it.
CultureReason = Literal["CATEGORY_A", "BAKRID_LOT"]
MAX_PRESCRIPTION_REF_LENGTH = 120
MAX_JUSTIFICATION_LENGTH = 255

# ---------------------------------------------------------------------------
# The Bakrid caution's medicine kind (medicine-fu-01, pa-22 part 1, OD-16)
# ---------------------------------------------------------------------------
BakridMedicineKind = Literal["ANTIBIOTIC", "DRENCH", "OTHER"]
# The classes a drench gives (a dewormer or an oral coccidiostat).
DRENCH_KIND_CLASSES: tuple[str, ...] = (*ANTHELMINTIC_CLASSES, COCCIDIOSTAT)


def bakrid_medicine_kind(
    event_type: str, substances: Iterable[str], route: str | None
) -> BakridMedicineKind:
    """How the Bakrid caution words a row (OD-16: "keep that line for
    drenches only"): ANTIBIOTIC when it gives any antibiotic (never steer to a
    shorter hold, never switch antibiotics: Batey et al. 2024); DRENCH for a
    deworming record, or a row whose substances are all dewormers or
    coccidiostats given by mouth or by an unknown route; OTHER otherwise (an
    NSAID, an acaricide, a tick fever medicine, an injected ivermectin on a
    treatment, a vaccine, nothing named)."""
    codes = set(substances)
    if codes & set(ANTIBIOTICS):
        return "ANTIBIOTIC"
    if event_type == "DEWORMING":
        return "DRENCH"
    if (
        codes
        and route_class(route) in (None, "ORAL")
        and all(classes_of([code]) & set(DRENCH_KIND_CLASSES) for code in codes)
    ):
        return "DRENCH"
    return "OTHER"


# ---------------------------------------------------------------------------
# Tick checks and the farm's tick drug (medicine-fu-01, pa-27 part 2, OD-7)
# ---------------------------------------------------------------------------
# OD-7 (research P11): count the live adult ticks on 5 goats before a pen's
# treatment, and again 5 to 7 days after it.
TICK_CHECK_GOATS = 5
TICK_RECHECK_FROM_DAYS = 5
TICK_RECHECK_TO_DAYS = 7
# WAAVP 2022 ectoparasite guideline A.3.3.1 (90% on live attached ticks) and
# the EMA cattle ectoparasiticide guideline (more than 90% for ticks): the
# drug worked when the live ticks fell by at least 9 in 10.
ACARICIDE_MIN_EFFICACY_PERCENT = 90
# A research decision: fewer than 20 ticks counted before can show the drug
# worked but never that it failed (a small sample).
TICK_CHECK_MIN_TICKS_BEFORE = 20
# Engineering bound of one goat's count.
TICK_COUNT_MAX = 999
# A goat given another acaricide in the 7 days before a treatment is not
# counted (its ticks already met a drug), nor one dipped the day before (the
# test dip): a check of the same pen from the day before stands for the pen.
TICK_CHECK_RECENT_TREATMENT_DAYS = 7
TICK_CHECK_SAME_TREATMENT_DAYS = 1
# Late-pregnant and kidding does are only spot-treated (CAL-ECTOPARASITE), so
# they are never counted, and a pen of them is never asked: the pens
# levamisole avoids, and an open pregnancy from the late-pregnancy day.
SPOT_TREAT_ONLY_BUCKETS: tuple[str, ...] = ("PREGNANCY_LATE", "DELIVERY")
SPOT_TREAT_ONLY_FROM_GESTATION_DAY = GOAT_PROFILE.pregnancy_late_day
TickAnswer = Literal["COUNTED", "NOT_COUNTED", "NO_TICKS", "TEST_DIP"]
# COUNTED: 5 goats counted before treating; NOT_COUNTED: treated before
# counting (a recheck of 5 goats then, without a verdict of failure);
# NO_TICKS: lice or mange only; TEST_DIP: the test-dip goats, the pen is
# treated the next day.
TICK_CHECK_ANSWERS: tuple[TickAnswer, ...] = ("COUNTED", "NOT_COUNTED", "NO_TICKS", "TEST_DIP")
RECHECKED_TICK_ANSWERS: tuple[TickAnswer, ...] = ("COUNTED", "NOT_COUNTED")
TickResult = Literal["WORKED", "FAILED", "UNCLEAR"]
TICK_RESULTS: tuple[TickResult, ...] = ("WORKED", "FAILED", "UNCLEAR")
TickUnclearReason = Literal[
    "RETREATED", "GOAT_NOT_COUNTED", "NONE_LEFT", "NO_BEFORE_COUNT", "FEW_TICKS", "APPLICATION"
]
TICK_UNCLEAR_REASONS: tuple[TickUnclearReason, ...] = (
    "RETREATED",
    "GOAT_NOT_COUNTED",
    "NONE_LEFT",
    "NO_BEFORE_COUNT",
    "FEW_TICKS",
    "APPLICATION",
)
# The farm's tick drug: a pyrethroid until a recheck records that ticks
# survived one here, then amitraz by its label, then the drug the vet names.
TickDrug = Literal["PYRETHROID", "AMITRAZ", "VET"]
TICK_DRUGS: tuple[TickDrug, ...] = ("PYRETHROID", "AMITRAZ", "VET")
_TENTH_PERCENT = Decimal("0.1")


def tick_efficacy_percent(before: int, after: int) -> Decimal | None:
    """100 x (before - after) / before, to one decimal place (half up); None
    when nothing was counted before."""
    if before <= 0:
        return None
    return (Decimal(100) * (before - after) / before).quantize(
        _TENTH_PERCENT, rounding=ROUND_HALF_UP
    )


@dataclass(frozen=True)
class TickGoatCount:
    """One marked goat of a recheck: its live adult ticks before treating
    (None on a check counted only after), after (None: not counted), and
    whether it left the herd before the recount."""

    before: int | None
    after: int | None
    departed: bool = False


@dataclass(frozen=True)
class TickVerdict:
    """A recheck's verdict: WORKED, FAILED, UNCLEAR (with its reason), or
    CONFIRM (the counts would record a failure: the crew confirms them and
    the label application first). ``efficacy``: the fall in live ticks, when
    there were before counts."""

    result: TickResult | Literal["CONFIRM"]
    reason: TickUnclearReason | None
    efficacy: Decimal | None


def tick_verdict(
    answer: str,
    goats: Sequence[TickGoatCount],
    *,
    retreated: bool = False,
    failure_confirmed: bool = False,
    application_ok: bool = False,
) -> TickVerdict:
    """A recheck's verdict on live adult ticks (OD-7, OD-9's verdicts with an
    inconclusive band), in order:

    1. another acaricide given to a marked goat between the treatment and
       the recount: UNCLEAR RETREATED;
    2. a marked goat still in the herd left uncounted: UNCLEAR
       GOAT_NOT_COUNTED;
    3. no goat counted: UNCLEAR NONE_LEFT;
    4. a check counted only after the treatment (NOT_COUNTED): WORKED when no
       live tick is left, else UNCLEAR NO_BEFORE_COUNT (persisting ticks may
       be re-infestation: never a failure without before counts);
    5. 10 x the ticks after at most the ticks before (a fall of at least
       ACARICIDE_MIN_EFFICACY_PERCENT): WORKED;
    6. fewer than TICK_CHECK_MIN_TICKS_BEFORE before: UNCLEAR FEW_TICKS;
    7. not yet confirmed: CONFIRM;
    8. the pen not treated by the label: UNCLEAR APPLICATION;
    9. FAILED.

    A departed goat's counts are left out of both sums."""
    counted = [goat for goat in goats if not goat.departed and goat.after is not None]
    before = sum(goat.before or 0 for goat in counted)
    after = sum(goat.after or 0 for goat in counted)
    efficacy = tick_efficacy_percent(before, after) if answer == "COUNTED" and counted else None
    if retreated:
        return TickVerdict("UNCLEAR", "RETREATED", efficacy)
    if any(not goat.departed and goat.after is None for goat in goats):
        return TickVerdict("UNCLEAR", "GOAT_NOT_COUNTED", efficacy)
    if not counted:
        return TickVerdict("UNCLEAR", "NONE_LEFT", None)
    if answer != "COUNTED":
        if after == 0:
            return TickVerdict("WORKED", None, None)
        return TickVerdict("UNCLEAR", "NO_BEFORE_COUNT", None)
    if 10 * after <= before:
        return TickVerdict("WORKED", None, efficacy)
    if before < TICK_CHECK_MIN_TICKS_BEFORE:
        return TickVerdict("UNCLEAR", "FEW_TICKS", efficacy)
    if not failure_confirmed:
        return TickVerdict("CONFIRM", None, efficacy)
    if not application_ok:
        return TickVerdict("UNCLEAR", "APPLICATION", efficacy)
    return TickVerdict("FAILED", None, efficacy)


def acaricide_classes_of(substances: Iterable[str]) -> tuple[str, ...]:
    """The acaricide classes ``substances`` give, in ACARICIDE_CLASSES order."""
    found = classes_of(substances)
    return tuple(cls for cls in ACARICIDE_CLASSES if cls in found)


def farm_tick_drug(failed_classes: Iterable[str]) -> TickDrug:
    """The farm's tick drug from the acaricide classes that failed here
    (OD-7; DAHD: rotational use of different acaricides): PYRETHROID while
    no pyrethroid failed; AMITRAZ once one did and amitraz has not; VET (the
    drug the vet names) when both failed."""
    failed = set(failed_classes)
    if PYRETHROID not in failed:
        return "PYRETHROID"
    if FORMAMIDINE not in failed:
        return "AMITRAZ"
    return "VET"
